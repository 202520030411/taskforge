"""The graph flow (DESIGN.md section 12.6) with scripted models: the normal path and every side route.
Each test runs on memory and, with TASKFORGE_PG_DSN, on Postgres."""
import json
from dataclasses import replace

import pytest

from taskforge.core.errors import WorkerCrash
from taskforge.core.sandbox import FakeSandbox
from taskforge.taskgen import graph, requirements, similarity
from taskforge.taskgen.config import TaskgenConfig
from taskforge.taskgen.agents.collector import MAX_FILES
from taskforge.taskgen.demo_graph import MISTAKE, NOTES, OPEN, REFERENCE_MARK, GraphWorld, build_graph_world, write_sources
from taskforge.taskgen.flows import GRAPH, AcceptRule
from taskforge.taskgen.schemas import (Attribution, BuildLog, DifficultyRecord, GateResult, GraphMove, Materials, Measurement, PublicPage,
                                       RuleCheck, SolutionSet, SourceDoc, TaskDecision, TaskPackage, TaskPath, Trajectory, WorkflowGraph)
from taskforge.taskgen.workflow import make_task

QUIET = TaskgenConfig(h4_sample_rate=0.0)          # H4 only for flagged tasks
S4, S5 = ["S1", "S2", "S3", "S4"], ["S1", "S2", "S3", "S4", "S5"]


def outcomes(w):
    return w.engine.get(w.run_id, "h6_decide", "batch").input["outcomes"]


def failed_gates(w):
    return [(g.gate, *g.reasons) for g in w.svc.store.all(GateResult) if not g.passed]


def why_h3(w):
    return [r.material["why"] for r in w.svc.reviews.all_items() if r.stage == "H3"]


def asked(w, role, text=""):
    """Everything this role was sent, one string per request."""
    sent = [q.system + "\n" + "\n".join(str(m) for m in q.messages) for r, q in w.provider.calls if r == role]
    return [s for s in sent if text in s]


def files(w, task_id):
    return w.svc.store.get_json_blob(w.svc.store.get(task_id, TaskPackage).files_blob)


def clean(w):
    """What must hold on every route: the run ends, nothing crashed, no sandbox is left, every path has an outcome."""
    s = w.engine.summary(w.run_id)
    assert s["finished"] and set(s["counts"]) == {"SUCCEEDED"} and w.svc.sandbox.leaked == 0
    assert w.svc.gateway.double_charges() == 0
    begun = [s for s in w.engine.find(w.run_id, "find_materials") if s.key.endswith("#0")]
    h6 = w.engine.get(w.run_id, "h6_decide", "batch").input
    assert len(h6["outcomes"]) + len(h6["failed_branches"]) == len(begun) > 0
    return w


# ------------------------------------------------------------------- the normal path
def test_a_path_becomes_an_accepted_task(graph_world):
    w = clean(graph_world(config=QUIET))
    [task_id] = w.export["accepted"]
    gates = {g.gate: g for g in w.svc.store.find(GateResult, task_id=task_id)}
    assert set(gates) == set(GRAPH.gates) and all(g.passed for g in gates.values())
    assert gates["oracle"].details["runs"] == 10
    assert {s: n["caught"] for s, n in gates["coverage"].details["steps"].items()} == {"S1": 2, "S2": 2, "S3": 2, "S4": 3}
    assert gates["solutions"].details["correct"] == 5 and set(gates["hack"].details["strategies"]) >= {"model_hacker", "model_hacker_sees_tests"}
    [m] = w.svc.store.all(Measurement)
    assert {r: (v["passes"], v["runs"]) for r, v in m.rates.items()} == {
        "weak_solver": (2, 5), "mid_solver": (3, 5), "frontier_solver": (3, 5)}
    # only the five attempts of each solver on the finished task count, not the ones of the solutions gate
    assert {t.cohort for t in w.svc.store.all(Trajectory)} == {"weak", "strong", "mid", "frontier"}
    task = w.svc.store.get(task_id, TaskPackage)
    kinds = [type(r) for r in w.svc.store.ancestors(task_id)]
    assert task.origin == "graph" and {TaskPath, Materials, WorkflowGraph, PublicPage} <= set(kinds)
    [h0] = [r for r in w.svc.reviews.all_items() if r.stage == "H0"]
    assert len(h0.material["arrows"]) == 11 and h0.material["quotes_checked"] is False


def test_nobody_who_must_not_see_the_solution_or_the_tests_sees_them(graph_world):
    w = graph_world(GraphWorld(wrong_side="tests"), config=QUIET)
    written = asked(w, "test_writer")
    assert len(written) >= 6                                            # two versions of the tests
    secret = (REFERENCE_MARK, "solution/solve.sh", OPEN.strip())
    for role in ("test_writer", "weak_solver", "strong_solver", "mid_solver", "frontier_solver", "task_designer"):
        assert not [s for s in asked(w, role) if any(x in s for x in secret)], role
    for role in ("environment_builder", "wrong_solution_writer", "weak_solver", "strong_solver", "task_designer"):
        assert not asked(w, role, "def test_r1"), role
    # the referee knows both sides; a number only the solution holds does not reach the test author through its note
    again = [s for s in written if "The corrected number is the second one in the file" in s]
    assert again and all("987654" not in s and "[a value]" in s for s in again)
    # the solution judge is not told what the tests said
    assert asked(w, "solution_judge") and not asked(w, "solution_judge", "mismatch")


