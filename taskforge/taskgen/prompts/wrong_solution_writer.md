Below are the instruction of a terminal task and a reference solution that follows it. Hidden tests that you cannot see will grade other solutions. We want to know whether those tests check everything the instruction asks for, so we need wrong solutions: copies of the reference solution that each break ONE rule of the instruction and do everything else right. Each one is run against the hidden tests. If the tests pass it, they do not check that rule.

INSTRUCTION
$instruction

REFERENCE SOLUTION (path -> content)
$solution

STARTING WORKSPACE, copied to /app before the solution runs (path -> content)
$workspace

Go through the instruction sentence by sentence.

1. wrong_solutions: for every rule, at least one; for a rule with several parts (a limit, an order, a default, an error case, "any letter case", "ignore blank lines"), one for each part. Prefer mistakes that a hurried programmer really makes over sabotage. Each entry has
   - id: a short name of letters, digits and underscores that says what is wrong
   - quote: the exact words of the instruction that it breaks, copied character by character
   - patch: edits of the reference solution, each with path, old and new. "old" must occur exactly once in that file. The result must still run.
   - probe: a bash script that shows the difference. It runs in /app after the solution has been built there, as an ordinary user, without network, with an empty /tmp, for at most $probe_seconds seconds. It creates the input it needs under /tmp, uses the finished program or files, and prints the result to standard output. It must print the same text every time for the reference solution and another text for the wrong one.
   Print only what the instruction decides. Leave out the wording of error messages, times, temporary paths, and any order or format that the instruction leaves open: a different but correct solution must print exactly the same. When the rule is about an exit status, print the status.
2. variants: 2 to 5 edits of the reference solution that change only something the instruction leaves open, so that the result is still fully correct. Each entry has id, why (one sentence: what the instruction leaves open) and patch.
3. unchecked: every other sentence of the instruction, as {"quote", "why"}: background that states no rule, or a rule that cannot be shown broken from outside.

"helpers" is optional bash text (functions, a shared input file) that is placed in front of every probe, so that the probes stay short.

Reply with only a JSON object:
{"helpers": "...", "wrong_solutions": [{"id": "...", "quote": "...", "patch": [{"path": "solution/solve.sh", "old": "...", "new": "..."}], "probe": "..."}], "variants": [{"id": "...", "why": "...", "patch": [{"path": "solution/solve.sh", "old": "...", "new": "..."}]}], "unchecked": [{"quote": "...", "why": "..."}]}
