"""Workflow settings. Defaults follow the spec's suggested values (DESIGN.md section 12.4)."""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, model_validator

from ..core.gateway.types import Route
from .flows import AcceptRule

OPUS = "anthropic/claude-opus-5-5"
QWEN = "openrouter/qwen/qwen3-coder-30b-a3b-instruct"
SONNET = "anthropic/claude-sonnet-5-5"
DEEPSEEK = "openrouter/deepseek/deepseek-v4.1-flash-1214"
GLM = "openrouter/z-ai/glm-5.3-flash"

# The engine treats a step still running after its timeout_s as stuck: it stops renewing the lease and
# another worker runs the step again while the first copy keeps going and keeps calling models (D-044).
# So a step that drives an agent loop must outlast the loop's time budget, plus one more turn that may
# start just before the budget runs out (a model call, up to 900 s on the Anthropic client, and a shell
# command, up to 150 s), the grading after it (up to 420 s) and the probes of a passing run (up to 300 s:
# no new container after PASS_CHECK_S, and the last one may take 124 s plus its start).
AGENT_STEP_TIMEOUT_S = 3600.0
AGENT_STEP_SLACK_S = 1800.0
PASS_CHECK_S = 150.0
# The authors of the graph flow (collector, builder, test writer) work in one container for all their rounds. A
# container removes itself after an hour, so their loops together must end well before that. The hack gate of that
# flow runs two hackers one after the other and needs the same time.
BUILD_STEP_TIMEOUT_S = 5400.0
AUTHOR_LOOPS_S = 2700.0

# Where the authors work before the task has an image of its own.
WORKBENCH = """FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git jq curl && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir pytest==8.3.3
COPY app/ /app/
"""


class TaskgenConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    models: dict[str, str] = {
        "rubric_writer": OPUS, "rubric_scorer": OPUS, "pattern_clusterer": OPUS, "proposal_writer": OPUS,
        "task_builder": OPUS, "hacker": OPUS, "leak_checker": OPUS, "blind_judge": OPUS, "repairer": OPUS,
        "wrong_solution_writer": OPUS, "strong_solver": OPUS, "weak_solver": QWEN,
        # graph flow
        "graph_miner": OPUS, "graph_joiner": OPUS, "material_collector": OPUS, "task_designer": OPUS,
        "environment_builder": OPUS, "test_writer": OPUS, "referee": OPUS, "solution_judge": OPUS,
        "failure_judge": OPUS, "batch_judge": OPUS, "rule_checker": OPUS, "mid_solver": SONNET, "frontier_solver": OPUS,
    }
    solver_params: dict = {"temperature": 1.0}
    # sent with every call of a role: effort for Claude roles, sampling for the weak model, and whether
    # an agent loop asks the provider to cache the growing prompt prefix
    role_params: dict[str, dict] = {}
    max_tokens: dict[str, int] = {}
    max_pairs: int | None = None       # None = every strong/weak pair
    max_patterns: int | None = None    # cap on patterns kept at H1 (the pilot keeps one)
    strong_solver_max_steps: int = 40

    items_per_pair: int = 6
    keep_margin: float = 0.25          # strong_mean - weak_mean >= margin ...
    keep_floor: float = 0.5            # ... and strong_mean > floor
    proposals_per_pattern: int = 5
    h2_sample_per_pattern: int = 3

    builder_fix_rounds: int = 2
    hack_fix_rounds: int = 2           # R for verifier fixes
    coverage_fix_rounds: int = 2       # R for tests that miss a rule or ask for too much
    coverage_min_wrong: int = 8        # with fewer usable wrong solutions the coverage gate shows too little
    repair_rounds: int = 2             # R for difficulty repairs
    use_model_hacker: bool = True
    hacker_max_steps: int = 15
    hacker_wall_s: float = 1800.0

    n_runs: int = 5
    rollout_retries: int = 2           # a failed attempt (infrastructure) is re-run this many times before giving up
    band_low: int = 1                  # accept when band_low <= k <= n - band_low
    solver_max_steps: int = 40
    solver_wall_s: float = 1800.0

    # graph flow
    paths_per_run: int = 10
    tasks_per_job: int = 2             # at most this many tasks for the same path (the owner's decision, 2026-12-27)
    workbench: str = WORKBENCH
    author_max_steps: int = 60
    author_wall_s: float = 1200.0
    author_fix_rounds: int = 1         # an author's second try after a program found problems
    allow_made_materials: bool = False # may a file that a step works on be written by a model?
    referee_max_steps: int = 20
    referee_wall_s: float = 900.0      # one more try after an unusable verdict fits into AGENT_STEP_TIMEOUT_S
    checker_max_steps: int = 30
    checker_wall_s: float = 900.0
    rule_rounds: int = 1               # corrections of rows that nothing decides; what is still undecided then is dropped
    settle_rounds: int = 4             # disagreements between tests and reference solution before giving up
    rebuild_rounds: int = 1            # new materials after a step turned out to make no difference
    move_rounds: int = 2               # changes of difficulty
    max_decoys: int = 3
    instruction_max_words: int = 250
    instruction_rewrites: int = 3      # new wordings when an instruction looks like an existing one, then the path ends
    solution_attempts: int = 5         # strong attempts from the instruction alone; once more if too few are right
    min_solutions: int = 2             # different correct results the tests must accept
    task_fault_runs: int = 2           # this many attempts that failed because of the task send it to a person
    measure_all: bool = True           # False: only the model that the accept rule looks at is measured
    accept: AcceptRule | None = None   # which solve rate is wanted; None: the flow's own rule (flows.py)

    h4_sample_rate: float = 0.2
    h5_sample_per_task: int = 1

    @model_validator(mode="after")
    def _agent_budgets_fit_the_step_timeout(self) -> "TaskgenConfig":
        for name in ("solver_wall_s", "hacker_wall_s"):
            wall = getattr(self, name)
            if wall + AGENT_STEP_SLACK_S > AGENT_STEP_TIMEOUT_S:
                raise ValueError(f"{name} = {wall:g} s leaves less than {AGENT_STEP_SLACK_S:g} s before the agent "
                                 f"steps' timeout of {AGENT_STEP_TIMEOUT_S:g} s, so a long attempt would run twice")
        loops = (self.author_fix_rounds + 1) * self.author_wall_s
        if loops > AUTHOR_LOOPS_S:
            raise ValueError(f"an author may work for {loops:g} s, longer than its container is sure to live")
        return self


