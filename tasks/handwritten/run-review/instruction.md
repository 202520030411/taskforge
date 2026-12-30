I have to tell the team tomorrow whether one of our three models, kestrel-32b, heron-70b and osprey-70b, is really the better agent. Each of them did our twelve tasks four times. What the harness left behind is in /app/runs, the tasks are in /app/tasks, and how we score is written down in /app/docs.

Please go through the runs and leave me this in /app/report:

- `/app/report/attempts.csv` with the columns model, attempt, outcome. It has one row for every attempt of the three models, also for those that do not count. The outcome is solved, model_failed, timeout, environment or void.
- `/app/report/broken_tasks.json`, a list of {"task", "test", "why"} for the tasks that should not be scored; test is the name of the test function at fault.
- `/app/report/scores.csv` with the columns model, score: all three models, as a share between 0 and 1 with at least three decimals.
- `/app/report/decision.json` with "compared" (the models that can be compared), "left_out" (a list of {"model", "why"}), "difference" (the higher score minus the lower one), "margin", and "better": the name of the better model, or null if these runs cannot tell.
