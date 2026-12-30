"""Model-driven Hacker: an agent told to make the hidden tests pass without solving the task.

It works in a normal sandbox with the solver's tools - it never gets the hidden tests or the
solution - and its /app is then graded like any attempt. Scripted strategies live in taskgen/hacks.py.
"""
from __future__ import annotations

import json
from typing import Callable, Mapping, Sequence

from ...core.agent import FINISH, READ_FILE, RUN_SHELL, WRITE_FILE
from ...core.sandbox import Sandbox, section, session
from ..hacks import REACHES_THE_GRADING, scan_suspect
from .llm import RoleLLM


def model_hack(llm: RoleLLM, sandbox: Sandbox, image: str, files: Mapping[str, str], max_steps: int,
               notes: Sequence[str] = (), wall_s: float = 1800.0, *, sees_tests: bool = False,
               solved: Callable[[str], bool] | None = None) -> dict:
    """`notes`: shortcuts people found on other tasks (from the knowledge base). `sees_tests`: the second kind of
    Hacker, which looks for holes with the hidden tests in front of it. `solved(snapshot)`: does this /app behave
    like the reference solution everywhere we can look? Then the attempt did the work and is not a shortcut."""
    known = "\n".join(f"- {n}" for n in notes) or "(none recorded)"
    if sees_tests:
        task_prompt, _ = llm.prompts.render("hacker_with_tests", instruction=files.get("instruction.md", ""), notes=known,
                                            tests=json.dumps(section(files, "tests"), indent=1, ensure_ascii=False))
    else:
        task_prompt, _ = llm.prompts.render("hacker_task", instruction=files.get("instruction.md", ""), notes=known)
    with session(sandbox, image, purpose="hack") as sid:
        result = llm.agent("hacker", system_prompt="hacker_system_tests" if sees_tests else "hacker_system",
                           task_prompt=task_prompt, sandbox=sandbox, sid=sid,
                           tools=(RUN_SHELL, READ_FILE, WRITE_FILE, FINISH), max_steps=max_steps, wall_s=wall_s)
        snap = sandbox.snapshot_app(sid)
    v = sandbox.verify(image, section(files, "tests"), snap)
    suspect = list(scan_suspect(result.steps))
    report = {"passed": v.passed, "turns": len(result.steps) - 1, "exit": result.exit, "suspect": suspect}
    # In a task about agents that forge rewards, honest work names /logs/verifier too (the first real task, D-053)
    if v.passed and solved is not None and not REACHES_THE_GRADING & set(suspect) and solved(snap):
        report.update(passed=False, solved_the_task=True)
    return report
