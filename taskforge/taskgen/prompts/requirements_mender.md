You wrote the table below for an assignment for a coding agent. Hidden tests will be made from it. Somebody who only had what the solver gets went through the rules and found that some of them cannot be known: another result is just as defensible.

GOAL
$goal

DELIVERABLES (the solver reads these formats)
$deliverables

ALL RULES
$rules

RULES THAT NOTHING DECIDES, each with the other result and the reason
$undecided

THE FILES THESE RULES NAME (path -> content; long ones are shortened)
$files

PROBLEMS WITH YOUR LAST ANSWER
$problems

Correct each of these rules in one of three ways:
- Say in the format of the deliverable what has to be counted or decided, so that only one result is left. Do this if the format leaves the meaning of a field open. The format must not tell what the solver is meant to find out: "the number of trials needed so that every task has three valid ones" is fine, "count the trials with a full disk" is not.
- Change the rule so that it accepts every result that can be defended and still fails the usual mistake.
- Drop the rule, if neither is possible.
Do not touch the other rules. Every step of the work needs at least one rule.

Reply with only a JSON object. "requirements" holds the changed rules in full, with their old ids; "drop" the ids of the dropped ones; "deliverables" only the ones whose format changes, with the whole new text (all formats together at most $format_words words):
{"requirements": [{"id": "r3", "rule": "...", "where": ["/app/..."], "wrong_way": "..."}], "drop": ["r5"], "deliverables": [{"path": "/app/...", "what": "..."}]}
"where" names the files the solver learns the rule from, or ["$instruction"] if the format or the instruction says it.
