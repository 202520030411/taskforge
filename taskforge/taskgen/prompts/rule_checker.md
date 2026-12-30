Hidden tests will fail every result that breaks one of the rules below. Somebody who solves the assignment never sees the rules. They only have what they are told and the files in /app. Find out for each rule whether that is enough to know it, or whether it is one author's opinion.

WHAT THE SOLVER IS TOLD
$told

THE RULES
$rules

$disputed
For every rule, first look for another result: one that breaks the rule and that a careful expert could still hand in without contradicting a sentence they were told or a line of a file. Look above all at
- a number or a list that is asked for without saying what counts: the rule fixes one way of counting, and other ways are just as sensible
- a document that supports a different result than the rule
- a limit that cuts off a result for which the files give a reason
- a decision for which the files give reasons on both sides
Then decide:
- decided: something the solver is told or a line in a file rules out every such result. A rule may take work to find, and it may be the point where most people go wrong; that does not make it an opinion. It is decided if the solver could have known better and you can show where.
- not decided: at least one other result stays defensible. That experts usually do it the author's way is not enough.

You have $turns turns and $minutes minutes. Write $work/verdict.json, with one entry for each rule:

{"rules": [{"id": "r1", "decided": true, "other": "...", "file": "/app/docs/scoring.md", "quote": "...", "why": "..."}]}

- other: the best result you found that breaks the rule, with its value, for decided rules too
- file: for a decided rule, the file whose line rules that result out, or "$instruction" if it is in what the solver is told
- quote: for a decided rule, that line or the deciding part of it, copied exactly from the file. A program looks it up there.
- why: one or two sentences: why the quote rules the other result out, or why nothing does
