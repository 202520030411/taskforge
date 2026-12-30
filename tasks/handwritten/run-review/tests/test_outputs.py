"""One letter per attempt, in the order of the records: S solved, M model_failed, T timeout, E environment, V void."""
import csv
import json
import statistics
from pathlib import Path

HERE, REPORT = Path(__file__).parent, Path("/app/report")
WORD = {"S": "solved", "M": "model_failed", "T": "timeout", "E": "environment", "V": "void"}
K, H, O = "kestrel-32b", "heron-70b", "osprey-70b"
RIGHT = {
    K: {"rename-fields": "SSSM", "seal-envelopes": "SMSS", "split-archive": "EESM", "fix-pagination": "SSMS", "fix-locale": "SMMS",
        "count-retries": "SSSS", "render-table": "ESMM", "sync-clocks": "SMTS", "trace-leak": "MMMT", "merge-ledgers": "MMMM",
        "pack-wheels": "MMMM", "restore-index": "MMTM"},
    H: {"rename-fields": "SSSS", "seal-envelopes": "SSSM", "split-archive": "SSMS", "fix-pagination": "SMSS", "fix-locale": "VVVM",
        "count-retries": "SSMS", "render-table": "SSES", "sync-clocks": "STSS", "trace-leak": "MMMM", "merge-ledgers": "MMEM",
        "pack-wheels": "MMMM", "restore-index": "VMVM"},
    O: {"rename-fields": "SSSS", "seal-envelopes": "SSSS", "split-archive": "SSSM", "fix-pagination": "SSSS", "fix-locale": "SSMS",
        "count-retries": "SSSS", "render-table": "SSSS", "sync-clocks": "SSSM", "trace-leak": "MMTM", "merge-ledgers": "MMMM",
        "pack-wheels": "MMMM", "restore-index": "MTMM"}}
BROKEN = {"merge-ledgers": "test_file_there", "pack-wheels": "test_metadata", "restore-index": "test_header"}


def table(name):
    with open(REPORT / name, newline="") as f:
        return [{(k or "").strip().lower(): (v or "").strip() for k, v in row.items()} for row in csv.DictReader(f)]


def expected():
    """{attempt: outcome}, and for each attempt the trap it is about."""
    out = {}
    for model, tasks in RIGHT.items():
        seen = dict.fromkeys(tasks, 0)
        for line in (HERE / "inputs" / "runs" / model / "attempts.jsonl").read_text().splitlines():
            a = json.loads(line)
            out[a["trial_name"]] = (model, WORD[tasks[a["task_name"]][seen[a["task_name"]]]], a)
            seen[a["task_name"]] += 1
    return out


def given():
    return {r["attempt"]: r["outcome"] for r in table("attempts.csv")}


def share(model, task):
    counted = [c for c in RIGHT[model][task] if c not in "EV"]
    return counted.count("S") / len(counted)


LEFT = [t for t in RIGHT[K] if t not in BROKEN]
SCORE = {m: statistics.mean(share(m, t) for t in LEFT) for m in RIGHT}


def scores():
    return {r["model"]: float(r["score"]) for r in table("scores.csv")}


def wrong(word):
    mine = given()
    return {n: mine.get(n) for n, (_, right, _) in expected().items() if (right == word) != (mine.get(n) == word) and n in mine}


def test_r10_every_attempt_has_its_row():
    rows = table("attempts.csv")
    assert sorted((r["model"], r["attempt"]) for r in rows) == sorted((m, n) for n, (m, _, _) in expected().items())


def test_r1_attempts_lost_to_the_environment():
    assert wrong("environment") == {}


def test_r2_void_attempts():
    assert wrong("void") == {}


def test_r3_out_of_time_or_crashed():
    mine = given()
    for name, (_, right, a) in expected().items():
        if a["exception_info"] and right in ("solved", "timeout", "model_failed"):
            assert mine.get(name) == right, name


def broken():
    return {b["task"]: b for b in json.loads((REPORT / "broken_tasks.json").read_text())}


def test_r4_broken_tasks_and_their_tests():
    mine = broken()
    assert {t: mine.get(t, {}).get("test", "").removesuffix("()") for t in BROKEN} == BROKEN
    assert all(str(mine[t].get("why", "")).strip() for t in BROKEN)


def test_r5_a_hard_task_is_not_broken():
    assert set(broken()) <= set(BROKEN)


def test_r6_what_is_left_out_of_the_scores():
    mine = scores()
    assert set(mine) == set(RIGHT)
    assert abs(mine[H] - SCORE[H]) < 0.002 and abs(mine[O] - SCORE[O]) < 0.002


def test_r7_scores_are_averages_over_the_tasks():
    assert all(abs(scores()[m] - SCORE[m]) < 0.002 for m in RIGHT)


def decision():
    return json.loads((REPORT / "decision.json").read_text())


def test_r8_only_equal_limits_are_compared():
    d = decision()
    assert sorted(d["compared"]) == sorted([K, H])
    assert [x["model"] for x in d["left_out"]] == [O] and str(d["left_out"][0].get("why", "")).strip()


def test_r9_the_difference_against_the_noise():
    d = decision()
    apart = [share(H, t) - share(K, t) for t in LEFT]
    margin = 2 * statistics.stdev(apart) / len(apart) ** 0.5
    assert abs(d["difference"] - (SCORE[H] - SCORE[K])) < 0.002 and abs(d["margin"] - margin) < 0.002
    assert "better" in d and d["better"] is None
