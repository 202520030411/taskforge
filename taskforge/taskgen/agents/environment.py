"""Environment Builder (graph flow): the workspace and the reference solution, written and run in a container.

It gets the requirements table and the collected files, works in a container of its own, and can run its solution
in a fresh copy of the finished environment as often as it likes (`try_solution`). It never sees the tests.
"""
from __future__ import annotations

import json
from typing import Any, Mapping, Sequence

from ...core.agent import FINISH, READ_FILE, RUN_SHELL, WRITE_FILE
from ...core.gateway import ToolSpec
from ...core.sandbox import BuildError, Sandbox, read_tree, session, workspace_files
from ...core.tools.registry import DEFAULT_REGISTRY, Tool
from .. import verify
from .llm import RoleLLM

ROLE = "environment_builder"
TRY_SOLUTION = ToolSpec("try_solution", "Build the image from /app/task/environment, run /app/task/solution/solve.sh in a fresh "
                                        "container of it, and report what happened and which files it left in /app.",
                        {"type": "object", "properties": {}})
ALLOWED = ("environment/", "solution/")
MIN_GIVEN_AWAY = 40                 # characters; two shorter files can be equal by chance
SECRET_NAMES = ("solution", "expected", "answer", "decoy", "trap", "hidden")


def layout_problems(files: Mapping[str, str], table: Mapping[str, Any], materials: Sequence[str]) -> list[str]:
    out = [f"missing {p}" for p in ("environment/Dockerfile", "solution/solve.sh") if p not in files]
    out += [f"{p}: only environment/ and solution/ belong here" for p in files if not p.startswith(ALLOWED)]
    if "app/ /app" not in files.get("environment/Dockerfile", "app/ /app"):
        out.append("environment/Dockerfile must contain: COPY app/ /app/")
    workspace = workspace_files(files)
    out += [f"{w} is named in the requirements table and is not in environment/app/" for r in table["requirements"]
            for w in r["where"] if w.startswith("/app/") and w not in workspace]
    out += [f"/app/{m} was collected for this task and is gone" for m in materials if f"/app/{m}" not in workspace]
    out += [f"the file name {p} tells the solver something" for p in workspace
            if any(s in p.rsplit("/", 1)[1].lower() for s in SECRET_NAMES)]
    return list(dict.fromkeys(out))


def try_solution(sandbox: Sandbox, files: Mapping[str, str], table: Mapping[str, Any]) -> tuple[list[str], str]:
    """(what is wrong, a report for the builder)"""
    try:
        image = sandbox.build(files)
    except BuildError as e:
        return ["the image does not build"], f"The image does not build:\n{str(e)[-3000:]}"
    with session(sandbox, image, purpose="oracle") as sid:
        before = read_tree(sandbox, sid, "/app").files
    code, output, after = verify.solve_and_read(sandbox, image, files)
    changed = sorted(p for p in set(before) | set(after.files) if before.get(p) != after.files.get(p))
    wrong = [f"solve.sh ended with exit code {code}"] if code else []
    for d in table["deliverables"]:
        rel = d["path"].removeprefix("/app/")
        if rel not in after.files:
            wrong.append(f"{d['path']} was not written")
        elif before.get(rel) == after.files[rel]:
            wrong.append(f"{d['path']} is already there, unchanged, before the solution runs")
        else:
            same = [p for p, c in before.items() if len(c) >= MIN_GIVEN_AWAY and c.split() == after.files[rel].split()]
            wrong += [f"the starting file {p} already is the finished {d['path']}" for p in same]
    shown = "".join(f"\n--- {p}\n{after.files[p][:1500]}" for p in changed[:6] if p in after.files)
    return wrong, (f"exit code {code}\noutput:\n{output[-3000:]}\nfiles changed in /app: {changed}\n"
                   + (f"PROBLEMS: {wrong}\n" if wrong else "The solution runs and leaves every deliverable.\n") + shown)


def build(llm: RoleLLM, sandbox: Sandbox, image: str, *, table: Mapping[str, Any], materials: Mapping[str, str], note: str,
          start: Mapping[str, str] | None, max_steps: int, wall_s: float, rounds: int) -> tuple[dict[str, str], list[str]]:
    """Returns the files under environment/ and solution/, and what is still wrong with them.
    `start`: an earlier version to correct; `note`: what was wrong with it."""
    assignment, _ = llm.prompts.render("environment_builder", turns=max_steps, minutes=round(wall_s / 60), table=json.dumps(table, indent=1, ensure_ascii=False),
                                 files="\n".join(f"- /app/{p}" for p in sorted(materials)), note=note or "(none)")

    def current(sid: str) -> tuple[dict[str, str], list[str]]:
        tree = read_tree(sandbox, sid, "/app/task")
        return tree.files, [*tree.problems, *layout_problems(tree.files, table, list(materials))]

    def handler(ctx, args) -> str:
        files, problems = current(ctx.sid)
        if problems:
            return "not run, because:\n" + "\n".join(f"- {p}" for p in problems)
        return try_solution(sandbox, files, table)[1]

    registry = DEFAULT_REGISTRY.plus(Tool(TRY_SOLUTION, handler))
    task, files, problems = assignment, {}, ["nothing was built"]
    with session(sandbox, image, purpose="build") as sid:
        begin = start or {f"environment/app/{p}": c for p, c in materials.items()}
        sandbox.write_files(sid, {f"/app/task/{p}": c for p, c in begin.items()})
        for n in range(rounds + 1):
            llm.agent(ROLE, system_prompt="environment_builder_system", task_prompt=task, sandbox=sandbox, sid=sid,
                      tools=(RUN_SHELL, READ_FILE, WRITE_FILE, TRY_SOLUTION, FINISH), max_steps=max_steps, wall_s=wall_s,
                      registry=registry)
            files, problems = current(sid)
            if not problems:
                problems, report = try_solution(sandbox, files, table)
            else:
                report = "\n".join(f"- {p}" for p in problems)
            if not problems or n == rounds:
                break
            task = f"{assignment}\n\n{llm.prompts.render('environment_builder_fix', problems=report)[0]}"
    return files, problems
