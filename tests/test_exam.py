"""The exam for the checkers. The questions that need no container are asked here for real, so that a check that
gets worse is noticed by the unit tests; the rest runs with `taskforge exam` on a machine with Docker."""
import json

import pytest

from taskforge.cli import _Cap
from taskforge.core.gateway import FakeProvider, Gateway, PromptRegistry
from taskforge.core.sandbox import FakeSandbox
from taskforge.core.scope import CallScope
from taskforge.taskgen import exam
from taskforge.taskgen.agents.llm import RoleLLM
from taskforge.taskgen.config import TaskgenConfig
from taskforge.taskgen.workflow import PROMPTS_DIR

CHECKS = {"requirements", "oracle", "initial", "coverage", "hack", "leak", "copy"}


def test_every_check_gets_defects_and_sound_tasks():
    asked = exam.questions()
    assert {q.check for q in asked} == CHECKS and len({(q.check, q.name) for q in asked}) == len(asked)
    for check in CHECKS:
        assert {q.answer for q in asked if q.check == check} == {exam.DEFECT, exam.SOUND}, check


def test_the_free_questions_are_answered_right():
    results = exam.sit([q for q in exam.questions() if q.check in ("requirements", "leak", "copy")], FakeSandbox())
    assert [(r.question.name, r.said, r.error) for r in results if not r.right] == [] and len(results) == 16


def test_marks_count_misses_false_alarms_and_what_could_not_be_asked():
    def fixed(said):
        return lambda sb: (said, ["because"])
    def broken(sb):
        raise RuntimeError("no container")
    asked = [exam.Question("c", "a", exam.DEFECT, fixed(exam.DEFECT)), exam.Question("c", "b", exam.DEFECT, fixed(exam.SOUND)),
             exam.Question("c", "d", exam.SOUND, fixed(exam.DEFECT)), exam.Question("c", "e", exam.SOUND, broken),
             exam.Question("judge", "f", "model", fixed("tests_too_strict"))]
    m = exam.marks(exam.sit(asked, None))
    assert m["c"]["defects"] == {"shown": 2, "missed": 1} and m["c"]["sound"] == {"shown": 2, "false_alarms": 1}
    assert (m["c"]["asked"], m["c"]["right"]) == (4, 1) and [w["question"] for w in m["c"]["wrong"]] == ["b", "d", "e"]
    assert m["judge"] == {"asked": 1, "right": 0, "wrong": [{"question": "f", "answer": "model", "said": "tests_too_strict", "reasons": ["because"]}]}


def test_an_edit_that_no_longer_applies_is_an_error():
    with pytest.raises(ValueError, match="occurs 0 times"):
        exam.edit({"a": "x"}, "a", "y", "z")
    with pytest.raises(ValueError, match="not in the task"):
        exam.without({"a": "x"}, "b")


def test_the_judges_questions_without_containers():
    """Scripted judges: what they are asked, not how well real ones answer."""
    def script(role, request):
        text = str(request.messages[0]["content"])
        texts = json.loads(text.split("INSTRUCTIONS (name -> text)", 1)[1].strip().split("\n\n")[0])
        return {"findings": [{"what": "one form", "quotes": {k: v[:20] for k, v in texts.items()}}] if all(v.startswith("You are given") for v in texts.values()) else []}
    cap, cfg, n = _Cap(50.0), TaskgenConfig(), iter(range(1, 100))
    llm = RoleLLM(Gateway({"anthropic": FakeProvider(script, cost_per_call=0.01)}, budget=cap), PromptRegistry(PROMPTS_DIR), cfg.models, lambda: CallScope("r", "r", "r/x", next(n)))
    asked = exam.judge_questions(llm)
    assert {q.check for q in asked} == {"solution_judge", "failure_judge", "leak_checker", "referee", "rule_checker", "batch_judge"}
    assert len(asked) == 48 and {q.answer for q in asked if q.check == "referee"} == {"tests", "solution", "requirements"}
    assert {q.answer for q in asked if q.check == "failure_judge"} == {"model", "tests_too_strict", "unclear_instruction", "broken_environment", "shortcut"}
    results = exam.sit([q for q in asked if q.check == "batch_judge"], None)
    assert [(r.question.name, r.said, r.error) for r in results if not r.right] == []
    assert cap.spent > 0 and abs(cap.held) < 1e-9
    cap.limit = cap.spent                                   # nothing left: every further question is refused, none is guessed
    assert {r.error.split(":")[0] for r in exam.sit([q for q in asked if q.check == "batch_judge"], None)} == {"BudgetExceeded"}


def test_the_attempts_do_not_say_that_they_come_from_the_reference_solution():
    from taskforge.taskgen.demo_run_review import FOLDER
    program = (FOLDER / "run-review" / exam.REVIEW).read_text()
    assert program.startswith(exam.TITLE) and "reference" not in exam.as_a_solver_wrote_it(program).lower()
    with pytest.raises(ValueError, match="where it comes from"):
        exam.as_a_solver_wrote_it("# an edit of the Reference Solution\n")


def test_judges_need_a_cap(capsys):
    from taskforge.cli import main
    assert main(["exam", "--sandbox", "fake", "--judges"]) == 2 and "--cap" in capsys.readouterr().err
