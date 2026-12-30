# Evaluation machine

- The model servers are restarted on Mondays at 08:00. Do not start a job before 09:00.
- Containers that are older than two days are removed at night.
- Disk full: delete `~/jobs/*/cache` first, never `~/jobs/*/attempts.jsonl`.
