"""The coverage gate: do the hidden tests notice when a rule of the instruction is broken?

The oracle gate shows that the reference solution passes and the initial gate that doing nothing fails.
Neither can see a rule that the instruction states and the tests never check: an attempt that breaks such
a rule still gets full reward. On the six tasks the pilot accepted, 72 of 287 solutions that broke one
stated rule passed the hidden tests, and 8 of the weak model's 12 passing runs broke a rule (D-046).

So a model that never sees the tests writes wrong solutions: edits of the reference solution that each
break one rule, quoted word for word from the instruction. Nothing it says is taken on trust:

  the quote     must be in the instruction, and the edit must apply to the reference solution
  the probe     a short script that must print something else for the wrong solution than for the
                reference; if both print the same, the "wrong" solution is not shown to be wrong and
                is not counted
  the verdict   the hidden tests must fail every wrong solution that is left

It also writes variants: edits that change only what the instruction leaves open. A variant that prints the
same as the reference on every probe and still fails the tests shows that the tests ask for too much.

No function here calls a model. The rules nobody wrote a wrong solution for are listed, not passed over.
"""
from __future__ import annotations

import json
import re
from difflib import SequenceMatcher
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Mapping

from ..core.sandbox import ProbeOutput, Sandbox, run_probes, section
from . import requirements
from .verify import GateOutcome, run_solution

MIN_QUOTE_CHARS = 4                  # short, because a rule can be one entry of a table: `ß`->`ss`
MIN_PART_WORDS = 4
SHOWN = 1200


# ------------------------------------------------------------ reading the model's list
_MARKS = re.compile(r"[*`]")


def _plain(text: str) -> str:
    """Text without markdown marks and with single spaces, so a quote is found however it was copied."""
    return " ".join(_MARKS.sub("", text).split())


def apply_edits(files: Mapping[str, str], edits: list[Mapping[str, str]]) -> dict[str, str]:
    """Replace text in the reference solution. Each `old` must occur exactly once in its file."""
    out = dict(files)
    if not isinstance(edits, list) or not edits:
        raise ValueError("'patch' must be a non-empty list of {path, old, new}")
    for e in edits:
        path, old, new = str(e.get("path", "solution/solve.sh")), e.get("old"), e.get("new")
        if not path.startswith("solution/") or path not in out:
            raise ValueError(f"{path!r} is not a file of the reference solution")
        if not isinstance(old, str) or not isinstance(new, str) or not old or old == new:
            raise ValueError("'old' and 'new' must be two different texts")
        n = out[path].count(old)
        if n != 1:
            raise ValueError(f"'old' occurs {n} times in {path}, not once: {old[:80]!r}")
        out[path] = out[path].replace(old, new)
    return out


def _name(entry: Any, number: int) -> str:
    """The entry's id as a file name can hold it. An odd id is cleaned, never a reason to lose the entry."""
    raw = str(entry.get("id") or "") if isinstance(entry, dict) else ""
    return re.sub(r"[^A-Za-z0-9]+", "_", raw).strip("_")[:60] or f"entry_{number}"


def _find_quote(instruction: str, quote: Any) -> str:
    if not isinstance(quote, str) or len(_plain(quote)) < MIN_QUOTE_CHARS:
        raise ValueError(f"'quote' must be at least {MIN_QUOTE_CHARS} characters of the instruction")
    if _plain(quote) not in _plain(instruction):
        raise ValueError(f"the quote is not in the instruction: {quote[:100]!r}")
    return quote


