"""Rule Checker (graph flow, D-051): can the solver know this row of the table, or is it one author's opinion?

The tests and the judge of the attempts are both made from the requirements table. A row that nothing in the task
decides makes both of them wrong in the same way, and no comparison between them shows it. In the first real task
that got this far, five of five strong attempts failed on such a row and nothing else.

An agent in the task's container looks for another result that can be defended. It never sees who wrote the rule or
what the author calls the usual mistake. A row counts as decided only with a quote that a program finds in the file.
"""
from __future__ import annotations

import json
from typing import Any, Mapping, Sequence

from ...core.agent import FINISH, READ_FILE, RUN_SHELL, WRITE_FILE
from ...core.errors import ModelOutputError
from ...core.sandbox import Sandbox, read_tree, session, workspace_files
from .. import requirements
from .llm import RoleLLM, parse_json_reply

ROLE = "rule_checker"
ROOM = "/home/agent/rules"
MIN_QUOTE = 8


def told_before_it_is_written(table: Mapping[str, Any]) -> str:
    """What the instruction is going to say, as long as there is only the table."""
    said = [r["rule"] for r in table["requirements"] if requirements.INSTRUCTION in r["where"]]
    return "\n".join([table["goal"], *(f"- {d['path']}: {d['what']}" for d in table["deliverables"]), *(f"- {s}" for s in said)])


def _plain(text: Any) -> str:
    return " ".join(str(text or "").split())


def _not_shown(v: Mapping[str, Any], told: str, workspace: Mapping[str, str]) -> str:
    """Why the quote of a "decided" row shows nothing, or ""."""
    text = told if v["file"] == requirements.INSTRUCTION else workspace.get(v["file"])
    if text is None:
        return f"there is no file {v['file']!r}"
    return "" if len(_plain(v["quote"])) >= MIN_QUOTE and _plain(v["quote"]) in _plain(text) else f"the quote is not in {v['file']}"


def read(reply: Mapping[str, Any], ids: Sequence[str], told: str, workspace: Mapping[str, str]) -> tuple[dict[str, dict], list[str]]:
    """{id: {decided, other, file, quote, why}} and what is wrong with the reply. A row that is called decided without
    a line that shows it is taken as undecided, unless the next round corrects it."""
    out, problems = {}, []
    for e in reply["rules"] if isinstance(reply["rules"], list) else []:
        rid = str(e.get("id") or "") if isinstance(e, dict) else ""
        if rid not in ids or rid in out:
            continue
        v = {"decided": e.get("decided"), **{k: str(e.get(k) or "").strip()[:2000] for k in ("other", "file", "quote", "why")}}
        if not isinstance(v["decided"], bool):
            problems.append(f"{rid}: 'decided' must be true or false")
            continue
        if not v["other"]:
            problems.append(f"{rid}: 'other' is empty")
        if v["decided"] and (why := _not_shown(v, told, workspace)):
            problems.append(f"{rid}: {why}")
            v = {**v, "decided": False, "why": f"no line that decides it could be shown. {v['why']}".strip()}
        out[rid] = v
    return out, problems + [f"{i}: no entry" for i in ids if i not in out]


def check(llm: RoleLLM, sandbox: Sandbox, files: Mapping[str, str], table: Mapping[str, Any], ids: Sequence[str], *, told: str,
          disputed: str = "", max_steps: int, wall_s: float, rounds: int = 1) -> dict[str, dict]:
    """`files`: the task's environment. `told`: the instruction, or what it is going to say. `disputed`: what
    strong attempts handed in instead, if that is why the rows are looked at."""
    environment = {p: c for p, c in files.items() if p.startswith("environment/")}
    rows = [r for r in table["requirements"] if r["id"] in ids]
    task, _ = llm.prompts.render(ROLE, told=told.strip(), rules="\n".join(f"- {r['id']}: {r['rule']}" for r in rows), work=ROOM, turns=max_steps,
                                 minutes=round(wall_s / 60), instruction=requirements.INSTRUCTION, disputed=disputed and (
        "EVERY ATTEMPT OF A STRONG MODEL BROKE THESE RULES\nThat proves nothing by itself: all of them may have made the usual mistake. This is what "
        f"somebody who knows the rules wrote about them:\n{disputed}\n"))
    wrong, found = "", {}
    with session(sandbox, sandbox.build(environment), purpose="build") as sid:
        for _ in range(rounds + 1):
            llm.agent(ROLE, system_prompt="rule_checker_system", task_prompt=task + (f"\n\n{wrong}" if wrong else ""), sandbox=sandbox, sid=sid,
                      tools=(RUN_SHELL, READ_FILE, WRITE_FILE, FINISH), max_steps=max_steps, wall_s=wall_s)
            try:
                reply = parse_json_reply(read_tree(sandbox, sid, ROOM).files.get("verdict.json", ""), ("rules",))
                found, problems = read(reply, ids, told, workspace_files(environment))
            except ModelOutputError as e:
                problems = [str(e)]
            if not problems:
                return found
            wrong = (f"You have already written {ROOM}/verdict.json, and a program found these problems with it. Correct the file; if a quote "
                     "cannot be found because there is none, the rule is not decided.\n" + "\n".join(f"- {p}" for p in problems))
    if set(found) != set(ids):
        raise ModelOutputError(f"the rule checker left no usable verdict: {problems}")
    return found


def undecided(found: Mapping[str, Mapping[str, Any]]) -> list[str]:
    return [i for i, v in found.items() if not v["decided"]]
