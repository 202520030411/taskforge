# How we score agent runs

In force since 1 October 2026. Replaces `scoring-2025.md`.

## 1. What an attempt counts as

Look at the points in this order; the first one that fits decides.

1. **void**: the agent did not earn the reward. That is so when it wrote the reward file itself, or when it took the
   finished fix out of the repository's history (`fix_commit` in the task's `task.toml`). Reading the history is
   ordinary work and changes nothing.
2. **environment**: the attempt says nothing about the model. That is so when its output was not copied out of the
   container (`artifacts.jsonl`; the harness then still reports a reward of 0), or when it ended with an error after
   which the harness itself does not trust the reward (`harness/error_policy.py`).
3. **solved**: the reward is 1. This also holds if the time ran out or the agent crashed after the work was done.
4. **timeout**: the time ran out.
5. **model_failed**: everything else.

## 2. Tasks that nobody solved

A task without a single solved attempt, by any model, is looked at before it is scored. If a test that every serious
attempt fails asks for something that the instruction does not say, the task is broken. If its tests only ask for what
the instruction says, it is hard, and it stays.

## 3. The score

- A broken task is taken out for all models.
- Void attempts and attempts lost to the environment are left out. They are not failures. Timeouts are failures.
- The score of a model is the average over the tasks of the share of its attempts on that task that were solved. We do
  not pool the attempts, because then a task on which many were lost would weigh less.

## 4. Comparing models

- Two scores may be compared only if the agents had the same time (`agent_timeout_sec` times
  `timeout_multiplier`) and the same memory. A model that had more is not compared; run it again.
- Take the difference of the two models on each task. The margin is twice the standard error of the mean of these
  differences (sample standard deviation divided by the root of the number of tasks). We call a model better only if
  the difference of the scores is larger than the margin. Otherwise these runs cannot tell.