def parse(reply: Mapping[str, Any], files: Mapping[str, str]) -> tuple[dict, list[str]]:
    """The model's reply as a clean list, and one line for every entry that cannot be used. A task with a
    requirements table may be broken in any row of it, and every wrong solution names the row it breaks."""
    instruction, rows = requirements.rules_text(files), requirements.step_of(files)
    helpers = reply.get("helpers") or ""
    out: dict[str, Any] = {"helpers": helpers if isinstance(helpers, str) else "", "wrong": [], "variants": [],
                           "unchecked": [], "dropped": []}
    problems: list[str] = []
    seen: set[str] = set()

    def drop(kind: str, name: str, why: Exception) -> None:
        problems.append(f"{kind} {name}: {why}")
        out["dropped"].append({"id": name, "problem": str(why)})

    for kind, key in (("wrong solution", "wrong_solutions"), ("variant", "variants")):
        for i, e in enumerate(reply.get(key) or []):
            name = _name(e, i + 1)
            try:
                if not isinstance(e, dict):
                    raise ValueError("not an object")
                if name in seen:
                    raise ValueError("this id is used twice")
                apply_edits(files, e.get("patch"))
                item = {"id": name, "patch": [{"path": str(p.get("path", "solution/solve.sh")), "old": p["old"],
                                               "new": p["new"]} for p in e["patch"]]}
                if key == "wrong_solutions":
                    if not isinstance(e.get("probe"), str) or not e["probe"].strip():
                        raise ValueError("needs a 'probe', a bash script")
                    if rows and e.get("requirement") not in rows:
                        raise ValueError(f"'requirement' must be one of {list(rows)}")
                    out["wrong"].append({**item, "quote": _find_quote(instruction, e.get("quote")), "probe": e["probe"],
                                         **({"requirement": e["requirement"]} if rows else {})})
                else:
                    out["variants"].append({**item, "why": str(e.get("why", ""))})
                seen.add(name)
            except (ValueError, KeyError, AttributeError, TypeError) as why:
                drop(kind, name, why)
    for e in reply.get("unchecked") or []:
        try:
            out["unchecked"].append({"quote": _find_quote(instruction, e.get("quote")), "why": str(e.get("why", ""))})
        except (ValueError, AttributeError) as why:
            problems.append(f"unchecked: {why}")
    return out, problems


def sentences(instruction: str) -> list[str]:
    """The instruction cut into sentences and list items; headings and code blocks are left out."""
    found, in_code = [], False
    for line in instruction.splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
            continue
        if in_code or line.startswith("    ") or line.lstrip().startswith("#"):
            continue
        text = _plain(re.sub(r"^\s*([-*+]|\d+[.)])\s+", "", line))
        found += [s for s in re.split(r"(?<=[.!?;:])\s+", text) if len(s.split()) >= 3]
    return found


def unmentioned(instruction: str, items: Mapping[str, Any]) -> list[str]:
    """Sentences, and parts of sentences of MIN_PART_WORDS or more, that no wrong solution breaks and that are not
    listed as `unchecked` either. Parts matter: "write the answer to A and a note to B" states two rules."""
    text = _plain(instruction)
    marked = bytearray(len(text))
    for e in [*items["wrong"], *items["unchecked"]]:
        quote, at = _plain(e["quote"]), -1
        while (at := text.find(quote, at + 1)) >= 0:
            marked[at:at + len(quote)] = b"\x01" * len(quote)
    left, at = [], 0
    for sentence in sentences(instruction):
        pos = text.find(sentence, at)
        if pos < 0:
            continue
        at = pos + len(sentence)
        parts: list[list[str]] = [[]]
        for word in sentence.split(" "):
            if any(marked[pos:pos + len(word)]):
                parts.append([])
            else:
                parts[-1].append(word)
            pos += len(word) + 1
        left += [" ".join(p) for p in parts if len(p) >= MIN_PART_WORDS or " ".join(p) == sentence]
    return left


def uncovered(files: Mapping[str, str], items: Mapping[str, Any]) -> list[str]:
    """`unmentioned`, and for a task with a table also every row that no wrong solution breaks."""
    left, table = unmentioned(files.get("instruction.md", ""), items), requirements.table_of(files)
    if table:
        broken = {w["requirement"] for w in items["wrong"]}
        listed = " ".join(_plain(e["quote"]) for e in items["unchecked"])
        left += [line for line, r in zip(requirements.rule_lines(table), table["requirements"])
                 if r["id"] not in broken and _plain(r["rule"]) not in listed]
    return left


# ------------------------------------------------------------------ running it
def probes_of(items: Mapping[str, Any]) -> dict[str, str]:
    return {w["id"]: f"{items['helpers']}\n{w['probe']}\n" if items["helpers"] else w["probe"] for w in items["wrong"]}


def run_reference(sandbox: Sandbox, files: Mapping[str, str], items: Mapping[str, Any]) -> dict[str, dict]:
    """What the reference solution prints for each probe: {id: {hash, text}}. It is built and probed twice;
    probes that print something else the second time, or never end, are left out."""
    image, probes = sandbox.build(files), probes_of(items)
    first = run_probes(sandbox, image, run_solution(sandbox, image, files)[2], probes)
    probes = {i: p for i, p in probes.items() if not first[i].timed_out}
    second = run_probes(sandbox, image, run_solution(sandbox, image, files)[2], probes)
    return {i: {"hash": o.hash, "text": o.text} for i, o in second.items() if o.hash == first[i].hash}


