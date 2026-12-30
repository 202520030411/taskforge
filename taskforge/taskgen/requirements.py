"""The requirements table of a task (DESIGN.md section 12.6).

It is written before the environment, the reference solution, the tests and the instruction, and each of those is
made from it by a different call. One row says what a correct result must respect, where the solver can find that
out, and the usual wrong way:

    {"goal": "...", "path": ["A3", "A4"], "deliverables": [{"path": "/app/report.json", "what": "..."}],
     "requirements": [{"id": "r1", "step": "A3", "rule": "a run without a reward file is not a failed run",
                       "where": ["/app/docs/scoring.md"], "wrong_way": "count it as 0", "stated_as": ""}]}

It travels inside the task package as requirements.json and is never shown to a solver. A hidden test belongs to
a row by its name: test_r1_... checks r1. So a program can answer three questions about any version of a task:
is every requirement tested, does every test belong to a requirement, and can the solver know what is tested?
"""
from __future__ import annotations

import ast
import json
import re
from typing import Any, Mapping, Sequence

from ..core.sandbox import section, workspace_files

FILE = "requirements.json"
INSTRUCTION = "instruction"                      # a `where` that means: the instruction says so
_ID = re.compile(r"r[1-9]\d*")
_TEST = re.compile(r"test_(r[1-9]\d*)(?:_|$)")
_APP_PATH = re.compile(r"/app/[A-Za-z0-9_.\-/]+")


def dumps(table: Mapping[str, Any]) -> str:
    return json.dumps(table, indent=1, ensure_ascii=False) + "\n"


def table_of(files: Mapping[str, str]) -> dict | None:
    """The task's table, or None for a task of the failures flow, which has none."""
    return json.loads(files[FILE]) if FILE in files else None


FORMAT_WORDS = 170                               # for all deliverables; the instruction that repeats them may have 250


def _text(value: Any) -> str:
    return " ".join(str(value or "").split())


def parse(reply: Mapping[str, Any], path: Sequence[str], materials: Sequence[str]) -> tuple[dict, list[str]]:
    """The model's table in a fixed form, and what is wrong with it. `materials`: the files as /app/... paths."""
    problems: list[str] = []
    deliverables, rows, seen = [], [], set()
    for d in reply.get("deliverables") or []:
        p = _text(d.get("path")) if isinstance(d, dict) else ""
        if not p.startswith("/app/") or not _text(d.get("what")):
            problems.append(f"deliverable {p or d!r}: needs a 'path' under /app/ and 'what' it must contain")
        else:
            deliverables.append({"path": p, "what": str(d["what"]).strip()})
    if not deliverables:
        problems.append("no usable deliverable")
    words = sum(len(d["what"].split()) for d in deliverables)
    if words > FORMAT_WORDS:
        problems.append(f"the formats of the deliverables take {words} words, at most {FORMAT_WORDS} fit into the instruction: "
                        "ask for fewer fields")
    for row in reply.get("requirements") or []:
        if not isinstance(row, dict):
            problems.append("a requirement is not an object")
            continue
        rid = _text(row.get("id"))
        where = [_text(w) for w in row.get("where") or [] if _text(w)] if isinstance(row.get("where"), list) else []
        bad = []
        if not _ID.fullmatch(rid) or rid in seen:
            bad.append("'id' must be r1, r2, ... and used once")
        if row.get("step") not in path:
            bad.append(f"'step' must be one of {list(path)}")
        bad += [f"'{f}' is empty" for f in ("rule", "wrong_way") if not _text(row.get(f))]
        if not where:
            bad.append(f"'where' must name the files the solver learns it from, or \"{INSTRUCTION}\"")
        unknown = [w for w in where if w != INSTRUCTION and w not in materials]
        if unknown:
            bad.append(f"'where' names files that do not exist: {unknown}")
        if bad:
            problems.append(f"requirement {rid or '(no id)'}: " + "; ".join(bad))
            continue
        seen.add(rid)
        rows.append({"id": rid, "step": row["step"], "rule": _text(row["rule"]), "where": where,
                     "wrong_way": _text(row["wrong_way"]), "stated_as": ""})
    problems += [f"step {s} has no requirement, so nothing would check it" for s in path
                 if s not in {r["step"] for r in rows}]
    return {"goal": _text(reply.get("goal")), "path": list(path), "deliverables": deliverables, "requirements": rows}, problems


