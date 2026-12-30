"""Material Collector (graph flow): finds the real logs, configurations, records and code a path needs.

It works in a container without network. Its one way out is the tool `fetch_url`, which reads a public page in
the worker and saves it into the container, so every page it used is known. materials.py decides whether what it
leaves behind is complete.
"""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Mapping, Sequence

from ...core.agent import FINISH, READ_FILE, RUN_SHELL, WRITE_FILE
from ...core.gateway import ToolSpec
from ...core.sandbox import Sandbox, read_tree, session
from ...core.tools.registry import DEFAULT_REGISTRY, Tool
from .llm import RoleLLM

ROLE = "material_collector"
FETCH_URL = ToolSpec("fetch_url", "Read one public page (GitHub or Hugging Face) and save it as /app/pages/<save_as>. Returns "
                                  "its length and its first lines.",
                     {"type": "object", "properties": {"url": {"type": "string"}, "save_as": {"type": "string"}},
                      "required": ["url", "save_as"]})
SHOWN = 1500
MAX_FILES = 80        # everybody after the collector reads these files too, and a prompt has to name them
AT_ONCE = 100         # files written into the container with one request


def fetch_tool(page: Callable[[str], str]) -> Tool:
    def handler(ctx, args: Mapping[str, Any]) -> str:
        text = page(str(args["url"]))
        name = re.sub(r"[^A-Za-z0-9._-]+", "_", str(args["save_as"])).strip("._") or "page"
        errors = ctx.sandbox.write_files(ctx.sid, {f"/app/pages/{name}": text})
        if errors:
            return f"error: {errors}"
        return f"saved /app/pages/{name} ({len(text)} characters). It begins:\n{text[:SHOWN]}"
    return Tool(FETCH_URL, handler)


def _index(sandbox: Sandbox, sid: str) -> Any:
    try:
        return json.loads(sandbox.read_file(sid, "/app/index.json"))
    except (FileNotFoundError, ValueError):
        return None


def collect(llm: RoleLLM, sandbox: Sandbox, image: str, *, path: Sequence[Mapping[str, Any]], variant: int, note: str,
            siblings: Sequence[Mapping[str, Any]], decoys: int, start: Mapping[str, str] | None, pages: Callable[[str], str],
            check: Callable[[Any, Mapping[str, str]], tuple[dict, list[str]]], max_steps: int, wall_s: float,
            rounds: int) -> tuple[dict, dict[str, str], list[str]]:
    """Returns (index, files, problems). `start`: the materials of an earlier version of this task, to build on;
    `check`: materials.parse for this path."""
    assignment, _ = llm.prompts.render(
        "material_collector", max_files=MAX_FILES, turns=max_steps, minutes=round(wall_s / 60), path=json.dumps(list(path), indent=1, ensure_ascii=False), variant=variant,
        note=note or "(none)", decoys=decoys,
        siblings=json.dumps(list(siblings), indent=1, ensure_ascii=False) if siblings else "(none)",
        start="/app/files and /app/index.json already hold the materials of an earlier version of this task. Change them "
              "as the note asks and keep the rest." if start else "/app is empty.")
    registry = DEFAULT_REGISTRY.plus(fetch_tool(pages))
    task, index, files, problems = assignment, {}, {}, ["nothing was collected"]
    with session(sandbox, image, purpose="build") as sid:
        if start:
            todo = [(f"/app/{p}", c) for p, c in start.items()]
            for i in range(0, len(todo), AT_ONCE):
                sandbox.write_files(sid, dict(todo[i:i + AT_ONCE]))
        for n in range(rounds + 1):
            llm.agent(ROLE, system_prompt="material_collector_system", task_prompt=task, sandbox=sandbox, sid=sid,
                      tools=(RUN_SHELL, READ_FILE, WRITE_FILE, FETCH_URL, FINISH), max_steps=max_steps, wall_s=wall_s,
                      registry=registry)
            tree = read_tree(sandbox, sid, "/app/files", max_files=MAX_FILES)
            files = dict(tree.files)
            index, problems = check(_index(sandbox, sid), files)
            # a folder that cannot be read explains everything the check misses in it, so nothing else is said
            problems = [*tree.problems, *problems] if files else list(tree.problems) or problems
            if not problems or n == rounds:
                break
            fix, _ = llm.prompts.render("material_collector_fix", problems="\n".join(f"- {p}" for p in problems))
            task = f"{assignment}\n\n{fix}"
    return index, files, problems