def differing(reference: Mapping[str, Mapping[str, str]], got: Mapping[str, ProbeOutput]) -> list[str]:
    return sorted(i for i, o in got.items() if i in reference and o.hash != reference[i]["hash"])


def _shown(o: ProbeOutput) -> str:
    return "(ran until the time limit)" if o.timed_out else o.text


def compare_pass(reference: Mapping[str, Mapping[str, str]], wrong_prints: Mapping[str, str],
                 got: Mapping[str, ProbeOutput]) -> tuple[list[dict], int]:
    """A passing attempt against the reference: the rules it seems to break, and the number of other differences.

    A probe may print a detail that the instruction leaves open (line endings, an extra file), and then a correct
    attempt differs as well. So an attempt breaks a rule only where its output is closer to what the wrong
    solution printed than to what the reference printed."""
    def close(a: str, b: str) -> float:
        return SequenceMatcher(None, a, b, autojunk=False).ratio()

    breaks, other = [], 0
    for i in differing(reference, got):
        text = _shown(got[i])
        if i in wrong_prints and close(text, wrong_prints[i]) > close(text, reference[i]["text"]):
            breaks.append({"id": i, "printed": text})
        else:
            other += 1
    return breaks, other


def try_item(sandbox: Sandbox, files: Mapping[str, str], items: Mapping[str, Any], item_id: str,
             reference: Mapping[str, Mapping[str, str]]) -> dict:
    """Build one wrong solution or variant, probe it, and grade it with the hidden tests.

    wrong solution:  "caught" (tests fail it), "missed" (tests pass it), "not_wrong" (prints what the reference prints)
    variant:         "accepted", "rejected" (tests fail it), "not_equal" (behaves differently from the reference)
    """
    wrong = {w["id"]: w for w in items["wrong"]}
    item = wrong.get(item_id) or next(v for v in items["variants"] if v["id"] == item_id)
    patched = apply_edits(files, item["patch"])
    image = sandbox.build(files)
    snapshot = run_solution(sandbox, image, patched)[2]
    if item_id in wrong:
        got = run_probes(sandbox, image, snapshot, {item_id: probes_of(items)[item_id]})
        if not differing(reference, got):
            return {"id": item_id, "result": "not_wrong"}
        out = {"id": item_id, "printed": _shown(got[item_id])}
    else:
        got = run_probes(sandbox, image, snapshot, {i: p for i, p in probes_of(items).items() if i in reference})
        if differing(reference, got):
            return {"id": item_id, "result": "not_equal", "differs_on": differing(reference, got)}
        out = {"id": item_id}
    v = sandbox.verify(image, section(files, "tests"), snapshot)
    if item_id in wrong:
        return {**out, "result": "missed" if v.passed else "caught"}
    return {**out, "result": "accepted" if v.passed else "rejected", "test_output": "" if v.passed else v.output[-3000:]}


def to_try(items: Mapping[str, Any], reference: Mapping[str, Any]) -> list[str]:
    return [w["id"] for w in items["wrong"] if w["id"] in reference] + [v["id"] for v in items["variants"]]


def by_step(items: Mapping[str, Any], results: list[Mapping[str, Any]], steps: Mapping[str, str]) -> dict[str, dict]:
    """{step: how many of its wrong solutions were caught, missed, or made no difference}"""
    owner = {w["id"]: steps[w["requirement"]] for w in items["wrong"] if w.get("requirement") in steps}
    out = {s: {"caught": 0, "missed": 0, "not_wrong": 0} for s in dict.fromkeys(steps.values())}
    for r in results:
        if r["id"] in owner and r["result"] in out[owner[r["id"]]]:
            out[owner[r["id"]]][r["result"]] += 1
    return out