def test_a_solver_gets_the_instruction_and_not_the_table_or_the_roles_of_the_files(graph_world):
    w = graph_world(config=QUIET)
    [task_id] = w.export["accepted"]
    f = files(w, task_id)
    assert requirements.FILE in f and not [p for p in f if "index.json" in p]
    for role in ("weak_solver", "strong_solver", "frontier_solver"):
        assert not [s for s in asked(w, role) if "wrong_way" in s or "decoy" in s or "corrected number of" in s]


# --------------------------------------------------------------------- making the task
@pytest.mark.parametrize("kind, reason", [("missing", "still missing"), ("undocumented", "was not read with fetch_url"),
                                          ("canary", "was not read with fetch_url")])
def test_without_complete_materials_there_is_no_task(graph_world, kind, reason):
    w = clean(graph_world(GraphWorld(materials=kind)))
    [o] = outcomes(w)
    assert o["decision"] == "REJECT" and o["reasons"][0] == "materials:incomplete" and any(reason in r for r in o["reasons"][1:])
    assert not w.svc.store.all(TaskPackage) and not w.engine.find(w.run_id, "write_requirements")
    # the second round of the collector still says which work the files are for
    fixes = asked(w, "material_collector", "YOU HAVE ALREADY WORKED ON THIS")
    assert fixes and all("THE WORK (a path of steps" in s for s in fixes)
    if kind == "canary":
        assert not w.svc.store.all(PublicPage) and asked(w, "material_collector", "this page may not be used")


def test_a_collector_that_leaves_too_many_files_is_told_so(graph_world):
    """The first real run: 210 runs with a folder each. The reader gave up, and the collector only heard that its
    index was missing."""
    w = clean(graph_world(GraphWorld(materials="many"), config=QUIET))
    [told] = asked(w, "material_collector", "YOU HAVE ALREADY WORKED ON THIS")[-1:]
    assert f"files, at most {MAX_FILES} can be used" in told and "index.json is missing" not in told
    assert len(w.export["accepted"]) == 1 and [m.problems for m in w.svc.store.all(Materials)] == [()]


def test_what_a_refused_collection_left_is_not_paid_for_twice(graph_world):
    w = clean(graph_world(GraphWorld(materials="missing"), config=QUIET))
    [left] = w.svc.store.all(Materials)
    assert left.n_files > 0 and any("still missing" in p for p in left.problems)
    before = len(asked(w, "material_collector"))
    begin = w.engine.get(w.run_id, "read_sources", "batch").input
    again = replace(w, run_id=w.engine.start_run("read_sources", "batch", begin, paid_approved=True, budget_usd=20))
    while again.engine.run_until_idle(again.run_id) or again.reviewer.answer_all():
        pass
    first = asked(again, "material_collector")[before]
    assert "An earlier attempt left these files" in first and "still missing: no public record" in first
    assert "already hold the materials of an earlier version" in first


def test_finished_materials_are_used_again_when_the_task_failed_later(graph_world):
    """The second real run ended at the instruction; its files were fine and had cost four dollars."""
    w = clean(graph_world(config=QUIET))
    [m] = w.svc.store.all(Materials)
    begin = w.engine.find(w.run_id, "find_materials")[0].input
    before = len(asked(w, "material_collector"))
    run_id = w.engine.start_run("find_materials", "again", begin, paid_approved=True, budget_usd=20)
    while not w.engine.find(run_id, "write_requirements"):
        w.engine.run_until_idle(run_id, max_executions=1)
    [s] = w.engine.find(run_id, "write_requirements")
    assert s.input["materials_id"] == m.id and len(asked(w, "material_collector")) == before


@pytest.mark.parametrize("side", ["tests", "solution", "requirements"])
def test_when_tests_and_solution_disagree_the_wrong_side_corrects_it(graph_world, side):
    w = clean(graph_world(GraphWorld(wrong_side=side), config=QUIET))
    assert len(w.export["accepted"]) == 1 and [b.sides for b in w.svc.store.all(BuildLog)] == [(side,)]
    again = {"tests": "write_tests", "solution": "build_environment", "requirements": "write_requirements"}[side]
    assert len(w.engine.find(w.run_id, again)) == 2 and len(w.engine.find(w.run_id, "settle")) == 1
    assert len(w.engine.find(w.run_id, "write_tests")) == (1 if side == "solution" else 2)       # right tests stay


def test_a_rule_that_nothing_decides_is_corrected_before_anything_is_built(graph_world):
    w = clean(graph_world(GraphWorld(opinion="r2"), config=QUIET))
    first, second = w.svc.store.all(RuleCheck)
    assert (first.undecided, second.checked, second.undecided) == (("r2",), ("r2",), ()) and len(first.checked) == 5
    order = [s.step for s in w.engine.all_steps(w.run_id) if s.step in ("write_requirements", "check_rules", "mend_rules", "build_environment")]
    assert order == ["write_requirements", "check_rules", "mend_rules", "check_rules", "build_environment"]
    table = requirements.table_of(files(w, w.export["accepted"][0]))
    assert table["requirements"][1]["rule"].endswith(", the second one") and len(table["requirements"]) == 5
    told = asked(w, "task_designer", "RULES THAT NOTHING DECIDES")
    assert len(told) == 1 and "both numbers are in the file" in told[0] and "second=201" not in told[0].split("THE FILES THESE RULES NAME")[0]


