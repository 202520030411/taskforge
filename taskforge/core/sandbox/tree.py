"""Read a folder of text files out of a sandbox, e.g. the task an agent has just written there."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .base import Sandbox

SKIPPED = re.compile(r"(^|/)(__pycache__|\.pytest_cache|\.git)(/|$)")
_LINE = re.compile(r"(\d+) (\d+) (.+)")


@dataclass(frozen=True)
class Tree:
    files: dict[str, str] = field(default_factory=dict)       # path inside the folder -> text
    executable: tuple[str, ...] = ()
    problems: tuple[str, ...] = ()                            # files that are left out, and why


def read_tree(sandbox: Sandbox, sid: str, root: str, *, max_files: int = 120, max_file_bytes: int = 400_000,
              max_bytes: int = 2_000_000) -> Tree:
    root = root.rstrip("/")
    listing = sandbox.exec(sid, f"find {root} -type f -printf '%m %s %p\\n'")
    if listing.exit_code != 0:
        return Tree(problems=(f"{root} cannot be read: {listing.output.strip()[-200:]}",))
    entries = sorted((m.group(3), int(m.group(1), 8), int(m.group(2)))
                     for m in map(_LINE.fullmatch, listing.output.splitlines()) if m and not SKIPPED.search(m.group(3)))
    if listing.truncated or len(entries) > max_files:
        n = "too many" if listing.truncated else len(entries)
        return Tree(problems=(f"{root} holds {n} files, at most {max_files} can be used",))
    files, executable, problems, total = {}, [], [], 0
    for path, mode, size in entries:
        rel = path[len(root) + 1:]
        total += size
        if size > max_file_bytes or total > max_bytes:
            problems.append(f"{rel}: too large ({size} bytes)")
            continue
        text = sandbox.read_file(sid, path)
        if "\ufffd" in text or "\\0" in text and size != len(text.encode()):
            problems.append(f"{rel}: not a text file")
            continue
        files[rel] = text
        if mode & 0o111:
            executable.append(rel)
    return Tree(files, tuple(executable), tuple(problems))
