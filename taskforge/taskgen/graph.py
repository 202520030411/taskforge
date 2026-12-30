"""The workflow graph: what real work in one field consists of, and paths through it (DESIGN.md section 12.6).

A point is how far the work has come ("scores that can go into one table"), not a file on disk. An arrow is one
professional action, with the mistake people make there, what that mistake looks like, and the public document
it was taken from, quoted word for word. A task is a path: a few arrows in a row, from raw material to something
that can be handed over.

    {"domain": "...", "points": {"v5": "one model's score", ...}, "ends": ["v8", ...],
     "sources": {"hf_mmlu": {"title", "url", "license", "fetched", "text_sha256"}, ...},
     "arrows": [{"id": "V8", "from": ["v5"], "also_needs": ["..."], "operation": "...", "to": "v7",
                 "level": "do" | "judge" | "define", "common_mistake": "...", "mistake_from": "source" | "inferred",
                 "mistake_shows_up_as": "...", "silent": true, "how_to_check": "...",
                 "only_if": null | "set:train" | "need:train|serve", "sources": [{"id": "hf_mmlu", "quote": "..."}]}]}

`only_if` keeps a path from mixing two situations: an arrow with "set:train" says the path is about training,
and one with "need:eval" can then not follow. `silent` means that nothing looks wrong at the time.
No function here calls a model.
"""
from __future__ import annotations

import collections
import random
from typing import Any, Iterable, Mapping, Sequence

MIN_STEPS, MAX_STEPS = 4, 7
SAME_STEPS = 3                       # two paths that share this many steps in a row, and disagree nowhere, are one job
LEVELS = {"do": "do", "judge": "judge", "define": "define", "执行": "do", "判断": "judge", "定义": "define"}
TEXTS = ("operation", "common_mistake", "mistake_shows_up_as", "how_to_check")


class GraphError(ValueError):
    pass


def _list(value: Any) -> list[str]:
    return [str(v) for v in value] if isinstance(value, (list, tuple)) else [str(value)] if value else []


def load(raw: Mapping[str, Any]) -> dict:
    """Bring a graph file into the form above (step 0 wrote `nodes`, `edges` and Chinese level names)."""
    arrows = []
    for a in raw.get("arrows") or raw.get("edges") or []:
        arrows.append({
            "id": str(a.get("id", "")), "from": _list(a.get("from")), "also_needs": _list(a.get("also_needs")),
            "operation": str(a.get("operation") or ""), "to": str(a.get("to") or ""),
            "level": LEVELS.get(str(a.get("level", "")).strip(), str(a.get("level", ""))),
            "common_mistake": str(a.get("common_mistake") or ""),
            "mistake_from": "inferred" if a.get("mistake_from") in ("inferred", "我补的") else "source",
            "mistake_shows_up_as": str(a.get("mistake_shows_up_as") or ""), "silent": bool(a.get("silent")),
            "how_to_check": str(a.get("how_to_check") or ""), "only_if": a.get("only_if") or None,
            "bad_pattern": a.get("bad_pattern") or None,
            "sources": [{"id": str(s.get("id", "")), "quote": str(s.get("quote") or "")} for s in a.get("sources") or []]})
    return {"domain": str(raw.get("domain") or ""), "ends": _list(raw.get("ends")),
            "points": {str(k): str(v) for k, v in (raw.get("points") or raw.get("nodes") or {}).items()},
            "sources": {str(k): dict(v) for k, v in (raw.get("sources") or {}).items()}, "arrows": arrows}


def problems(g: Mapping[str, Any]) -> list[str]:
    """Why this graph cannot be used. Every arrow must be complete and must rest on a document we can name."""
    out = []
    points, ids = g["points"], [a["id"] for a in g["arrows"]]
    if not g["arrows"]:
        out.append("the graph has no arrows")
    out += [f"two arrows are called {i!r}" for i, n in collections.Counter(ids).items() if n > 1]
    if not g["ends"]:
        out.append("no point is marked as an end (something that can be handed over)")
    out += [f"end {e!r} is not a point" for e in g["ends"] if e not in points]
    for a in g["arrows"]:
        name = f"arrow {a['id'] or '(no id)'}"
        out += [f"{name}: point {p!r} does not exist" for p in [*a["from"], a["to"]] if p not in points]
        if not a["from"]:
            out.append(f"{name}: starts nowhere")
        out += [f"{name}: '{f}' is empty" for f in TEXTS if not a[f].strip()]
        if a["level"] not in ("do", "judge", "define"):
            out.append(f"{name}: level {a['level']!r} is not do, judge or define")
        quoted = [s for s in a["sources"] if s["quote"].strip()]
        if not quoted:
            out.append(f"{name}: no quoted source")
        out += [f"{name}: source {s['id']!r} is not listed" for s in quoted if s["id"] not in g["sources"]]
    for sid, s in g["sources"].items():
        out += [f"source {sid}: no {f}" for f in ("url", "license") if not str(s.get(f) or "").strip()]
    return out


def without(g: Mapping[str, Any], drop: Iterable[str]) -> dict:
    """The graph after a person struck out some arrows. Points and sources nothing uses any more go too."""
    drop = set(drop)
    arrows = [a for a in g["arrows"] if a["id"] not in drop]
    used = {p for a in arrows for p in (*a["from"], a["to"])}
    cited = {s["id"] for a in arrows for s in a["sources"]}
    return {**g, "arrows": arrows, "points": {k: v for k, v in g["points"].items() if k in used},
            "ends": [e for e in g["ends"] if e in used], "sources": {k: v for k, v in g["sources"].items() if k in cited}}