# ------------------------------------------------------------- the program's checks
def test_names(files: Mapping[str, str]) -> tuple[list[str], list[str]]:
    """Names of all test functions under tests/, and files that are not valid Python."""
    names, broken = [], []
    for rel, text in section(files, "tests").items():
        if not rel.endswith(".py"):
            continue
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError) as e:
            broken.append(f"tests/{rel} is not valid Python: {e}")
            continue
        names += [n.name for n in ast.walk(tree)
                  if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test")]
    return names, broken


def check_tests(files: Mapping[str, str], table: Mapping[str, Any]) -> list[str]:
    """Every requirement has a test, and every test belongs to a requirement."""
    names, problems = test_names(files)
    ids = [r["id"] for r in table["requirements"]]
    owner = {n: m.group(1) for n in names if (m := _TEST.match(n))}
    problems += [f"requirement {i} has no test (a function called test_{i}_...)" for i in ids if i not in owner.values()]
    problems += [f"{n} belongs to no requirement: call it test_<id>_... with an id of the table" for n in names
                 if owner.get(n) not in ids]
    return problems


def check_known(files: Mapping[str, str], table: Mapping[str, Any]) -> list[str]:
    """Whatever is tested, the solver can find out: the files named in `where` are in the workspace, the sentence
    of the instruction is still there, and the tests open no file that nobody was told about."""
    instruction = files.get("instruction.md", "")
    workspace = workspace_files(files)
    problems = []
    for r in table["requirements"]:
        for w in r["where"]:
            if w == INSTRUCTION:
                if not r["stated_as"] or _plain(r["stated_as"]) not in _plain(instruction):
                    problems.append(f"requirement {r['id']} should be stated in the instruction, and is not")
            elif w not in workspace:
                problems.append(f"requirement {r['id']} is learned from {w}, which is not in the workspace")
    told = instruction + "\n" + "\n".join(workspace.values())
    for p in sorted({m.rstrip("./") for t in section(files, "tests").values() for m in _APP_PATH.findall(t)}):
        if p != "/app" and p not in told and p not in workspace and not any(w.startswith(p + "/") for w in workspace):
            problems.append(f"the tests use {p}, which is neither in the workspace nor mentioned anywhere")
    return problems


def _plain(text: str) -> str:
    return " ".join(re.sub(r"[*`]", "", text).split())


SAME_SENTENCE = 0.5                              # share of the old sentence's words that the new one keeps


def restate(files: Mapping[str, str]) -> dict[str, str]:
    """After a person rewrote the instruction: where a requirement's sentence is no longer in it, point to the
    sentence that kept most of its words. If none kept half of them, the row stays as it is and the requirements
    gate asks the person."""
    table = table_of(files)
    if table is None:
        return dict(files)
    text = files.get("instruction.md", "")
    said = [s for line in text.splitlines() for s in re.split(r"(?<=[.!?;])\s+", _plain(line)) if s]
    rows = []
    for r in table["requirements"]:
        old = set(_plain(r["stated_as"]).lower().split())
        if old and _plain(r["stated_as"]) not in _plain(text) and said:
            kept, best = max((len(old & set(s.lower().split())) / len(old), s) for s in said)
            if kept >= SAME_SENTENCE:
                r = {**r, "stated_as": best}
        rows.append(r)
    return {**files, FILE: dumps({**table, "requirements": rows})}


def check(files: Mapping[str, str]) -> list[str]:
    """All of it, for a finished package (the requirements gate)."""
    table = table_of(files)
    if table is None:
        return [f"{FILE} is missing"]
    problems = [f"step {s} has no requirement" for s in table["path"] if s not in {r["step"] for r in table["requirements"]}]
    return problems + check_tests(files, table) + check_known(files, table)


# ------------------------------------------------------------- taking rows out
def without_rows(table: Mapping[str, Any], ids: Sequence[str]) -> tuple[dict, list[str]]:
    """The table without these rows, and the steps of the path that would be left without any."""
    rows = [r for r in table["requirements"] if r["id"] not in ids]
    return {**table, "requirements": rows}, [s for s in table["path"] if s not in {r["step"] for r in rows}]


def _without_tests(text: str, ids: Sequence[str]) -> str:
    """The source of a test file without the test functions of these rows."""
    lines, gone = text.splitlines(keepends=True), set()
    for node in ast.walk(ast.parse(text)):
        body = node.body if isinstance(getattr(node, "body", None), list) else []
        cut = [n for n in body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and (m := _TEST.match(n.name)) and m.group(1) in ids]
        if cut and len(cut) == len(body) and not isinstance(node, ast.Module):
            raise ValueError(f"nothing would be left of {getattr(node, 'name', 'a block')}")
        for n in cut:
            gone |= set(range(min([n.lineno, *(d.lineno for d in n.decorator_list)]), n.end_lineno + 1))
    return "".join(line for i, line in enumerate(lines, 1) if i not in gone)


def drop_rows(files: Mapping[str, str], ids: Sequence[str]) -> dict[str, str]:
    """A finished task without these rows and without their tests. Nothing the solver sees changes."""
    table, idle = without_rows(table_of(files), ids)
    if idle:
        raise ValueError(f"no row would be left for {', '.join(idle)}")
    out = {**files, FILE: dumps(table)}
    for p, text in files.items():
        if p.startswith("tests/") and p.endswith(".py"):
            out[p] = _without_tests(text, ids)
    if left := check_tests(out, table):
        raise ValueError("; ".join(left))
    return out


# ------------------------------------------------------------- the rules a solution is held to
def rule_lines(table: Mapping[str, Any]) -> list[str]:
    return [f"{r['id']}: {r['rule']}" for r in table["requirements"]]


def rules_text(files: Mapping[str, str]) -> str:
    """Everything a solution can be blamed for breaking: the instruction, and for a task with a table also its
    requirements, most of which the solver has to find in the files."""
    table, instruction = table_of(files), files.get("instruction.md", "")
    if table is None:
        return instruction
    return (instruction.rstrip() + "\n\nWhat a correct result also respects (the solver learns these from the files named "
            "in brackets):\n" + "\n".join(f"- {line} [{', '.join(r['where'])}]"
                                          for line, r in zip(rule_lines(table), table["requirements"])) + "\n")


def step_of(files: Mapping[str, str]) -> dict[str, str]:
    """{requirement id: the step of the path it belongs to}"""
    table = table_of(files)
    return {r["id"]: r["step"] for r in table["requirements"]} if table else {}
