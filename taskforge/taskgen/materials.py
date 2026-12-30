"""The raw materials of one task: real logs, configurations, records and code for every step of its path.

The collector (agents/collector.py) leaves files and an index. This module decides whether that is complete.
A path whose materials are not complete is dropped: what a model writes to fill a gap is what makes a task
look made up.

    index.json  {"files": [{"path": "runs/a.jsonl", "role": "needed", "origin": "changed", "source": "https://...",
                            "license": "MIT", "note": "what was changed, or why it was made"}],
                 "steps": {"A3": {"files": ["runs/a.jsonl"], "trap": "where the usual mistake gives another result"}},
                 "missing": []}

role     needed      a step works on it
         auxiliary   helps to understand the needed ones
         decoy       looks right and must not be used (an old version, another team's settings)
         irrelevant  is simply there, as in any real folder
         Roles are never told to a solver; the files only have their names.
origin   real        as it was found
         changed     a real file with the task's own bug, names or numbers put in
         made        written by the collector; not allowed for a needed file unless the configuration says so
"""
from __future__ import annotations

from typing import Any, Callable, Mapping, Sequence

ROLES = ("needed", "auxiliary", "decoy", "irrelevant")
ORIGINS = ("real", "changed", "made")
UNKNOWN_LICENSE = ("", "unknown", "unconfirmed", "none")


def parse(index: Any, files: Mapping[str, str], path: Sequence[str], fetched: Sequence[str], *, decoys: int = 0,
          allow_made: bool = False, refuse: Callable[[str], str | None] = lambda text: None) -> tuple[dict, list[str]]:
    """The index in a fixed form, and everything that is missing or wrong. `files`: path -> text, as left by the
    collector; `fetched`: the pages it really read; `refuse(text)`: why a text may not be used, or None."""
    if not isinstance(index, dict):
        return {"files": [], "steps": {}}, ["index.json is missing or is not a JSON object"]
    problems = [f"still missing: {m}" for m in index.get("missing") or []]
    rows, seen = [], set()
    for f in index.get("files") or []:
        if not isinstance(f, dict):
            problems.append("a file entry is not an object")
            continue
        p = str(f.get("path") or "").lstrip("/")
        row = {"path": p, "role": str(f.get("role") or ""), "origin": str(f.get("origin") or ""),
               "source": str(f.get("source") or ""), "license": str(f.get("license") or ""), "note": str(f.get("note") or "")}
        bad = []
        if p not in files or p in seen:
            bad.append("is not among the files, or is listed twice")
        if row["role"] not in ROLES:
            bad.append(f"role must be one of {ROLES}")
        if row["origin"] not in ORIGINS:
            bad.append(f"origin must be one of {ORIGINS}")
        if row["origin"] in ("real", "changed") and row["source"] not in fetched:
            bad.append(f"its source {row['source'] or '(none)'} was not read with fetch_url")
        if row["origin"] == "made" and row["role"] == "needed" and not allow_made:
            bad.append("a needed file must come from a real one")
        if row["origin"] != "real" and not row["note"].strip():
            bad.append("'note' must say what was changed or why it was made")
        why = refuse(files.get(p, ""))
        if why:
            bad.append(f"cannot be used: {why}")
        if bad:
            problems.append(f"{p or '(no path)'}: " + "; ".join(bad))
        seen.add(p)
        rows.append(row)
    problems += [f"{p} is not listed in index.json" for p in sorted(set(files) - seen)]
    needed = {r["path"] for r in rows if r["role"] == "needed"}
    listed = index.get("steps") if isinstance(index.get("steps"), dict) else {}
    steps = {}
    for s in path:
        entry = listed.get(s) if isinstance(listed.get(s), dict) else {}
        steps[s] = {"files": [str(f).lstrip("/") for f in entry.get("files") or []], "trap": str(entry.get("trap") or "")}
        wrong = [f for f in steps[s]["files"] if f not in needed]
        if not steps[s]["files"] or wrong:
            problems.append(f"step {s}: name the needed files it works on" + (f" (not needed files: {wrong})" if wrong else ""))
        if not steps[s]["trap"].strip():
            problems.append(f"step {s}: say where the usual mistake gives a different result")
    if sum(r["role"] == "decoy" for r in rows) < decoys:
        problems.append(f"{decoys} decoy file(s) are asked for")
    return {"files": rows, "steps": steps}, problems


def unknown_licenses(index: Mapping[str, Any]) -> list[str]:
    return [r["path"] for r in index["files"] if r["origin"] != "made" and r["license"].strip().lower() in UNKNOWN_LICENSE]