# ----------------------------------------------------------------------- paths
Path = tuple[str, ...]               # arrow ids, in order


def _by_id(g: Mapping[str, Any]) -> dict[str, dict]:
    return {a["id"]: a for a in g["arrows"]}


def connected(g: Mapping[str, Any], path: Sequence[str]) -> bool:
    """Each arrow starts where the one before it ended, no point comes twice, and no situation is mixed in."""
    arrows, context = _by_id(g), None
    if any(i not in arrows for i in path):
        return False
    seen, at = set(), None
    for i in path:
        a = arrows[i]
        if at is not None and at not in a["from"] or a["to"] in seen or a["to"] in a["from"]:
            return False
        rule = a["only_if"] or ""
        if rule.startswith("set:"):
            context = rule[4:]
        if rule.startswith("need:") and context not in rule[5:].split("|"):
            return False
        seen |= {at if at is not None else a["from"][0], a["to"]}
        at = a["to"]
    return True


def is_good(g: Mapping[str, Any], path: Sequence[str]) -> bool:
    """Ends with something that can be handed over, and an early step can go wrong without anyone noticing, so a
    mistake there only shows in the result."""
    arrows = _by_id(g)
    return (MIN_STEPS <= len(path) <= MAX_STEPS and connected(g, path) and arrows[path[-1]]["to"] in g["ends"]
            and any(arrows[i]["silent"] for i in path[:len(path) // 2]))


def all_paths(g: Mapping[str, Any]) -> list[Path]:
    starts: dict[str, list[str]] = collections.defaultdict(list)
    for a in g["arrows"]:
        for p in a["from"]:
            starts[p].append(a["id"])
    arrows, found = _by_id(g), set()

    def walk(point: str, path: Path) -> None:
        if path and is_good(g, path):
            found.add(path)
        if len(path) < MAX_STEPS:
            for i in starts[point]:
                if connected(g, (*path, i)):
                    walk(arrows[i]["to"], (*path, i))

    for p in g["points"]:
        walk(p, ())
    return sorted(found)


def same_job(p: Sequence[str], q: Sequence[str]) -> bool:
    """The two can be laid over each other so that every step both have is the same one, and there are enough of
    those: the same work, starting or ending a step or two earlier or later."""
    for shift in range(-len(q) + 1, len(p)):
        i, j = max(shift, 0), max(-shift, 0)
        n = min(len(p) - i, len(q) - j)
        if n >= min(SAME_STEPS, len(p), len(q)) and tuple(p[i:i + n]) == tuple(q[j:j + n]):
            return True
    return False


def has_room(path: Sequence[str], taken: Iterable[Sequence[str]], per_job: int) -> bool:
    """May there be a task on `path` beside the ones on `taken`? Neither its own job nor that of any path it counts
    as the same as may then have more than `per_job` tasks. (Being the same job is not passed on: the first and the
    last four steps of six are different jobs, and each is the same job as all six.)"""
    taken = [tuple(t) for t in taken]
    same = [t for t in taken if same_job(path, t)]
    return len(same) < per_job and all(sum(same_job(t, u) for u in taken) < per_job for t in same)


def pick(g: Mapping[str, Any], n: int, used: Iterable[Sequence[str]] = (), *, seed: str = "",
         per_job: int = 2) -> list[Path]:
    """Up to n paths. Each time: a random one of those whose arrows were used least so far, and at most `per_job`
    paths of the same job, counting the tasks that already exist (`used`). Fewer than n come back when the graph
    has no more different work to offer."""
    rng = random.Random(seed)
    good, taken, chosen = all_paths(g), [tuple(u) for u in used], []
    count = collections.Counter(i for p in taken for i in p)
    while len(chosen) < n:
        free = [p for p in good if has_room(p, taken, per_job)]
        if not free:
            break
        cost = {p: sum(count[i] for i in p) / len(p) for p in free}
        path = rng.choice([p for p in free if cost[p] <= min(cost.values()) + 1e-9])
        chosen.append(path)
        taken.append(path)
        count.update(path)
    return chosen


def harder(g: Mapping[str, Any], path: Sequence[str]) -> Path | None:
    """One step longer: first at the end (more work after the same start), then at the front (rawer material)."""
    path = tuple(path)
    longer = [(*path, a["id"]) for a in g["arrows"]] + [(a["id"], *path) for a in g["arrows"]]
    return next((p for p in longer if is_good(g, p)), None)


def easier(g: Mapping[str, Any], path: Sequence[str]) -> Path | None:
    """One step shorter: the result of the first step is handed to the solver."""
    path = tuple(path[1:])
    return path if len(path) >= MIN_STEPS and connected(g, path) else None


def steps(g: Mapping[str, Any], path: Sequence[str]) -> list[dict]:
    """The path spelled out for a prompt or a person."""
    arrows = _by_id(g)
    return [{"step": i, "from": [g["points"][p] for p in arrows[i]["from"]], "also_needs": arrows[i]["also_needs"],
             "action": arrows[i]["operation"], "leads_to": g["points"][arrows[i]["to"]], "level": arrows[i]["level"],
             "usual_mistake": arrows[i]["common_mistake"], "the_mistake_looks_like": arrows[i]["mistake_shows_up_as"],
             "how_to_check": arrows[i]["how_to_check"]} for i in path]


def source_ids(g: Mapping[str, Any], path: Sequence[str]) -> list[str]:
    return sorted({s["id"] for i in path for s in _by_id(g)[i]["sources"]})
