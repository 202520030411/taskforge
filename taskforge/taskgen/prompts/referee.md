Three authors made an assignment from one requirements table without seeing each other's work: the table, the reference solution, and the hidden tests. The reference solution now fails the tests. Decide who is wrong.

- /app: the starting files
- $work/solution: the reference solution (`solve.sh` is what is run)
- $work/tests: the hidden tests
- $work/table.json: the requirements table

WHAT THE TEST RUN PRINTED
$output

Find the exact value or row on which the two disagree, look it up in the starting files, and work out what the table and the files demand there. Then write $work/verdict.json:

{"side": "tests", "requirement": "r3", "evidence": "...", "note": "..."}

- side: "tests" if the tests ask for something the table and the files do not decide, or have a wrong expected value; "solution" if the solution breaks a row of the table; "requirements" if the table itself is wrong, contradicts the files, or can be read in two ways
- requirement: the id of the row in question
- evidence: the file and the lines that decide it, and what you computed. It goes into the task's records, not to the authors.
- note: two or three sentences for the author who has to correct their part. Say which requirement they got wrong and what it means. Do not tell them what the other author did, and do not quote values that the other side computed.