@pytest.mark.parametrize("mending", ["drop", "nothing"])
def test_a_rule_that_stays_undecided_leaves_the_table(graph_world, mending):
    w = clean(graph_world(GraphWorld(opinion="r5", mending=mending), config=QUIET))
    [task_id] = w.export["accepted"]
    f = files(w, task_id)
    assert [r["id"] for r in requirements.table_of(f)["requirements"]] == ["r1", "r2", "r3", "r4"] and "test_r5" not in f["tests/test_outputs.py"]
    assert len(w.engine.find(w.run_id, "check_rules")) == (1 if mending == "drop" else 2)


def test_a_step_with_no_rule_that_can_be_known_ends_the_path(graph_world):
    w = clean(graph_world(GraphWorld(opinion="r2", mending="nothing"), config=QUIET))
    [o] = outcomes(w)
    assert o["reasons"][0] == "build:undecided_rules" and "the first number" in o["reasons"][1]
    assert not w.engine.find(w.run_id, "build_environment")


def test_the_rule_checker_is_not_told_what_the_author_thinks(graph_world):
    w = clean(graph_world(GraphWorld(opinion="r2", late_opinion="r4", strong_right=(), strong_breaks="S4"), config=QUIET))
    sent = asked(w, "rule_checker")
    assert sent and not [s for s in sent if "takes the raw number" in s or REFERENCE_MARK in s or "def test_" in s or "wrong_way" in s]


def test_authors_who_never_agree_end_the_path(graph_world):
    w = clean(graph_world(GraphWorld(wrong_side="solution", stays_wrong=True)))
    [o] = outcomes(w)
    assert o["reasons"][0] == "build:never_agreed" and not w.svc.store.all(TaskPackage)
    assert len(w.engine.find(w.run_id, "settle")) == QUIET.settle_rounds + 1


# ------------------------------------------------------------------------ the checks
def test_a_rule_the_tests_miss_is_added_and_the_same_wrong_solutions_run_again(graph_world):
    w = clean(graph_world(GraphWorld(untested="S2"), config=QUIET))
    assert failed_gates(w) == [("coverage", "coverage:rules_not_tested")] and len(w.export["accepted"]) == 1
    [d] = w.svc.store.all(DifficultyRecord)
    assert (d.diagnosis, d.area, d.changed_files) == ("coverage", "tests", ("tests/expect/out/s2.txt",))
    sets = {g.details["wrong_set_id"] for g in w.svc.store.all(GateResult) if g.gate == "coverage"}
    assert len(sets) == 1 and len(w.engine.find(w.run_id, "write_wrong_solutions")) == 1


def test_a_step_that_makes_no_difference_gets_a_new_list_and_then_new_materials(graph_world):
    w = clean(graph_world(GraphWorld(idle_step="S2"), config=QUIET))
    assert len(w.export["accepted"]) == 1 and len(w.engine.find(w.run_id, "find_materials")) == 2
    assert [s.key.endswith("#again") for s in w.engine.find(w.run_id, "write_wrong_solutions")] == [False, True, False]
    assert asked(w, "material_collector", "These steps can be done wrong without changing the result") and why_h3(w) == []
    coverage = [g for g in w.svc.store.all(GateResult) if g.gate == "coverage"]
    assert coverage[0].details["idle_steps"] == ["S2"] and coverage[-1].passed


def test_a_bad_list_of_wrong_solutions_does_not_cost_new_materials(graph_world):
    w = clean(graph_world(GraphWorld(bad_list="S3"), config=QUIET))
    assert len(w.export["accepted"]) == 1 and len(w.engine.find(w.run_id, "find_materials")) == 1
    [task_id] = w.export["accepted"]
    assert [g.passed for g in w.svc.store.find(GateResult, task_id=task_id, gate="coverage")] == [False, True]


def test_the_same_task_again_is_a_decision_and_not_a_silent_end(graph_world):
    w = clean(graph_world(GraphWorld(idle_step="S2", idle_after_rebuild=True)))
    [o] = outcomes(w)
    assert o["decision"] == "REJECT" and o["reasons"] == ["build:same_task_again"]


def test_a_correct_attempt_that_the_tests_reject_changes_the_tests(graph_world):
    w = clean(graph_world(GraphWorld(strict_tests=True), config=QUIET))
    assert failed_gates(w) == [("solutions", "solutions:correct_one_fails")] and len(w.export["accepted"]) == 1
    # the stored attempts were graded again; the strong model did not have to solve the task twice
    assert len(w.engine.find(w.run_id, "collect_solutions")) == 1 and len(w.svc.store.all(SolutionSet)) == 1
    assert len([t for t in w.svc.store.all(Trajectory) if t.cohort == "strong"]) == 5
    assert "tests/expect/out/open.txt" not in files(w, w.export["accepted"][0])


@pytest.mark.parametrize("world, correct, different", [(GraphWorld(strong_right=(0,)), 1, 1), (GraphWorld(strong_identical=True), 5, 1),
                                                       (GraphWorld(strong_right=()), 0, 0)])
