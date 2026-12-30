"""Records of the task-generation workflow (DESIGN.md section 12.2; field lists follow spec section 7).

Every record is immutable and content-addressed (core/store). A changed task is a
new TaskPackage whose `parents` holds the task it came from.
"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from ..core.agent import AgentStep
from ..core.review import ReviewRecord
from ..core.store import Record
from . import package as pkg
from .flows import BASE_GATES

Decision = Literal["ACCEPT", "REJECT", "REVIEW"]
Verdict = Literal["reasonable", "unreasonable", "cannot_judge", "no_good_solution"]
Move = Literal["longer", "shorter", "more_decoys", "fewer_decoys"]
Diagnosis = Literal["too_easy", "exploit", "coverage", "undecided_rule", "broken", "truly_hard", "human_edit"]
GATES = BASE_GATES                     # what every task must pass; a flow may add gates of its own (flows.py)


class Trajectory(Record):
    KIND = "trajectory"
    task_ref: str
    cohort: Literal["strong", "weak", "mid", "frontier"]
    model: str
    provider: str = ""
    harness: str = ""
    source: str                        # "import:<trial dir>" or "rollout"
    rollout_index: int | None = None
    task_prompt: str = ""
    steps: tuple[AgentStep, ...]
    reward: float | None
    exit: str = ""
    suspect: tuple[str, ...] = ()      # reasons this trajectory looks like a shortcut (hacks.scan_suspect)

    @property
    def passed(self) -> bool:
        return self.reward is not None and self.reward >= 1.0


class TrajectoryPair(Record):
    KIND = "trajectory_pair"
    task_ref: str
    strong_traj: str
    weak_traj: str


class RubricItem(Record):
    KIND = "rubric_item"
    pair_id: str
    task_ref: str
    description: str
    scoring_rule: str


class RubricScore(Record):
    KIND = "rubric_score"
    item_id: str
    traj_id: str
    cohort: Literal["strong", "weak"]
    score: Literal[0, 1]


class RubricVerdict(Record):
    """Outcome of the partial-order check for one rubric item."""
    KIND = "rubric_verdict"
    item_id: str
    strong_mean: float
    weak_mean: float
    n_strong: int
    n_weak: int
    kept: bool


class BadPattern(Record):
    KIND = "bad_pattern"
    category: str
    description: str
    item_ids: tuple[str, ...]
    evidence_pairs: tuple[str, ...]


class PatternBrief(BaseModel):
    """The only view of a BadPattern the Proposal Writer gets: no task text, no trajectories."""
    model_config = ConfigDict(frozen=True)
    pattern_id: str
    category: str
    description: str


class TaskProposal(Record):
    KIND = "task_proposal"
    target_pattern_id: str
    title: str
    statement: str

    @field_validator("target_pattern_id")
    @classmethod
    def _has_pattern(cls, v: str) -> str:
        if not v.startswith("bad_pattern:"):
            raise ValueError("every proposal must name the bad pattern it targets (invariant 5)")
        return v


class ContaminationCheck(Record):
    KIND = "contamination_check"
    target_id: str
    text_kind: Literal["proposal", "instruction", "steps"]
    status: Literal["CLEAN", "GREY", "OVERLAP"]
    score: float
    closest: str | None = None


class TaskPackage(Record):
    KIND = "task_package"
    proposal_id: str
    target_pattern_id: str
    files_blob: str                     # sha256 of the canonical JSON {path: content}
    origin: Literal["builder", "fix_verifier", "fix_coverage", "drop_rules", "repair", "human", "graph"]
    builder_oracle_ok: bool | None = None


class GateResult(Record):
    KIND = "gate_result"
    task_id: str
    gate: Literal["oracle", "initial", "coverage", "hack", "leak", "difficulty", "requirements", "solutions"]
    passed: bool
    reasons: tuple[str, ...] = ()
    details: dict[str, Any] = {}


class WrongSolutionSet(Record):
    """Edits of a task's reference solution that each break one stated rule (coverage gate). The instruction and
    the solution fix the set, so a child task that changes neither is measured with the same one."""
    KIND = "wrong_solution_set"
    task_id: str
    items_blob: str                     # {helpers, wrong[], variants[], unchecked[], dropped[], unmentioned[]}
    n_wrong: int
    n_variants: int
    n_unchecked: int


class PassCheck(Record):
    """A passing weak run, probed for the rules of the coverage gate (coverage.compare_pass)."""
    KIND = "pass_check"
    task_id: str
    traj_id: str
    n_probes: int
    breaks: tuple[dict[str, str], ...]  # {id, printed}: closer to the wrong solution than to the reference
    n_other: int                        # other differences: details the probe should not have printed


class DifficultyRecord(Record):
    """One repair round: parent task -> child task, exactly one change (invariant 8)."""
    KIND = "difficulty_record"
    parent_task: str
    child_task: str
    round: int
    diagnosis: Diagnosis
    mutation: str
    area: Literal["instruction", "environment", "tests", "solution"]
    changed_files: tuple[str, ...]
    pass_count: int | None = None
    n_runs: int | None = None
    by: Literal["agent", "human"]

    @model_validator(mode="after")
    def _one_change(self) -> "DifficultyRecord":
        if not self.mutation.strip() or any(sep in self.mutation for sep in (";", "\n", " and ", "+")):
            raise ValueError(f"one change per round: mutation must name a single change, got {self.mutation!r}")
        if not self.changed_files:
            raise ValueError("a repair round must change at least one file")
        # a person who rewrites the instruction may have to say again which sentence states which requirement, and a
        # row that nothing decides leaves the table together with its tests
        table = {"requirements.json"} if self.by == "human" or self.diagnosis == "undecided_rule" else set()
        areas = {pkg.area(p) for p in self.changed_files if p not in table}
        if areas != {self.area}:
            raise ValueError(f"one change per round: files touch {sorted(areas)}, declared area {self.area!r}")
        return self


class JudgeRecord(Record):
    KIND = "judge_record"
    task_id: str
    verdict: Verdict
    evidence: str
    traj_ids: tuple[str, ...]


class TaskDecision(Record):
    KIND = "task_decision"
    task_id: str
    decision: Decision
    reasons: tuple[str, ...]
    gates: dict[str, bool]


class ExportRecord(Record):
    KIND = "export"
    run_id: str
    accepted_task_ids: tuple[str, ...]
    funnel: dict[str, Any]
    measures: dict[str, Any]


# ------------------------------------------------------------- the graph flow (DESIGN.md section 12.6)
class SourceDoc(Record):
    """One public document a graph was mined from."""
    KIND = "source_doc"
    source_id: str
    title: str
    url: str
    license: str                        # "unconfirmed" is allowed and stays visible
    fetched: str
    text_sha256: str
    text_blob: str


class WorkflowGraph(Record):
    KIND = "workflow_graph"
    domain: str
    graph_blob: str                     # the form described in graph.py
    n_points: int
    n_arrows: int
    quotes_checked: bool                # the pipeline itself found every quote in its document
    reviewed: bool = False              # a person has gone through the arrows (H0)


class TaskPath(Record):
    """A way through the graph: what one task is about. Moving on the graph gives a new path (its parent)."""
    KIND = "task_path"
    graph_id: str
    arrows: tuple[str, ...]
    variant: int = 1                    # 1 or 2: at most two tasks for the same job, with different materials
    decoys: int = 1                     # how many files must look right and be wrong to use

    @field_validator("graph_id")
    @classmethod
    def _has_graph(cls, v: str) -> str:
        if not v.startswith("workflow_graph:"):
            raise ValueError("every path must name the graph it runs through (invariant 5)")
        return v


class PublicPage(Record):
    """A page the material collector read. The first reading is kept, so a repeated step sees the same text."""
    KIND = "public_page"
    url: str
    text_sha256: str
    text_blob: str


class Materials(Record):
    KIND = "materials"
    path_id: str
    files_blob: str                     # {path: text}
    index_blob: str                     # roles, origins, licenses and traps (materials.py)
    n_files: int
    problems: tuple[str, ...] = ()      # why they were refused; the next attempt at this path starts from them


class BuildLog(Record):
    """How often the reference solution and the tests disagreed while the task was made, and who was wrong."""
    KIND = "build_log"
    task_id: str
    sides: tuple[str, ...]
    verdicts: tuple[str, ...] = ()     # what the referee rested each of its decisions on


class RuleCheck(Record):
    """Can a solver know these rows of the table? Asked before anything is built from it (target: the path), and again
    about rows that every strong attempt broke (target: the task)."""
    KIND = "rule_check"
    target_id: str
    checked: tuple[str, ...]
    undecided: tuple[str, ...]
    verdicts_blob: str                  # {row id: {decided, other, file, quote, why}}


class SolutionSet(Record):
    """Complete results of a strong model that only saw the instruction, each judged correct or wrong. They are
    run again whenever the tests change."""
    KIND = "solution_set"
    task_id: str
    items_blob: str                     # {correct: [{traj_id, files, exec, evidence}], wrong: [...]}
    n_attempts: int
    n_correct: int
    n_different: int                    # correct ones that are not the same text


class Attribution(Record):
    """Why one failed attempt failed."""
    KIND = "attribution"
    task_id: str
    traj_id: str
    cause: Literal["model", "unclear_instruction", "tests_too_strict", "broken_environment", "shortcut"]
    requirement: str
    evidence: str


class Measurement(Record):
    """Solve rates of the finished task. Only runs on exactly this version of the task are in it."""
    KIND = "measurement"
    task_id: str
    rates: dict[str, dict[str, Any]]    # {solver role: {model, runs, passes, model_failures, excluded, rate}}


class GraphMove(Record):
    """One change of difficulty: the task is made again on a path that is one step (or one decoy) different."""
    KIND = "graph_move"
    from_task: str
    from_path: str
    to_path: str
    move: Move
    why: Literal["too_easy", "too_hard"]
    passes: int
    runs: int


__all__ = ["Attribution", "BadPattern", "BuildLog", "GraphMove", "Materials", "Measurement", "PublicPage", "RuleCheck", "SolutionSet",
           "SourceDoc", "TaskPath", "WorkflowGraph", "ContaminationCheck", "DifficultyRecord", "ExportRecord", "GATES", "GateResult",
           "JudgeRecord", "PassCheck", "PatternBrief", "ReviewRecord", "RubricItem", "RubricScore", "RubricVerdict", "TaskDecision",
           "TaskPackage", "TaskProposal", "Trajectory", "TrajectoryPair", "WrongSolutionSet"]