SILICONFLOW = "siliconflow/fp8"
BEDROCK = "amazon-bedrock/us-west-2"
HOST_PRICES = {SILICONFLOW: (0.07, 0.28), BEDROCK: (0.15, 0.60)}      # dollars per million tokens, in / out
# Open-weight models that write and check tasks: each is pinned to one host (prices of 2026-12-29).
ROUTES = {DEEPSEEK.split("/", 1)[1]: Route("deepinfra/fp8", 0.098, 0.294, thinks=True),
          GLM.split("/", 1)[1]: Route("z-ai/fp8", 0.15, 0.50, thinks=True)}

# The P3 pilot (approved 2026-11-16): 10 proposals for one pattern, one repair round, Hacker <= 10 turns.
PILOT = TaskgenConfig(
    proposals_per_pattern=10,
    repair_rounds=1,
    hacker_max_steps=10,
    strong_solver_max_steps=25,
    max_patterns=1,
    solver_params={"temperature": 0.7, "top_p": 0.8, "top_k": 20},    # Qwen3-Coder's recommended sampling
    role_params={
        "rubric_writer": {"effort": "medium"}, "rubric_scorer": {"effort": "low"},
        "pattern_clusterer": {"effort": "medium"}, "proposal_writer": {"effort": "medium"},
        "task_builder": {"effort": "high"}, "hacker": {"effort": "low", "cache": True},
        "leak_checker": {"effort": "low"}, "blind_judge": {"effort": "medium"}, "repairer": {"effort": "high"},
        "strong_solver": {"effort": "medium", "cache": True}, "wrong_solution_writer": {"effort": "medium"},
        # graph flow; the three authors work in long loops, so their growing prompt is cached
        "graph_miner": {"effort": "medium"}, "graph_joiner": {"effort": "high"}, "task_designer": {"effort": "high"},
        "material_collector": {"effort": "medium", "cache": True}, "environment_builder": {"effort": "medium", "cache": True},
        "test_writer": {"effort": "medium", "cache": True}, "referee": {"effort": "medium", "cache": True}, "rule_checker": {"effort": "medium", "cache": True},
        "solution_judge": {"effort": "medium"}, "failure_judge": {"effort": "medium"}, "batch_judge": {"effort": "medium"},
        "mid_solver": {"effort": "medium", "cache": True}, "frontier_solver": {"effort": "medium", "cache": True},
    },
    max_tokens={"task_builder": 64000, "repairer": 64000, "rubric_writer": 24000, "rubric_scorer": 8000,
                "wrong_solution_writer": 64000, "strong_solver": 32000, "hacker": 16000, "weak_solver": 8000,
                "graph_miner": 32000, "graph_joiner": 64000, "task_designer": 32000, "material_collector": 32000,
                "environment_builder": 32000, "test_writer": 32000, "rule_checker": 32000, "mid_solver": 32000, "frontier_solver": 32000},
)

# No frontier model (the owner's decision, 2026-12-29: a task made by Opus cost about $11). An open model writes and tries the
# tasks, and the programs' checks sort them. Only the model that decides about acceptance is measured.
OPEN = PILOT.model_copy(update={
    "models": {**{role: DEEPSEEK for role in PILOT.models}, "weak_solver": QWEN},
    "role_params": {role: {"effort": "high"} for role in PILOT.models if role != "weak_solver"},     # it knows max, high, low, none
    # its thinking counts too: with 16,000 tokens 3 of 66 judgements of an attempt ended before the answer began
    "max_tokens": {role: 8000 if role == "weak_solver" else max(PILOT.max_tokens.get(role, 0), 32000) for role in PILOT.models},
    "measure_all": False,
    "strong_solver_max_steps": 50, "hacker_max_steps": 25, "referee_max_steps": 30, "checker_max_steps": 40,    # it takes more, smaller turns
})
MODEL_SETS = {"open": OPEN, "claude": PILOT}
