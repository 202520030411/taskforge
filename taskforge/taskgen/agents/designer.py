"""Task Designer (graph flow): the requirements table first, the instruction last (requirements.py).

Neither call sees the reference solution. The table comes before anything is built, so that the solution, the
tests and the instruction are three readings of the same rows and not of each other.
"""
from __future__ import annotations

import json
import re
from typing import Any, Mapping, Sequence

from ...core.errors import ModelOutputError
from .. import coverage, requirements
from ..contamination import shingles
from .llm import RoleLLM

ROLE = "task_designer"
MAX_FILES = 80_000
GIVEN_AWAY = 0.6                    # share of a rule's 5-word pieces found in the instruction


def table(llm: RoleLLM, steps: Sequence[Mapping[str, Any]], index: Mapping[str, Any], files: Mapping[str, str], *,
          note: str, siblings: Sequence[Mapping[str, Any]]) -> dict:
    """The requirements table; one more call if a program finds something wrong with it."""
    path = [s["step"] for s in steps]
    shown = {f"/app/{p}": c for p, c in files.items()}
    values = dict(format_words=requirements.FORMAT_WORDS, path=json.dumps(list(steps), indent=1, ensure_ascii=False),
                  index=json.dumps(index, indent=1, ensure_ascii=False), files=coverage.dumps(shown, MAX_FILES),
                  siblings=json.dumps(list(siblings), indent=1, ensure_ascii=False) if siblings else "(none)")
    problems: list[str] = []
    for _ in range(2):
        reply = llm.ask_json(ROLE, prompt="requirements_writer", required=("goal", "deliverables", "requirements"),
                             note="\n".join(filter(None, [note, *(f"- {p}" for p in problems)])) or "(none)", **values)
        found, problems = requirements.parse(reply, path, list(shown))
        if not problems:
            return found
    raise ModelOutputError(f"the requirements table cannot be used: {problems}")


def mend(llm: RoleLLM, tab: Mapping[str, Any], undecided: Mapping[str, Mapping[str, Any]], files: Mapping[str, str],
         rounds: int = 2) -> tuple[dict, list[str]]:
    """The table after its author corrected the rows that nothing decides, and the ids of the rows that changed. Only
    these rows and the formats may change."""
    shown = {f"/app/{p}": c for p, c in files.items()}
    old = {r["id"]: r for r in tab["requirements"]}
    named = {w for i in undecided for w in [*old[i]["where"], undecided[i].get("file", "")] if w in shown}
    problems: list[str] = []
    for _ in range(rounds):
        reply = llm.ask_json(
            ROLE, prompt="requirements_mender", required=("requirements",), goal=tab["goal"],
            deliverables=json.dumps(tab["deliverables"], indent=1, ensure_ascii=False),
            rules="\n".join(f"- {r['id']} (step {r['step']}, from {', '.join(r['where'])}): {r['rule']}" for r in tab["requirements"]),
            undecided=json.dumps([{"id": i, "rule": old[i]["rule"], "other_result": v["other"], "why": v["why"]} for i, v in undecided.items()],
                                 indent=1, ensure_ascii=False),
            files=coverage.dumps({p: shown[p] for p in sorted(named)}, MAX_FILES), problems="\n".join(f"- {p}" for p in problems) or "(none)",
            format_words=requirements.FORMAT_WORDS, instruction=requirements.INSTRUCTION)
        new = {str(r.get("id")): r for r in reply["requirements"] or [] if isinstance(r, dict)}
        gone = {str(i) for i in reply.get("drop") or []}
        formats = {str(d.get("path")): str(d.get("what") or "") for d in reply.get("deliverables") or [] if isinstance(d, dict)}
        rows = [{**r, **{k: new[i][k] for k in ("rule", "where", "wrong_way") if k in new[i]}} if i in new else r
                for i, r in old.items() if i not in gone or i in new]
        found, problems = requirements.parse(
            {**tab, "deliverables": [{**d, "what": formats.get(d["path"]) or d["what"]} for d in tab["deliverables"]], "requirements": rows},
            tab["path"], list(shown))
        problems += [f"{i} is not one of the rules to correct" for i in sorted((set(new) | gone) - set(undecided))]
        problems += [f"{i} is neither changed nor dropped" for i in undecided if i not in new and i not in gone]
        if not problems:
            return found, [i for i in undecided if i in new]
    raise ModelOutputError(f"the corrected table cannot be used: {problems}")


def _mentions(text: str, path: str) -> bool:
    """The whole path, or its folder in one place and its name in another, as people write a list of files."""
    folder, _, name = path.rpartition("/")
    return path in text or folder in text and name in text


def instruction(llm: RoleLLM, tab: Mapping[str, Any], files: Mapping[str, str], *, max_words: int, unlike: Sequence[str],
                rounds: int = 2) -> tuple[str, dict]:
    """The instruction and the table with `stated_as` filled in. `files` hold the environment and the tests; the
    model is shown the environment only. `unlike`: existing instructions this one must not resemble."""
    told = [r for r in tab["requirements"] if requirements.INSTRUCTION in r["where"]]
    found_out = [r for r in tab["requirements"] if requirements.INSTRUCTION not in r["where"]]
    environment = {p: c for p, c in files.items() if p.startswith("environment/app/")}
    problems: list[str] = []
    for _ in range(rounds):
        reply = llm.ask_json(ROLE, prompt="instruction_writer", required=("instruction",), goal=tab["goal"],
                             deliverables=json.dumps(tab["deliverables"], indent=1, ensure_ascii=False),
                             told="\n".join(f"- {r['id']}: {r['rule']}" for r in told) or "(none)",
                             found_out="\n".join(f"- {r['id']}: {r['rule']} (in {', '.join(r['where'])})" for r in found_out)
                             or "(none)", files=coverage.dumps(environment, MAX_FILES), max_words=max_words,
                             unlike="\n\n---\n".join(unlike) or "(none)", problems="\n".join(f"- {p}" for p in problems) or "(none)")
        text = str(reply["instruction"]).strip() + "\n"
        stated = {str(k): str(v) for k, v in (reply.get("states") or {}).items()} if isinstance(reply.get("states"), dict) else {}
        filled = {**tab, "requirements": [{**r, "stated_as": stated.get(r["id"], "") if r in told else ""}
                                          for r in tab["requirements"]]}
        problems = requirements.check_known({**files, "instruction.md": text}, filled)
        problems += [f"{d['path']} has to be delivered and is not mentioned" for d in tab["deliverables"] if not _mentions(text, d["path"])]
        words = len(text.split())
        if words > max_words:
            problems.append(f"{words} words; at most {max_words} are allowed")
        mine = shingles(text)
        problems += [f"it gives away {r['id']}, which the solver has to find in {', '.join(r['where'])}" for r in found_out
                     if len(shingles(r["rule"])) >= 3 and len(shingles(r["rule"]) & mine) / len(shingles(r["rule"])) >= GIVEN_AWAY]
        if not problems:
            return text, filled
    raise ModelOutputError(f"the instruction cannot be used: {problems}")


_NUMBER = re.compile(r"\d[\d.,]*")


def without_new_numbers(note: str, known: str) -> str:
    """A note for the test author, with every number taken out that the author cannot already see. What the
    reference solution computed must not reach the tests that way."""
    seen = {n.rstrip(".,") for n in _NUMBER.findall(known)}
    return _NUMBER.sub(lambda m: m.group() if m.group().rstrip(".,") in seen else "[a value]", note)
