REQUIREMENTS TABLE (the solver never sees it; other authors write the tests and the instruction from it)
$table

The files collected for this assignment are already in /app/task/environment/app/, which becomes /app in the solver's container:
$files

NOTE
$note

You have $turns turns and $minutes minutes. Have a complete first version after half of them.

Write
- /app/task/environment/Dockerfile: any base image that suits the work. It must install python3 and pytest and contain the line COPY app/ /app/ . Nothing can be downloaded after the image is built.
- /app/task/environment/app/: keep the collected files as they are. Add only what the work needs to run (for example a small package a script imports). Leave no note about the assignment and no file name that tells what is expected.
- /app/task/solution/solve.sh, and helper files next to it if it needs them: does the whole work from the starting files, following every row of the table, and writes the deliverables into /app. It runs from /solution in the solver's container. It must derive its results from the files in /app and not write down values you worked out here, and it must give the same result every time.

If a row of the table contradicts the files, do not bend the files silently: follow the files' meaning, and the disagreement will show when the tests run.
