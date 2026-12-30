"""Graph Miner and Graph Joiner: public documents -> arrows with quotes -> one graph (graph.py).

The miner reads one document at a time. A program keeps only arrows whose quote is really in that document.
The joiner sees all arrows and says which points, and which arrows, are the same thing in other words.
"""
from __future__ import annotations

import json
from typing import Any, Mapping, Sequence

from ...core.errors import ModelOutputError
from .. import graph
from .llm import RoleLLM

PIECE = 50_000                  # characters of a document read in one call
OVERLAP = 2_000
MIN_QUOTE = 20


def _plain(text: str) -> str:
    return " ".join(text.split())


def pieces(text: str) -> list[str]:
    if len(text) <= PIECE:
        return [text]
    return [text[i:i + PIECE] for i in range(0, len(text) - OVERLAP, PIECE - OVERLAP)]


def mine(llm: RoleLLM, domain: str, title: str, text: str) -> tuple[list[dict], list[str]]:
    """Arrows of one document, and one line for each that could not be used."""
    arrows, dropped = [], []
    whole = _plain(text)
    for part in pieces(text):
        reply = llm.ask_json("graph_miner", required=("arrows",), domain=domain, title=title, document=part)
        for a in reply["arrows"] if isinstance(reply["arrows"], list) else []:
            if not isinstance(a, dict):
                continue
            quote = _plain(str(a.get("quote") or ""))
            empty = [f for f in ("from", "to", *graph.TEXTS) if not a.get(f)]
            level = graph.LEVELS.get(str(a.get("level")), "")
            why = (f"empty {empty}" if empty else "unknown level" if not level else
                   "the quote is too short" if len(quote) < MIN_QUOTE else
                   "the quote is not in the document" if quote not in whole else None)
            if why:
                dropped.append(f"{str(a.get('operation') or '(no operation)')[:80]}: {why}")
                continue
            arrows.append({"from": [_plain(str(p)) for p in (a["from"] if isinstance(a["from"], list) else [a["from"]])],
                           "also_needs": [str(x) for x in a.get("also_needs") or []], "to": _plain(str(a["to"])),
                           **{f: _plain(str(a[f])) for f in graph.TEXTS}, "level": level, "silent": bool(a.get("silent")),
                           "mistake_from": "source" if a.get("mistake_from") == "source" else "inferred", "quote": quote})
    return arrows, dropped


def join(llm: RoleLLM, domain: str, arrows: Sequence[Mapping[str, Any]], sources: Mapping[str, Mapping[str, Any]]) -> dict:
    """One graph. `arrows` carry `source_id`. The model only groups and names; the texts stay the miner's."""
    points: dict[str, str] = {}                                     # text -> p1, p2, ...
    for a in arrows:
        for text in (*a["from"], a["to"]):
            points.setdefault(text, f"p{len(points) + 1}")
    ids = [f"a{i + 1}" for i in range(len(arrows))]
    listing = [{"id": i, "from": [points[t] for t in a["from"]], "to": points[a["to"]], "operation": a["operation"],
                "source": a["source_id"]} for i, a in zip(ids, arrows)]
    reply = llm.ask_json("graph_joiner", required=("points", "ends"), domain=domain,
                         points=json.dumps({i: t for t, i in points.items()}, indent=1, ensure_ascii=False),
                         arrows=json.dumps(listing, indent=1, ensure_ascii=False))
    group, names = {}, {}
    for n, g in enumerate(reply["points"] if isinstance(reply["points"], list) else [], 1):
        members = [m for m in (g.get("members") or []) if m in points.values() and m not in group] if isinstance(g, dict) else []
        if members:
            names[f"s{n}"] = _plain(str(g.get("name") or "")) or next(t for t, i in points.items() if i == members[0])
            group.update({m: f"s{n}" for m in members})
    for text, i in points.items():                                  # a point the model left out stays on its own
        if i not in group:
            group[i] = i
            names[i] = text
    same: dict[str, str] = {}
    for g in reply.get("same_arrows") or []:
        members = [m for m in g if m in ids and m not in same] if isinstance(g, list) else []
        same.update({m: members[0] for m in members})
    situations = reply.get("only_if") if isinstance(reply.get("only_if"), dict) else {}
    out: dict[str, dict] = {}
    for i, a in zip(ids, arrows):
        start = list(dict.fromkeys(group[points[t]] for t in a["from"]))
        end, first = group[points[a["to"]]], out.get(same.get(i, i))
        cited = {"id": a["source_id"], "quote": a["quote"]}
        if first is not None and first["to"] == end and set(first["from"]) & set(start):
            first["sources"].append(cited)
            if first["mistake_from"] == "inferred" and a["mistake_from"] == "source":     # a mistake somebody really made
                first.update({f: a[f] for f in ("common_mistake", "mistake_shows_up_as", "mistake_from", "silent")})
            continue
        if end in start:                                            # grouping turned it into a loop
            continue
        rule = situations.get(i)
        out[i] = {"id": i.upper(), "from": start, "also_needs": a["also_needs"], "to": end, "level": a["level"],
                  **{f: a[f] for f in graph.TEXTS}, "mistake_from": a["mistake_from"], "silent": a["silent"],
                  "only_if": rule if isinstance(rule, str) and rule.startswith(("set:", "need:")) else None,
                  "bad_pattern": None, "sources": [cited]}
    used = {p for a in out.values() for p in (*a["from"], a["to"])}
    g = {"domain": domain, "points": {k: v for k, v in names.items() if k in used},
         "ends": list(dict.fromkeys(group[e] for e in reply["ends"] if e in group and group[e] in used)),
         "sources": {k: dict(v) for k, v in sources.items()}, "arrows": list(out.values())}
    wrong = graph.problems(g)
    if wrong:
        raise ModelOutputError(f"the joined graph cannot be used: {wrong[:5]}")
    return g
