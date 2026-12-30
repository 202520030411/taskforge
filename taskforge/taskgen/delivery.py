"""The delivery: what somebody who wants to use the accepted tasks of a run gets (DESIGN.md section 12.6).

    manifest.json                 what is in here: every task, where its parts are, and the hash of every file
    tasks/<name>/                 the task in Harbor's layout, ready to run
    records/<name>/quality.json   what was shown about it (quality.py): wrong solutions, correct solutions, solve rates, sources
    records/<name>/requirements.json, wrong_solutions.json, gates.json
    records/<name>/attempts/*.json   every attempt behind these numbers, complete: commands, outputs, reward, and in
                                  task_ref the version of the task it was made on
    scores.json                   solve rates per task and solver
    QUALITY.md                    the same in one table, for people

Nothing under records/ may reach a solver: it says what the hidden tests check.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from . import quality, requirements
from .schemas import ExportRecord, GateResult, SolutionSet, TaskPackage, Trajectory, WrongSolutionSet

FORMAT = "taskforge-delivery/1"


def _json(value: Any) -> str:
    return json.dumps(value, indent=1, ensure_ascii=False, default=str) + "\n"


def name_of(svc, task_id: str) -> str:
    """Readable, and different for every task: the steps of its path, and the first characters of its hash."""
    path, short = quality.path_of(svc, task_id), task_id.split(":", 1)[1][:8]
    return "-".join([*(a.lower() for a in path.arrows), short]) if path else f"task-{short}"


def _percent(value: float | None) -> str:
    return "-" if value is None else f"{value:.0%}"


def _table(cards: Mapping[str, Mapping[str, Any]]) -> str:
    roles = list(dict.fromkeys(r for c in cards.values() for r in c.get("solve_rates", {})))
    head = ["task", "wrong solutions the tests fail", "correct solutions the tests pass", "reference solution",
            *(f"solve rate, {r.removesuffix('_solver')}" for r in roles), "files of unknown license"]
    rows = []
    for name, c in cards.items():
        w, k, ref = c.get("wrong_solutions", {}), c.get("correct_solutions", {}), c.get("reference_solution", {})
        rates = [c.get("solve_rates", {}).get(r, {}) for r in roles]
        unknown = sum(f["origin"] != "made" and f["license"].strip().lower() in ("", "unknown", "unconfirmed", "none") for f in c.get("starting_files", []))
        rows.append([name, f"{w.get('failed_by_the_tests', '-')} of {w.get('tried', '-')}", f"{k.get('passed_by_the_tests', '-')} of {k.get('correct', '-')}",
                     f"{ref.get('passed', '-')} of {ref.get('runs', '-')}",
                     *(f"{_percent(r.get('rate'))} ({r.get('passes')} of {r['passes'] + r['model_failures']})" if r else "-" for r in rates), str(unknown)])
    return "\n".join("| " + " | ".join(r) + " |" for r in [head, ["---"] * len(head), *rows])


def build(svc, run_id: str, outcomes: Sequence[Mapping[str, Any]], export: ExportRecord) -> dict[str, str]:
    """{path in the delivery: text}. `outcomes`: those of the run; only the accepted tasks are delivered."""
    files, cards, listed, scores = {}, {}, [], {}
    history = {o["task_id"]: o.get("versions") for o in outcomes if o.get("task_id")}
    for task_id in export.accepted_task_ids:
        name, task = name_of(svc, task_id), svc.store.get(task_id, TaskPackage)
        package = svc.store.get_json_blob(task.files_blob)
        table = package.pop(requirements.FILE, None)
        files.update({f"tasks/{name}/{p}": c for p, c in package.items()})
        base, c = f"records/{name}", quality.card(svc, task_id, history.get(task_id))
        cards[name] = c
        files[f"{base}/quality.json"] = _json(c)
        if table:
            files[f"{base}/{requirements.FILE}"] = table
        gates = {g.gate: g for g in svc.store.find(GateResult, task_id=task_id)}
        files[f"{base}/gates.json"] = _json({g: {"passed": r.passed, "reasons": r.reasons, "details": r.details} for g, r in gates.items()})
        if "coverage" in gates:
            kept = svc.store.get(gates["coverage"].details["wrong_set_id"], WrongSolutionSet)
            files[f"{base}/wrong_solutions.json"] = _json(svc.store.get_json_blob(kept.items_blob))
        attempts = {t.id: t for t in svc.store.find(Trajectory, task_ref=task_id)}
        if set_id := (gates["solutions"].details.get("solutions_id") if "solutions" in gates else None):
            # the strong attempts may be older than the last correction of the tests, which only graded them again
            attempts.update({i: svc.store.get(i, Trajectory) for i in svc.store.get(set_id, SolutionSet).parents if i.startswith("trajectory:")})
        for t in attempts.values():
            files[f"{base}/attempts/{t.cohort}-{t.rollout_index:02d}-{t.id.split(':', 1)[1][:6]}.json"] = _json(
                t.model_dump(mode="json", exclude={"parents", "produced_by", "schema_version"}))
        scores[name] = c.get("solve_rates")
        listed.append({"name": name, "task": f"tasks/{name}", "records": base, "task_id": task_id, "attempts": len(attempts),
                       "steps": [s["step"] for s in c.get("steps", [])], "gates": sorted(c["gates"])})
    files["scores.json"] = _json(scores)
    files["QUALITY.md"] = ("# Quality card\n\n" + _table(cards) + "\n\n"
                           "A wrong solution is the reference solution with one step done wrong; each was run. A correct solution is a strong model's "
                           "own result, judged without the tests' verdict. A solve rate leaves out attempts that failed because of the task or the "
                           "environment. Details and sources: `records/<task>/quality.json`.\n")
    files["manifest.json"] = _json({
        "format": FORMAT, "run": run_id, "export": export.id, "tasks": listed, "funnel": export.funnel, "measures": export.measures,
        "not_for_solvers": ["records/", "tasks/*/tests/", "tasks/*/solution/"],
        "files": {p: hashlib.sha256(c.encode()).hexdigest() for p, c in sorted(files.items())}})
    return files


def write(files: Mapping[str, str], folder: Path) -> None:
    folder = Path(folder)
    if folder.exists() and any(folder.iterdir()):
        raise FileExistsError(f"{folder} is not empty")
    for p, c in files.items():
        (folder / p).parent.mkdir(parents=True, exist_ok=True)
        (folder / p).write_text(c)


def check(folder: Path) -> list[str]:
    """What does not fit the manifest: changed, missing and unlisted files."""
    folder = Path(folder)
    listed = json.loads((folder / "manifest.json").read_text())["files"]
    there = {str(p.relative_to(folder)): p for p in folder.rglob("*") if p.is_file() and p != folder / "manifest.json"}
    return ([f"missing: {p}" for p in sorted(set(listed) - set(there))] + [f"not in the manifest: {p}" for p in sorted(set(there) - set(listed))]
            + [f"changed: {p}" for p in sorted(set(listed) & set(there)) if hashlib.sha256(there[p].read_bytes()).hexdigest() != listed[p]])


def of_run(platform, run_id: str) -> dict[str, str]:
    """The delivery of a finished run."""
    step = platform.engine.get(run_id, "export", "batch")
    if step is None or not step.output:
        raise ValueError(f"run {run_id} has exported nothing yet")
    return build(platform.svc, run_id, step.input["outcomes"], platform.svc.store.get(step.output["export_id"], ExportRecord))
