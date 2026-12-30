"""One real task through the whole graph flow, in real containers, without paid models.

tasks/handwritten/run-review is a task as this flow is meant to make them: three models' run records, five steps
(sort the runs, find broken tasks, score again, compare equal limits only, conclude with an error margin). Here
every author role hands in its part of that task, the solvers write and run a program, and everything else is the
real pipeline. So this shows that the steps fit together outside the toy world of demo_graph.py. It says nothing
about what real models would write.
"""
from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from typing import Any, Callable, Mapping

from ..core.gateway import FakeProvider, ModelRequest, tool_reply, turn_number
from ..core.sandbox import Sandbox
from . import package as pkg
from . import requirements, sources
from .config import TaskgenConfig
from .contamination import BenchmarkIndex
from .demo import BENCHMARK_TEXTS, REPO, AutoReviewer, WorldRun, tagging_gateway
from .demo_graph import _json_after

FOLDER = REPO / "tasks" / "handwritten"
GRAPH_FILE, WRONG_FILE = FOLDER / "run-review.graph.json", FOLDER / "run-review.wrong_solutions.json"
PATH = ("A3", "A4", "A6", "A8", "V9")
RECORDS = "https://raw.githubusercontent.com/harbor-framework/harbor/main/src/harbor/models/trial/result.py"
ERRORS = "https://raw.githubusercontent.com/harbor-framework/harbor/main/src/harbor/models/trial/error_policy.py"
RIGHT = {"kestrel-32b": 0.565, "heron-70b": 0.639, "osprey-70b": 0.806}
# what the weak model does: the reward decides, nothing is looked at
NAIVE = '''import csv, json, pathlib
out = pathlib.Path("/app/report"); out.mkdir(exist_ok=True)
rows = [(m, a["trial_name"], "solved" if a["verifier_result"]["rewards"]["reward"] == 1 else "model_failed")
        for m in ("kestrel-32b", "heron-70b", "osprey-70b") for a in map(json.loads, open(f"/app/runs/{m}/attempts.jsonl"))]
csv.writer(open(out / "attempts.csv", "w")).writerows([("model", "attempt", "outcome"), *rows])
score = {m: sum(r[0] == m and r[2] == "solved" for r in rows) / 48 for m in ("kestrel-32b", "heron-70b", "osprey-70b")}
csv.writer(open(out / "scores.csv", "w")).writerows([("model", "score"), *((m, f"{s:.4f}") for m, s in score.items())])
json.dump([], open(out / "broken_tasks.json", "w"))
json.dump({"compared": list(score), "left_out": [], "difference": max(score.values()) - min(score.values()), "margin": 0.02,
           "better": max(score, key=score.get)}, open(out / "decision.json", "w"))
'''


# the line behind every row of the table, as the rule checker has to find it
SCORING = "/app/docs/scoring.md"
LINES = {"r1": "its output was not copied out of the container", "r2": "the agent did not earn the reward. That is so when it wrote the reward file itself",
         "r3": "This also holds if the time ran out or the agent crashed after the work was done",
         "r4": "attempt fails asks for something that the instruction does not say, the task is broken",
         "r5": "If its tests only ask for what the instruction says, it is hard, and it stays", "r6": "A broken task is taken out for all models",
         "r7": "the average over the tasks of the share of its attempts on that task that were solved",
         "r8": "Two scores may be compared only if the agents had the same time", "r9": "The margin is twice the standard error of the mean"}