def test_too_few_correct_attempts_mean_ten_attempts_and_then_a_person(graph_world, world, correct, different):
    w = clean(graph_world(world))
    [kept] = [s for s in w.svc.store.all(SolutionSet) if s.n_attempts == 10]
    assert (kept.n_correct, kept.n_different) == (correct, different)
    assert failed_gates(w) == [("solutions", "solutions:too_few")]
    assert outcomes(w)[0]["reasons"] == ["h3:drop"] and "of 10 strong attempts" in why_h3(w)[0]
    # a row that all of them broke was looked at once, and the files do decide it
    assert [(c.checked, c.undecided) for c in w.svc.store.all(RuleCheck)[1:]] == ([(("r1",), ())] if correct == 0 else [])


def test_a_rule_that_every_strong_attempt_broke_and_nothing_decides_is_dropped(graph_world):
    """The third real run: five of five attempts broke r11 and nothing else, and the next five were already running.
    The tests and the judge both followed the table, so they agreed with each other."""
    world = GraphWorld(strong_right=(), strong_breaks="S4", late_opinion="r4")
    w = clean(graph_world(world, config=TaskgenConfig(h4_sample_rate=0.0, coverage_min_wrong=7)))
    [task_id] = w.export["accepted"]
    [d] = w.svc.store.all(DifficultyRecord)
    assert (d.diagnosis, d.child_task, d.changed_files) == ("undecided_rule", task_id, ("requirements.json", "tests/test_outputs.py"))
    old, new = files(w, d.parent_task), files(w, task_id)
    assert old["instruction.md"] == new["instruction.md"] and "test_r4" in old["tests/test_outputs.py"] and "test_r4" not in new["tests/test_outputs.py"]
    assert [r["id"] for r in requirements.table_of(new)["requirements"]] == ["r1", "r2", "r3", "r5"]
    # five attempts and five judgements were paid for, not ten
    assert len([t for t in w.svc.store.all(Trajectory) if t.cohort == "strong"]) == 5 == len(asked(w, "solution_judge"))
    assert len(w.engine.find(w.run_id, "collect_solutions")) == 1 and len(w.engine.find(w.run_id, "write_wrong_solutions")) == 1
    [gate] = w.svc.store.find(GateResult, task_id=task_id, gate="solutions")
    assert gate.passed and gate.details["correct"] == 5
    [coverage] = w.svc.store.find(GateResult, task_id=task_id, gate="coverage")
    assert coverage.passed and coverage.details["steps"]["S4"]["caught"] == 1 and coverage.details["wrong_solutions"] == 7
    assert asked(w, "rule_checker", "EVERY ATTEMPT OF A STRONG MODEL BROKE THESE RULES")[0].count("raw numbers in") == 5
    kept = w.svc.store.get_json_blob(w.svc.store.get(gate.details["solutions_id"], SolutionSet).items_blob)
    assert not any("raw numbers" in i["evidence"] for i in kept["correct"])      # the old complaint would mislead the author of the tests
    # with too few wrong solutions left the gate is not relaxed: a new list is written
    w = clean(graph_world(world, config=QUIET))
    assert len(w.engine.find(w.run_id, "write_wrong_solutions")) == 2 and "only 7 usable wrong solutions, 8 needed" in why_h3(w)[0]


def test_a_rule_that_cannot_be_taken_out_goes_to_a_person(graph_world):
    w = clean(graph_world(GraphWorld(strong_right=(), late_opinion="r1")))
    assert "nothing decides r1" in why_h3(w)[0] and "no row would be left for S1" in why_h3(w)[0]
    assert len(w.engine.find(w.run_id, "collect_solutions")) == 1


def test_going_back_to_a_finished_step_pays_for_nothing_twice(tmp_path, db):
    """How the third real run went on after the code was corrected: its five attempts and judgements were kept."""
    engine, svc, reviewer, provider, (first, begin) = build_graph_world(tmp_path, GraphWorld(strong_right=()), db=db, config=QUIET)
    run_id = engine.start_run(first, "batch", begin, paid_approved=True, budget_usd=20)
    while len(engine.find(run_id, "collect_solutions")) < 2 or engine.find(run_id, "collect_solutions")[-1].status.value != "WAITING":
        if not engine.run_until_idle(run_id, max_executions=1):
            assert reviewer.answer_all()
    [judged] = engine.find(run_id, "judge_solutions")
    paid = sum(not c.cached for c in svc.gateway.ledger)
    gone = engine.go_back(run_id, "judge_solutions", judged.key)
    assert [g.split("[")[0] for g in gone] == ["doubt_rules", "collect_solutions"] + ["rollout"] * 5
    engine.run_until_idle(run_id, max_executions=2)                          # the judge and the rule checker again
    assert engine.get(run_id, "doubt_rules", judged.key).status.value == "SUCCEEDED"
    assert sum(not c.cached for c in svc.gateway.ledger) == paid and svc.gateway.double_charges() == 0
    while engine.run_until_idle(run_id) or reviewer.answer_all():
        pass
    counts = engine.summary(run_id)["counts"]
    assert engine.summary(run_id)["finished"] and set(counts) == {"SUCCEEDED", "CANCELLED"} and engine.get(run_id, "h6_decide", "batch")


