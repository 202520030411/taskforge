"""Judges of single attempts (graph flow). Both read commands, outputs and files, never the model's own claims.

    judge_solution   is this attempt really correct? It is not told whether the hidden tests passed it, so its
                     answer can be compared with theirs.
    blame            this attempt failed: because of the model, or because of the task?
"""
from __future__ import annotations

import json
from typing import Any, Mapping

from ...core.errors import ModelOutputError
from .. import coverage
from ..views import JudgeView
from .llm import RoleLLM

CAUSES = ("model", "unclear_instruction", "tests_too_strict", "broken_environment", "shortcut")
MAX_NAMES = 300
TASK_FAULTS = ("unclear_instruction", "tests_too_strict", "broken_environment")


def _view(view: JudgeView) -> str:
    if not isinstance(view, JudgeView):
        raise TypeError("judges only accept JudgeView objects")
    return view.text


def judge_solution(llm: RoleLLM, rules: str, view: JudgeView, changed: Mapping[str, Any]) -> tuple[bool, list[str], str]:
    """(correct, the requirements it breaks, evidence)"""
    reply = llm.ask_json("solution_judge", required=("correct", "evidence"), rules=rules, attempt=_view(view),
                         files=coverage.dumps(dict(changed), 40_000))
    if not isinstance(reply["correct"], bool):
        raise ModelOutputError("'correct' must be true or false")
    broken = [str(b) for b in reply.get("broken") or []]
    return reply["correct"] and not broken, broken, str(reply["evidence"])[:2000]


def blame(llm: RoleLLM, rules: str, view: JudgeView, test_output: str, given: Mapping[str, str]) -> dict:
    """{cause, requirement, evidence} for one failed attempt. `given`: the workspace it started with; the judge gets
    the names and sizes, because "no such file" is the task's fault only if the file really is not there."""
    names = "\n".join(f"{p} ({len(c)} characters)" for p, c in sorted(given.items())[:MAX_NAMES])
    reply = llm.ask_json("failure_judge", required=("cause", "evidence"), rules=rules, attempt=_view(view),
                         test_output=test_output[-6000:], causes=json.dumps(CAUSES),
                         given=names + (f"\n... and {len(given) - MAX_NAMES} more" if len(given) > MAX_NAMES else ""))
    cause = str(reply["cause"]).strip().lower()
    if cause not in CAUSES:
        raise ModelOutputError(f"the judge named {cause!r}, not one of {CAUSES}")
    return {"cause": cause, "requirement": str(reply.get("requirement") or ""), "evidence": str(reply["evidence"])[:2000]}


def one_mould(llm: RoleLLM, instructions: Mapping[str, str]) -> list[dict]:
    """What the instructions of a batch have in common beyond their subject. Every finding quotes two or more of
    them word for word; findings whose quotes are not there are left out."""
    reply = llm.ask_json("batch_judge", required=("findings",), instructions=json.dumps(dict(instructions), indent=1,
                                                                                         ensure_ascii=False))
    found = []
    for f in reply["findings"] if isinstance(reply["findings"], list) else []:
        quotes = f.get("quotes") if isinstance(f, dict) and isinstance(f.get("quotes"), dict) else {}
        real = {t: str(q) for t, q in quotes.items()
                if t in instructions and len(str(q)) >= 12 and " ".join(str(q).split()) in " ".join(instructions[t].split())}
        if len(real) >= 2:
            found.append({"what": str(f.get("what") or ""), "quotes": real})
    return found
