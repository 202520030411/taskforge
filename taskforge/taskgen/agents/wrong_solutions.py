"""Wrong Solution Writer (coverage gate, D-046): breaks the instruction's rules one at a time.

It sees the instruction, the reference solution and the starting workspace, never the hidden tests, so what
it writes cannot be shaped by what the tests already check. `coverage` decides what of its reply is usable.
"""
from __future__ import annotations

import json
from typing import Mapping

from ...core.sandbox import section, workspace_files
from ...core.sandbox.probes import PROBE_TIMEOUT_S
from .. import coverage, requirements
from .llm import RoleLLM

ROLE = "wrong_solution_writer"
MAX_SOLUTION, MAX_WORKSPACE = 60000, 30000


def _rules(files: Mapping[str, str]) -> str:
    """The instruction; for a task with a requirements table also its rows and the usual mistake for each."""
    table = requirements.table_of(files)
    if table is None:
        return files.get("instruction.md", "")
    return (requirements.rules_text(files) + "\nThe lines above that begin with r1, r2, ... are rules as well: quote them like "
            "the instruction, and add \"requirement\": \"r3\" to every wrong solution to say which one it breaks. Write at "
            "least one for every rule. The first one for a rule makes the usual mistake:\n"
            + "\n".join(f"- {r['id']}: {r['wrong_way']}" for r in table["requirements"]) + "\n")


def write(llm: RoleLLM, files: Mapping[str, str], min_wrong: int, showed_nothing: list | None = None) -> dict:
    """One call; if entries are unusable, too few, or a sentence of the instruction is not covered, one more.
    `showed_nothing`: entries of an earlier list that behaved like the reference solution, for rules that no other
    entry broke either."""
    instruction = _rules(files)
    if showed_nothing is not None:
        instruction += ("\nAn earlier list did not show for every rule that it can be broken. The wrong solutions below behaved "
                        "exactly like the reference solution: the edit had no effect, or the probe looked at something else. "
                        "Write better ones for their rules. If the usual mistake really gives the same result with these "
                        "files, leave the rule out and put it under \"unchecked\".\n" + coverage.dumps(showed_nothing, MAX_WORKSPACE))
    solution = coverage.dumps({f"solution/{p}": c for p, c in section(files, "solution").items()}, MAX_SOLUTION)
    reply = llm.ask_json(ROLE, required=("wrong_solutions",), max_tokens=32000, instruction=instruction,
                         solution=solution, workspace=coverage.dumps(workspace_files(files), MAX_WORKSPACE),
                         probe_seconds=PROBE_TIMEOUT_S)
    items, problems = coverage.parse(reply, files)
    left = coverage.uncovered(files, items)
    if problems or left or len(items["wrong"]) < min_wrong:
        accepted = {"helpers": items["helpers"], "wrong_solutions": [{"id": w["id"], "quote": w["quote"]} for w in items["wrong"]],
                    "variants": [v["id"] for v in items["variants"]]}
        more = llm.ask_json(ROLE, prompt="wrong_solution_more", required=("wrong_solutions",), max_tokens=32000,
                            instruction=instruction, solution=solution, accepted=json.dumps(accepted, indent=1, ensure_ascii=False),
                            problems="\n".join(f"- {p}" for p in problems) or "(none)",
                            unmentioned="\n".join(f"- {s}" for s in left) or "(none)")
        items, _ = coverage.parse({
            "helpers": items["helpers"],                         # accepted probes depend on it, so it stays
            "wrong_solutions": [*items["wrong"], *(more.get("wrong_solutions") or [])],
            "variants": [*items["variants"], *(more.get("variants") or [])],
            "unchecked": [*items["unchecked"], *(more.get("unchecked") or [])]}, files)
        left = coverage.uncovered(files, items)
    return {**items, "unmentioned": left}
