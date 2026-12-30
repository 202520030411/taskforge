"""The delivery of a run, its quality card, and the numbers report.py adds up for the graph flow."""
import json

import pytest

from taskforge.runtime import Platform
from taskforge.taskgen import delivery, quality
from taskforge.taskgen.config import TaskgenConfig
from taskforge.taskgen.demo_graph import GraphWorld
from taskforge.taskgen.package import load_dir, validate_layout
from taskforge.taskgen.workflow import branch_outcomes

QUIET = TaskgenConfig(h4_sample_rate=0.0)


def delivered(w):
    return delivery.of_run(Platform(w.engine, w.svc), w.run_id)


def test_a_delivery_holds_the_task_its_records_and_what_was_shown(graph_world, tmp_path):
    w = graph_world(GraphWorld(untested="S2", strict_tests=True), config=QUIET)
    files = delivered(w)
    [task] = json.loads(files["manifest.json"])["tasks"]
    name = task["name"]
    assert name.startswith("s1-s2-s3-s4-") and task["steps"] == ["S1", "S2", "S3", "S4"]
    delivery.write(files, tmp_path / "out")
    package = load_dir(tmp_path / "out" / task["task"])
    assert validate_layout(package) == [] and "requirements.json" not in package                # nothing for a solver to find
    card = json.loads(files[f"records/{name}/quality.json"])
    assert card["wrong_solutions"]["share"] == 1.0 and card["wrong_solutions"]["by_step"]["S2"] == 2
    assert card["correct_solutions"] == {"attempts": 5, "correct": 5, "different": 5, "passed_by_the_tests": 5, "share": 1.0, "unsure": 0}
    assert card["reference_solution"] == {"runs": 10, "passed": 10} and card["shortcuts"]["got_through"] == []
    assert card["how_it_was_made"]["versions"] == 3 and card["solve_rates"]["weak_solver"]["rate"] == 0.4
    assert card["steps"][0]["sources"][0]["license"] == "MIT" and card["starting_files"][0]["source"].startswith("https://github.com/")
    assert card["benchmark_overlap"]["steps_compared"] is False                                  # said, not left out
    attempts = [p for p in files if "/attempts/" in p]
    assert len(attempts) == task["attempts"] == 20                    # the strong ones were made before the tests were corrected
    assert len([p for p in attempts if "/strong-" in p]) == 5 and json.loads(files[attempts[0]])["steps"]
    assert "| 9 of 9 | 5 of 5 | 10 of 10 |" in files["QUALITY.md"]
    # the first version of the tests missed both wrong solutions of S2
    assert w.export["measures"]["graph_flow"]["wrong_solutions_failed_at_first"] == round(7 / 9, 4)


def test_changed_missing_and_added_files_are_noticed(graph_world, tmp_path):
    out = tmp_path / "out"
    delivery.write(delivered(graph_world(config=QUIET)), out)
    assert delivery.check(out) == []
    (out / "scores.json").write_text("{}")
    (out / "QUALITY.md").unlink()
    (out / "tasks" / "extra.txt").write_text("x")
    assert delivery.check(out) == ["missing: QUALITY.md", "not in the manifest: tasks/extra.txt", "changed: scores.json"]
    with pytest.raises(FileExistsError):
        delivery.write({"a": "b"}, out)


def test_the_run_report_counts_disagreements_moves_and_versions(graph_world):
    w = graph_world(GraphWorld(wrong_side="tests", weak_right=((4, tuple(range(10))), (5, (0, 2)))), config=QUIET)
    g = w.export["measures"]["graph_flow"]
    assert g["tests_and_solution_disagreed"] == {"times": 2, "builds": 2, "wrong_side": {"tests": 2}}       # once per path length
    assert g["moves_on_the_graph"] == {"longer": 1} and g["mean_solve_rate_of_accepted"]["weak_solver"] == 0.4
    [task_id] = w.export["accepted"]
    outcome = w.engine.get(w.run_id, "export", "batch").input["outcomes"][0]
    assert outcome["versions"] == quality.versions(w.svc, task_id) and len(outcome["versions"]) == 2


def test_the_first_flow_can_be_delivered_too(world, tmp_path):
    w = world()
    files = delivered(w)
    listed = json.loads(files["manifest.json"])["tasks"]
    assert len(listed) == len(w.export["accepted"]) and "graph_flow" not in w.export["measures"]
    card = json.loads(files[f"{listed[0]['records']}/quality.json"])
    assert card["wrong_solutions"]["share"] == 1.0 and "correct_solutions" not in card and "steps" not in card


def test_a_branch_that_ends_without_an_outcome_is_reported():
    class Result:
        def __init__(self, status, output=None, error=None):
            self.status, self.output, self.error, self.step, self.key = status, output, error, "s", "k"
    done, lost = branch_outcomes([Result("SUCCEEDED", {"decision": "ACCEPT"}), Result("SUCCEEDED"), Result("FAILED", error="a\nboom")])
    assert done == [{"decision": "ACCEPT"}] and [x["error"] for x in lost] == [["ended without a decision"], ["boom"]]
