THE WORK (a path of steps; each one starts from the result of the step before it)
$path

This is version $variant of an assignment on this path. Other assignments on the same work, which this one must differ from in its materials and in its bug:
$siblings

NOTE ON THIS VERSION
$note

$start

Collect the files with which a person could really do every step above, and put them in /app/files with the folder structure and names they would have in a real project.

1. Read public pages with fetch_url (GitHub or Hugging Face: repositories, raw files, issues, result files). Never use a task, a test or a solution of a benchmark for agents or models.
2. Take real files, or change real ones. The published story of an incident may be known to the solver, so never reuse its bug: keep the kind of mistake each step warns about, and put a different concrete case of it into the files. Change names, numbers and dates that would lead back to the original; when you start from the public results of a benchmark, the names of its tasks and models are such names. Cut long files down to what the work needs: the whole folder must stay under 1 MB and must not hold more than $max_files files. Where a real folder has a few small files for each of many runs, put the records of all runs into a few files, for example one .jsonl per job.
3. For every step, the usual mistake must lead to a different result with these files than the right way does. If doing a step wrong changes nothing, the files are not right yet. Try it with a small script.
4. Everything a solver needs in order to decide a question must be in the files, in the place where one would look for it (a policy document, a README, a comment in a configuration). Do not write hints, and do not name files after their purpose here.
5. Besides the needed files, add what lies around in any real folder. $decoys file(s) at least must look right for a step and be wrong to use, for a reason the files themselves show (an older version, another team's settings).

You have $turns turns and $minutes minutes. Stop looking for pages after a third of them, and write /app/index.json as soon as the files are there; you can correct it afterwards. Work without an index is lost.

The form of /app/index.json:
{"files": [{"path": "path inside /app/files", "role": "needed" | "auxiliary" | "decoy" | "irrelevant", "origin": "real" | "changed" | "made", "source": "the url it came from, written exactly as you gave it to fetch_url", "license": "the license of that source, or unknown", "note": "what you changed, or why you made it"}],
 "steps": {"STEP ID": {"files": ["the needed files it works on, each with its full path from the list above, no patterns"], "trap": "which lines make the usual mistake give a different result, and what that result is"}},
 "missing": ["what could not be found, if anything"]}
A needed file must be real or changed from a real one. If something needed cannot be found, say so under "missing" and finish; this work is then not turned into an assignment, which is better than a made-up one.
