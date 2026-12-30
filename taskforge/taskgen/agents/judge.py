"""Blind Judge (spec section 5, stage 8) and the model half of the leak check.

The Blind Judge reads JudgeViews: commands and outputs, no rewards, no model reasoning.
Its verdict is an audit signal and never a gate (invariant 1).
"""
from __future__ import annotations

from typing import Mapping, Sequence

from .. import coverage
from ..views import JudgeView, clip_middle
from .llm import RoleLLM

VERDICTS = ("reasonable", "unreasonable", "cannot_judge", "no_good_solution")


def blind_judge(llm: RoleLLM, instruction: str, views: Sequence[JudgeView]) -> tuple[str, str]:
    if not all(isinstance(v, JudgeView) for v in views):
        raise TypeError("the blind judge only accepts JudgeView objects")
    attempts = "\n\n".join(f"### Attempt {i + 1}\n{v.text}" for i, v in enumerate(views))
    reply = llm.ask_json("blind_judge", required=("verdict", "evidence"), instruction=instruction,
                         attempts=clip_middle(attempts, 60000))
    verdict = str(reply["verdict"]).strip().lower()
    return (verdict if verdict in VERDICTS else "cannot_judge"), str(reply["evidence"])[:2000]


def leak_suspicion(llm: RoleLLM, files: Mapping[str, str], results: Mapping[str, str]) -> tuple[bool, str]:
    """`results`: the files the reference solution leaves behind. Without them the model has to work out itself whether
    a number in a note is the right one, and in the exam of 2026-12-27 it got that wrong."""
    visible = {p: c for p, c in files.items() if p == "instruction.md" or p.startswith("environment/app/")}
    hidden = {p: c for p, c in files.items() if p.startswith(("tests/", "solution/"))}
    reply = llm.ask_json("leak_checker", required=("suspect", "reason"),
                         visible=coverage.dumps(visible, 40_000), results=coverage.dumps(dict(results), 8_000),
                         hidden=coverage.dumps(hidden, 15_000))
    return bool(reply["suspect"]), str(reply["reason"])[:1000]