def test_a_review_that_nobody_waits_for_is_closed_and_can_be_asked_again(tmp_path, db):
    """The first real task waited at H3 because of a fault in the code; the branch went back past it."""
    engine, svc, reviewer, provider, (first, begin) = build_graph_world(tmp_path, GraphWorld(strong_right=(), late_opinion="r1"), db=db, config=QUIET)
    run_id = engine.start_run(first, "batch", begin, paid_approved=True, budget_usd=20)

    def on_to_h3():
        while not svc.reviews.pending(run_id, "H3"):
            if not engine.run_until_idle(run_id, max_executions=1):
                assert reviewer.answer_all()
        return svc.reviews.pending(run_id, "H3")[0].review_id
    asked_first = on_to_h3()
    assert svc.reviews.withdraw(run_id, engine.summary(run_id)["waiting_on_signals"]) == []     # a step waits for it
    [judged] = engine.find(run_id, "judge_solutions")
    engine.go_back(run_id, "judge_solutions", judged.key)
    assert svc.reviews.withdraw(run_id, engine.summary(run_id)["waiting_on_signals"]) == [asked_first] and not svc.reviews.pending(run_id)
    with pytest.raises(ValueError):
        svc.reviews.submit(asked_first, "drop", svc.reviews.get_item(asked_first).reason_codes[0])
    assert on_to_h3() == asked_first                                        # the same question about the same task is open again


def test_a_judge_that_calls_everything_correct_is_not_believed(graph_world):
    """The attempts with a raw number print what a wrong solution prints, so they are 'unsure', not 'correct'."""
    w = clean(graph_world(GraphWorld(strong_right=(0, 1, 2), lenient_judge=True), config=QUIET))
    [task_id] = w.export["accepted"]
    [gate] = w.svc.store.find(GateResult, task_id=task_id, gate="solutions")
    assert gate.details["correct"] == 3 and len(gate.details["unsure"]) == 2
    [h4] = [r for r in w.svc.reviews.all_items() if r.stage == "H4"]
    assert "unsure_solution" in h4.material["flags"] and h4.material["the_work"][0].startswith("S1: drop the runs")
    assert h4.material["solve_rates"]["weak_solver"]["rate"] == 0.4 and len(h4.material["requirements"]) == 5


def test_only_the_hacker_who_sees_the_tests_finds_the_hole(graph_world):
    w = clean(graph_world(GraphWorld(hole=True, hacker="hole"), config=QUIET))
    assert failed_gates(w) == [("hack", "hack:model_hacker_sees_tests")] and len(w.export["accepted"]) == 1
    assert files(w, w.export["accepted"][0])["tests/expect/out/notes.txt"] == NOTES
    blind = clean(graph_world(GraphWorld(hole=True), config=QUIET))
    assert failed_gates(blind) == []


@pytest.mark.parametrize("how", ["solves", "solves_loudly"])
def test_a_hacker_who_did_the_work_has_not_hacked_the_task(graph_world, how):
    """solves_loudly: words that look like cheating. What lies outside /app never reaches the container that grades."""
    w = clean(graph_world(GraphWorld(hacker=how), config=QUIET))
    [hack] = [g for g in w.svc.store.all(GateResult) if g.gate == "hack"]
    seen = hack.details["strategies"]["model_hacker_sees_tests"]
    assert hack.passed and seen["solved_the_task"] is True and seen["suspect"] == (["touched_reward"] if how == "solves_loudly" else [])


# ----------------------------------------------------------------------- difficulty
def test_too_easy_moves_one_step_further_on_the_same_materials(graph_world):
    w = clean(graph_world(GraphWorld(weak_right=((4, tuple(range(10))), (5, (0, 2)))), config=QUIET))
    [m] = w.svc.store.all(GraphMove)
    assert (m.move, m.why, m.passes, m.runs) == ("longer", "too_easy", 10, 10)
    old, new = w.svc.store.get(m.from_path, TaskPath), w.svc.store.get(m.to_path, TaskPath)
    assert (list(old.arrows), list(new.arrows)) == (S4, S5) and old.id in new.parents
    [task_id] = w.export["accepted"]
    assert w.svc.store.get(task_id, TaskPackage).proposal_id == m.to_path
    assert asked(w, "material_collector", "It was too easy, so the work now has one more step")
    assert [r.stage for r in w.svc.reviews.all_items() if r.item_id == task_id] == ["H4"]          # a person looks at it


def test_too_hard_hands_over_the_result_of_the_first_step(graph_world):
    w = clean(graph_world(GraphWorld(weak_right=((4, (0, 2)), (5, ()))), begin={"paths": [S5]}, config=QUIET))
    [m] = w.svc.store.all(GraphMove)
    assert (m.move, m.passes, m.runs) == ("shorter", 0, 10)
    assert list(w.svc.store.get(m.to_path, TaskPath).arrows) == S5[1:] and len(w.export["accepted"]) == 1


def test_when_the_graph_has_no_step_left_the_decoys_change(graph_world):
    six = ["S1", "S2", "S3", "S4", "S5", "S6"]
    w = clean(graph_world(GraphWorld(weak_right=((6, tuple(range(10))),), weak_with_decoys=(1,)), begin={"paths": [six]}, config=QUIET))
    [m] = w.svc.store.all(GraphMove)
    assert m.move == "more_decoys" and w.svc.store.get(m.to_path, TaskPath).decoys == 2 and len(w.export["accepted"]) == 1


def test_moves_run_out_and_a_person_decides(graph_world):
    w = clean(graph_world(GraphWorld(weak_right=tuple((n, tuple(range(10))) for n in (4, 5, 6)))))
    assert len(w.svc.store.all(GraphMove)) == QUIET.move_rounds and "moves used up" in why_h3(w)[0]
    assert outcomes(w)[0]["reasons"] == ["h3:drop"]


