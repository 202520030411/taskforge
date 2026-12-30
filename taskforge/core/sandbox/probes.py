"""Run many small commands on one stored copy of /app and compare what they print.

A probe is a short bash script that uses a finished solution and prints what it did. Two solutions that
print the same thing for a probe behave the same as far as that probe can see.

Probes run the way hidden tests do: in a fresh container that receives only /app, as `grader`. Each one
starts from its own untouched copy of /app and an empty /tmp, so the files one probe leaves behind cannot
change what the next one prints. Only standard output counts; error text differs between correct programs.
"""
from __future__ import annotations

import base64
import hashlib
import re
import time
from dataclasses import dataclass
from typing import Mapping

from .base import Sandbox, SandboxError

PROBE_TIMEOUT_S = 10
PROBES_PER_CONTAINER = 8             # one line each must fit in the sandbox's output limit
SHOWN_BYTES = 1200                   # how much of a probe's output is kept to show people and models
TIMED_OUT = "timeout"
ID = re.compile(r"[A-Za-z0-9_]{1,60}")

RUNNER = f"""#!/bin/bash
keep=$(mktemp -d /var/tmp/app.XXXXXX)
cp -a /app/. "$keep"/
for p in /tests/probe/*.sh; do
  find /app /tmp -mindepth 1 -delete 2>/dev/null
  cp -a "$keep"/. /app/
  cd /app
  timeout --kill-after=2 {PROBE_TIMEOUT_S} bash "$p" > "$keep.out" 2>/dev/null < /dev/null
  code=$?
  hash=$(sha256sum < "$keep.out" | cut -d' ' -f1)
  if [ $code -eq 124 ] || [ $code -eq 137 ]; then hash={TIMED_OUT}; fi
  echo "PROBE $(basename "$p" .sh) $hash $(head -c {SHOWN_BYTES} "$keep.out" | base64 -w0)"
done
"""


@dataclass(frozen=True)
class ProbeOutput:
    hash: str                        # of everything printed, or TIMED_OUT
    text: str                        # the start of it

    @property
    def timed_out(self) -> bool:
        return self.hash == TIMED_OUT


def probe_line(name: str, output: str) -> str:
    """The line RUNNER prints for one probe (used by FakeSandbox)."""
    data = output.encode()
    return f"PROBE {name} {hashlib.sha256(data).hexdigest()} {base64.b64encode(data[:SHOWN_BYTES]).decode()}"


def _parse(output: str) -> dict[str, ProbeOutput]:
    found = {}
    for line in output.splitlines():
        parts = line.split(" ")
        if len(parts) == 4 and parts[0] == "PROBE":
            found[parts[1]] = ProbeOutput(parts[2], base64.b64decode(parts[3]).decode(errors="replace"))
    return found


def run_probes(sandbox: Sandbox, image: str, snapshot: str, probes: Mapping[str, str], *,
               stop_after_s: float | None = None) -> dict[str, ProbeOutput]:
    """Run every probe on the stored /app. With `stop_after_s`, no new container is started after that many
    seconds and the probes that did not run are missing from the result."""
    bad = [name for name in probes if not ID.fullmatch(name)]
    if bad:
        raise ValueError(f"probe names must match {ID.pattern}: {bad}")
    names, results, started = sorted(probes), {}, time.monotonic()
    for i in range(0, len(names), PROBES_PER_CONTAINER):
        if stop_after_s is not None and i and time.monotonic() - started > stop_after_s:
            break
        batch = names[i:i + PROBES_PER_CONTAINER]
        files = {"test.sh": RUNNER, **{f"probe/{n}.sh": probes[n] for n in batch}}
        done = sandbox.verify(image, files, snapshot, timeout_s=len(batch) * (PROBE_TIMEOUT_S + 3) + 20)
        found = _parse(done.output)
        missing = [n for n in batch if n not in found]
        if missing:
            raise SandboxError(f"probes did not report back: {missing}; output: {done.output[-300:]!r}")
        results.update({n: found[n] for n in batch})
    return results
