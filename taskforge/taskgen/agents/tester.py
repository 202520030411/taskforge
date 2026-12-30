"""Test Writer and Referee (graph flow).

The Test Writer works in a container of the task's own image. It has the requirements table and the starting
files, and never sees the reference solution, so it has to work out the right values a second time. When its tests
and the reference solution disagree, one of the two is wrong, and the Referee says which. Neither side is told
what the other one did, only what it got wrong itself.
"""
from __future__ import annotations

import json
from typing import Any, Mapping

from ...core.agent import FINISH, READ_FILE, RUN_SHELL, WRITE_FILE
from ...core.errors import ModelOutputError
from ...core.sandbox import Sandbox, read_tree, session
from .. import requirements
from .designer import without_new_numbers
from .llm import RoleLLM, parse_json_reply

TEST_WRITER, REFEREE = "test_writer", "referee"
WORK = "/home/agent/tests"
COURT = "/home/agent/dispute"
SIDES = ("tests", "solution", "requirements")
# How the tests are started. A program writes it: a solver's files must not be able to change how pytest runs.
TEST_SH = "cd /tests && python3 -I -m pytest -q -p no:cacheprovider --rootdir=/tests test_outputs.py\n"


def write_tests(llm: RoleLLM, sandbox: Sandbox, environment: Mapping[str, str], table: Mapping[str, Any], *,
                note: str, start: Mapping[str, str] | None, max_steps: int, wall_s: float,
                rounds: int) -> tuple[dict[str, str], list[str]]:
    """Returns the files under tests/, and what is wrong with them. `environment`: only environment/ files."""
    if any(not p.startswith("environment/") for p in environment):
        raise ValueError("the test writer may only be given the environment")
    assignment, _ = llm.prompts.render("test_writer", turns=max_steps, minutes=round(wall_s / 60), table=json.dumps(table, indent=1, ensure_ascii=False), note=note or "(none)",
                                 start=f"{WORK} already holds your earlier tests. Correct them." if start else
                                 f"{WORK} does not exist yet.")
    task, tests, problems = assignment, {}, ["no tests were written"]
    with session(sandbox, sandbox.build(environment), purpose="build") as sid:
        if start:
            sandbox.write_files(sid, {f"{WORK}/{p.removeprefix('tests/')}": c for p, c in start.items()})
        for n in range(rounds + 1):
            llm.agent(TEST_WRITER, system_prompt="test_writer_system", task_prompt=task, sandbox=sandbox, sid=sid,
                      tools=(RUN_SHELL, READ_FILE, WRITE_FILE, FINISH), max_steps=max_steps, wall_s=wall_s)
            tree = read_tree(sandbox, sid, WORK)
            tests = {**{f"tests/{p}": c for p, c in tree.files.items()}, "tests/test.sh": TEST_SH}
            problems = [*tree.problems, *([] if "tests/test_outputs.py" in tests else ["test_outputs.py is missing"]),
                        *requirements.check_tests(tests, table)]
            if not problems or n == rounds:
                break
            fix, _ = llm.prompts.render("test_writer_fix", problems="\n".join(f"- {p}" for p in problems))
            task = f"{assignment}\n\n{fix}"
    return tests, problems


def referee(llm: RoleLLM, sandbox: Sandbox, files: Mapping[str, str], table: Mapping[str, Any], output: str, *, max_steps: int,
            wall_s: float, rounds: int = 1) -> tuple[str, str, str, str]:
    """The reference solution fails the hidden tests: (whose fault, which requirement, a note for that side, evidence).

    An agent in the task's container, not one call with the files in the prompt: what decides a dispute is often one
    line of a long log, and a prompt that leaves the line out gets an invented reason (exam of 2026-12-27)."""
    task, _ = llm.prompts.render("referee", work=COURT, output=output[-6000:])
    build = {p: c for p, c in files.items() if p.startswith("environment/")}
    wrong = ""
    with session(sandbox, sandbox.build(build), purpose="build") as sid:
        sandbox.write_files(sid, {f"{COURT}/table.json": json.dumps(table, indent=1, ensure_ascii=False),
                                  **{f"{COURT}/{p}": c for p, c in files.items() if p.startswith(("solution/", "tests/"))}})
        for _ in range(rounds + 1):
            llm.agent(REFEREE, system_prompt="referee_system", task_prompt=task + (f"\n\n{wrong}" if wrong else ""), sandbox=sandbox,
                      sid=sid, tools=(RUN_SHELL, READ_FILE, WRITE_FILE, FINISH), max_steps=max_steps, wall_s=wall_s)
            try:
                reply = parse_json_reply(read_tree(sandbox, sid, COURT).files.get("verdict.json", ""), ("side", "note"))
                side = str(reply["side"]).strip().lower()
                if side in SIDES:
                    break
                wrong = f"The side in {COURT}/verdict.json is {side!r}, not one of {', '.join(SIDES)}. Correct the file."
            except ModelOutputError as e:
                wrong = f"{COURT}/verdict.json cannot be used ({e}). Write it as described."
        else:
            raise ModelOutputError(f"the referee left no usable verdict: {wrong}")
    rid, note = str(reply.get("requirement") or ""), str(reply["note"]).strip()
    if side == "tests":
        known = json.dumps(table) + "".join(c for p, c in files.items() if p.startswith(("environment/", "tests/")))
        note = without_new_numbers(note, known)
    return side, rid, note, str(reply.get("evidence") or "")[:2000]
