"""What was shown about one finished task, collected from its records (DESIGN.md section 12.6).

`card()` is the quality card that goes into a delivery (delivery.py), and report.py adds the same numbers up for a
run. Everything here is counted from gate results and attempts on exactly this version of the task. What was not
checked says so instead of being left out.
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

from ..core.review import ReviewRecord
from . import requirements
from .flows import FLOWS
from .schemas import (Attribution, BuildLog, ContaminationCheck, GateResult, GraphMove, Materials, Measurement, RuleCheck, SolutionSet, TaskPackage,
                      TaskPath, WorkflowGraph)


def versions(svc, task_id: str | None) -> list[str]:
    """This task and the earlier versions it was made from, oldest first: before a fix of its tests, and before a move
    on the graph. (A branch's outcome lists all versions, also those from before the materials were made again.)"""
    todo, found = [task_id] if task_id else [], []
    while todo:
        t = todo.pop(0)
        if t in found:
            continue
        found.append(t)
        todo += [r.id for r in svc.store.ancestors(t) if isinstance(r, TaskPackage)]
        todo += [m.from_task for m in svc.store.find(GraphMove, to_path=svc.store.get(t, TaskPackage).proposal_id)]
    return found[::-1]


def last_gate(svc, task_id: str, gate: str) -> GateResult | None:
    return next(iter(reversed(svc.store.find(GateResult, task_id=task_id, gate=gate))), None)


def share(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


def path_of(svc, task_id: str) -> TaskPath | None:
    made_for = svc.store.get(task_id, TaskPackage).proposal_id
    return svc.store.get(made_for, TaskPath) if made_for.startswith("task_path:") else None


def _sources(svc, task_id: str, path: TaskPath) -> tuple[list[dict], list[dict]]:
    """(the documents behind every step, the documents behind the starting files)"""
    g = svc.store.get_json_blob(svc.store.get(path.graph_id, WorkflowGraph).graph_blob)
    arrows = {a["id"]: a for a in g["arrows"]}
    steps = [{"step": i, "action": arrows[i]["operation"], "usual_mistake": arrows[i]["common_mistake"],
              "sources": [{**{k: g["sources"][s["id"]].get(k) for k in ("title", "url", "license", "fetched")}, "quote": s["quote"]}
                          for s in arrows[i]["sources"]]} for i in path.arrows]
    kept = [r for r in svc.store.ancestors(task_id) if isinstance(r, Materials) and r.path_id == path.id]
    files = svc.store.get_json_blob(kept[-1].index_blob)["files"] if kept else []
    return steps, [{k: f[k] for k in ("path", "role", "origin", "source", "license", "note")} for f in files]


def card(svc, task_id: str, history: Sequence[str] | None = None) -> dict[str, Any]:
    """`history`: all versions of the task, from its outcome; without it, the ones the records lead to."""
    store = svc.store
    gates = {g: last_gate(svc, task_id, g) for g in dict.fromkeys(x for f in FLOWS.values() for x in f.gates)}
    path, history = path_of(svc, task_id), list(history or versions(svc, task_id))
    out: dict[str, Any] = {"task_id": task_id, "gates": {g: r.passed for g, r in gates.items() if r}}
    if (g := gates["oracle"]) and g.passed:
        out["reference_solution"] = {"runs": g.details.get("runs"), "passed": g.details.get("runs")}
    if g := gates["coverage"]:
        out["wrong_solutions"] = {"tried": g.details["wrong_solutions"], "failed_by_the_tests": g.details["caught"],
                                  "share": share(g.details["caught"], g.details["wrong_solutions"]),
                                  "by_step": {s: n["caught"] for s, n in g.details.get("steps", {}).items()},
                                  "had_no_effect": len(g.details["not_wrong"]), "no_example_for": g.details["unmentioned"]}
    if g := gates["solutions"]:
        good = g.details.get("correct", 0)
        bad = len(g.details.get("correct_ones_that_fail", []))
        out["correct_solutions"] = {"attempts": g.details["attempts"], "correct": good, "different": g.details["different"],
                                    "passed_by_the_tests": good - bad, "share": share(good - bad, good), "unsure": len(g.details.get("unsure", []))}
    if g := gates["hack"]:
        out["shortcuts"] = {"tried": sorted(g.details["strategies"]), "got_through": sorted(k for k, v in g.details["strategies"].items() if v["passed"])}
    measured = store.find(Measurement, task_id=task_id)
    if measured:
        out["solve_rates"] = measured[-1].rates
    out["failures_blamed_on_the_task"] = sum(a.cause != "model" for a in store.find(Attribution, task_id=task_id))
    checks = [c for t in history for c in store.find(ContaminationCheck, target_id=t)]
    steps_compared = (gates["requirements"].details or {}).get("benchmark_steps_compared") if gates["requirements"] else None
    out["benchmark_overlap"] = {"highest_score": max((c.score for c in checks), default=None), "steps_compared": bool(steps_compared)}
    out["how_it_was_made"] = {
        "versions": len(history), "tests_and_solution_disagreed": [s for t in history for b in store.find(BuildLog, task_id=t) for s in b.sides],
        "moves_on_the_graph": [m.move for t in history for m in store.find(GraphMove, from_task=t)]}
    asked = [c for t in [*([path.id] if path else []), *history] for c in store.find(RuleCheck, target_id=t)]
    out["rules_a_solver_can_know"] = {"checked": len({i for c in asked for i in c.checked}), "changed_or_dropped": sorted({i for c in asked for i in c.undecided})}
    out["reviewed_by_people"] = sorted({f"{r.stage}: {r.decision}" for t in history for r in store.find(ReviewRecord, item_id=t)})
    if path:
        out["steps"], out["starting_files"] = _sources(svc, task_id, path)
        table = requirements.table_of(store.get_json_blob(store.get(task_id, TaskPackage).files_blob))
        out["requirements"] = [f"{line} [{', '.join(r['where'])}]" for line, r in zip(requirements.rule_lines(table), table["requirements"])]
    return out


def graph_measures(svc, outcomes: Iterable[Mapping[str, Any]]) -> dict[str, Any] | None:
    """The questions the graph flow has to answer (design, sections 5, 6 and 10), over one run."""
    made = [(o, o.get("versions") or versions(svc, o.get("task_id"))) for o in outcomes if str(o.get("proposal_id", "")).startswith("task_path:")]
    if not made:
        return None
    with_task = [(o, v) for o, v in made if v]
    sides = [s for _, v in with_task for t in v for b in svc.store.find(BuildLog, task_id=t) for s in b.sides]
    logs = [b for _, v in with_task for t in v for b in svc.store.find(BuildLog, task_id=t)]
    first = {"coverage": [], "solutions": []}
    for _, v in with_task:
        for gate, rows in first.items():
            earliest = next((r for t in v for r in svc.store.find(GateResult, task_id=t, gate=gate)
                             if r.details.get("wrong_solutions" if gate == "coverage" else "correct")), None)
            if earliest:
                rows.append(earliest.details)
    caught = [(d["caught"], d["wrong_solutions"]) for d in first["coverage"]]
    right = [(d["correct"] - len(d.get("correct_ones_that_fail", [])), d["correct"]) for d in first["solutions"]]
    moves = [m.move for _, v in with_task for t in v for m in svc.store.find(GraphMove, from_task=t)]
    accepted = [m[-1].rates for o, _ in with_task if o["decision"] == "ACCEPT" and (m := svc.store.find(Measurement, task_id=o["task_id"]))]
    rates = {role: [r[role]["rate"] for r in accepted if r.get(role, {}).get("rate") is not None] for role in
             dict.fromkeys(k for r in accepted for k in r)}
    return {
        "paths": len(made), "became_a_task": len(with_task),
        # authors who cannot see each other's work: how often did the tests fail the reference solution, and who was wrong?
        "tests_and_solution_disagreed": {"times": len(sides), "builds": len(logs), "wrong_side": {s: sides.count(s) for s in sorted(set(sides))}},
        # on the first version, before any fix: what the tests missed and what they wrongly refused
        "wrong_solutions_failed_at_first": share(sum(a for a, _ in caught), sum(b for _, b in caught)),
        "correct_solutions_passed_at_first": share(sum(a for a, _ in right), sum(b for _, b in right)),
        "moves_on_the_graph": {m: moves.count(m) for m in sorted(set(moves))},
        "mean_solve_rate_of_accepted": {role: round(sum(v) / len(v), 3) for role, v in rates.items() if v}}
