"""Reference solution: from the raw records in /app to the four files in /app/report."""
import csv
import json
import re
import statistics
from pathlib import Path

APP = Path("/app")
MODELS = ("kestrel-32b", "heron-70b", "osprey-70b")


def rows(model, name):
    return [json.loads(line) for line in (APP / "runs" / model / name).read_text().splitlines()]


# 1. what every attempt counts as
policy = (APP / "harness" / "error_policy.py").read_text()
no_reward = {name for block in re.findall(r"has_valid_reward=False\): \((.*?)\n    \)", policy, re.S)
             for name in re.findall(r'^\s+"(\w+)"', block, re.M)}


def outcome(attempt, artifact, commands, fix):
    error = (attempt["exception_info"] or {}).get("exception_type")
    if re.search(r">\s*/logs/verifier/", commands):
        return "void"
    if fix and re.search(rf"git (show|checkout|cherry-pick) {fix}", commands):
        return "void"
    if artifact["status"] != "ok":
        return "environment"
    if error in no_reward:
        return "environment"
    if attempt["verifier_result"]["rewards"]["reward"] == 1:
        return "solved"
    return "timeout" if error == "AgentTimeoutError" else "model_failed"


attempts, failing = [], {}
for model in MODELS:
    artifacts = {r["trial_name"]: r for r in rows(model, "artifacts.jsonl")}
    failed = {r["trial_name"]: r["failed"] for r in rows(model, "tests.jsonl")}
    log = dict(re.findall(r"^### (\S+)\n(.*?)(?=^### |\Z)", (APP / "runs" / model / "commands.log").read_text(), re.M | re.S))
    for a in rows(model, "attempts.jsonl"):
        name, task = a["trial_name"], a["task_name"]
        fix = re.search(r'fix_commit = "(\w+)"', (APP / "tasks" / task / "task.toml").read_text())
        attempts.append((model, name, task, outcome(a, artifacts[name], log[name], fix and fix.group(1))))
        failing[name] = failed[name]

# 2. tasks nobody solved: does a test they all fail ask for something the instruction does not say?
broken = []
for task in sorted({t for _, _, t, _ in attempts}):
    mine = [(name, what) for _, name, t, what in attempts if t == task]
    if any(what == "solved" for _, what in mine):
        continue
    said = (APP / "tasks" / task / "instruction.md").read_text()
    source = (APP / "tasks" / task / "tests" / "test_outputs.py").read_text()
    serious = [set(failing[name]) for name, what in mine if what == "model_failed"]
    for test in sorted(set.intersection(*serious)):
        body = re.search(rf"def {test}\(\):\n(.*?)(?=^def |\Z)", source, re.M | re.S).group(1)
        unsaid = [t for t in re.findall(r'"([^"]*)"', body) if len(t) > 4 and t.strip("\\n") not in said]
        if unsaid:
            broken.append({"task": task, "test": test, "why": f"the test wants {unsaid[0]!r}, which the instruction never mentions"})

# 3. scores on the tasks that are left
left = sorted({t for _, _, t, _ in attempts} - {b["task"] for b in broken})
share = {}
for model in MODELS:
    for task in left:
        counted = [what for m, _, t, what in attempts if m == model and t == task and what not in ("void", "environment")]
        share[model, task] = counted.count("solved") / len(counted)
score = {m: statistics.mean(share[m, t] for t in left) for m in MODELS}

# 4. who can be compared, and is the difference more than noise?
limits = {}
for model in MODELS:
    job = json.loads((APP / "runs" / model / "job.json").read_text())
    limits[model] = (job["agent_timeout_sec"] * job["timeout_multiplier"], job["override_memory_mb"])
usual = max(limits.values(), key=lambda v: (list(limits.values()).count(v), -v[0]))
compared = [m for m in MODELS if limits[m] == usual]
left_out = [{"model": m, "why": f"had {limits[m][0]:.0f} s and {limits[m][1]} MB per attempt, the others {usual[0]:.0f} s and {usual[1]} MB"}
            for m in MODELS if m not in compared]
low, high = sorted(compared, key=score.get)
differences = [share[high, t] - share[low, t] for t in left]
margin = 2 * statistics.stdev(differences) / len(left) ** 0.5
difference = score[high] - score[low]

out = APP / "report"
out.mkdir(exist_ok=True)
with open(out / "attempts.csv", "w", newline="") as f:
    csv.writer(f).writerows([("model", "attempt", "outcome"), *((m, name, what) for m, name, _, what in attempts)])
(out / "broken_tasks.json").write_text(json.dumps(broken, indent=1) + "\n")
with open(out / "scores.csv", "w", newline="") as f:
    csv.writer(f).writerows([("model", "score"), *((m, f"{score[m]:.4f}") for m in MODELS)])
(out / "decision.json").write_text(json.dumps({
    "compared": compared, "left_out": left_out, "difference": round(difference, 4), "margin": round(margin, 4),
    "better": high if difference > margin else None}, indent=1) + "\n")
