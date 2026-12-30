The hidden tests of a terminal task do not match its instruction. Change only files under tests/ so that they do.

INSTRUCTION
$instruction

CURRENT TESTS (path -> content)
$tests

WRONG SOLUTIONS THAT PASSED THE TESTS
Each one breaks the quoted rule. "probe" is a script that shows it, with what the reference solution and the wrong solution print.
$missed

CORRECT SOLUTIONS THAT THE TESTS FAILED
Each one changes only something the instruction leaves open, or is the complete result ("files") of another solver that was judged correct.
$rejected

- For each wrong solution, add a check of the quoted rule itself, with inputs of your own. The check should fail any program that breaks the rule, not only this one.
- For each correct solution that failed, relax the check so that it accepts everything the instruction allows, and still fails what the instruction forbids.
- Do not add requirements that the instruction does not state, and keep every check the tests already make.
- If the instruction does not really decide a point, do not write a check for it. Put its id under "disputed" with the reason; a person will look at it.

Reply with only a JSON object containing the test files you change, each with its full new text:
{"files": {"tests/test_outputs.py": "..."}, "disputed": [{"id": "...", "why": "..."}]}