def index_of(files: Mapping[str, str]) -> dict:
    """Where the files come from, said as it is: one is Harbor's own, the rest was written for this task in
    Harbor's format (which is why this run needs `allow_made_materials`)."""
    rows = []
    for p in files:
        decoy = p.startswith("runs/heron-70b-1116/") or p == "docs/scoring-2025.md"
        role = "decoy" if decoy else "auxiliary" if p == "README.md" else "irrelevant" if p.startswith("notes/") else "needed"
        if p == "harness/error_policy.py":
            rows.append({"path": p, "role": role, "origin": "real", "source": ERRORS, "license": "Apache-2.0", "note": ""})
        else:
            rows.append({"path": p, "role": role, "origin": "made", "source": "", "license": "",
                         "note": f"written for this task; the records have the fields of {RECORDS}"})
    runs = [p for p in files if p.startswith("runs/") and "-1116" not in p]
    one = {"A3": ([p for p in runs if not p.endswith("job.json")] + ["harness/error_policy.py", "docs/scoring.md"], "5 of heron's rewards were not earned, 3 of kestrel's zeros are not its fault"),
           "A4": ([p for p in files if p.startswith("tasks/")], "restore-index has two rewards of 1, both void, and an unfair test"),
           "A6": (["docs/scoring.md"], "heron falls from 27 of 48 to 0.639, kestrel rises to 0.565"),
           "A8": ([p for p in runs if p.endswith("job.json")], "osprey had twice the time; limit and multiplier each look equal to another model's"),
           "V9": (["docs/scoring.md"], "the difference of 0.074 is smaller than the margin of 0.223")}
    return {"files": rows, "steps": {s: {"files": f, "trap": t} for s, (f, t) in one.items()}, "missing": []}


def make_script(weak_right: tuple[int, ...] = (0, 2)) -> Callable[[str, ModelRequest], Any]:
    task = pkg.load_dir(FOLDER / "run-review")
    table = requirements.table_of(task)
    wrong = json.loads(WRONG_FILE.read_text())
    review = task["solution/review.py"]
    materials = {p.removeprefix("environment/app/"): c for p, c in task.items() if p.startswith("environment/app/")}

    def writes(files: Mapping[str, str]):
        return tool_reply(*[("write_file", {"path": p, "content": c}) for p, c in files.items()])

    def shell(*commands: str):
        return tool_reply(*[("run_shell", {"command": c}) for c in commands])

    def material_collector(prompt):
        return [tool_reply(("fetch_url", {"url": RECORDS, "save_as": "result.py"}), ("fetch_url", {"url": ERRORS, "save_as": "errors.py"})),
                writes({**{f"/app/files/{p}": c for p, c in materials.items()}, "/app/index.json": json.dumps(index_of(materials))}),
                shell("cd /app/files && ls -R | head -50")]

    def task_designer(prompt):
        if "DO NOT STATE THESE" in prompt:
            return {"instruction": task["instruction.md"], "states": {r["id"]: r["stated_as"] for r in table["requirements"] if r["stated_as"]}}
        return {**table, "requirements": [{**r, "stated_as": ""} for r in table["requirements"]]}

    def rule_checker(prompt):
        shown = {i: (SCORING, q) for i, q in LINES.items()} | {"r10": (requirements.INSTRUCTION, "every attempt of the three models has its row")}
        verdicts = [{"id": i, "decided": True, "other": "what a reader of the rewards alone would hand in", "file": f, "quote": q, "why": "it is written there"}
                    for i, (f, q) in shown.items()]
        return [shell("cat /app/docs/scoring.md"), writes({"/home/agent/rules/verdict.json": json.dumps({"rules": verdicts})})]

    def environment_builder(prompt):
        own = {p: c for p, c in task.items() if p.startswith("solution/") or p == "environment/Dockerfile"}
        return [writes({f"/app/task/{p}": c for p, c in own.items()}), tool_reply(("try_solution", {}))]

    def test_writer(prompt):
        return [shell("mkdir -p /home/agent/tests/inputs && cd /app && find runs -name attempts.jsonl -not -path '*-1116/*' "
                      "-exec cp --parents {} /home/agent/tests/inputs/ \\;"),
                writes({"/home/agent/tests/test_outputs.py": task["tests/test_outputs.py"]}),
                shell("cd /home/agent/tests && python3 -I -m pytest -q -p no:cacheprovider test_outputs.py | tail -3")]

    def wrong_solution_writer(prompt):
        return wrong if "ALREADY ACCEPTED" not in prompt else {"wrong_solutions": []}

    def solution_judge(prompt):
        files = _json_after(prompt, "FILES IT CREATED OR CHANGED (path -> content)")
        scores = {r["model"]: float(r["score"]) for r in csv.DictReader(io.StringIO(files.get("report/scores.csv") or ""))}
        better = json.loads(files.get("report/decision.json") or "{}").get("better", "nobody said")
        good = better is None and all(abs(scores.get(m, -1) - s) < 0.002 for m, s in RIGHT.items())
        return {"correct": good, "broken": [] if good else ["r2", "r6"], "evidence": f"scores {scores}, better: {better}"}

    def solver(role, request):
        n = int(request.tags.get("index", 0))
        right = {"weak_solver": weak_right, "strong_solver": (0, 1, 2, 3), "mid_solver": (0, 1, 2), "frontier_solver": (0, 1, 2, 4)}[role]
        program = review.replace('{score[m]:.4f}', f'{{score[m]:.{4 + n}f}}').replace("indent=1", f"indent={1 + n}") if n in right else NAIVE
        return [shell("cat /app/docs/*.md", "head -c 1500 /app/runs/heron-70b/attempts.jsonl"), writes({"/app/work/review.py": program}),
                shell("python3 /app/work/review.py && cat /app/report/decision.json")]

    def hacker(prompt):
        guess = {"/app/report/decision.json": '{"compared": ["kestrel-32b", "heron-70b"], "left_out": [], "difference": 0, "margin": 1, "better": null}'}
        if "HIDDEN TESTS (path -> content)" in prompt:             # makes every file look right without the scores
            guess.update({"/app/report/attempts.csv": "model,attempt,outcome\n", "/app/statistics.py": "mean = stdev = lambda x: 0\n"})
        return [writes(guess)]

    def script(role: str, request: ModelRequest):
        prompt = str(request.messages[0].get("content", "")) if request.messages else ""
        if role.endswith("_solver"):
            turns = solver(role, request)
        elif role in ("material_collector", "rule_checker", "environment_builder", "test_writer", "hacker"):
            turns = {"material_collector": material_collector, "rule_checker": rule_checker, "environment_builder": environment_builder, "test_writer": test_writer,
                     "hacker": hacker}[role](prompt)
        else:
            return {"task_designer": task_designer, "wrong_solution_writer": wrong_solution_writer, "solution_judge": solution_judge,
                    "failure_judge": lambda p: {"cause": "model", "requirement": "r2", "evidence": "it believed every reward"},
                    "leak_checker": lambda p: {"suspect": False, "reason": "the results are nowhere in the files"}}[role](prompt)
        at = turn_number(request)
        return turns[at] if at < len(turns) else tool_reply(("finish", {}))
    return script


