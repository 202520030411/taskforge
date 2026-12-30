"""The coverage gate (D-046): hidden tests must fail solutions that break a stated rule and pass correct ones."""
import json

import pytest

from taskforge.core.sandbox import FakeSandbox, run_probes, session
from taskforge.core.sandbox.probes import PROBES_PER_CONTAINER, SHOWN_BYTES, RUNNER
from taskforge.taskgen import coverage
from taskforge.taskgen.config import AGENT_STEP_SLACK_S, PASS_CHECK_S, TaskgenConfig
from taskforge.taskgen.demo import FakeKit, WorldConfig
from taskforge.taskgen.schemas import (DifficultyRecord, GateResult, PassCheck, TaskDecision, TaskPackage,
                                       WrongSolutionSet)

ONE = dict(proposals=1, add_overlap_proposal=False)
NO_SAMPLING = TaskgenConfig(h4_sample_rate=0.0)


def coverage_gates(w):
    return [g for g in w.svc.store.all(GateResult) if g.gate == "coverage"]


def prompts(w, role, text=""):
    return [p for r, q in w.provider.calls if r == role and text in (p := str(q.messages[0]["content"]))]


# ------------------------------------------------------------------- the list
FILES = {"instruction.md": "# T\n\nWrite `total` to /app/out.txt.  Ignore\nblank lines. Keys go in ascending order.\n",
         "solution/solve.sh": "a = 1\nb = 2\nb = 2\n", "tests/test.sh": "exit 0\n"}


def entry(**changes):
    return {"id": "x", "quote": "Ignore blank lines", "patch": [{"path": "solution/solve.sh", "old": "a = 1", "new": "a = 3"}],
            "probe": "cat /app/out.txt", **changes}


@pytest.mark.parametrize("bad, why", [
    (entry(quote="Ignore empty lines"), "not in the instruction"),
    (entry(quote=""), "at least"),
    (entry(patch=[{"path": "solution/solve.sh", "old": "b = 2", "new": "b = 3"}]), "occurs 2 times"),
    (entry(patch=[{"path": "solution/solve.sh", "old": "a = 1", "new": "a = 1"}]), "two different"),
    (entry(patch=[{"path": "tests/test.sh", "old": "exit 0", "new": "exit 1"}]), "not a file of the reference solution"),
    (entry(patch=[]), "non-empty list"),
    (entry(probe=" "), "needs a 'probe'"),
    (entry(id="ok"), "used twice"),
    ("just text", "not an object"),
])
def test_entries_that_cannot_be_used_are_dropped_with_a_reason(bad, why):
    items, problems = coverage.parse({"wrong_solutions": [entry(id="ok"), bad]}, FILES)
    assert [w["id"] for w in items["wrong"]] == ["ok"]
    assert len(problems) == len(items["dropped"]) == 1 and why in problems[0]


def test_an_odd_id_is_cleaned_not_a_reason_to_lose_the_entry():
    ids = ("char_U+00DF", "status-case", "../../x", "", "a" * 99)
    items, problems = coverage.parse({"wrong_solutions": [entry(id=i) for i in ids]}, FILES)
    assert not problems and [w["id"] for w in items["wrong"]] == ["char_U_00DF", "status_case", "x", "entry_4", "a" * 60]


def test_one_entry_of_a_table_is_a_rule_that_can_be_quoted():
    files = {**FILES, "instruction.md": "Replace: `ß`->`ss`, `æ`->`ae`.\n"}
    items, problems = coverage.parse({"wrong_solutions": [entry(quote="`æ`->`ae`")]}, files)
    assert not problems and len(items["wrong"]) == 1


def test_a_quote_is_found_across_line_breaks_and_markdown_marks():
    items, problems = coverage.parse({"wrong_solutions": [entry(quote="Write total to  /app/out.txt")],
                                      "unchecked": [{"quote": "Ignore blank", "why": "-"}]}, FILES)
    assert not problems
    assert coverage.unmentioned(FILES["instruction.md"], items) == ["Keys go in ascending order."]
    two_rules = "Write the answer to /app/a.txt and a one-line note to /app/b.txt."
    assert coverage.unmentioned(two_rules, {"wrong": [{"quote": "Write the answer to /app/a.txt"}], "unchecked": []}) \
        == ["and a one-line note to /app/b.txt."]


