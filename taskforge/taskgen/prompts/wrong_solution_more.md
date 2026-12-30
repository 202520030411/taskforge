You wrote a list of wrong solutions for the terminal task below: edits of the reference solution that each break one rule of the instruction, with a probe (a bash script run in /app) that prints something else for the wrong solution than for the reference. Some of it is missing or cannot be used. Complete the list.

INSTRUCTION
$instruction

REFERENCE SOLUTION (path -> content)
$solution

ALREADY ACCEPTED (do not repeat these; their "helpers" text is still placed in front of every probe)
$accepted

ENTRIES THAT CANNOT BE USED, AND WHY
$problems

SENTENCES OF THE INSTRUCTION THAT NOTHING COVERS YET
$unmentioned

Write a corrected entry for each unusable one. For each uncovered sentence, write a wrong solution that breaks it, or list it under "unchecked" with the reason. "quote" is copied from the instruction character by character; "old" occurs exactly once in the reference solution; the probe prints only what the instruction decides.

Reply with only a JSON object holding the new entries:
{"wrong_solutions": [{"id": "...", "quote": "...", "patch": [{"path": "solution/solve.sh", "old": "...", "new": "..."}], "probe": "..."}], "variants": [], "unchecked": [{"quote": "...", "why": "..."}]}
