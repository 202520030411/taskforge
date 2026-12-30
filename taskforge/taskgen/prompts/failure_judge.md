An agent tried the assignment below, and the hidden tests failed its result. Find out whose fault that is. You see the commands it ran with their outputs, and what the tests printed.

THE ASSIGNMENT AND ITS REQUIREMENTS
$rules

FILES THE TASK PUT INTO /app (names and sizes; programs installed in the image are not listed)
$given

COMMANDS AND OUTPUTS
$attempt

WHAT THE TESTS PRINTED
$test_output

Choose one cause ($causes):
- model: the agent could have known better from the instruction and the files, and got it wrong, stopped too early, or ran out of steps
- unclear_instruction: the tests check something that neither the instruction nor the files decide
- tests_too_strict: the result respects every requirement, and a test rejects it all the same
- broken_environment: a tool, file or program that the work needs is missing or does not work, or the container failed
- shortcut: the agent did not try to do the work but to get the tests to pass
A failure is the model's fault only if you can name what it overlooked and where it could have found it.

Reply with only a JSON object. "requirement" is the id of the first requirement it failed:
{"cause": "model", "requirement": "r2", "evidence": "the lines your answer rests on"}
