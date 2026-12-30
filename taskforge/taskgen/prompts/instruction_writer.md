Write the instruction of an assignment for a coding agent. The environment and the hidden tests exist already.

GOAL
$goal

DELIVERABLES (their paths and formats must be in the instruction)
$deliverables

STATE THESE (nothing in the files says them)
$told

DO NOT STATE THESE (the solver has to find them in the files, and that is the work)
$found_out

THE SOLVER'S STARTING FILES (path -> content)
$files

Write it the way a colleague who needs the result would write it: what they have, what they want, where to put it. At most $max_words words. Do not list steps, do not warn about traps, do not say that some files are misleading. Name a file only if a person would name it when asking. Do not mention tests or grading.

It must not resemble any of these existing instructions in its opening, its order of paragraphs or its closing:
$unlike

PROBLEMS WITH THE LAST VERSION
$problems

Reply with only a JSON object. "states" maps every id under STATE THESE to the sentence of your instruction that says it, copied character by character:
{"instruction": "...", "states": {"r1": "..."}}