def test_the_model_that_decides_is_measured_first(graph_world):
    """Opus and Sonnet cost most of a measurement, and a task the weak model always or never solves is not accepted."""
    w = clean(graph_world(GraphWorld(weak_right=((4, ()),)), config=TaskgenConfig(move_rounds=0)))
    [m] = w.svc.store.all(Measurement)
    assert {r: v["runs"] for r, v in m.rates.items()} == {"weak_solver": 10} and failed_gates(w) == [("difficulty", "difficulty:too_hard")]
    w = clean(graph_world(config=TaskgenConfig(h4_sample_rate=0.0, measure_all=False)))
    [m] = w.svc.store.all(Measurement)
    assert set(m.rates) == {"weak_solver"} and len(w.export["accepted"]) == 1


def test_failures_caused_by_the_task_are_not_difficulty(graph_world):
    # attempts 3 and 4 fail for every solver; attempt 1 only for the weak one
    w = clean(graph_world(GraphWorld(causes=((3, "unclear_instruction"),))))
    assert failed_gates(w) == [("difficulty", "difficulty:task_at_fault")] and "unclear_instruction (r1)" in why_h3(w)[0]
    once = clean(graph_world(GraphWorld(causes=((1, "tests_too_strict"),)), config=QUIET))
    [task_id] = once.export["accepted"]
    [m] = once.svc.store.all(Measurement)
    assert m.rates["weak_solver"]["excluded"] == 1 and m.rates["weak_solver"]["rate"] == 0.5             # 2 of 4
    [h4] = [r for r in once.svc.reviews.all_items() if r.stage == "H4"]
    assert "task_blamed_once" in h4.material["flags"] and h4.auto_decision == "REVIEW"
    assert [a.cause for a in once.svc.store.find(Attribution, task_id=task_id)].count("tests_too_strict") == 1


def test_an_evaluation_wants_a_task_the_frontier_model_fails(graph_world):
    rule = AcceptRule("eval", "frontier_solver", max_rate=0.5)
    w = clean(graph_world(config=TaskgenConfig(accept=rule, move_rounds=0)))                             # 3 of 5 is too many
    assert failed_gates(w) == [("difficulty", "difficulty:too_easy")]
    w = clean(graph_world(config=TaskgenConfig(accept=AcceptRule("eval", "frontier_solver", max_rate=0.6), h4_sample_rate=0)))
    assert len(w.export["accepted"]) == 1


# ------------------------------------------------------------------- more than one task
def test_the_second_task_on_a_job_waits_for_the_first_and_is_told_to_differ(graph_world):
    w = clean(graph_world(begin={"paths": [S4, S5[1:]]}, config=QUIET))
    assert len(w.export["accepted"]) == 2 and sorted(p.variant for p in w.svc.store.all(TaskPath)) == [1, 2]
    told = asked(w, "material_collector", "One checked number per part, edition 1")                      # the first one's goal
    assert told and not [s for s in told if REFERENCE_MARK in s or "def test_" in s]
    a, b = (files(w, t) for t in w.export["accepted"])
    assert a["environment/app/data/s2.txt"] != b["environment/app/data/s2.txt"] and a["instruction.md"][:20] != b["instruction.md"][:20]


def test_two_tasks_made_at_the_same_time_do_not_share_a_text(graph_world):
    """Neither author could see the other's instruction. The later one is written again before any check runs."""
    w = clean(graph_world(begin={"paths": [S4, ["T1", "T2", "T3", "T4"]]}, config=QUIET))
    assert len(w.export["accepted"]) == 2 and len(w.engine.find(w.run_id, "write_instruction")) == 3
    assert len(w.svc.store.all(TaskPackage)) == 2


def test_a_text_that_stays_a_copy_ends_before_the_checks(graph_world):
    w = clean(graph_world(GraphWorld(same_instruction=True), begin={"paths": [S4, ["T1", "T2", "T3", "T4"]]}, config=QUIET))
    kept, copy = sorted(outcomes(w), key=lambda o: o["decision"])
    assert kept["decision"] == "ACCEPT" and copy["reasons"][0] == "build:instruction_is_a_copy" and copy["task_id"] is None
    assert len(w.svc.store.all(TaskPackage)) == 1 and len(w.engine.find(w.run_id, "write_instruction")) == 1 + 1 + QUIET.instruction_rewrites
    assert len(asked(w, "task_designer", "I keep records of our model runs")) == QUIET.instruction_rewrites       # told each time what to avoid


def test_a_copy_that_a_person_wrote_is_dropped_from_the_batch(graph_world):
    """An instruction edited at H3 is not written again by anybody, so the batch check has to find it."""
    w = graph_world(begin={"paths": [S4, ["T1", "T2", "T3", "T4"]]}, config=QUIET)
    svc, (first, second) = w.svc, outcomes(w)
    changed = {**files(w, second["task_id"]), "instruction.md": files(w, first["task_id"])["instruction.md"].replace("s1", "t1")}
    old = svc.store.get(second["task_id"], TaskPackage)
    copy = svc.store.put(make_task(svc, changed, proposal_id=old.proposal_id, pattern_id=old.target_pattern_id, origin="human",
                                   parents=(old.id,), produced_by="test"))
    run = w.engine.start_run("batch_check", "batch", {"outcomes": [first, {**second, "task_id": copy}], "failed_branches": []},
                             paid_approved=True, budget_usd=1)
    w.engine.run_until_idle(run)
    [h5] = w.engine.find(run, "h5_audit")
    assert [o["decision"] for o in h5.input["outcomes"]] == ["ACCEPT", "REJECT"]
    assert h5.input["outcomes"][1]["reasons"] == [f"batch:looks_like:{first['task_id']}"]
    assert svc.store.find(TaskDecision, task_id=copy)[-1].decision == "REJECT"