# ------------------------------------------------------------------- the gate
def gate(world, *, min_wrong=8, change=lambda reply: None):
    kit = FakeKit(world)
    reply = kit.wrong_solutions(first=True)
    change(reply)
    return coverage.run_gate(FakeSandbox(), kit.package("t"), reply, min_wrong=min_wrong)


def test_tests_that_check_everything_pass_the_gate():
    res, _ = gate(WorldConfig())
    assert res.passed and res.details["wrong_solutions"] == res.details["caught"] == 10
    assert res.details["variants_accepted"] == 1 and res.details["unmentioned"] == []


def test_a_stated_rule_that_no_test_checks_fails_the_gate():
    res, found = gate(WorldConfig(untested_rule=True))
    assert res.reasons == ("coverage:rules_not_tested",)
    assert res.details["missed"] == [{"id": "note_missing", "quote": "a one-line note to /app/work.log"}]
    [m] = found["missed"]
    assert m["reference_prints"].startswith("computed from") and m["wrong_solution_prints"].startswith("nothing to say")


def test_tests_that_fail_a_correct_solution_fail_the_gate():
    res, found = gate(WorldConfig(strict_tests=True))
    assert res.reasons == ("coverage:tests_too_strict",) and [r["id"] for r in found["rejected"]] == ["other_tidy"]
    assert "tidy.txt" in found["rejected"][0]["test_output"]


def test_claims_that_are_not_shown_do_not_count():
    """A 'wrong' solution whose probe shows no difference, and a 'correct' variant that behaves differently."""
    def change(reply):
        reply["wrong_solutions"][0]["probe"] = "cat /app/work.log"           # the edit changes answer.txt
        reply["variants"][0]["patch"] = [{"path": "solution/files/answer.txt", "old": "42", "new": "7"}]
    res, _ = gate(WorldConfig(), change=change)
    assert res.passed and res.details["not_wrong"] == ["answer_0"] and res.details["wrong_solutions"] == 9
    assert res.details["variants_not_equal"] == ["other_tidy"]


def test_too_few_wrong_solutions_show_too_little():
    res, _ = gate(WorldConfig(), change=lambda r: r.update(wrong_solutions=r["wrong_solutions"][:3]))
    assert res.reasons == ("coverage:too_few_wrong_solutions",) and res.details["caught"] == 3


def test_a_probe_that_prints_something_new_each_time_is_left_out():
    n = iter(range(100))
    from taskforge.core.sandbox import ExecResult
    sb = FakeSandbox(programs={"date": lambda fs, a: ExecResult(0, str(next(n)))})
    kit = FakeKit(WorldConfig())
    reply = kit.wrong_solutions(first=True)
    reply["wrong_solutions"][0]["probe"] = "date"
    res, _ = coverage.run_gate(sb, kit.package("t"), reply, min_wrong=8)
    assert res.passed and res.details["unstable_probe"] == ["answer_0"] and sb.leaked == 0