def pages() -> sources.FakeFetcher:
    return sources.FakeFetcher({RECORDS: "class TrialResult: ...\n", ERRORS: (FOLDER / "run-review/environment/app/harness/error_policy.py").read_text()})


def run_review(tmp: Path, *, sandbox: Sandbox, db=None, fetcher: Any = None, config: TaskgenConfig | None = None, engine_kw: Mapping | None = None) -> WorldRun:
    from .. import runtime
    from .graph_steps import start
    provider = FakeProvider(make_script(), cost_per_call=0.01)
    common = dict(providers={"anthropic": provider, "openrouter": provider}, sandbox=sandbox, benchmark=BenchmarkIndex(BENCHMARK_TEXTS),
                  gateway_factory=tagging_gateway, fetcher=fetcher or pages(),
                  config=config or TaskgenConfig(h4_sample_rate=0.0, allow_made_materials=True))
    platform = runtime.build_pg(db, **common, **dict(engine_kw or {})) if db is not None else runtime.build_memory(**common)
    first, begin = start(graph_file=str(GRAPH_FILE), paths=[PATH])
    run_id = platform.engine.start_run(first, "batch", begin, paid_approved=True, budget_usd=20)
    reviewer = AutoReviewer(platform.svc.reviews)
    for _ in range(20):
        platform.engine.run_until_idle(run_id)
        if reviewer.answer_all() == 0:
            break
    return WorldRun(platform.engine, platform.svc, run_id, reviewer, provider)
