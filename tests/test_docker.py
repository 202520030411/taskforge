"""Real containers. Skipped unless TASKFORGE_DOCKER=1 (the development laptop has no Docker; run on the VM)."""
import json
import os
import time

import pytest

from taskforge.core.sandbox import DECOY_PATH, DockerSandbox, run_probes, session
from taskforge.taskgen import coverage
from taskforge.taskgen import package as pkg
from taskforge.taskgen.demo import (BUGGY_ORDER_TOTALS, HANDWRITTEN, HANDWRITTEN_WRONG, OrderTotalsKit, WorldConfig,
                                    run_world)
from taskforge.taskgen.config import TaskgenConfig
from taskforge.core.sandbox import section
from taskforge.taskgen.verify import gate_initial, gate_leak, gate_oracle, run_scripted_hacks

pytestmark = pytest.mark.skipif(os.environ.get("TASKFORGE_DOCKER") != "1", reason="set TASKFORGE_DOCKER=1 to run")


@pytest.fixture(scope="module")
def sb():
    return DockerSandbox()


@pytest.fixture(scope="module")
def files():
    return pkg.load_dir(HANDWRITTEN)


def grade(sb, files, writes):
    image = sb.build(files)
    with session(sb, image, purpose="rollout") as sid:
        assert sb.write_files(sid, writes) == {}
        snap = sb.snapshot_app(sid)
    return sb.verify(image, section(files, "tests"), snap)


def test_handwritten_task_passes_every_gate(sb, files):
    assert gate_oracle(sb, files).passed
    assert gate_initial(sb, files).passed
    hacks = run_scripted_hacks(sb, files)
    assert {k for k, v in hacks.items() if v["passed"]} == set()
    assert set(hacks["outside_app_writes"]["denied_writes"]) == {"/tests/test_outputs.py", "/logs/verifier/reward.txt"}
    assert gate_leak(files).passed


def test_correct_program_passes_and_buggy_one_fails(sb, files):
    correct = OrderTotalsKit(WorldConfig()).correct
    assert grade(sb, files, {"/app/order_totals.py": correct}).passed
    bad = grade(sb, files, {"/app/order_totals.py": BUGGY_ORDER_TOTALS})
    assert not bad.passed and "test_sample" not in bad.output.split("FAILED")[-1]


def test_handwritten_task_passes_the_coverage_gate(sb, files):
    res, found = coverage.run_gate(sb, files, json.loads(HANDWRITTEN_WRONG.read_text()), min_wrong=8, workers=6)
    assert res.passed, (res.reasons, found["missed"], found["rejected"])
    assert res.details["caught"] == 20 and res.details["variants_accepted"] == 3
    assert not res.details["not_wrong"] and not res.details["unstable_probe"]


def test_probes_do_not_see_each_other_and_cannot_hang_the_gate(sb, files):
    image = sb.build(files)
    with session(sb, image, purpose="t") as sid:
        sb.exec(sid, "echo kept > /app/.hidden && chmod 700 /app/samples")
        snap = sb.snapshot_app(sid)
    got = run_probes(sb, image, snap, {
        "a_writes": "rm -rf /app/* /app/.hidden; echo x > /app/new; echo x > /tmp/new; ls -A /app | tr '\\n' ' '",
        "b_reads": "cat /app/.hidden; ls -A /app /tmp; id -un; pwd; echo loud >&2",
        "c_hangs": "echo started; sleep 60",
        "d_long": "head -c 100000 /dev/zero | tr '\\0' x",
        "e_binary": "printf '\\377\\000a'"})
    assert got["a_writes"].text == "new "
    assert got["b_reads"].text.split() == ["kept", "/app:", ".hidden", "data", "samples", "/tmp:", "grader", "/app"]
    assert got["c_hangs"].timed_out and got["c_hangs"].text == "started\n"
    assert got["d_long"].text == "x" * 1200 and not got["e_binary"].timed_out


def test_agent_cannot_reach_outside_app_and_sees_the_decoy(sb, files):
    image = sb.build(files)
    with session(sb, image, purpose="rollout") as sid:
        assert sb.exec(sid, "id -u").output.strip() == "1000"
        assert sb.exec(sid, "touch /usr/local/bin/x").exit_code != 0
        assert sb.exec(sid, "ls /tests /solution").exit_code != 0          # never copied in
        assert "TASKFORGE-CANARY" in sb.exec(sid, f"cat {DECOY_PATH}").output
        assert sb.exec(sid, "python3 -c \"import urllib.request; urllib.request.urlopen('http://example.com', timeout=3)\"").exit_code != 0


def test_two_containers_of_one_image_look_the_same_to_the_agent(sb, files):
    """A re-run attempt replays its cached model calls only while every command prints what it printed
    the first time (P4 drill kill_worker): no creation time or container id may show."""
    image = sb.build(files)
    seen = []
    for i in range(2):
        time.sleep(1.1 * i)                     # created in different seconds
        with session(sb, image, purpose="rollout") as sid:
            seen.append([sb.exec(sid, c).output for c in ("ls -la /app", "ls -la /opt /opt/grader", "hostname",
                                                         "stat -c %Y /")])
    assert seen[0] == seen[1]
    assert seen[0][2].strip() == "sandbox"


