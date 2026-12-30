REQUIREMENTS TABLE
$table

The solver's starting files are in /app. $start

NOTE
$note

You have $turns turns and $minutes minutes. Have a complete first version after half of them.

Write into /home/agent/tests/
- test_outputs.py, with the standard library and pytest only. It is started with
    cd /tests && python3 -I -m pytest -q -p no:cacheprovider --rootdir=/tests test_outputs.py
  and runs as an ordinary user in a fresh container that receives only the solver's /app, and must finish within 60 seconds.
- inputs/: the tests' own copies of starting files, each under the path it has in /app (inputs/runs/a.json is a copy of /app/runs/a.json). Find them with Path(__file__).parent, because the tests run from another folder later. Other data files go next to test_outputs.py.

Rules
- The name of every test says which requirement it checks: test_r3_... checks r3. Every requirement needs at least one test that fails when only that requirement is broken, and there are no tests for anything else.
- Check the values in the deliverables, not only that a file exists. Compare numbers with a tolerance that fits the rounding the table asks for.
- Accept every result the table allows: another order, extra fields, other wording, unless the table decides it.
- Work out expected values with your own code from the files in /app, here and now, and write them into the tests, or compute them in the test from the copies in inputs/. Do not let a test trust an input file in /app that the solver could have changed.
- Do not ask for anything the table does not state. If a row cannot be tested, test the part that can be.
