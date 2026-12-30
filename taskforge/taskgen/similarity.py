"""Do two tasks look as if they came out of one mould? (DESIGN.md section 12.6)

Tasks drawn from one graph and written by one model easily end up as the same text with other names in it. So
names, numbers and paths are first replaced by a mark, and only then are overlapping 5-word pieces compared, as
the contamination check does. Without the replacement, a renamed copy looks new.

    copy_score(a, b)      0..1 for two instructions
    steps_score(a, b)     0..1 for two lists of steps: how much of the shorter list appears, in the same order,
                          in the other one; two steps match when they share enough of their words

LIMIT was set on the 99 instructions of a public benchmark (2026-12-27; used only to test this check). Each one,
copied with its numbers, file names and proper names changed, scored 0.72 or more against the original. Of the
4851 pairs of different tasks, two scored 0.5 or more, and both are twins by design. Without the masking, a renamed copy could score as low as 0.32. The limit was chosen on these
same texts, and none of them was written by this pipeline.
"""
from __future__ import annotations

import re
from typing import Mapping, Sequence

from .contamination import shingles

LIMIT = 0.5
STEPS_LIMIT = 0.75
_CODE = re.compile(r"`[^`]*`|\"[^\"\n]*\"|'[^'\n]{1,60}'")
_PATHLIKE = re.compile(r"\S*[/_\\]\S*|\b\w+\.[A-Za-z]{1,5}\b")
_NUMBER = re.compile(r"\b\d[\d.,:%-]*\b")
_NAME = re.compile(r"(?<![.!?:\n] )(?<!^)\b[A-Z][A-Za-z0-9-]*\b", re.M)
_WORD = re.compile(r"[a-z0-9\u4e00-\u9fff]+")
STOP = frozenset("a an the and or of to in on at by for from with into as is are be it its that this these those "
                 "then than which when not no do does did your you we our their".split())


def masked(text: str) -> str:
    """The sentence patterns that are left when names, numbers, paths and quoted things are taken out."""
    for pattern in (_CODE, _PATHLIKE, _NUMBER, _NAME):
        text = pattern.sub(" x ", text)
    return re.sub(r"(?:\bx\b[\s,;]*)+", "x ", text)


def copy_score(a: str, b: str) -> float:
    pa, pb = shingles(masked(a)), shingles(masked(b))
    if not pa or not pb:
        return 0.0
    shared = len(pa & pb)
    return round(max(shared / len(pa), shared / len(pb)), 4)


def alike(text: str, others: Mapping[str, str], limit: float = LIMIT) -> list[tuple[str, float]]:
    """(name, score) of every text that is too close to this one, closest first."""
    scored = ((name, copy_score(text, t)) for name, t in others.items())
    return sorted(((n, s) for n, s in scored if s >= limit), key=lambda x: (-x[1], x[0]))


def copies(texts: Mapping[str, str], limit: float = LIMIT) -> list[dict]:
    """Every pair that is too alike, most alike first."""
    names = list(texts)
    pairs = [{"a": a, "b": b, "score": copy_score(texts[a], texts[b])} for i, a in enumerate(names) for b in names[i + 1:]]
    return sorted((p for p in pairs if p["score"] >= limit), key=lambda p: -p["score"])


def _step_words(step: str) -> set[str]:
    return {w for w in _WORD.findall(step.lower()) if w not in STOP}


def steps_score(a: Sequence[str], b: Sequence[str], enough: float = 0.4) -> float:
    """Longest common run of steps in order (steps in between may differ), as a share of the shorter list."""
    wa, wb = [_step_words(s) for s in a], [_step_words(s) for s in b]
    if not wa or not wb:
        return 0.0

    def match(x: set[str], y: set[str]) -> bool:
        return bool(x and y) and len(x & y) / min(len(x), len(y)) >= enough

    best = [[0] * (len(wb) + 1) for _ in range(len(wa) + 1)]
    for i, x in enumerate(wa):
        for j, y in enumerate(wb):
            best[i + 1][j + 1] = best[i][j] + 1 if match(x, y) else max(best[i][j + 1], best[i + 1][j])
    return round(best[-1][-1] / min(len(wa), len(wb)), 4)