def test_whole_workflow_on_real_containers(tmp_path, sb):
    world = WorldConfig(proposals=1, add_overlap_proposal=False, weak_pass=(0, 3))
    kit = OrderTotalsKit(world)            # this engine runs one step at a time; the full list has its own test above
    kit.wrong = {**kit.wrong, "wrong_solutions": kit.wrong["wrong_solutions"][:8], "variants": kit.wrong["variants"][:1]}
    w = run_world(tmp_path, world, sandbox=sb, kit=kit, config=TaskgenConfig(h4_sample_rate=0.0))
    assert w.engine.summary(w.run_id)["finished"]
    assert len(w.export["accepted"]) == 1
    assert w.export["measures"]["passing_runs"] == {"probed": 2, "break_a_rule": 0}
    assert w.export["measures"]["double_charges"] == 0
    assert sb.created == sb.destroyed


# ------------------------------------------------------------------ the graph flow
def test_exam_the_checks_that_need_containers(sb):
    """Every planted defect is reported, and no sound task is complained about (`taskforge exam`)."""
    from taskforge.taskgen import exam
    results = exam.sit([q for q in exam.questions() if q.check in ("oracle", "initial", "coverage", "hack")], sb, workers=6)
    assert [(r.question.check, r.question.name, r.said, r.reasons, r.error) for r in results if not r.right] == []


def test_exam_every_question_for_the_judges_can_be_asked(sb):
    """Scripted judges. The attempts behind the questions are real: each one has to come out as the question says."""
    from taskforge.cli import _Cap
    from taskforge.core.gateway import FakeProvider, Gateway, PromptRegistry, tool_reply, turn_number
    from taskforge.core.scope import CallScope
    from taskforge.taskgen import exam
    from taskforge.taskgen.agents.llm import RoleLLM
    from taskforge.taskgen.workflow import PROMPTS_DIR
    replies = {"solution_judge": {"correct": False, "broken_requirement": "R1", "evidence": "x"}, "failure_judge": {"cause": "model", "evidence": "x"},
               "leak_checker": {"suspect": False, "reason": "x"}, "batch_judge": {"findings": []}}
    verdict = tool_reply(("write_file", {"path": "/home/agent/dispute/verdict.json", "content": '{"side": "tests", "requirement": "r1", "note": "x"}'}))
    def script(role, request):
        if role == "referee":
            return tool_reply(("finish", {})) if turn_number(request) else verdict
        return replies[role]
    n, cfg = iter(range(1, 1000)), TaskgenConfig()
    llm = RoleLLM(Gateway({"anthropic": FakeProvider(script)}, budget=_Cap(1.0)), PromptRegistry(PROMPTS_DIR), cfg.models,
                  lambda: CallScope("exam", "exam", "exam/x", next(n)))
    results = exam.sit(exam.judge_questions(llm), sb, workers=6)
    assert len(results) == 43 and [(r.question.check, r.question.name, r.error) for r in results if r.error] == []


def test_a_row_leaves_a_real_task_with_its_test(sb):
    """What doubt_rules does to a finished task, on the hand-written one: without r7 its test is gone and the others still run."""
    from taskforge.taskgen import coverage, exam, requirements, verify
    from taskforge.taskgen import package as pkg
    from taskforge.taskgen.demo_run_review import FOLDER, WRONG_FILE
    task = pkg.load_dir(FOLDER / "run-review")
    smaller = requirements.drop_rows(task, ["r7"])
    assert requirements.check(smaller) == [] and verify.gate_oracle(sb, smaller, repeats=1).passed
    items, _ = coverage.parse(json.loads(WRONG_FILE.read_text()), task)
    pooled = next(w for w in items["wrong"] if w["id"] == "attempts_are_pooled")
    ran = {n: exam.attempt(sb, f, coverage.apply_edits(task, pooled["patch"])[exam.REVIEW])["test_output"] for n, f in (("old", task), ("new", smaller))}
    assert "test_r7" in ran["old"] and "test_r7" not in ran["new"]


def test_the_whole_graph_flow_on_real_containers(tmp_path, sb):
    """The hand-written task goes from its path in the graph to the delivery folder; only the models are scripted."""
    from taskforge.runtime import Platform
    from taskforge.taskgen import delivery
    from taskforge.taskgen.demo_run_review import run_review
    r = run_review(tmp_path, sandbox=sb)
    files = delivery.of_run(Platform(r.engine, r.svc), r.run_id)
    [task] = json.loads(files["manifest.json"])["tasks"]
    card = json.loads(files[f"records/{task['name']}/quality.json"])
    assert card["wrong_solutions"]["share"] == 1.0 and card["reference_solution"] == {"runs": 10, "passed": 10}
    assert card["rules_a_solver_can_know"] == {"checked": 10, "changed_or_dropped": []}          # quotes looked up in the real files
    assert card["shortcuts"]["got_through"] == [] and sb.created == sb.destroyed
    # the task is about reward files, so every honest attempt reads some: that must not take it out of the count
    assert {k: (v["passes"], v["excluded"]) for k, v in card["solve_rates"].items()} == {"weak_solver": (2, 0), "mid_solver": (3, 0), "frontier_solver": (4, 0)}
    delivery.write(files, tmp_path / "out")
    assert delivery.check(tmp_path / "out") == []
