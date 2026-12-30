"""Task Builder (spec section 5, stage 5) and its two test-fix modes (stage 6: hack gate, coverage gate).

The builder drafts a full package as JSON, runs its own oracle and initial-state check,
and fixes the draft from the error report, at most `fix_rounds` times. A draft that still
fails is returned anyway: the oracle gate then rejects it, so the funnel shows the loss.
"""
from __future__ import annotations

import json
from typing import Mapping

from ...core.errors import ModelOutputError
from ...core.sandbox import Sandbox
from .. import package as pkg
from .. import requirements
from ..coverage import dumps
from ..schemas import PatternBrief
from ..verify import self_check
from .llm import RoleLLM

MAX_FILES_JSON = 60000


def _files_from(reply: dict) -> dict[str, str | None]:
    files = reply.get("files")
    if not isinstance(files, dict) or not files:
        raise ModelOutputError("'files' must be a non-empty object of path -> content")
    return {str(p): (None if c is None else str(c)) for p, c in files.items()}


def draft(llm: RoleLLM, sandbox: Sandbox, brief: PatternBrief, title: str, statement: str,
          fix_rounds: int) -> tuple[dict[str, str], bool, list[str]]:
    reply = llm.ask_json("task_builder", required=("files",), max_tokens=32000, category=brief.category,
                         pattern=brief.description, title=title, statement=statement)
    files = {p: c for p, c in _files_from(reply).items() if c is not None}
    log: list[str] = []
    for round_no in range(fix_rounds + 1):
        problems = pkg.validate_layout(files)
        if problems:
            feedback = "Layout problems:\n" + "\n".join(f"- {p}" for p in problems)
        else:
            check = self_check(sandbox, files)
            if check.passed:
                log.append(f"round {round_no}: self-check passed")
                return files, True, log
            feedback = f"Self-check failed: {', '.join(check.reasons)}\n{json.dumps(check.details, default=str)[:6000]}"
        log.append(f"round {round_no}: {feedback.splitlines()[0]}")
        if round_no == fix_rounds:
            break
        reply = llm.ask_json("task_builder", prompt="task_builder_fix", required=("files",), max_tokens=32000,
                             feedback=feedback,
                             files=json.dumps(files, indent=1)[:MAX_FILES_JSON])
        files = pkg.apply_changes(files, _files_from(reply))
    return files, False, log


def strengthen_tests(llm: RoleLLM, files: Mapping[str, str], hack_report: Mapping[str, dict]) -> dict[str, str | None]:
    """Change only tests/ so that the shortcuts that passed now fail and the reference solution still passes."""
    passed = {k: v for k, v in hack_report.items() if v.get("passed")}
    reply = llm.ask_json("task_builder", prompt="verifier_fixer", required=("files",), max_tokens=32000,
                         instruction=_rules(files),
                         tests=json.dumps({p: c for p, c in files.items() if p.startswith("tests/")}, indent=1),
                         shortcuts=json.dumps(passed, indent=1, default=str))
    return _tests_only(_files_from(reply), files)


def _rules(files: Mapping[str, str]) -> str:
    text = requirements.rules_text(files)
    return text if requirements.table_of(files) is None else text + (
        "\nThe name of every test says which rule it checks: test_r3_... checks r3. Keep it that way; a test that belongs "
        "to none of the rules is not allowed.\n")


def _tests_only(changes: dict[str, str | None], files: Mapping[str, str]) -> dict[str, str | None]:
    outside = [p for p in changes if pkg.area(p) != "tests"]
    if outside:
        raise ModelOutputError(f"the verifier fix may only change tests/, but it changed {outside}")
    table = requirements.table_of(files)
    problems = requirements.check_tests(pkg.apply_changes(files, changes), table) if table else []
    if problems:
        raise ModelOutputError(f"the changed tests no longer fit the requirements table: {problems[:3]}")
    return changes


def cover_rules(llm: RoleLLM, files: Mapping[str, str], report: Mapping[str, list]) -> tuple[dict[str, str | None], list[dict]]:
    """Change only tests/ so that the hidden tests check the rules they missed and accept the correct solutions
    they failed. Returns the changed files and the points the model says the instruction does not decide."""
    reply = llm.ask_json("task_builder", prompt="coverage_fixer", required=("files",), max_tokens=32000,
                         instruction=_rules(files),
                         tests=json.dumps({p: c for p, c in files.items() if p.startswith("tests/")}, indent=1),
                         missed=dumps(report["missed"], MAX_FILES_JSON) if report["missed"] else "(none)",
                         rejected=dumps(report["rejected"], MAX_FILES_JSON) if report["rejected"] else "(none)")
    shown = {str(i["id"]) for i in [*report["missed"], *report["rejected"]]}
    disputed = [{"id": str(d.get("id", "")), "why": str(d.get("why", ""))}
                for d in reply.get("disputed") or [] if isinstance(d, dict)]
    unknown = [d["id"] for d in disputed if d["id"] not in shown]
    if unknown and not reply["files"]:
        raise ModelOutputError(f"it disputes {unknown}, which it was not asked about, and changes nothing")
    disputed = [d for d in disputed if d["id"] in shown]
    return (_tests_only(_files_from(reply), files) if reply["files"] or not disputed else {}), disputed
