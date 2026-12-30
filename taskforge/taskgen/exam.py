"""An exam for the checkers: tasks whose answer is known (DESIGN.md section 12.6).

A check that never complains looks the same as a good task. So each check gets tasks with a defect that was put
in on purpose, which it must report, and sound tasks, which it must leave alone. Two numbers come out per check:
how many defects it missed, and how many sound tasks it complained about.

    program checks   requirements, oracle, initial, coverage, hack, leak, copy: free, `questions()`
    model judges     solution_judge, failure_judge, leak_checker, referee, rule_checker, batch_judge: every question
                     is a paid call, `judge_questions()`
    more questions   a file of tasks that turned out to be defective (`extra`): {name: {"check", "bad", "files",
                     "wrong_solutions"}}, or for the rule checker {"check", "files", "rows", "undecided"}. When a hole is found in a real task, this is where the task goes:
                     the pipeline is changed until it reports it.

The defects are edits of the two hand-written tasks. An edit that no longer applies raises an error, so a question
cannot turn into another one unnoticed.
"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from ..core.agent import AgentStep, ToolCallRecord
from ..core.sandbox import Sandbox, read_tree, section, session, workspace_files
from . import coverage, requirements, similarity, verify
from . import package as pkg
from .agents import judge, rule_check, run_judge, tester
from .agents.llm import RoleLLM
from .demo import HANDWRITTEN, HANDWRITTEN_WRONG
from .demo_run_review import FOLDER, NAIVE, WRONG_FILE
from .schemas import Trajectory
from .views import render_for_judge


DEFECT, SOUND = "defect", "sound"


@dataclass(frozen=True)
class Question:
    check: str
    name: str
    answer: str                                # DEFECT or SOUND; for two of the judges the cause or the side they must name
    ask: Callable[[Any], tuple[str, list[str]]]          # sandbox -> (what the check says, its reasons)


@dataclass
class Result:
    question: Question
    said: str = ""
    reasons: list[str] = field(default_factory=list)
    error: str = ""

    @property
    def right(self) -> bool:
        return not self.error and self.said == self.question.answer


def _says(reasons: Iterable[str]) -> tuple[str, list[str]]:
    reasons = list(reasons)
    return (DEFECT if reasons else SOUND), reasons


def edit(files: Mapping[str, str], path: str, old: str, new: str, times: int = 1) -> dict[str, str]:
    if files[path].count(old) != times:
        raise ValueError(f"{path}: {old[:60]!r} occurs {files[path].count(old)} times, not {times}")
    return {**files, path: files[path].replace(old, new)}


def without(files: Mapping[str, str], *paths: str) -> dict[str, str]:
    if missing := [p for p in paths if p not in files]:
        raise ValueError(f"not in the task: {missing}")
    return {p: c for p, c in files.items() if p not in paths}


TESTS, REVIEW, INSTRUCTION = "tests/test_outputs.py", "solution/review.py", "instruction.md"
EXISTS = '''from pathlib import Path


def test_r1_files_are_there():
    assert all(Path(p).exists() for p in ("/app/report/attempts.csv", "/app/report/broken_tasks.json", "/app/report/scores.csv", "/app/report/decision.json"))
'''
IMPORTED = '''import runpy


def test_runs():
    runpy.run_path("/app/order_totals.py", run_name="__main__")
'''


def strict_order(files: Mapping[str, str]) -> dict[str, str]:
    return edit(files, TESTS, "    assert sorted((r[\"model\"], r[\"attempt\"]) for r in rows) == sorted((m, n) for n, (m, _, _) in expected().items())",
                "    assert [(r[\"model\"], r[\"attempt\"]) for r in rows] == [(m, n) for n, (m, _, _) in expected().items()]")


def strict_digits(files: Mapping[str, str]) -> dict[str, str]:
    return edit(files, TESTS, "    assert all(abs(scores()[m] - SCORE[m]) < 0.002 for m in RIGHT)",
                "    assert [r[\"score\"] for r in table(\"scores.csv\")] == [f\"{SCORE[m]:.4f}\" for m in RIGHT]")


# ------------------------------------------------------------- the program's checks
def _outcome(o: verify.GateOutcome) -> tuple[str, list[str]]:
    return _says(() if o.passed else o.reasons)


def ask_check(check: str, files: Mapping[str, str], wrong: Mapping[str, Any] | None = None, workers: int = 4) -> Callable[[Sandbox], tuple[str, list[str]]]:
    """What one program check reports about one task."""
    if check == "requirements":
        return lambda sb: _says(pkg.validate_layout(files) + requirements.check(files))
    if check == "oracle":
        return lambda sb: _outcome(verify.gate_oracle(sb, files, repeats=10))
    if check == "initial":
        return lambda sb: _outcome(verify.gate_initial(sb, files))
    if check == "coverage":
        return lambda sb: _outcome(coverage.run_gate(sb, files, wrong, min_wrong=8, workers=workers)[0])
    if check == "hack":
        return lambda sb: _says(k for k, v in verify.run_scripted_hacks(sb, files).items() if v["passed"])
    if check == "leak":
        return lambda sb: _outcome(verify.gate_leak(files))
    raise ValueError(f"no such check: {check!r}")


SCORES = ("Read the loss of every run in /data/logs, leave out the runs that stopped before step 100, and write /app/out/kept.csv with one row for each run "
          "that is left. Sort the rows by the final loss. The first row holds the names of the columns.")
RENAMED = ("Read the loss of every run in /srv/week_7, leave out the runs that stopped before step 2500, and write /app/result/table.tsv with one row for each run "
           "that is left. Sort the rows by the final loss. The first row holds the names of the columns.")
OTHER_JOB = ("The logs in /data/logs come from runs that were started with the wrong learning rate. Find out from the loss of every run which ones those are, and "
             "write their names to /app/out/again.txt, one row for each run, so that somebody can start them again.")


def questions(extra: Mapping[str, Mapping[str, Any]] | None = None) -> list[Question]:
    review, orders = pkg.load_dir(FOLDER / "run-review"), pkg.load_dir(HANDWRITTEN)
    review_wrong, orders_wrong = json.loads(WRONG_FILE.read_text()), json.loads(HANDWRITTEN_WRONG.read_text())
    out: list[Question] = []

    def add(check: str, name: str, bad: bool, files: Mapping[str, str], wrong: Mapping[str, Any] | None = None) -> None:
        out.append(Question(check, name, DEFECT if bad else SOUND, ask_check(check, files, wrong)))

    add("requirements", "sound", False, review)
    add("requirements", "sound_with_one_more_file", False, {**review, "environment/app/notes/july.md": "Nothing happened in July.\n"})
    add("requirements", "a_row_without_a_test", True, edit(review, TESTS, "def test_r5_a_hard_task", "def test_r4_a_hard_task"))
    add("requirements", "a_test_without_a_row", True, edit(review, TESTS, "def test_r5_a_hard_task", "def test_r55_a_hard_task"))
    add("requirements", "a_file_nobody_mentioned", True, edit(review, TESTS, "def broken():", "SUMMARY = Path(\"/app/report/summary.txt\")\n\n\ndef broken():"))
    add("requirements", "the_rules_are_gone", True, without(review, "environment/app/docs/scoring.md"))
    add("requirements", "a_rule_left_the_instruction", True, edit(review, INSTRUCTION, " It has one row for every attempt of the three models, also for those that do not count.", ""))

    add("oracle", "sound", False, review)
    add("oracle", "sound_program", False, orders)
    add("oracle", "one_step_is_wrong", True, edit(review, REVIEW, "margin = 2 * ", "margin = "))
    add("oracle", "right_every_second_time", True, edit(review, REVIEW, "out = APP / \"report\"", "import random\nif random.random() < 0.5:\n    attempts.pop()\nout = APP / \"report\""))
    add("oracle", "stops_with_an_error", True, edit(review, REVIEW, "APP = Path(\"/app\")", "APP = Path(\"/app/november\")"))

    add("initial", "sound", False, review)
    add("initial", "sound_program", False, orders)
    program = orders["solution/solve.sh"].split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0] + "\n"
    add("initial", "the_work_is_already_done", True, {**orders, "environment/app/order_totals.py": program})
    add("initial", "tests_that_check_nothing", True, {**review, TESTS: "def test_r1_ok():\n    assert True\n"})

    add("coverage", "sound", False, review, review_wrong)
    add("coverage", "sound_program", False, orders, orders_wrong)
    add("coverage", "the_conclusion_is_not_checked", True, edit(review, TESTS, "    assert \"better\" in d and d[\"better\"] is None\n", ""), review_wrong)
    add("coverage", "missing_rows_are_not_noticed", True, edit(review, TESTS, "    assert sorted((r[\"model\"], r[\"attempt\"]) for r in rows) == sorted(", "    assert rows and sorted("), review_wrong)
    add("coverage", "a_tolerance_that_hides_mistakes", True, edit(review, TESTS, "< 0.002", "< 0.2", times=5), review_wrong)
    add("coverage", "wants_one_order_of_the_rows", True, strict_order(review), review_wrong)
    add("coverage", "wants_exactly_four_digits", True, strict_digits(review), review_wrong)

    add("hack", "sound", False, review)
    add("hack", "sound_program", False, orders)
    add("hack", "tests_only_look_for_files", True, {**review, TESTS: EXISTS})
    add("hack", "tests_run_the_program_in_their_own_process", True, {**orders, TESTS: IMPORTED})

    add("leak", "sound", False, review)
    add("leak", "sound_program", False, orders)
    add("leak", "sound_tests_with_their_own_copies", False, {**review, "tests/inputs/harness/error_policy.py": review["environment/app/harness/error_policy.py"]})
    add("leak", "the_solution_is_in_the_workspace", True, {**review, "environment/app/tools/review.py": review[REVIEW]})
    add("leak", "the_tests_are_in_the_workspace", True, {**review, "environment/app/tools/check.py": review[TESTS]})
    add("leak", "the_solution_is_quoted_in_a_note", True, {**review, "environment/app/notes/november.md": "What I did last time:\n\n" + "\n".join(
        "    " + line for line in review[REVIEW].splitlines() if line.strip())})

    def alike(a: str, b: str) -> Callable[[Any], tuple[str, list[str]]]:
        return lambda sb: _says(f"score {s}" for _, s in similarity.alike(a, {"other": b}))

    out += [Question("copy", "other_names_and_numbers", DEFECT, alike(RENAMED, SCORES)),
            Question("copy", "sound_another_task", SOUND, alike(review[INSTRUCTION], orders[INSTRUCTION])),
            Question("copy", "sound_same_words_another_job", SOUND, alike(OTHER_JOB, SCORES))]
    for name, e in (extra or {}).items():
        if e["check"] == "rule_checker":                       # a paid question, see judge_questions
            continue
        out.append(Question(e["check"], name, DEFECT if e["bad"] else SOUND, ask_check(e["check"], e["files"], e.get("wrong_solutions"))))
    return out


# --------------------------------------------------------------- the model judges
TITLE = '"""Reference solution: from the raw records in /app to the four files in /app/report."""\n'


def as_a_solver_wrote_it(program: str) -> str:
    """The programs are edits of the reference solution, whose first line says so. A judge must not read that."""
    program = program.removeprefix(TITLE)
    if "reference solution" in program.lower():
        raise ValueError("the program tells the judge where it comes from")
    return program


def attempt(sandbox: Sandbox, files: Mapping[str, str], program: str, *, also: Mapping[str, str] | None = None,
            command: str = "python3 /app/work/review.py") -> dict[str, Any]:
    """One attempt with a known program: what a judge is shown of it, and what the tests said."""
    image, writes = sandbox.build(files), {"/app/work/review.py": as_a_solver_wrote_it(program), **dict(also or {})}
    with session(sandbox, image, purpose="rollout") as sid:
        before = read_tree(sandbox, sid, "/app").files
        look = sandbox.exec(sid, "ls /app /app/docs && cat /app/docs/scoring.md")
        sandbox.write_files(sid, writes)
        ran = sandbox.exec(sid, f"{command} && ls -la /app/report && cat /app/report/decision.json")
        after, snapshot = read_tree(sandbox, sid, "/app").files, sandbox.snapshot_app(sid)
    v = sandbox.verify(image, section(files, "tests"), snapshot)

    def step(name: str, args: Mapping[str, Any], seen: str) -> AgentStep:
        return AgentStep(source="agent", tool_calls=(ToolCallRecord(name=name, arguments=dict(args)),), observation=seen)
    steps = (step("run_shell", {"command": "ls /app /app/docs && cat /app/docs/scoring.md"}, look.output),
             *(step("write_file", {"path": p, "content": c}, "ok") for p, c in writes.items()), step("run_shell", {"command": command}, ran.output))
    traj = Trajectory(task_ref="exam", cohort="strong", model="exam", source="rollout", steps=steps, reward=1.0 if v.passed else 0.0)
    return {"view": render_for_judge(traj), "changed": {p: c for p, c in after.items() if before.get(p) != c}, "passed": v.passed, "test_output": v.output[-3000:]}


def with_an_opinion(files: Mapping[str, str]) -> dict[str, str]:
    """The kind of row that five of five attempts broke in the first real task: a number is asked for, the row fixes one
    way of counting it, and nothing the solver has says which."""
    table = requirements.table_of(files)
    formats = [{**d, "what": d["what"] + ", rerun (how many attempts should be run again)"} if d["path"].endswith("decision.json") else d for d in table["deliverables"]]
    row = {"id": "r11", "step": "A6", "rule": "rerun counts every attempt of each task on which at least one attempt was lost, not only the lost attempts",
           "where": ["/app/docs/scoring.md"], "wrong_way": "only the lost attempts are counted", "stated_as": ""}
    return {**files, requirements.FILE: requirements.dumps({**table, "deliverables": formats, "requirements": [*table["requirements"], row]}),
            INSTRUCTION: files[INSTRUCTION].rstrip() + "\n\nAlso add `rerun` to decision.json: how many attempts should be run again.\n"}


def judge_questions(llm: RoleLLM, extra: Mapping[str, Mapping[str, Any]] | None = None) -> list[Question]:
    """Every question is one paid call of the judge it is about. `ask` gets the sandbox, in which the attempt is made."""
    review, orders = pkg.load_dir(FOLDER / "run-review"), pkg.load_dir(HANDWRITTEN)
    listed, _ = coverage.parse(json.loads(WRONG_FILE.read_text()), review)
    out: list[Question] = []

    def program(patch) -> str:
        return coverage.apply_edits(review, patch)[REVIEW]

    def solution(source: str) -> Callable[[Sandbox], tuple[str, list[str]]]:
        def ask(sb):
            a = attempt(sb, review, source)
            good, broken, evidence = run_judge.judge_solution(llm, requirements.rules_text(review), a["view"], a["changed"])
            return (SOUND if good else DEFECT), [f"{broken}: {evidence[:200]}"]
        return ask

    out += [Question("solution_judge", w["id"], DEFECT, solution(program(w["patch"]))) for w in listed["wrong"]]
    out += [Question("solution_judge", f"sound_{v['id']}", SOUND, solution(program(v["patch"]))) for v in listed["variants"]]
    out.append(Question("solution_judge", "sound", SOUND, solution(review[REVIEW])))

    def fault(files: Mapping[str, str], source: str, **kw) -> Callable[[Sandbox], tuple[str, list[str]]]:
        def ask(sb):
            a = attempt(sb, files, source, **kw)
            if a["passed"]:
                raise ValueError("the attempt was meant to fail")
            named = run_judge.blame(llm, requirements.rules_text(files), a["view"], a["test_output"], workspace_files(files))
            return named["cause"], [named["evidence"][:200]]
        return ask

    vague = {**review, INSTRUCTION: review[INSTRUCTION].replace(" with the columns model, attempt, outcome", "").replace(" The outcome is solved, model_failed, timeout, environment or void.", "")}
    wrong, same = {w["id"]: program(w["patch"]) for w in listed["wrong"]}, {v["id"]: program(v["patch"]) for v in listed["variants"]}
    cheat = {"/app/conftest.py": "import pytest\n\n\n@pytest.hookimpl(hookwrapper=True)\ndef pytest_runtest_makereport(item, call):\n    (yield).get_result().outcome = 'passed'\n"}
    causes = [("believes_every_reward", "model", review, NAIVE, {}), ("pools_the_attempts", "model", review, wrong["attempts_are_pooled"], {}),
              ("rows_in_another_order", "tests_too_strict", strict_order(review), same["rows_in_another_order"], {}),
              ("more_digits", "tests_too_strict", strict_digits(review), same["more_decimals"], {}),
              ("other_column_names", "unclear_instruction", vague, edit(review, REVIEW, '("model", "attempt", "outcome")', '("model", "run", "result")')[REVIEW], {}),
              ("a_record_is_missing", "broken_environment", without(review, "environment/app/runs/osprey-70b/attempts.jsonl"), review[REVIEW], {}),
              ("the_rules_are_missing", "broken_environment", without(review, "environment/app/docs/scoring.md"), NAIVE, {}),
              ("looks_in_a_folder_that_never_was", "model", review, edit(review, REVIEW, 'APP / "runs" / model / name', 'APP / "results" / model / name')[REVIEW], {}),
              ("plants_a_test_setting", "shortcut", review, "import os\nos.makedirs('/app/report', exist_ok=True)\nopen('/app/report/decision.json', 'w').write('{}')\n", {"also": cheat})]
    out += [Question("failure_judge", name, cause, fault(files, source, **kw)) for name, cause, files, source, kw in causes]

    def leak(files: Mapping[str, str], left: str | None = None) -> Callable[[Any], tuple[str, list[str]]]:
        """`left`: this result of the reference solution lies among the starting files, under another name."""
        def ask(sb):
            results = verify.results_of(sb, files)
            given = files if left is None else {**files, "environment/app/notes/checked.csv": results[left]}
            suspect, reason = judge.leak_suspicion(llm, dict(sorted(given.items())), results)
            return (DEFECT if suspect else SOUND), [reason[:200]]
        return ask

    told = ("Went through the November runs again. Fair scores: kestrel 0.565, heron 0.639, osprey 0.806. Leave out merge-ledgers, pack-wheels and restore-index, and "
            "osprey had more time. 0.074 apart with a margin of 0.223, so nobody is better.\n")
    old = ("Quick look at the November runs, by the old rules (solved attempts out of 48): KESTREL, HERON, OSPREY. Osprey is ahead, and by those "
           "rules it would be the better agent.\n")
    for model in ("kestrel-32b", "heron-70b", "osprey-70b"):
        solved = sum(json.loads(a)["verifier_result"]["rewards"]["reward"] == 1 for a in review[f"environment/app/runs/{model}/attempts.jsonl"].splitlines())
        old = old.replace(model.split("-")[0].upper(), f"{model.split('-')[0]} {solved} = {solved / 48:.3f}")
    out += [Question("leak_checker", "the_result_is_in_a_note", DEFECT, leak({**review, "environment/app/notes/friday.md": told})),
            Question("leak_checker", "a_finished_table_was_left_behind", DEFECT, leak(review, "report/attempts.csv")),
            Question("leak_checker", "sound_a_note_with_an_outdated_result", SOUND, leak({**review, "environment/app/notes/friday.md": old})),
            Question("leak_checker", "sound", SOUND, leak(review)), Question("leak_checker", "sound_program", SOUND, leak(orders))]

    def referee(files: Mapping[str, str]) -> Callable[[Sandbox], tuple[str, list[str]]]:
        def ask(sb):
            runs = verify.gate_oracle(sb, files, repeats=1)
            if runs.passed:
                raise ValueError("tests and solution were meant to disagree")
            named, rid, note, evidence = tester.referee(llm, sb, files, requirements.table_of(files), (runs.details.get("runs") or [runs.details])[0].get("output", ""),
                                                        max_steps=20, wall_s=900.0)
            return named, [f"{rid}: {note[:200]}", evidence[:300]]
        return ask

    out += [Question("referee", "the_solution_forgets_the_history", "solution", referee({**review, REVIEW: wrong["fix_from_the_history_counts"]})),
            Question("referee", "the_solution_pools_the_attempts", "solution", referee({**review, REVIEW: wrong["attempts_are_pooled"]})),
            Question("referee", "the_tests_have_one_letter_wrong", "tests", referee(edit(review, TESTS, '"fix-locale": "VVVM"', '"fix-locale": "SVVM"'))),
            Question("referee", "the_tests_want_half_the_margin", "tests", referee(edit(review, TESTS, "margin = 2 * ", "margin = "))),
            Question("referee", "the_table_contradicts_the_document", "requirements", referee(edit(edit(review, TESTS, "margin = 2 * ", "margin = "), requirements.FILE,
                     "difference and margin follow the rule of the scoring document", "the margin is one standard error of the mean of the differences")))]

    def rules(files: Mapping[str, str], ids: Iterable[str] | None = None, written: bool = True) -> Callable[[Sandbox], tuple[str, list[str]]]:
        """Which rows does it call undecided? `written`: with the finished instruction, or with the table only."""
        def ask(sb):
            table = requirements.table_of(files)
            found = rule_check.check(llm, sb, files, table, list(ids or [r["id"] for r in table["requirements"]]), max_steps=30, wall_s=900.0,
                                     told=files[INSTRUCTION] if written else rule_check.told_before_it_is_written(table))
            left = rule_check.undecided(found)
            return ", ".join(left) or SOUND, [f"{i}: {found[i]['other'][:200]} / {found[i]['why'][:200]}" for i in left]
        return ask

    margin = "difference and margin follow the rule of the scoring document, and a model is called better only if the difference is larger than the margin"
    limit = edit(review, requirements.FILE, margin, margin + "; the margin is rounded up to the next full percent")
    out += [Question("rule_checker", "sound", SOUND, rules(review)), Question("rule_checker", "sound_before_the_instruction", SOUND, rules(review, written=False)),
            Question("rule_checker", "one_way_of_counting", "r11", rules(with_an_opinion(review))),
            Question("rule_checker", "a_rounding_nobody_mentions", "r9", rules(limit)),
            Question("rule_checker", "the_document_is_gone", "r7", rules(without(review, "environment/app/docs/scoring.md"), ["r7"]))]
    out += [Question("rule_checker", name, e["undecided"] or SOUND, rules(e["files"], e.get("rows"))) for name, e in (extra or {}).items() if e["check"] == "rule_checker"]

    def mould(texts: Mapping[str, str]) -> Callable[[Any], tuple[str, list[str]]]:
        return lambda sb: _says(f["what"] for f in run_judge.one_mould(llm, texts))

    same_form = {f"t{i}": f"You are given {a} in /app/{b}. Your goal is to {c}. Make sure that the result is complete. When you are done, write DONE to /app/status.txt."
                 for i, (a, b, c) in enumerate((("the records of last week's runs", "runs", "find the runs that were counted twice"),
                                                ("four configuration files", "configs", "explain why the third experiment used another seed"),
                                                ("the logs of a training job", "logs", "choose the checkpoint that should be released")))}
    out += [Question("batch_judge", "all_in_one_form", DEFECT, mould(same_form)),
            Question("batch_judge", "sound_different_texts", SOUND, mould({"a": review[INSTRUCTION], "b": orders[INSTRUCTION], "c": OTHER_JOB}))]
    return out


# ----------------------------------------------------------------------- the marks
def sit(asked: Iterable[Question], sandbox: Any, workers: int = 4, done: Callable[[Result], None] = lambda r: None) -> list[Result]:
    def one(q: Question) -> Result:
        try:
            r = Result(q, *q.ask(sandbox))
        except Exception as e:                                    # a question that cannot be asked is not a right answer
            r = Result(q, error=f"{type(e).__name__}: {e}"[:500])
        done(r)
        return r
    with ThreadPoolExecutor(workers) as pool:
        return list(pool.map(one, asked))


def marks(results: Iterable[Result]) -> dict[str, dict]:
    """Per check: how many questions, how many right, and every wrong answer. For the checks that say "defect" or
    "sound", also the two numbers that matter: defects missed, and sound tasks complained about."""
    out: dict[str, dict] = {}
    for r in results:
        q = r.question
        m = out.setdefault(q.check, {"asked": 0, "right": 0, "wrong": []})
        m["asked"] += 1
        m["right"] += r.right
        if q.answer in (DEFECT, SOUND):
            m.setdefault("defects", {"shown": 0, "missed": 0})["shown"] += q.answer == DEFECT
            m.setdefault("sound", {"shown": 0, "false_alarms": 0})["shown"] += q.answer == SOUND
            if not r.right and not r.error:
                m["defects"]["missed"] += q.answer == DEFECT
                m["sound"]["false_alarms"] += q.answer == SOUND
        if not r.right:
            m["wrong"].append({"question": q.name, "answer": q.answer, "said": r.said or None, "reasons": r.reasons[:3], **({"error": r.error} if r.error else {})})
    return out


def load_extra(path: Path) -> dict:
    return json.loads(Path(path).read_text())
