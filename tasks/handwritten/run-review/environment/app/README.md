# Agent evaluation, November

- `runs/` one folder per job, as the harness left it: `job.json` (settings), `attempts.jsonl` (one result per attempt),
  `artifacts.jsonl` (what was copied out of the container), `tests.jsonl` (the tests' names per attempt), `commands.log`
  (the shell commands of every attempt)
- `tasks/` the twelve tasks: instruction, settings, hidden tests
- `harness/` the part of the harness that says what an error means
- `docs/` how we score
