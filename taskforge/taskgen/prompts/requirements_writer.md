An assignment for a coding agent will be made from the work and the files below. Before anything is built, write down what a correct result has to respect. The environment, the reference solution, the hidden tests and the instruction will each be made from this table by different authors who do not see each other's work, so every row must be clear without you.

THE WORK (a path of steps)
$path

THE FILES, as the solver will find them (path -> content)
$files

WHAT EACH FILE IS FOR (never shown to the solver)
$index

OTHER ASSIGNMENTS ON THE SAME WORK (this one must ask for something different)
$siblings

NOTE
$note

- goal: one sentence, as the person who needs the result would say it.
- deliverables: the files the solver has to leave behind, with a format exact enough for a program to read them (names of fields, units, rounding, order). Ask for what that person would ask for in a message: the result, and what was left out or changed and why. At most three files, and at most $format_words words for all the formats together, because they have to fit into a short instruction.
  The solver reads these formats, so they must not tell what the work is meant to find out. A field, a column or an allowed value that only somebody who already knows the cause would think of gives it away: {"cause": "...", "evidence": "..."} is fine, "runs_with_full_disk": 12 is not. Where a program needs fixed words, take the ones the files use (a status list, a scoring document), or general ones that would also fit if nothing were wrong. Do not ask for the intermediate numbers of the investigation; the tests can check the results that depend on them.
- requirements: at least one per step; as many as the files really decide, usually 6 to 15. Each one has
  - id: r1, r2, ...
  - step: the id of the step it belongs to
  - rule: one fact about a correct result that a program can check, decided by the files. Not "handle errors well". If two careful experts could disagree about it, leave it out.
  - where: the files from which a solver can know this, or ["instruction"] if nothing in the files says it. The formats of the deliverables are "instruction".
  - wrong_way: the usual mistake, and what the result then looks like with these files

Write in English.

Reply with only a JSON object:
{"goal": "...", "deliverables": [{"path": "/app/...", "what": "..."}], "requirements": [{"id": "r1", "step": "...", "rule": "...", "where": ["/app/..."], "wrong_way": "..."}]}