def test_probes_are_split_over_containers_and_stop_on_time():
    sb, files = FakeSandbox(), FakeKit(WorldConfig()).package("t")
    image = sb.build(files)
    with session(sb, image, purpose="t") as sid:
        snap = sb.snapshot_app(sid)
    probes = {f"p{i:02d}": "cat /app/data/input.txt" for i in range(PROBES_PER_CONTAINER * 2 + 1)}
    assert {o.text for o in run_probes(sb, image, snap, probes).values()} == {"6 7\n"} and sb.verify_calls == 3
    assert len(run_probes(sb, image, snap, probes, stop_after_s=-1)) == PROBES_PER_CONTAINER      # one container, then stop
    with pytest.raises(ValueError):
        run_probes(sb, image, snap, {"a b": "ls"})
    # a full container's report fits in what a sandbox returns
    assert PROBES_PER_CONTAINER * (SHOWN_BYTES * 4 // 3 + 150) < 16000 and "base64" in RUNNER


# --------------------------------------------------------------- the workflow
def test_untested_rule_is_fixed_and_the_child_is_measured_with_the_same_list(world):
    w = world(WorldConfig(untested_rule=True, **ONE))
    [record] = w.svc.store.all(DifficultyRecord)
    assert (record.diagnosis, record.area, record.mutation) == ("coverage", "tests", "match_tests_to_instruction")
    first, second = coverage_gates(w)
    assert (first.task_id, first.passed, second.task_id, second.passed) == (record.parent_task, False, record.child_task, True)
    assert first.details["wrong_set_id"] == second.details["wrong_set_id"] and len(w.svc.store.all(WrongSolutionSet)) == 1
    assert w.engine.get(w.run_id, "gate_hack", f"task:{record.parent_task}") is None      # no money spent on the weak task
    assert not w.svc.store.find(TaskDecision, task_id=record.parent_task)
    assert w.export["accepted"] == [record.child_task]
    assert w.svc.store.get(record.child_task, TaskPackage).origin == "fix_coverage"


def test_the_writer_never_sees_the_hidden_tests(world):
    w = world(WorldConfig(**ONE))
    shown = prompts(w, "wrong_solution_writer")
    assert len(shown) == 1 and "solution/files/answer.txt" in shown[0]
    assert "tests/" not in shown[0] and "expect" not in shown[0].replace("expected.txt", "")


def test_a_writer_that_leaves_a_sentence_out_is_asked_again(world):
    w = world(WorldConfig(untested_rule=True, writer_forgets=1, **ONE))
    [again] = prompts(w, "wrong_solution_writer", "ALREADY ACCEPTED")
    assert "/app/work.log" in again.split("NOTHING COVERS YET")[1]
    assert coverage_gates(w)[0].details["missed"][0]["id"] == "note_missing"             # found thanks to the second call


def test_too_few_wrong_solutions_go_to_a_person(world):
    w = world(WorldConfig(writer_forgets=6, writer_too_few=True, **ONE))
    [h3] = [r for r in w.svc.reviews.all_items() if r.stage == "H3"]
    assert h3.material["why"] == "only 4 usable wrong solutions, 8 needed"


@pytest.mark.parametrize("fix, why, tried", [("nothing", "coverage fix changed nothing", 1),
                                             ("disputed", "the instruction may not decide these points: note_missing", 1),
                                             ("useless", "after 2 fixes the tests still miss 1 broken rules", 2)])
def test_a_fix_that_does_not_work_goes_to_a_person_with_the_evidence(world, fix, why, tried):
    w = world(WorldConfig(untested_rule=True, coverage_fix=fix, **ONE))
    [h3] = [r for r in w.svc.reviews.all_items() if r.stage == "H3"]
    assert why in h3.material["why"] and h3.material["coverage"]["missed"][0]["id"] == "note_missing"
    assert len(prompts(w, "task_builder", "WRONG SOLUTIONS THAT PASSED THE TESTS")) == tried
    assert not w.export["accepted"] and not w.engine.find(w.run_id, "gate_hack")


def test_a_new_instruction_gets_a_new_list(world):
    files = FakeKit(WorldConfig()).package("Summarise records 0")
    edit = {"files": {"instruction.md": files["instruction.md"] + "\nThe note must not be empty.\n"}}
    w = world(WorldConfig(weak_pass=(), strong_passes=False, **ONE),
              overrides={"H3": ("edit_instruction", "ambiguous_spec", edit)})
    edited = [d for d in w.svc.store.all(DifficultyRecord) if d.by == "human"]
    sets = {g.task_id: g.details["wrong_set_id"] for g in coverage_gates(w)}
    assert edited and sets[edited[0].parent_task] != sets[edited[0].child_task]


def test_harder_tests_keep_the_list(world):
    w = world(WorldConfig(weak_pass=tuple(range(10)), **ONE))                             # too easy -> harder tests
    [record] = w.svc.store.all(DifficultyRecord)
    sets = {g.task_id: g.details["wrong_set_id"] for g in coverage_gates(w)}
    assert record.area == "tests" and sets[record.parent_task] == sets[record.child_task]


def test_passing_runs_that_follow_every_rule_need_no_extra_review(world):
    w = world(WorldConfig(**ONE), config=NO_SAMPLING)
    checks = w.svc.store.all(PassCheck)
    assert len(checks) == 3 and all(c.n_probes == 10 and not c.breaks and c.n_other == 0 for c in checks)
    assert not [r for r in w.svc.reviews.all_items() if r.stage == "H4"]


def test_a_passing_run_that_breaks_a_rule_always_goes_to_a_person(world):
    w = world(WorldConfig(sloppy_passes=True, **ONE), config=NO_SAMPLING)
    [h4] = [r for r in w.svc.reviews.all_items() if r.stage == "H4"]
    assert h4.material["flags"] == ["passing_run_breaks_a_rule"]
    runs = h4.material["passing_runs_that_break_a_rule"]
    assert len(runs) == 3 and [r["rule"] for r in runs[0]["rules"]] == ["Read /app/data/input.txt"]
    assert runs[0]["rules"][0] | {"probe": ""} == {
        "rule": "Read /app/data/input.txt", "probe": "", "run_printed": "42\nforgot\n",
        "reference_printed": "42\nedge-case-handled\n", "wrong_solution_printed": "42 \nforgot it\n"}
    assert w.export["measures"]["passing_runs"] == {"probed": 3, "break_a_rule": 3}


def test_a_difference_counts_only_when_it_looks_like_the_wrong_solution():
    """The pilot's inventory task: line endings are left open, accepting Arabic digits is not."""
    from taskforge.core.sandbox import ProbeOutput
    def printed(text): return ProbeOutput(str(hash(text)), text)
    ref = {i: {"hash": printed(t).hash, "text": t} for i, t in
           {"digits": "stock []\nrejects: A,W1,12,bad\n", "city": "Rome\nrejects:\n", "same": "x\n"}.items()}
    wrong = {"digits": "stock [A W1 12]\nrejects:\n", "city": " Rome \nrejects:\n", "same": "y\n"}
    run = {"digits": "stock [A W1 12]\r\nrejects:\r\n", "city": "Rome\r\nrejects:\r\n", "same": "x\n"}
    breaks, other = coverage.compare_pass(ref, wrong, {i: printed(t) for i, t in run.items()})
    assert [b["id"] for b in breaks] == ["digits"] and other == 1


class FailFirstAttempt(FakeSandbox):
    """The first wrong solution cannot be stored, once."""
    def __init__(self):
        super().__init__()
        self.armed = True

    def snapshot_app(self, sid):
        if self.armed and self.boxes[sid].get("/app/answer.txt", "").strip() == "43":
            self.armed = False
            raise RuntimeError("could not store the attempt")
        return super().snapshot_app(sid)


def test_a_wrong_solution_that_could_not_be_run_is_run_again(world):
    w = world(WorldConfig(**ONE), sandbox=FailFirstAttempt(), config=NO_SAMPLING)
    keys = [s.key for s in w.engine.find(w.run_id, "try_wrong_solution")]
    assert len(keys) == 12 and [k.rsplit(":", 1)[1] for k in keys if "#r" in k] == ["answer_0#r1"]
    assert coverage_gates(w)[0].details["caught"] == 10 and len(w.export["accepted"]) == 1


def test_the_time_for_probing_a_pass_fits_in_the_agent_step():
    from taskforge.core.sandbox.probes import PROBE_TIMEOUT_S
    one_container = PROBES_PER_CONTAINER * (PROBE_TIMEOUT_S + 3) + 20
    assert 900 + 150 + 420 + PASS_CHECK_S + one_container <= AGENT_STEP_SLACK_S


def test_the_list_for_the_handwritten_task_is_usable():
    from taskforge.taskgen import package as pkg
    from taskforge.taskgen.demo import HANDWRITTEN, HANDWRITTEN_WRONG
    files = pkg.load_dir(HANDWRITTEN)
    items, problems = coverage.parse(json.loads(HANDWRITTEN_WRONG.read_text()), files)
    assert not problems and len(items["wrong"]) == 20 and len(items["variants"]) == 3
    assert coverage.unmentioned(files["instruction.md"], items) == []


def test_the_author_of_the_tests_can_only_dispute_what_was_shown():
    """On the first real task it disputed r11, a row that was no longer in the table, and the task went to a person."""
    from taskforge.core.errors import ModelOutputError
    from taskforge.taskgen.agents import builder
    files = {"instruction.md": "Write a.", "tests/test_outputs.py": "def test_a(): pass\n"}
    report = {"missed": [], "rejected": [{"id": "attempt_1", "why_correct": "all right", "files": {}, "test_output": "E"}]}

    class Says:
        def __init__(self, **reply): self.reply = reply
        def ask_json(self, role, **kw): return self.reply
    with pytest.raises(ModelOutputError, match="r11"):
        builder.cover_rules(Says(files={}, disputed=[{"id": "r11", "why": "open"}]), files, report)
    new = {"tests/test_outputs.py": "def test_b(): pass\n"}
    assert builder.cover_rules(Says(files=new, disputed=[{"id": "r11", "why": "open"}]), files, report) == (new, [])
    assert builder.cover_rules(Says(files={}, disputed=[{"id": "attempt_1", "why": "open"}]), files, report)[1][0]["id"] == "attempt_1"