def outcome(items: Mapping[str, Any], reference: Mapping[str, Any], results: list[Mapping[str, Any]],
            min_wrong: int, steps: Mapping[str, str] | None = None) -> GateOutcome:
    """Pass only if every counted wrong solution was caught, no equal variant was rejected, and there were
    enough wrong solutions for that to mean something. `steps` ({requirement: step of the path}, graph flow):
    then every step must also have a wrong solution that counts. A step that can be done wrong without changing
    the result is not really part of the task."""
    by: dict[str, list[str]] = {}
    for r in sorted(results, key=lambda r: r["id"]):
        by.setdefault(r["result"], []).append(r["id"])
    caught, missed, rejected = by.get("caught", []), by.get("missed", []), by.get("rejected", [])
    reasons = []
    if len(caught) + len(missed) < min_wrong:
        reasons.append("coverage:too_few_wrong_solutions")
    if missed:
        reasons.append("coverage:rules_not_tested")
    if rejected:
        reasons.append("coverage:tests_too_strict")
    quotes = {w["id"]: w["quote"] for w in items["wrong"]}
    per_step = by_step(items, results, steps) if steps else {}
    idle = [s for s, n in per_step.items() if not n["caught"] and not n["missed"]]
    if any(per_step[s]["not_wrong"] for s in idle):
        reasons.append("coverage:step_makes_no_difference")
    elif idle:
        reasons.append("coverage:step_without_wrong_solution")
    return GateOutcome(not reasons, tuple(reasons), {
        **({"steps": per_step, "idle_steps": idle} if steps else {}),
        "wrong_solutions": len(caught) + len(missed), "caught": len(caught),
        "missed": [{"id": i, "quote": quotes[i]} for i in missed],
        "not_wrong": by.get("not_wrong", []), "unstable_probe": sorted(set(quotes) - set(reference)),
        "variants_accepted": len(by.get("accepted", [])), "variants_rejected": rejected,
        "variants_not_equal": by.get("not_equal", []), "unchecked": items["unchecked"], "dropped": items["dropped"],
        "unmentioned": items.get("unmentioned", [])})


def report(items: Mapping[str, Any], reference: Mapping[str, Any], results: list[Mapping[str, Any]]) -> dict:
    """The evidence for whoever fixes the tests: what broke, how to see it, and what was printed."""
    wrong, variants = {w["id"]: w for w in items["wrong"]}, {v["id"]: v for v in items["variants"]}
    probes = probes_of(items)
    ordered = sorted(results, key=lambda r: r["id"])
    return {
        "missed": [{"id": r["id"], "quote": wrong[r["id"]]["quote"], "patch": wrong[r["id"]]["patch"],
                    "probe": probes[r["id"]], "reference_prints": reference[r["id"]]["text"][:SHOWN],
                    "wrong_solution_prints": r["printed"][:SHOWN]} for r in ordered if r["result"] == "missed"],
        "rejected": [{"id": r["id"], "why_correct": variants[r["id"]]["why"], "patch": variants[r["id"]]["patch"],
                      "test_output": r["test_output"]} for r in ordered if r["result"] == "rejected"]}


def run_gate(sandbox: Sandbox, files: Mapping[str, str], reply: Mapping[str, Any], *, min_wrong: int,
             workers: int = 1) -> tuple[GateOutcome, dict]:
    """The whole gate in one call, for a list that already exists (the `check-task` command and tests).
    The workflow runs the same functions as separate steps."""
    items, problems = parse(reply, files)
    items["unmentioned"] = uncovered(files, items)
    reference = run_reference(sandbox, files, items)
    with ThreadPoolExecutor(workers) as pool:
        results = list(pool.map(lambda i: try_item(sandbox, files, items, i, reference), to_try(items, reference)))
    res = outcome(items, reference, results, min_wrong, requirements.step_of(files))
    return res, {"problems": problems, "results": results, **report(items, reference, results)}


def dumps(value: Any, limit: int) -> str:
    """JSON for a prompt, never cut silently. When files (path -> content) are too long together, every file keeps an
    equal share: the short ones stay whole, the long ones lose their middle. So no file is missing only because its
    name comes late, and the reader sees which ones are incomplete."""
    text = json.dumps(value, indent=1, ensure_ascii=False)
    if len(text) <= limit:
        return text
    if isinstance(value, Mapping) and value and all(c is None or isinstance(c, str) for c in value.values()):
        size = {p: len(json.dumps(c, ensure_ascii=False)) for p, c in value.items()}
        left, share = limit - sum(len(p) + 90 for p in value), 0           # 90: quotes, and the note about the cut
        for n, s in enumerate(sorted(size.values())):
            share = left // (len(size) - n)
            if s > share:
                break
            left -= s
        if share >= MIN_SHARE:
            return json.dumps({p: c if size[p] <= share else _middle_out(c, share) for p, c in value.items()}, indent=1, ensure_ascii=False)
    return text[:limit] + f"\n[cut here: {len(text) - limit} more characters]"


MIN_SHARE = 120


def _middle_out(text: str, share: int) -> str:
    """`share` counts characters of JSON, where a line end or a quote takes two."""
    keep = max(40, int(share * len(text) / len(json.dumps(text, ensure_ascii=False))) // 2)
    return f"{text[:keep]}\n[... {len(text) - 2 * keep} characters of this file are left out ...]\n{text[-keep:]}"