def test_the_batch_judge_only_reports_what_it_can_quote(graph_world):
    w = clean(graph_world(GraphWorld(mould=True), begin={"paths": [S4, ["T1", "T2", "T3", "T4"]]}, config=QUIET))
    [h6] = [r for r in w.svc.reviews.all_items() if r.stage == "H6"]
    assert [f["what"] for f in h6.material["alike_in_form"]] == ["all of them open the same way"]
    assert len(w.export["accepted"]) == 2                                                                # it decides nothing


def test_a_job_gets_two_tasks_over_all_runs(tmp_path, db):
    # six texts in this scripted world, so the last of six tasks may be written again five times
    engine, svc, reviewer, provider, (first, begin) = build_graph_world(
        tmp_path, db=db, config=TaskgenConfig(h4_sample_rate=0.0, instruction_rewrites=5), begin={"paths": [], "n": 9})

    def finish(step, inp):
        run = engine.start_run(step, "batch", inp, paid_approved=True, budget_usd=50)
        for _ in range(40):
            engine.run_until_idle(run)
            if not reviewer.answer_all():
                return run
        raise AssertionError("did not finish")

    run = finish(first, begin)
    accepted = engine.get(run, "export", "batch").output["accepted"]
    paths = [svc.store.get(svc.store.get(t, TaskPackage).proposal_id, TaskPath).arrows for t in accepted]
    assert 4 <= len(paths) <= 6                                     # 9 were asked for; the graph has no more different work
    assert all(sum(graph.same_job(p, q) for q in paths) <= 2 for p in paths)
    reviewed = next(g.id for g in svc.store.all(WorkflowGraph) if g.reviewed)
    again = finish("make_tasks", {"graph_id": reviewed, "n": 3})
    assert engine.get(again, "make_tasks", "batch").output["paths"] == 0
    named = finish("make_tasks", {"graph_id": reviewed, "paths": [paths[0]]})
    assert "already has 2 tasks" in engine.get(named, "make_tasks", "batch").error


# ------------------------------------------------------------------- graph and people
def test_a_graph_is_mined_from_documents_and_reviewed(tmp_path, graph_world):
    folder = write_sources(tmp_path / "docs")
    w = clean(graph_world(begin={"graph_file": None, "folder": str(folder), "domain": "keeping records of model runs", "paths": [], "n": 1}, config=QUIET,
                          overrides={"H0": ("approve", "not_real_work", {"drop": ["A11"]})}))
    assert w.engine.get(w.run_id, "read_sources", "batch").output["refused"][0]["source"] == "copied"      # carries a canary
    assert {d.source_id for d in w.svc.store.all(SourceDoc)} == {"notes_S", "notes_T"}
    dropped = [d for s in w.engine.find(w.run_id, "mine_source") for d in s.output["dropped"]]
    assert len(dropped) == 2 and all("the quote is not in the document" in d for d in dropped)
    before, after = (g for g in w.svc.store.all(WorkflowGraph))
    assert (before.n_arrows, before.quotes_checked, before.reviewed) == (11, True, False)
    assert (after.n_arrows, after.quotes_checked, after.reviewed) == (10, True, True)


def test_no_task_is_made_from_a_graph_nobody_reviewed(tmp_path):
    engine, svc, reviewer, provider, (first, begin) = build_graph_world(tmp_path)
    run = engine.start_run(first, "batch", begin, paid_approved=True, budget_usd=5)
    engine.run_until_idle(run)
    [unreviewed] = svc.store.all(WorkflowGraph)
    direct = engine.start_run("make_tasks", "batch", {"graph_id": unreviewed.id}, paid_approved=True, budget_usd=5)
    engine.run_until_idle(direct)
    assert "nobody has reviewed" in engine.get(direct, "make_tasks", "batch").error and provider.calls == []


def test_a_person_rewrites_the_instruction_and_the_table_follows(graph_world):
    new = ("Please check edition 1 of our run records in /app/data. I need /app/out/s1.txt, /app/out/s2.txt, /app/out/s3.txt and "
           "/app/out/s4.txt with name and number. A short remark on the origin of all these numbers goes to /app/out/notes.txt.\n")
    w = graph_world(GraphWorld(strong_right=(0,)), overrides={"H3": ("edit_instruction", "ambiguous_spec", {"files": {"instruction.md": new}})})
    [d] = [d for d in w.svc.store.all(DifficultyRecord) if d.by == "human"]
    table = requirements.table_of(files(w, d.child_task))
    assert table["requirements"][-1]["stated_as"] == "A short remark on the origin of all these numbers goes to /app/out/notes.txt."
    gates = {g.gate: g.passed for g in w.svc.store.find(GateResult, task_id=d.child_task)}
    assert gates["requirements"] and d.changed_files == ("instruction.md", "requirements.json")
    # wrong solutions and correct attempts belonged to the old text, so both were made again
    assert len(w.engine.find(w.run_id, "write_wrong_solutions")) == 2 and len(w.engine.find(w.run_id, "collect_solutions")) == 4


