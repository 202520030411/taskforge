"""The steps only the graph flow has (DESIGN.md section 12.6). The checks it shares are in workflow.py.

    read_sources -> mine_graph (mine_source per document) -> join_graph -> h0_graph -> make_tasks
    per path:  find_materials -> write_requirements -> check_rules (mend_rules) -> build_environment -> write_tests -> try_build
                 -> (settle -> back to the side that is wrong) -> write_instruction -> store_task
                 -> the checks in flows.GRAPH
    its own checks:  gate_requirements, gate_solutions (collect_solutions, judge_solutions, doubt_rules),
                     measure (attribute, move_on_graph)
    at the end:  batch_check -> h5_audit -> h6_decide -> export

Keys: while a task is being made there is no task id yet, so its steps are keyed "path:<path id>#<hop>"; every
time the work goes back to an earlier step, hop is one higher. From the first check on the key is "task:<id>".
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Iterable, Mapping

from ..core.engine import Done, Fork, Next, Resource, Spawn
from ..core.errors import ModelOutputError
from ..core.hashing import content_hash
from ..core.sandbox import read_tree, section, session, workspace_files
from . import graph, materials, requirements, similarity, sources, verify
from . import difficulty as diff
from . import package as pkg
from .agents import collector, designer, environment, graph_miner, rule_check, run_judge, tester
from .config import AGENT_STEP_TIMEOUT_S, BUILD_STEP_TIMEOUT_S
from .flows import GRAPH, flow_of
from .schemas import (Attribution, BuildLog, ContaminationCheck, ExportRecord, GateResult, GraphMove, Materials,
                      Measurement, PublicPage, RuleCheck, SolutionSet, SourceDoc, TaskDecision, TaskPackage, TaskPath, Trajectory,
                      WorkflowGraph, WrongSolutionSet)
from .views import render_for_judge
from .workflow import (Services, _decision, _llm, _prewarm, _review, _runs, _spawn_child, _svc, _wrong_set,
                       accept_or_review, branch_outcomes, carry, files_of, finish, gate_map, go_on, make_task, record_gate, seen,
                       step)


# ------------------------------------------------------------------ the graph
def graph_of(svc: Services, graph_id: str) -> dict:
    return svc.store.get_json_blob(svc.store.get(graph_id, WorkflowGraph).graph_blob)


def _store_graph(ctx, g: Mapping[str, Any], *, parents: Iterable[str], quotes_checked: bool, reviewed: bool) -> str:
    svc = _svc(ctx)
    wrong = graph.problems(g)
    if wrong:
        raise graph.GraphError(f"this graph cannot be used: {wrong[:10]}")
    return svc.store.put(WorkflowGraph(domain=g["domain"], graph_blob=svc.store.put_json_blob(g), n_points=len(g["points"]),
                                       n_arrows=len(g["arrows"]), quotes_checked=quotes_checked, reviewed=reviewed,
                                       parents=tuple(parents), produced_by=ctx.step_run_id))


def start(*, graph_file: str | None = None, folder: str | None = None, domain: str = "", graph_id: str | None = None,
          n: int | None = None, paths: Iterable[Iterable[str]] = ()) -> tuple[str, dict]:
    """The first step of a run of this flow and its input: from a graph file, from a folder of documents, or from a
    graph a person has already reviewed. `paths` names the paths; without it `n` of them are drawn."""
    if sum(map(bool, (graph_file, folder, graph_id))) != 1:
        raise ValueError("give one of: a graph file, a folder of documents, the id of a reviewed graph")
    if folder and not domain:
        raise ValueError("documents need a domain, e.g. 'ML training and evaluation'")
    paths = [list(p) for p in paths]
    if graph_file:                                            # say now what is wrong, not when a worker gets there
        g = graph.load(json.loads(Path(graph_file).read_text()))
        wrong = graph.problems(g) + [f"not a path that can be used: {' '.join(p)}" for p in paths if not graph.is_good(g, p)]
        if wrong:
            raise ValueError("; ".join(wrong[:10]))
    more = {"n": n, "paths": paths}
    if graph_id:
        return "make_tasks", {"graph_id": graph_id, **more}
    return "read_sources", {**({"graph_file": str(Path(graph_file).resolve())} if graph_file else
                               {"folder": str(Path(folder).resolve()), "domain": domain}), **more}


def _wanted(inp: Mapping[str, Any]) -> dict:
    return {k: inp[k] for k in ("n", "paths") if k in inp}


@step("read_sources")
def read_sources(ctx, inp):
    """Either a graph that already exists as a file (`graph_file`), or documents to mine one from (`folder`)."""
    svc = _svc(ctx)
    if inp.get("graph_file"):
        g = graph.load(json.loads(Path(inp["graph_file"]).read_text()))
        gid = _store_graph(ctx, g, parents=(), quotes_checked=False, reviewed=False)
        return Next(Spawn("h0_graph", "batch", {"graph_id": gid, **_wanted(inp)}))
    kept, refused = [], []
    for d in sources.load_folder(Path(inp["folder"])):
        why = sources.benchmark_text(d["text"], svc.benchmark)
        if why:
            refused.append({"source": d["source_id"], "why": why})
            continue
        kept.append(svc.store.put(SourceDoc(**{k: v for k, v in d.items() if k != "text"},
                                            text_blob=svc.store.put_json_blob(d["text"]), produced_by=ctx.step_run_id)))
    if not kept:
        return Done({"documents": 0, "refused": refused})
    return Next(Spawn("mine_graph", "batch", {"source_ids": kept, "domain": inp["domain"], **_wanted(inp)}),
                output={"documents": len(kept), "refused": refused})


@step("mine_graph")
def mine_graph(ctx, inp):
    if ctx.resume is None:
        return Fork(*[Spawn("mine_source", f"source:{s}", {"source_id": s, "domain": inp["domain"]})
                      for s in inp["source_ids"]])
    arrows = [a for r in ctx.resume.results if r.status == "SUCCEEDED" for a in r.output["arrows"]]
    failed = sum(r.status != "SUCCEEDED" for r in ctx.resume.results)
    if not arrows:
        return Done({"arrows": 0, "failed_documents": failed})
    return Next(Spawn("join_graph", "batch", {**inp, "arrows": arrows}),
                output={"arrows": len(arrows), "failed_documents": failed})


@step("mine_source", resource=Resource.LLM, timeout_s=AGENT_STEP_TIMEOUT_S)
def mine_source(ctx, inp):
    svc = _svc(ctx)
    doc = svc.store.get(inp["source_id"], SourceDoc)
    arrows, dropped = graph_miner.mine(_llm(ctx), inp["domain"], doc.title, svc.store.get_json_blob(doc.text_blob))
    return Done({"arrows": [{**a, "source_id": doc.source_id} for a in arrows], "dropped": dropped})


@step("join_graph", resource=Resource.LLM, timeout_s=AGENT_STEP_TIMEOUT_S)
def join_graph(ctx, inp):
    svc = _svc(ctx)
    docs = [svc.store.get(s, SourceDoc) for s in inp["source_ids"]]
    listed = {d.source_id: {"title": d.title, "url": d.url, "license": d.license, "fetched": d.fetched,
                            "text_sha256": d.text_sha256} for d in docs}
    g = graph_miner.join(_llm(ctx), inp["domain"], inp["arrows"], listed)
    gid = _store_graph(ctx, graph.without(g, ()), parents=inp["source_ids"], quotes_checked=True, reviewed=False)
    return Next(Spawn("h0_graph", "batch", {"graph_id": gid, **_wanted(inp)}))


@step("h0_graph", resource=Resource.HUMAN)
def h0_graph(ctx, inp):
    """A person strikes out the arrows that are not real work. One look here serves every task made later."""
    svc = _svc(ctx)
    g, rec = graph_of(svc, inp["graph_id"]), svc.store.get(inp["graph_id"], WorkflowGraph)
    if ctx.resume is None:
        paths = graph.all_paths(g)
        return _review(ctx, "H0", inp["graph_id"], "PROPOSED", {
            "domain": g["domain"], "paths": len(paths), "quotes_checked": rec.quotes_checked,
            "arrows": [{"id": a["id"], "from": [g["points"][p] for p in a["from"]], "action": a["operation"],
                        "to": g["points"][a["to"]], "level": a["level"], "usual_mistake": a["common_mistake"],
                        "mistake_from": a["mistake_from"], "looks_like": a["mistake_shows_up_as"],
                        "quotes": [f"{s['quote']} [{g['sources'][s['id']]['url']}]" for s in a["sources"]]}
                       for a in g["arrows"]]}, (inp["graph_id"],))
    _, payload = _decision(ctx)
    kept = graph.without(g, payload.get("drop") or [])
    if not kept["arrows"] or not kept["ends"]:
        return Done({"graph_id": None, "why": "nothing is left of the graph"})
    gid = _store_graph(ctx, kept, parents=(inp["graph_id"],), quotes_checked=rec.quotes_checked, reviewed=True)
    return Next(Spawn("make_tasks", "batch", {"graph_id": gid, **_wanted(inp)}), output={"graph_id": gid})


# ------------------------------------------------------------ paths and the batch
def _made_before(svc: Services, g: Mapping[str, Any]) -> list[tuple[tuple[str, ...], str]]:
    """(path, task) for the tasks earlier runs exported on the same work. Arrow names mean something only within
    one graph, so the actions behind them are compared as well."""
    actions = {a["id"]: a["operation"] for a in g["arrows"]}
    out = []
    for export in svc.store.all(ExportRecord):
        for task_id in export.accepted_task_ids:
            made_for = svc.store.get(task_id, TaskPackage).proposal_id
            if not made_for.startswith("task_path:"):
                continue
            path = svc.store.get(made_for, TaskPath)
            theirs = {a["id"]: a["operation"] for a in graph_of(svc, path.graph_id)["arrows"]}
            if all(actions.get(i) == theirs[i] for i in path.arrows):
                out.append((path.arrows, task_id))
    return out


@step("make_tasks")
def make_tasks(ctx, inp):
    """Choose the paths, then make one task per path. A second task for the same job starts only when the first
    is finished, so that its author can be shown what must be different."""
    svc, cfg = _svc(ctx), _svc(ctx).config
    g = graph_of(svc, inp["graph_id"])
    before = _made_before(svc, g)
    if ctx.resume is None:
        if not svc.store.get(inp["graph_id"], WorkflowGraph).reviewed:
            raise graph.GraphError("nobody has reviewed this graph (H0)")
        chosen = [tuple(p) for p in inp.get("paths") or []]
        wrong = [p for p in chosen if not graph.is_good(g, p)]
        if wrong:
            raise graph.GraphError(f"not paths of this graph that can be used: {wrong}")
        if not chosen:
            chosen = graph.pick(g, inp.get("n") or cfg.paths_per_run, [p for p, _ in before], seed=ctx.run_id,
                                per_job=cfg.tasks_per_job)
        if not chosen:
            return Done({"paths": 0, "why": "every job in this graph already has its tasks"})
        waves: dict[int, list[str]] = {}
        for i, arrows in enumerate(chosen):
            taken = [*(p for p, _ in before), *chosen[:i]]
            variant = 1 + sum(graph.same_job(arrows, p) for p in taken)
            if not graph.has_room(arrows, taken, cfg.tasks_per_job):      # only paths a person named can get here
                raise graph.GraphError(f"{' '.join(arrows)}: this job already has {cfg.tasks_per_job} tasks")
            pid = svc.store.put(TaskPath(graph_id=inp["graph_id"], arrows=arrows, variant=variant,
                                         parents=(inp["graph_id"],), produced_by=ctx.step_run_id))
            waves.setdefault(variant, []).append(pid)
        state = {"waves": [waves[v] for v in sorted(waves)], "outcomes": [], "failed": []}
    else:
        state = dict(ctx.resume.state)
        done, lost = branch_outcomes(ctx.resume.results)
        state.update(outcomes=state["outcomes"] + done, failed=state["failed"] + lost)
    if state["waves"]:
        wave, state["waves"] = state["waves"][0], state["waves"][1:]
        made = before + [(svc.store.get(o["proposal_id"], TaskPath).arrows, o["task_id"]) for o in state["outcomes"]
                         if o.get("task_id")]
        spawns = []
        for pid in wave:
            arrows = svc.store.get(pid, TaskPath).arrows
            begin = {"flow": GRAPH.name, "proposal_id": pid, "pattern_id": inp["graph_id"], "hop": 0, "rebuild_round": 0,
                     "move_round": 0, "note": "", "sibling_ids": [t for p, t in made if graph.same_job(arrows, p)]}
            spawns.append(Spawn("find_materials", _key(begin), begin))
        return Fork(*spawns, state=state)
    return Next(Spawn("batch_check", "batch", {"outcomes": state["outcomes"], "failed_branches": state["failed"]}))


@step("batch_check", resource=Resource.LLM)
def batch_check(ctx, inp):
    """The accepted tasks side by side. The tasks are finished and measured, so nothing is rewritten here: of two
    tasks from one mould, one is dropped. What the judge notices goes to the person at H6."""
    svc, cfg = _svc(ctx), _svc(ctx).config
    accepted = [o for o in inp["outcomes"] if o["decision"] == "ACCEPT"]
    texts = {o["task_id"]: files_of(svc, o["task_id"])["instruction.md"] for o in accepted}
    dropped: dict[str, str] = {}
    for pair in similarity.copies(texts):
        if pair["a"] not in dropped and pair["b"] not in dropped:
            dropped[pair["b"]] = f"batch:looks_like:{pair['a']}"
    kept: list[tuple[str, ...]] = []
    for o in accepted:                                       # moving on the graph can bring a third task to one job
        arrows = svc.store.get(o["proposal_id"], TaskPath).arrows
        if o["task_id"] in dropped:
            continue
        if not graph.has_room(arrows, kept, cfg.tasks_per_job):
            dropped[o["task_id"]] = "batch:job_has_enough_tasks"
        else:
            kept.append(arrows)
    outcomes = []
    for o in inp["outcomes"]:
        if o["task_id"] in dropped:
            o = {**o, "decision": "REJECT", "reasons": [dropped[o["task_id"]]]}
            svc.store.put(TaskDecision(task_id=o["task_id"], decision="REJECT", reasons=tuple(o["reasons"]),
                                       gates=gate_map(svc, o["task_id"]), parents=(o["task_id"],), produced_by=ctx.step_run_id))
        outcomes.append(o)
    left = {t: s for t, s in texts.items() if t not in dropped}
    try:
        findings = run_judge.one_mould(_llm(ctx), left) if len(left) > 1 else []
    except ModelOutputError as e:
        findings = [{"what": f"not judged: {e}", "quotes": {}}]
    return Next(Spawn("h5_audit", "batch", {**inp, "outcomes": outcomes, "findings": findings}))


# ----------------------------------------------------------------- making a task
SHOWN_COPIES = 5                    # how many texts to keep away from an author is shown at once


def _key(inp: Mapping[str, Any]) -> str:
    return f"path:{inp['proposal_id']}#{inp['hop']}"


def _to(name: str, inp: Mapping[str, Any], *, back: bool = False, **changes) -> Next:
    """On to the step `name` with everything made so far; `back` when that step has run before for this path."""
    nxt = {**inp, **changes, "hop": inp["hop"] + bool(back)}
    return Next(Spawn(name, _key(nxt), nxt))


def _path_steps(svc: Services, path_id: str) -> list[dict]:
    path = svc.store.get(path_id, TaskPath)
    return graph.steps(graph_of(svc, path.graph_id), path.arrows)


def _siblings(svc: Services, inp: Mapping[str, Any]) -> list[dict]:
    """What the other tasks on this job ask for. Never their solutions or tests."""
    tables = [requirements.table_of(files_of(svc, t)) for t in inp.get("sibling_ids") or []]
    return [{"goal": t["goal"], "requirements": requirements.rule_lines(t)} for t in tables if t]


def rebuild(ctx, inp, note: str):
    """Make the task again from its materials, with a note on what was wrong with them."""
    if inp.get("rebuild_round", 0) >= _svc(ctx).config.rebuild_rounds:
        return Next(Spawn("h3_fix", ctx.key, carry(inp, why=f"{note} (it was already rebuilt once)")))
    begin = {k: inp[k] for k in ("flow", "proposal_id", "pattern_id", "sibling_ids", "materials_id", "move_round", "hop")}
    begin["seen_tasks"] = seen(inp)
    return _to("find_materials", {**begin, "rebuild_round": inp.get("rebuild_round", 0) + 1}, back=True, note=note)


@step("find_materials", resource=Resource.AGENT, timeout_s=BUILD_STEP_TIMEOUT_S)
def find_materials(ctx, inp):
    svc, cfg = _svc(ctx), _svc(ctx).config
    path = svc.store.get(inp["proposal_id"], TaskPath)
    earlier, note = svc.store.get(inp["materials_id"], Materials) if inp.get("materials_id") else None, inp.get("note", "")
    if earlier is None:                                       # what an earlier attempt at this path collected is not paid for twice
        known = svc.store.find(Materials, path_id=path.id)
        whole, refused = [m for m in known if not m.problems], [m for m in known if m.problems]
        if whole and not note:
            return _to("write_requirements", inp, materials_id=whole[-1].id, flags=_license_flags(svc, whole[-1]))
        if refused:
            earlier = refused[-1]
            note = "\n".join([*filter(None, [note]), "An earlier attempt left these files, and a program refused them. Keep what is "
                              "good and correct this:", *(f"- {p}" for p in earlier.problems)])
    pages: dict[str, str] = {}                                # url -> record id

    def page(url: str) -> str:
        known = svc.store.find(PublicPage, url=url)
        if known:
            pages[url] = known[0].id
            return svc.store.get_json_blob(known[0].text_blob)
        if svc.fetcher is None:
            raise sources.SourceError("this system has no web access configured")
        text = svc.fetcher.get(url)
        why = sources.benchmark_text(text, svc.benchmark)
        if why:
            raise sources.SourceError(f"this page may not be used: {why}")
        pages[url] = svc.store.put(PublicPage(url=url, text_sha256=hashlib.sha256(text.encode()).hexdigest()[:16],
                                              text_blob=svc.store.put_json_blob(text), produced_by=ctx.step_run_id))
        return text

    start, known_pages = None, {}
    if earlier:
        index = svc.store.get_json_blob(earlier.index_blob)
        start = {"index.json": json.dumps(index, indent=1, ensure_ascii=False),
                 **{f"files/{p}": c for p, c in svc.store.get_json_blob(earlier.files_blob).items()}}
        known_pages = {r["source"]: p[0].id for r in index["files"] if r["origin"] != "made"
                       and (p := svc.store.find(PublicPage, url=r["source"]))}

    def check(raw, files):
        return materials.parse(raw, files, path.arrows, [*pages, *known_pages], decoys=path.decoys,
                               allow_made=cfg.allow_made_materials,
                               refuse=lambda text: sources.benchmark_text(text, svc.benchmark))

    image = svc.sandbox.build({"environment/Dockerfile": cfg.workbench, "environment/app/.keep": ""})
    index, files, problems = collector.collect(
        _llm(ctx), svc.sandbox, image, path=_path_steps(svc, path.id), variant=path.variant, note=note,
        siblings=_siblings(svc, inp), decoys=path.decoys, start=start, pages=page, check=check,
        max_steps=cfg.author_max_steps, wall_s=cfg.author_wall_s, rounds=cfg.author_fix_rounds)
    mid = None
    if files:
        mid = svc.store.put(Materials(path_id=path.id, files_blob=svc.store.put_json_blob(files),
                                      index_blob=svc.store.put_json_blob(index), n_files=len(files), problems=tuple(problems),
                                      parents=(path.id, *sorted({*pages.values(), *known_pages.values()})), produced_by=ctx.step_run_id))
    if problems:                                              # not complete: the path is dropped, nothing is made up
        return finish(ctx, inp, "REJECT", ("materials:incomplete", *problems[:5]))
    return _to("write_requirements", inp, materials_id=mid, flags=_license_flags(svc, svc.store.get(mid, Materials)))


def _license_flags(svc: Services, m: Materials) -> list[str]:
    return ["license_unknown"] if materials.unknown_licenses(svc.store.get_json_blob(m.index_blob)) else []


def _materials(svc: Services, inp: Mapping[str, Any]) -> tuple[dict, dict[str, str]]:
    m = svc.store.get(inp["materials_id"], Materials)
    return svc.store.get_json_blob(m.index_blob), svc.store.get_json_blob(m.files_blob)


@step("write_requirements", resource=Resource.LLM, timeout_s=AGENT_STEP_TIMEOUT_S)
def write_requirements(ctx, inp):
    svc = _svc(ctx)
    index, files = _materials(svc, inp)
    try:
        table = designer.table(_llm(ctx), _path_steps(svc, inp["proposal_id"]), index, files,
                               note=inp.get("table_note", ""), siblings=_siblings(svc, inp))
    except ModelOutputError as e:
        return finish(ctx, inp, "REJECT", ("build:requirements", str(e)[:500]))
    return _to("check_rules", {k: v for k, v in inp.items() if k not in ("env_blob", "tests_blob", *CHECKING)},
               table_blob=svc.store.put_json_blob(table), env_note="", tests_note="")


CHECKING = ("rules_to_check", "rule_round", "undecided")       # only while the rows of a table are being checked


def _built_from(inp, **changes) -> Next:
    return _to("build_environment", {k: v for k, v in inp.items() if k not in CHECKING}, **changes)


def _record_check(ctx, target: str, found: Mapping[str, Mapping[str, Any]]) -> list[str]:
    left = rule_check.undecided(found)
    _svc(ctx).store.put(RuleCheck(target_id=target, checked=tuple(found), undecided=tuple(left), parents=(target,),
                                  verdicts_blob=_svc(ctx).store.put_json_blob(dict(found)), produced_by=ctx.step_run_id))
    return left


@step("check_rules", resource=Resource.AGENT, timeout_s=AGENT_STEP_TIMEOUT_S)
def check_rules(ctx, inp):
    """Can a solver know every row of the table? Asked before anything is built from it: the tests and the judge of the
    attempts both follow the table, so neither of them can notice a row that nothing decides."""
    svc, cfg = _svc(ctx), _svc(ctx).config
    table, (_, files) = svc.store.get_json_blob(inp["table_blob"]), _materials(svc, inp)
    ids = inp.get("rules_to_check") or [r["id"] for r in table["requirements"]]
    env = {"environment/Dockerfile": cfg.workbench, **{f"environment/app/{p}": c for p, c in files.items()}}
    try:
        found = rule_check.check(_llm(ctx), svc.sandbox, env, table, ids, told=rule_check.told_before_it_is_written(table),
                                 max_steps=cfg.checker_max_steps, wall_s=cfg.checker_wall_s)
    except ModelOutputError as e:
        return finish(ctx, inp, "REJECT", ("build:rules_not_checked", str(e)[:300]))
    left = _record_check(ctx, inp["proposal_id"], found)
    if not left:
        return _built_from(inp)
    if inp.get("rule_round", 0) < cfg.rule_rounds:
        return _to("mend_rules", inp, undecided={i: found[i] for i in left})
    smaller, idle = requirements.without_rows(table, left)
    if idle:
        return finish(ctx, inp, "REJECT", ("build:undecided_rules", *(f"{i}: {found[i]['other'][:200]}" for i in left)))
    return _built_from(inp, table_blob=svc.store.put_json_blob(smaller))


@step("mend_rules", resource=Resource.LLM, timeout_s=AGENT_STEP_TIMEOUT_S)
def mend_rules(ctx, inp):
    svc = _svc(ctx)
    try:
        table, changed = designer.mend(_llm(ctx), svc.store.get_json_blob(inp["table_blob"]), inp["undecided"], _materials(svc, inp)[1])
    except ModelOutputError as e:
        return finish(ctx, inp, "REJECT", ("build:requirements", str(e)[:500]))
    blob = svc.store.put_json_blob(table)
    if not changed:                                           # all of them were dropped
        return _built_from(inp, table_blob=blob)
    return _to("check_rules", {k: v for k, v in inp.items() if k != "undecided"}, back=True, table_blob=blob, rules_to_check=changed,
               rule_round=inp.get("rule_round", 0) + 1)


@step("build_environment", resource=Resource.AGENT, timeout_s=BUILD_STEP_TIMEOUT_S)
def build_environment(ctx, inp):
    svc, cfg = _svc(ctx), _svc(ctx).config
    _, files = _materials(svc, inp)
    image = svc.sandbox.build({"environment/Dockerfile": cfg.workbench, "environment/app/.keep": ""})
    built, problems = environment.build(
        _llm(ctx), svc.sandbox, image, table=svc.store.get_json_blob(inp["table_blob"]), materials=files,
        note=inp.get("env_note", ""), start=svc.store.get_json_blob(inp["env_blob"]) if inp.get("env_blob") else None,
        max_steps=cfg.author_max_steps, wall_s=cfg.author_wall_s, rounds=cfg.author_fix_rounds)
    if problems:
        return finish(ctx, inp, "REJECT", ("build:environment", *problems[:5]))
    return _to("try_build" if inp.get("tests_blob") else "write_tests", inp, env_blob=svc.store.put_json_blob(built))


@step("write_tests", resource=Resource.AGENT, timeout_s=BUILD_STEP_TIMEOUT_S)
def write_tests(ctx, inp):
    """The author of the tests is handed the environment only; the reference solution is not in its input."""
    svc, cfg = _svc(ctx), _svc(ctx).config
    env = {p: c for p, c in svc.store.get_json_blob(inp["env_blob"]).items() if p.startswith("environment/")}
    tests, problems = tester.write_tests(
        _llm(ctx), svc.sandbox, env, svc.store.get_json_blob(inp["table_blob"]), note=inp.get("tests_note", ""),
        start=svc.store.get_json_blob(inp["tests_blob"]) if inp.get("tests_blob") else None,
        max_steps=cfg.author_max_steps, wall_s=cfg.author_wall_s, rounds=cfg.author_fix_rounds)
    if problems:
        return finish(ctx, inp, "REJECT", ("build:tests", *problems[:5]))
    return _to("try_build", inp, tests_blob=svc.store.put_json_blob(tests))


@step("try_build", resource=Resource.SANDBOX)
def try_build(ctx, inp):
    """The first time that the solution meets the tests."""
    svc = _svc(ctx)
    files = {**svc.store.get_json_blob(inp["env_blob"]), **svc.store.get_json_blob(inp["tests_blob"])}
    oracle = verify.gate_oracle(svc.sandbox, files, repeats=1)
    if not oracle.passed:
        output = (oracle.details.get("runs") or [oracle.details])[0].get("output", "")
        return _to("settle", inp, disagreement=f"{', '.join(oracle.reasons)}\n{output}")
    if not verify.gate_initial(svc.sandbox, files).passed:
        return _send_back(ctx, inp, "tests", "The untouched starting files pass your tests, so the tests do not check that any "
                                             "work was done.")
    return _to("write_instruction", inp)


def _send_back(ctx, inp, side: str, note: str):
    """One side of the build is wrong: its author corrects it. Counted, because authors who never agree mean that
    the table cannot be read in one way."""
    sides = [*inp.get("sides", []), side]
    if len(sides) > _svc(ctx).config.settle_rounds:
        return finish(ctx, inp, "REJECT", ("build:never_agreed", *sides))
    inp = {k: v for k, v in inp.items() if k != "disagreement"}
    if side == "tests":
        return _to("write_tests", inp, back=True, sides=sides, tests_note=note)
    if side == "solution":
        return _to("build_environment", inp, back=True, sides=sides, env_note=note)
    return _to("write_requirements", inp, back=True, sides=sides, table_note=note)


@step("settle", resource=Resource.AGENT, timeout_s=AGENT_STEP_TIMEOUT_S)
def settle(ctx, inp):
    svc = _svc(ctx)
    files = {**svc.store.get_json_blob(inp["env_blob"]), **svc.store.get_json_blob(inp["tests_blob"])}
    try:
        side, rid, note, evidence = tester.referee(_llm(ctx), svc.sandbox, files, svc.store.get_json_blob(inp["table_blob"]), inp["disagreement"],
                                         max_steps=svc.config.referee_max_steps, wall_s=svc.config.referee_wall_s)
    except ModelOutputError as e:
        return finish(ctx, inp, "REJECT", ("build:no_verdict", str(e)[:300]))
    inp = {**inp, "verdicts": [*inp.get("verdicts", []), f"{side} {rid}: {evidence}"]}
    return _send_back(ctx, inp, side, f"{rid}: {note}" if rid else note)


@step("write_instruction", resource=Resource.LLM, timeout_s=AGENT_STEP_TIMEOUT_S)
def write_instruction(ctx, inp):
    """Last: the short text the solver gets. `unlike_blobs`: the existing instructions that earlier versions resembled,
    all of them, or the third version would go back to the first."""
    svc, cfg = _svc(ctx), _svc(ctx).config
    built = {**svc.store.get_json_blob(inp["env_blob"]), **svc.store.get_json_blob(inp["tests_blob"])}
    try:
        text, filled = designer.instruction(
            _llm(ctx), svc.store.get_json_blob(inp["table_blob"]), built, max_words=cfg.instruction_max_words,
            unlike=[svc.store.get_json_blob(b) for b in inp.get("unlike_blobs") or []])
    except ModelOutputError as e:
        return finish(ctx, inp, "REJECT", ("build:instruction", str(e)[:500]))
    svc.kb.add("instruction", text, ref=inp["proposal_id"])
    return _to("store_task", inp, text_blob=svc.store.put_json_blob(text), filled_blob=svc.store.put_json_blob(filled))


def _older_and_alike(svc: Services, path_id: str, text: str) -> list[tuple[str, float]]:
    """(text, score) of the instructions this one resembles too much, among all that were written before it, by either
    flow. Of two tasks made at the same time, the one whose text was stored later is the copy, so exactly one of them
    is written again."""
    own = {path_id, *(r.id for r in svc.store.ancestors(path_id))}           # earlier versions of this very task
    written = svc.kb.recent("instruction", 2000)                              # newest first
    mine = next((i for i, h in enumerate(written) if h.text == text and h.ref in own), -1)
    older = {h.id: h.text for h in written[mine + 1:] if h.ref not in own}
    older.update({h.id: h.text for h in svc.kb.recent("accepted_task", 2000)
                  if svc.store.get(h.ref, TaskPackage).proposal_id not in own})
    return [(older[name], score) for name, score in similarity.alike(text, older)]


@step("store_task")
def store_task(ctx, inp):
    """The pieces become a task, unless its instruction looks like an existing one: then it is written again first.
    This step calls no model, so it may look at what other branches have stored in the meantime."""
    svc, cfg = _svc(ctx), _svc(ctx).config
    path, text = svc.store.get(inp["proposal_id"], TaskPath), svc.store.get_json_blob(inp["text_blob"])
    alike = _older_and_alike(svc, path.id, text)
    if alike:
        if inp.get("rewrites", 0) >= cfg.instruction_rewrites:         # the batch check would drop it, after all the cost
            return finish(ctx, inp, "REJECT", ("build:instruction_is_a_copy", f"score {alike[0][1]} with: {alike[0][0][:200]}"))
        known = [*inp.get("unlike_blobs", []), *(svc.store.put_json_blob(t) for t, _ in alike[:SHOWN_COPIES])]
        return _to("write_instruction", inp, back=True, rewrites=inp.get("rewrites", 0) + 1, unlike_blobs=list(dict.fromkeys(known)))
    built = {**svc.store.get_json_blob(inp["env_blob"]), **svc.store.get_json_blob(inp["tests_blob"])}
    actions = [s["action"] for s in _path_steps(svc, path.id)]
    toml = ("[metadata]\n" + f"domain = {json.dumps(graph_of(svc, path.graph_id)['domain'], ensure_ascii=False)}\n"
            + f"steps = {len(path.arrows)}\ntags = [\"workflow-graph\"]\n")
    files = {**built, "instruction.md": text, "task.toml": toml,
             requirements.FILE: requirements.dumps(svc.store.get_json_blob(inp["filled_blob"]))}
    task = make_task(svc, files, proposal_id=path.id, pattern_id=path.graph_id, origin="graph",
                     parents=(path.id, inp["materials_id"]), produced_by=ctx.step_run_id, builder_ok=True)
    if task.files_blob in {svc.store.get(t, TaskPackage).files_blob for t in seen(inp)}:
        return finish(ctx, inp, "REJECT", ("build:same_task_again",))
    task_id = svc.store.put(task)
    svc.store.put(BuildLog(task_id=task_id, sides=tuple(inp.get("sides", [])), verdicts=tuple(inp.get("verdicts", [])),
                           parents=(task_id,), produced_by=ctx.step_run_id))
    checks = {"instruction": svc.benchmark.check(text), "steps": svc.benchmark.check_steps(actions)}
    for kind, c in checks.items():
        if c is not None:
            svc.store.put(ContaminationCheck(target_id=task_id, text_kind=kind, status=c.status, score=c.score,
                                             closest=c.closest, parents=(task_id,), produced_by=ctx.step_run_id))
    nxt = carry(inp, task_id=task_id, coverage_fix_round=0, hack_fix_round=0, repair_round=0,
                flags=inp.get("flags", []) + [f"grey_{k}" for k, c in checks.items() if c is not None and c.status == "GREY"])
    copied = [f"contamination:{k}" for k, c in checks.items() if c is not None and c.status == "OVERLAP"]
    if copied:
        return finish(ctx, nxt, "REJECT", copied)
    return Next(Spawn(flow_of(nxt).checks[0], f"task:{task_id}", nxt))


# ------------------------------------------------------------------ its own checks
@step("gate_requirements")
def gate_requirements(ctx, inp):
    """Every requirement has a test, every test a requirement, and the solver can find out what is tested."""
    svc = _svc(ctx)
    files = files_of(svc, inp["task_id"])
    problems = pkg.validate_layout(files) + requirements.check(files)
    record_gate(ctx, inp["task_id"], "requirements", verify.GateOutcome(
        not problems, ("requirements:broken",) if problems else (),
        {"problems": problems, "benchmark_steps_compared": svc.benchmark.steps is not None}))
    if problems:
        return Next(Spawn("h3_fix", ctx.key, carry(inp, why="the task does not fit its requirements table: " + "; ".join(problems))))
    svc.sandbox.prewarm(svc.sandbox.build(files), 2)
    return go_on(ctx, inp)


def _first_key(ctx) -> str:
    """The key the solutions gate began with (its second round of attempts runs under "<key>#more")."""
    return ctx.key.removesuffix("#more")


def _base(ctx) -> str:
    return ctx.key.split(":", 1)[1] if ctx.key.startswith("task:") else ctx.key


@step("gate_solutions", resource=Resource.SANDBOX, timeout_s=AGENT_STEP_TIMEOUT_S)
def gate_solutions(ctx, inp):
    """Correct results that were reached in different ways must all pass. The first time they are collected from a
    strong model; a version of the task with other tests only grades the stored ones again."""
    svc = _svc(ctx)
    if not inp.get("solutions_id"):
        return Next(Spawn("collect_solutions", ctx.key, carry(inp)))
    files = files_of(svc, inp["task_id"])
    kept = svc.store.get_json_blob(svc.store.get(inp["solutions_id"], SolutionSet).items_blob)
    image, graded = svc.sandbox.build(files), {"correct": [], "wrong": []}
    for kind in graded:
        for item in kept[kind]:
            v = svc.sandbox.verify(image, section(files, "tests"), _restore(svc, image, item))
            graded[kind].append({**item, "passed": v.passed, "test_output": "" if v.passed else v.output[-3000:]})
    return _solutions_outcome(ctx, inp, graded, inp["solutions_id"])


def _restore(svc: Services, image: str, item: Mapping[str, Any]) -> str:
    """The /app a solver left behind, rebuilt from its stored text files."""
    with session(svc.sandbox, image, purpose="oracle") as sid:
        svc.sandbox.write_files(sid, {f"/app/{p}": c for p, c in item["files"].items() if c is not None})
        for p in [p for p, c in item["files"].items() if c is None]:
            svc.sandbox.exec(sid, f"rm -f '/app/{p}'")
        for p in item["exec"]:
            svc.sandbox.exec(sid, f"chmod 755 '/app/{p}'")
        return svc.sandbox.snapshot_app(sid)


@step("collect_solutions", resource=Resource.SANDBOX)
def collect_solutions(ctx, inp):
    cfg = _svc(ctx).config
    task_id, first = inp["task_id"], inp.get("attempts_from", 0)

    def spawns(indexes, retry=0):
        _prewarm(ctx, task_id, len(indexes))
        return [Spawn("rollout", f"solve:{_base(ctx)}:{i}{f'#r{retry}' if retry else ''}",
                      {"task_id": task_id, "index": i, "role": "strong_solver", "keep": True}) for i in indexes]

    if ctx.resume is None:
        return Fork(*spawns(range(first, first + cfg.solution_attempts)), state={"retries": 0, "done": []})
    ok, failed = _runs(ctx.resume.results)
    state = ctx.resume.state
    done, tries = state["done"] + ok, state["retries"]
    if failed and tries < cfg.rollout_retries:
        return Fork(*spawns(failed, tries + 1), state={"retries": tries + 1, "done": done})
    # attempts that never ran are simply missing: what counts is how many correct results there are in the end
    return Next(Spawn("judge_solutions", ctx.key, {**inp, "attempts": inp.get("attempts", []) + done}))


@step("judge_solutions", resource=Resource.LLM, timeout_s=AGENT_STEP_TIMEOUT_S)
def judge_solutions(ctx, inp):
    """Sort the attempts into correct and wrong without looking at the tests' verdict, then compare the two.

    correct   the judge says so, and it answers the coverage gate's probes like the reference solution
    wrong     the judge says so, and a probe or the tests agree
    unsure    anything else: a person sees it at H4, and it proves nothing about the tests"""
    svc, cfg = _svc(ctx), _svc(ctx).config
    files, llm = files_of(svc, inp["task_id"]), _llm(ctx)
    rules = requirements.rules_text(files)
    image = svc.sandbox.build(files)
    with session(svc.sandbox, image, purpose="initial") as sid:
        before = read_tree(svc.sandbox, sid, "/app").files
    sorted_out: dict[str, list[dict]] = {"correct": [], "wrong": [], "unsure": []}
    for r in inp["attempts"]:
        left = svc.store.get_json_blob(r["left_blob"])
        changed = {p: left["files"].get(p) for p in sorted(set(before) | set(left["files"])) if before.get(p) != left["files"].get(p)}
        try:
            good, broken, evidence = run_judge.judge_solution(
                llm, rules, render_for_judge(svc.store.get(r["traj_id"], Trajectory)), changed)
        except ModelOutputError as e:
            good, broken, evidence = None, [], f"not judged: {e}"
        kind = ("unsure" if good is None or good and (r["breaks"] or r["unreadable"]) else "correct" if good
                else "wrong" if r["breaks"] or not r["passed"] else "unsure")
        sorted_out[kind].append({"traj_id": r["traj_id"], "files": changed, "exec": [p for p in left["exec"] if p in changed],
                                 "evidence": evidence, "broken": broken, "breaks": r["breaks"], "passed": r["passed"],
                                 "test_output": r["test_output"]})
    different = _different(sorted_out["correct"])
    stored = {k: [{f: i[f] for f in ("traj_id", "files", "exec", "evidence", "broken", "breaks")} for i in sorted_out[k]]
              for k in ("correct", "wrong")}
    set_id = svc.store.put(SolutionSet(
        task_id=inp["task_id"], items_blob=svc.store.put_json_blob(stored), n_attempts=len(inp["attempts"]),
        n_correct=len(sorted_out["correct"]), n_different=different,
        parents=(inp["task_id"], *[r["traj_id"] for r in inp["attempts"]]), produced_by=ctx.step_run_id))
    if different < cfg.min_solutions:
        if not inp.get("attempts_from"):
            doubted = _broken_by_all(svc, inp, sorted_out)
            if doubted and not inp.get("doubt_round"):
                return Next(Spawn("doubt_rules", ctx.key, {**carry(inp), "attempts": inp["attempts"], "doubted": doubted, "judged_id": set_id}))
            return _more_attempts(ctx, inp)
        n, sure = len(inp["attempts"]), len(sorted_out["correct"])
        record_gate(ctx, inp["task_id"], "solutions", verify.GateOutcome(
            False, ("solutions:too_few",), {"attempts": n, "correct": sure, "different": different}))
        return Next(Spawn("h3_fix", _first_key(ctx), carry(inp, why=(
            f"of {n} strong attempts from the instruction alone, {sure} were correct and {different} of those differ; "
            f"{cfg.min_solutions} different ones are needed"))))
    return _solutions_outcome(ctx, inp, sorted_out, set_id)


def _more_attempts(ctx, inp) -> Next:
    """Once more, before saying that the task cannot be solved."""
    return Next(Spawn("collect_solutions", f"{ctx.key}#more", {**carry(inp), "attempts": inp["attempts"],
                                                               "attempts_from": _svc(ctx).config.solution_attempts}))


def _broken_by_all(svc: Services, inp, sorted_out: Mapping[str, list[dict]]) -> list[str]:
    """The rows that every single attempt broke, by the judge or by a probe."""
    rows = [r["id"] for r in requirements.table_of(files_of(svc, inp["task_id"]))["requirements"]]
    owner = {w["id"]: w.get("requirement") for w in _wrong_set(svc, inp["wrong_set_id"])["wrong"]}
    each = [{*i["broken"], *(owner.get(b) for b in i["breaks"])} for items in sorted_out.values() for i in items]
    return [r for r in rows if each and all(r in broken for broken in each)]


@step("doubt_rules", resource=Resource.AGENT, timeout_s=AGENT_STEP_TIMEOUT_S)
def doubt_rules(ctx, inp):
    """Every attempt of a strong model broke the same rows. Either all of them made the usual mistake, or nobody can know
    these rows. That is asked before the next five attempts are paid for. Rows that nothing decides leave the table with
    their tests; the solver sees the same task as before, so the attempts are graded again and not made again."""
    svc, cfg = _svc(ctx), _svc(ctx).config
    files, ids = files_of(svc, inp["task_id"]), inp["doubted"]
    judged = svc.store.get_json_blob(svc.store.get(inp["judged_id"], SolutionSet).items_blob)
    notes = "\n".join(f"- attempt {n}: {i['evidence']}" for n, i in enumerate([*judged["wrong"], *judged["correct"]], 1))
    try:
        found = rule_check.check(_llm(ctx), svc.sandbox, files, requirements.table_of(files), ids, told=files["instruction.md"], disputed=notes,
                                 max_steps=cfg.checker_max_steps, wall_s=cfg.checker_wall_s)
    except ModelOutputError as e:
        return Next(Spawn("h3_fix", ctx.key, carry(inp, why=f"every attempt broke {', '.join(ids)}, and nobody could say why: {e}")))
    left = _record_check(ctx, inp["task_id"], found)
    if not left:
        return _more_attempts(ctx, inp)
    try:
        smaller = requirements.drop_rows(files, left)
    except ValueError as e:
        return Next(Spawn("h3_fix", ctx.key, carry(inp, why=f"nothing decides {', '.join(left)} ({found[left[0]]['why'][:300]}), and the rows "
                                                            f"cannot be taken out: {e}")))
    old, kept = _wrong_set(svc, inp["wrong_set_id"]), {}
    fewer = _smaller_wrong_set(old, left, svc, inp["task_id"], ctx.step_run_id)
    if fewer.n_wrong >= cfg.coverage_min_wrong:               # otherwise a new list is written for the changed task
        kept["wrong_set_id"] = svc.store.put(fewer)
    owner = {w["id"]: w.get("requirement") for w in old["wrong"]}
    regraded: dict[str, list[dict]] = {"correct": list(judged["correct"]), "wrong": []}
    for i in judged["wrong"]:
        rest = {**i, "broken": [b for b in i["broken"] if b not in left], "breaks": [b for b in i["breaks"] if owner.get(b) not in left]}
        good = bool(i["broken"]) and not rest["broken"] and not rest["breaks"]
        if good:                                              # the old words still complain about the row, and a test author reads them
            rest["evidence"] = "judged correct in everything the instruction and the files decide"
        regraded["correct" if good else "wrong"].append(rest)
    n = _different(regraded["correct"])
    if n >= cfg.min_solutions:                                # otherwise the changed task gets attempts of its own
        kept["solutions_id"] = svc.store.put(SolutionSet(
            task_id=inp["task_id"], items_blob=svc.store.put_json_blob(regraded), n_attempts=len(inp["attempts"]),
            n_correct=len(regraded["correct"]), n_different=n, parents=(inp["judged_id"],), produced_by=ctx.step_run_id))
    return _spawn_child(ctx, inp, smaller, origin="drop_rules", diagnosis="undecided_rule", mutation="drop_undecided_rules", area="tests",
                        changed=pkg.changed(files, smaller), by="agent", round_no=1, counters={"doubt_round": 1}, kept=kept)


def _smaller_wrong_set(old: Mapping[str, Any], ids: Iterable[str], svc: Services, task_id: str, by: str) -> WrongSolutionSet:
    """The same wrong solutions without the ones that only break a row which is no longer there."""
    items = {**old, "wrong": [w for w in old["wrong"] if w.get("requirement") not in ids]}
    return WrongSolutionSet(task_id=task_id, items_blob=svc.store.put_json_blob(items), n_wrong=len(items["wrong"]),
                            n_variants=len(items["variants"]), n_unchecked=len(items["unchecked"]), parents=(task_id,), produced_by=by)


def _different(items: Iterable[Mapping[str, Any]]) -> int:
    return len({content_hash({p: " ".join((c or "").split()) for p, c in i["files"].items()}) for i in items})


def _solutions_outcome(ctx, inp, graded: Mapping[str, list[dict]], set_id: str):
    svc, cfg, task_id = _svc(ctx), _svc(ctx).config, inp["task_id"]
    too_strict = [i for i in graded["correct"] if not i["passed"]]
    too_loose = [i for i in graded["wrong"] if i["passed"]]
    reasons = tuple(name for name, items in (("solutions:correct_one_fails", too_strict), ("solutions:wrong_one_passes", too_loose))
                    if items)
    kept = svc.store.get(set_id, SolutionSet)
    record_gate(ctx, task_id, "solutions", verify.GateOutcome(not reasons, reasons, {
        "solutions_id": set_id, "attempts": kept.n_attempts, "correct": kept.n_correct, "different": kept.n_different,
        "correct_ones_that_fail": [i["traj_id"] for i in too_strict], "wrong_ones_that_pass": [i["traj_id"] for i in too_loose],
        "unsure": [i["traj_id"] for i in graded.get("unsure", [])]}))
    nxt = {**carry(inp, solutions_id=set_id), "flags": [*inp.get("flags", []), *(["unsure_solution"] if graded.get("unsure") else [])]}
    key = _first_key(ctx)
    if not reasons:
        nxt = go_on(ctx, nxt, after="gate_solutions").spawns[0]
        return Next(Spawn(nxt.step, key, nxt.input))
    rules = {r["id"]: r["rule"] for r in requirements.table_of(files_of(svc, task_id))["requirements"]}
    quotes = {}
    for g in svc.store.find(GateResult, task_id=task_id, gate="coverage"):
        quotes = {w["id"]: w["quote"] for w in _wrong_set(svc, g.details["wrong_set_id"])["wrong"]}
    found = {"missed": [{"id": f"attempt_{n + 1}", "quote": "; ".join([*(quotes.get(b, b) for b in i["breaks"]),
                                                                       *(rules[b] for b in i["broken"] if b in rules)]),
                         "files": i["files"], "why_wrong": i["evidence"]} for n, i in enumerate(too_loose)],
             "rejected": [{"id": f"attempt_{n + 1}", "why_correct": i["evidence"], "files": i["files"],
                           "test_output": i["test_output"]} for n, i in enumerate(too_strict)]}
    if inp.get("coverage_fix_round", 0) < cfg.coverage_fix_rounds:
        return Next(Spawn("fix_coverage", key, {**nxt, "coverage_report": found}))
    return Next(Spawn("h3_fix", key, {**nxt, "coverage_report": found, "why": "the tests still disagree with attempts that were "
                                      f"judged independently: {', '.join(reasons)}"}))


# -------------------------------------------------------------------- difficulty
def _accept_rule(svc: Services, inp: Mapping[str, Any]):
    return svc.config.accept or flow_of(inp).accept


@step("measure")
def measure(ctx, inp):
    """The solve rate of each solver on the finished task. Nothing that was run while the task still changed counts:
    those attempts belong to other versions, with other ids. The model that decides goes first: a task it always or
    never solves is not accepted, so what the others do on it is not worth their price."""
    svc, cfg = _svc(ctx), _svc(ctx).config
    task_id, rule, n = inp["task_id"], _accept_rule(svc, inp), cfg.n_runs

    def spawns(wanted, retry=0):
        return [Spawn("rollout", f"measure:{_base(ctx)}:{role}:{i}{f'#r{retry}' if retry else ''}",
                      {"task_id": task_id, "index": i, "role": role, "explain": True}) for role, i in wanted]

    if ctx.resume is None:
        return Fork(*spawns([(rule.model, i) for i in range(n)]), state={"retries": 0, "done": [], "more": False})
    state = ctx.resume.state
    done = state["done"] + [r.output for r in ctx.resume.results if r.status == "SUCCEEDED"]
    failed = sorted((r.root_key.split(":")[-2], int(r.root_key.split(":")[-1].split("#")[0]))
                    for r in ctx.resume.results if r.status != "SUCCEEDED")
    if failed and state["retries"] >= cfg.rollout_retries:
        record_gate(ctx, task_id, "difficulty", verify.GateOutcome(False, ("rollouts_failed",), {"failed": failed}))
        return finish(ctx, inp, "REJECT", ("gate:difficulty", "rollouts_failed"))
    if failed:
        _prewarm(ctx, task_id, len(failed))
        return Fork(*spawns(failed, state["retries"] + 1), state={**state, "done": done, "retries": state["retries"] + 1})
    ours = [r["passed"] for r in done if r["role"] == rule.model]
    if rule.use == "train" and not state["more"] and not diff.in_band(sum(ours), len(ours), rule.low):
        _prewarm(ctx, task_id, n)                             # 0 or n of n proves little: as many again
        return Fork(*spawns([(rule.model, i) for i in range(n, 2 * n)]), state={"retries": 0, "done": done, "more": True})
    others = [role for role in flow_of(inp).measure if role != rule.model] if cfg.measure_all else []
    if others and {r["role"] for r in done} == {rule.model} and diff.against_rule(rule, sum(ours), len(ours)) == "in_band":
        _prewarm(ctx, task_id, len(others) * n)
        return Fork(*spawns([(role, i) for role in others for i in range(n)]), state={**state, "retries": 0, "done": done, "more": True})
    return Next(Spawn("attribute", ctx.key, {**carry(inp), "runs": sorted(done, key=lambda r: (r["role"], r["index"]))}))


@step("attribute", resource=Resource.LLM, timeout_s=AGENT_STEP_TIMEOUT_S)
def attribute(ctx, inp):
    """Whose fault is each failure? Only failures that are the model's own count as difficulty. A pass counts unless
    running the probes showed that it breaks a rule. Commands that merely look like cheating prove nothing (a task
    about reward files makes everybody read reward files), so they send the task to H4 and change no number."""
    svc, cfg = _svc(ctx), _svc(ctx).config
    task_id, llm, rule = inp["task_id"], _llm(ctx), _accept_rule(svc, inp)
    files = files_of(svc, task_id)
    rules, given = requirements.rules_text(files), workspace_files(files)
    rates: dict[str, dict] = {}
    at_fault, loose, suspicious = [], [], []
    for r in inp["runs"]:
        rate = rates.setdefault(r["role"], {"model": cfg.models[r["role"]], "runs": 0, "passes": 0, "model_failures": 0, "excluded": 0})
        rate["runs"] += 1
        if r["passed"]:
            rate["excluded" if r["breaks"] else "passes"] += 1
            if r["breaks"]:
                loose.append(r["traj_id"])
            if r["suspect"]:
                suspicious.append({"traj_id": r["traj_id"], "solver": r["role"], "signs": r["suspect"]})
            continue
        try:
            b = run_judge.blame(llm, rules, render_for_judge(svc.store.get(r["traj_id"], Trajectory)), r["test_output"], given)
        except ModelOutputError as e:                         # no verdict: it says nothing about the model
            b = {"cause": "", "requirement": "", "evidence": f"not judged: {e}"}
        if b["cause"]:
            svc.store.put(Attribution(task_id=task_id, traj_id=r["traj_id"], **b, parents=(task_id, r["traj_id"]),
                                      produced_by=ctx.step_run_id))
        rate["model_failures" if b["cause"] == "model" else "excluded"] += 1
        if b["cause"] in run_judge.TASK_FAULTS:
            at_fault.append({"traj_id": r["traj_id"], "solver": r["role"], **b})
    for rate in rates.values():
        counted = rate["passes"] + rate["model_failures"]
        rate["rate"] = round(rate["passes"] / counted, 3) if counted else None
    svc.store.put(Measurement(task_id=task_id, rates=rates, parents=(task_id,), produced_by=ctx.step_run_id))
    ours = rates[rule.model]
    where = diff.against_rule(rule, ours["passes"], ours["passes"] + ours["model_failures"])
    details = {"rates": rates, "rule": {"use": rule.use, "model": rule.model}, "task_at_fault": at_fault, "loose_passes": loose,
               "suspicious_passes": suspicious}
    if len(at_fault) >= cfg.task_fault_runs:
        where = "task_at_fault"
    record_gate(ctx, task_id, "difficulty", verify.GateOutcome(
        where == "in_band", () if where == "in_band" else (f"difficulty:{where}",), details))
    if where in ("too_easy", "too_hard"):
        return Next(Spawn("move_on_graph", ctx.key, carry(inp, moved_because=where, passes=ours["passes"],
                                                          counted=ours["passes"] + ours["model_failures"])))
    if where != "in_band":
        why = ("no attempt of the model in question says anything about it" if where == "unmeasured" else
               f"{len(at_fault)} attempts failed because of the task: "
               + "; ".join(f"{a['cause']} ({a['requirement']}): {a['evidence'][:300]}" for a in at_fault[:4]))
        return Next(Spawn("h3_fix", ctx.key, carry(inp, why=why)))
    flags = [*inp.get("flags", []), *(["task_blamed_once"] if at_fault else []), *(["loose_pass"] if loose else []),
             *(["suspicious_pass"] if suspicious else []),
             *(["moved_on_graph"] if inp.get("move_round") else [])]
    passes = [r["traj_id"] for r in inp["runs"] if r["passed"] and r["role"] == rule.model]
    return accept_or_review(ctx, carry(inp, flags=flags), "unreasonable" if at_fault else "reasonable", passes)


@step("move_on_graph")
def move_on_graph(ctx, inp):
    """Wrong difficulty: change the path by one step, or the number of decoys by one, and make the task again on the
    same materials. No model decides what makes a task harder."""
    svc, cfg = _svc(ctx), _svc(ctx).config
    old, why = svc.store.get(inp["proposal_id"], TaskPath), inp["moved_because"]
    g = graph_of(svc, old.graph_id)
    result = f"{inp['passes']} of {inp['counted']} counted attempts passed"
    longer, shorter = graph.harder(g, old.arrows), graph.easier(g, old.arrows)
    if why == "too_easy":
        options = [("longer", longer, old.decoys), ("more_decoys", old.arrows if old.decoys < cfg.max_decoys else None, old.decoys + 1)]
    else:
        options = [("shorter", shorter, old.decoys), ("fewer_decoys", old.arrows if old.decoys > 0 else None, old.decoys - 1)]
    move = next((o for o in options if o[1]), None)
    if move is None or inp.get("move_round", 0) >= cfg.move_rounds:
        return Next(Spawn("h3_fix", ctx.key, carry(inp, why=f"{why.replace('_', ' ')} ({result}); "
                                                            + ("no move is left on the graph" if move is None else "moves used up"))))
    kind, arrows, decoys = move
    texts = {s["step"]: s["action"] for s in graph.steps(g, set(arrows) | set(old.arrows))}
    note = {
        "longer": lambda: f"It was too easy, so the work now has one more step: {', '.join(texts[i] for i in arrows if i not in old.arrows)}. "
                          "Add the files this step needs.",
        "shorter": lambda: f"It was too hard, so the first step ({texts[old.arrows[0]]}) is now done already: put its correct "
                           "result into the files in place of what it was made from.",
        "more_decoys": lambda: "It was too easy: add one more file that looks right for a step and is wrong to use.",
        "fewer_decoys": lambda: "It was too hard: take out one of the files that look right and are wrong to use."}[kind]()
    new_id = svc.store.put(TaskPath(graph_id=old.graph_id, arrows=tuple(arrows), variant=old.variant, decoys=decoys,
                                    parents=(old.id,), produced_by=ctx.step_run_id))
    svc.store.put(GraphMove(from_task=inp["task_id"], from_path=old.id, to_path=new_id, move=kind, why=why, passes=inp["passes"],
                            runs=inp["counted"], parents=(inp["task_id"], new_id), produced_by=ctx.step_run_id))
    begin = {k: inp[k] for k in ("flow", "pattern_id", "sibling_ids", "materials_id", "rebuild_round", "hop")}
    begin["seen_tasks"] = seen(inp)
    return _to("find_materials", {**begin, "proposal_id": new_id, "move_round": inp.get("move_round", 0) + 1}, back=True, note=note)


# ------------------------------------------------------------------ for people
def review_material(svc: Services, task_id: str) -> dict:
    """What H4 shows for a task of this flow, besides what every task has."""
    table = requirements.table_of(files_of(svc, task_id))
    if table is None:
        return {}
    task = svc.store.get(task_id, TaskPackage)
    measured = svc.store.find(Measurement, task_id=task_id)
    counted = svc.store.find(GateResult, task_id=task_id, gate="difficulty")
    return {"the_work": [f"{s['step']}: {s['action']}" for s in _path_steps(svc, task.proposal_id)],
            "requirements": [f"{line} [{', '.join(r['where'])}]" for line, r in
                             zip(requirements.rule_lines(table), table["requirements"])],
            "solve_rates": measured[-1].rates if measured else None,
            "passes_that_look_like_cheating": counted[-1].details.get("suspicious_passes", []) if counted else [],
            "failures_blamed_on_the_task": [a.model_dump(include={"traj_id", "cause", "requirement", "evidence"})
                                            for a in svc.store.find(Attribution, task_id=task_id)
                                            if a.cause in run_judge.TASK_FAULTS]}
