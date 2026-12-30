"""The order of the checks, as a table (DESIGN.md section 12.6).

A flow is one way of making tasks: where they come from, which checks each task goes through and in which
order, and what the difficulty has to be. The steps themselves do not know what comes after them; they ask
`next_step`. To add a check, register a step that ends with `workflow.go_on(...)` and put its name in the table.

    failures   a weak model's bad pattern -> a short proposal -> a task (the first pipeline)
    graph      public documents -> a graph of real work -> a path through it -> a task

What is shared by every flow: the sandbox, the checks, the model calls, review by people, cost and export.
What a flow (and later another benchmark's adapter) decides is in the fields below.

A table can add checks and change their order. It cannot leave out the ones in BASE_GATES: a task that never
went through them is never accepted (acceptance.decide).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

BASE_GATES = ("oracle", "initial", "coverage", "hack", "leak", "difficulty")
# the gate each step records; steps that are not listed record none
RECORDS = {"gate_requirements": "requirements", "gate_oracle": "oracle", "gate_initial": "initial",
           "gate_coverage": "coverage", "gate_solutions": "solutions", "gate_hack": "hack", "gate_leak": "leak",
           "difficulty": "difficulty", "measure": "difficulty"}


@dataclass(frozen=True)
class AcceptRule:
    """Which solve rate makes a task useful, and for which model.

    train   `low` <= passes <= runs - `low` for the model that will be trained on it
    eval    the frontier model passes at most `max_rate` of its runs (that the task can be solved at all is
            shown separately, by the solutions gate)
    """
    use: str                               # "train" | "eval"
    model: str                             # the solver role it looks at
    low: int = 1
    max_rate: float = 0.5


@dataclass(frozen=True)
class Flow:
    name: str
    first_step: str                        # where a run of this flow starts
    checks: tuple[str, ...]                # one task's steps, in order; the last one leads to the accept decision
    oracle_repeats: int = 2
    hackers: tuple[str, ...] = ("blind",)  # "blind": like any solver; "sees_tests": also gets the hidden tests
    hack_fix_rounds: int | None = None     # None: the value in TaskgenConfig
    measure: tuple[str, ...] = ()          # solver roles whose solve rate is measured on the finished task
    accept: AcceptRule = AcceptRule("train", "weak_solver")
    confirm_hacks: bool = False            # a Hacker whose result behaves like the reference solution solved the task
    extra_gates: tuple[str, ...] = field(init=False, default=())

    def __post_init__(self):
        if len(set(self.checks)) != len(self.checks):
            raise ValueError(f"flow {self.name!r} lists a check twice")
        recorded = [RECORDS[s] for s in self.checks if s in RECORDS]
        missing = [g for g in BASE_GATES if g not in recorded]
        if missing:
            raise ValueError(f"flow {self.name!r} leaves out {missing}; every flow needs {list(BASE_GATES)}")
        object.__setattr__(self, "extra_gates", tuple(g for g in recorded if g not in BASE_GATES))

    @property
    def gates(self) -> tuple[str, ...]:
        """Every gate a task of this flow must have passed to be accepted."""
        return BASE_GATES + self.extra_gates


FAILURES = Flow("failures", "ingest", (
    "gate_oracle", "gate_initial", "write_wrong_solutions", "gate_coverage", "gate_hack", "gate_leak",
    "difficulty", "blind_judge"))

GRAPH = Flow("graph", "read_sources", (
    "gate_requirements", "gate_oracle", "gate_initial", "write_wrong_solutions", "gate_coverage", "gate_solutions",
    "gate_hack", "gate_leak", "measure"),
    oracle_repeats=10, hackers=("blind", "sees_tests"), hack_fix_rounds=3,
    measure=("weak_solver", "mid_solver", "frontier_solver"), confirm_hacks=True)

FLOWS: dict[str, Flow] = {f.name: f for f in (FAILURES, GRAPH)}

# steps that have nothing to do for some tasks: {step: a test on the task's fields}
SKIP = {"write_wrong_solutions": lambda inp: bool(inp.get("wrong_set_id"))}    # a tests-only child keeps its list


def flow_of(inp: Mapping[str, Any], flows: Mapping[str, Flow] = FLOWS) -> Flow:
    """The flow a task belongs to. Tasks from before there were two flows carry no name."""
    return flows[inp.get("flow", "failures")]


def next_step(flow: Flow, step: str, inp: Mapping[str, Any]) -> str:
    at = flow.checks.index(step) + 1
    while SKIP.get(flow.checks[at], lambda _: False)(inp):
        at += 1
    return flow.checks[at]