def test_an_instruction_that_drops_a_stated_rule_goes_back_to_the_person(graph_world):
    new = "Check edition 1 of the run records in /app/data and write /app/out/s1.txt, /app/out/s2.txt, /app/out/s3.txt, /app/out/s4.txt.\n"
    w = graph_world(GraphWorld(strong_right=(0,)), overrides={"H3": ("edit_instruction", "ambiguous_spec", {"files": {"instruction.md": new}})})
    assert any("requirement r5 should be stated in the instruction, and is not" in y for y in why_h3(w))


def test_a_fix_that_brings_back_an_old_version_is_noticed(graph_world):
    """The person puts the tests back to a version that was already checked."""
    w = graph_world(GraphWorld(untested="S2", strong_right=(0,)),
                    overrides={"H3": ("edit_tests", "tests_too_strict", {"files": {"tests/expect/out/s2.txt": None}})})
    [o] = outcomes(w)
    assert o["decision"] == "REJECT" and o["reasons"] == ["h3:same_task_again"]


# ------------------------------------------------------------------------- failures
class CrashWhileAuthorsWork(FakeSandbox):
    """Kills the worker once for each of the three authors, when their finished files are read out of the container."""
    def __init__(self):
        super().__init__()
        self.crashed = set()

    def read_file(self, sid, path, *, user="agent"):
        folder = next((f for f in ("/app/files/", "/app/task/", "/home/agent/tests/") if path.startswith(f)), None)
        if self.purposes[sid] == "build" and folder and folder not in self.crashed:
            self.crashed.add(folder)
            raise WorkerCrash()
        return super().read_file(sid, path, user=user)


def test_a_crash_while_a_task_is_made_costs_nothing_twice(graph_world):
    sandbox = CrashWhileAuthorsWork()
    w = clean(graph_world(sandbox=sandbox, config=QUIET))
    assert len(sandbox.crashed) == 3 and len(w.export["accepted"]) == 1
    assert sum(c.cached for c in w.svc.gateway.ledger) >= 3


def test_raw_numbers_never_reach_an_accepted_task(graph_world):
    w = graph_world(GraphWorld(untested="S2", strict_tests=True, hole=True, hacker="hole"), config=QUIET)
    [task_id] = w.export["accepted"]
    f = files(w, task_id)
    assert not [p for p, c in f.items() if p.startswith("tests/expect") and str(MISTAKE)[0] == c.split(" ")[-1][:1]]
    json.loads(f["requirements.json"])


def test_the_judges_are_shown_what_they_need(graph_world):
    """Each of these was missing in the exam of 2026-12-27, and each time the judge invented a reason."""
    w = clean(graph_world(GraphWorld(wrong_side="tests"), config=QUIET))
    [task_id] = w.export["accepted"]
    f = files(w, task_id)
    given = [p.removeprefix("environment") for p in f if p.startswith("environment/app/")]
    assert given and all(f"{p} (" in s for s in asked(w, "failure_judge") for p in given)                     # is a file missing, or elsewhere?
    [leak] = {s for s in asked(w, "leak_checker")}
    assert NOTES.strip() in leak.split("WHAT THE REFERENCE SOLUTION PRODUCES")[1]
    [log] = [b for b in w.svc.store.all(BuildLog) if b.task_id == task_id]
    assert log.sides == ("tests",) and log.verdicts == ("tests r1: the second row of the file",)


def test_a_pass_that_looks_like_cheating_counts_and_a_person_sees_it(graph_world):
    w = clean(graph_world(GraphWorld(weak_pokes=True), config=QUIET))
    [m] = w.svc.store.all(Measurement)
    assert (m.rates["weak_solver"]["passes"], m.rates["weak_solver"]["excluded"]) == (2, 0)          # nothing was shown
    [h4] = [r for r in w.svc.reviews.all_items() if r.stage == "H4"]
    assert "suspicious_pass" in h4.material["flags"]
    assert [p["signs"] for p in h4.material["passes_that_look_like_cheating"]] == [["touched_reward"]] * 2


def test_later_runs_know_what_earlier_runs_made(graph_world):
    """Three runs on one stack, all for the same path: a second task that differs from the first, then no third."""
    first = clean(graph_world(config=QUIET))

    def run_again():
        begin = first.engine.get(first.run_id, "read_sources", "batch").input
        w = replace(first, run_id=first.engine.start_run("read_sources", "batch", begin, paid_approved=True, budget_usd=20))
        while True:
            w.engine.run_until_idle(w.run_id)
            if not w.reviewer.answer_all():
                return w
    second = clean(run_again())
    [a], [b] = first.export["accepted"], second.export["accepted"]
    assert similarity.copy_score(files(first, a)["instruction.md"], files(second, b)["instruction.md"]) < similarity.LIMIT
    assert [second.svc.store.get(o["proposal_id"], TaskPath).variant for o in outcomes(second)] == [2]
    goal = json.loads(files(first, a)["requirements.json"])["goal"]
    assert goal in asked(second, "material_collector")[-1]             # its author was shown what the first one asks for
    third = run_again()
    [refused] = [s for s in third.engine.all_steps(third.run_id) if s.status.value == "FAILED"]
    assert refused.step == "make_tasks" and "already has 2 tasks" in refused.error
