"""The pure pieces of the graph flow (DESIGN.md section 12.6): paths, materials, the requirements table, the copy
check, sources, and the settings that choose a flow and an accept rule. No engine and no model."""
import copy
import json

import pytest

from taskforge.core.sandbox import FakeSandbox
from taskforge.runtime import Settings, accept_rule, with_changes
from taskforge.taskgen import graph, materials, requirements, similarity, sources
from taskforge.taskgen.agents import designer, rule_check
from taskforge.taskgen.agents.designer import _mentions
from taskforge.taskgen.agents.environment import layout_problems, try_solution
from taskforge.taskgen.agents.graph_miner import OVERLAP, PIECE, pieces
from taskforge.taskgen.config import PILOT, TaskgenConfig
from taskforge.taskgen.contamination import BenchmarkIndex, ContaminationError
from taskforge.taskgen.demo_graph import graph_file, write_graph, write_sources
from taskforge.taskgen.flows import BASE_GATES, FAILURES, GRAPH, AcceptRule, Flow, next_step
from taskforge.taskgen.graph_steps import start
from taskforge.taskgen.verify import gate_leak

G = graph.load(graph_file())
S = ("S1", "S2", "S3", "S4", "S5", "S6")
T = ("T1", "T2", "T3", "T4", "T5")


def with_arrow(change, arrow="S2"):
    """The scripted graph with one arrow changed."""
    raw = copy.deepcopy(graph_file())
    change(next(a for a in raw["arrows"] if a["id"] == arrow))
    return graph.load(raw)


# ------------------------------------------------------------------------ the graph
def test_a_graph_names_everything_that_is_missing():
    assert graph.problems(G) == []
    def broken(**fields):
        return graph.problems(with_arrow(lambda a: a.update(fields)))
    assert broken(to="nowhere") == ["arrow S2: point 'nowhere' does not exist"]
    assert broken(common_mistake=" ") == ["arrow S2: 'common_mistake' is empty"]
    assert broken(level="expert") == ["arrow S2: level 'expert' is not do, judge or define"]
    assert broken(sources=[{"id": "notes", "quote": ""}]) == ["arrow S2: no quoted source"]
    assert broken(sources=[{"id": "gone", "quote": "x"}]) == ["arrow S2: source 'gone' is not listed"]
    assert "two arrows are called 'S1'" in broken(id="S1") and broken(**{"from": []}) == ["arrow S2: starts nowhere"]
    raw = graph_file()
    raw["ends"], raw["sources"]["notes"]["license"] = [], ""
    assert set(graph.problems(graph.load(raw))) == {"no point is marked as an end (something that can be handed over)",
                                                    "source notes: no license"}
    assert graph.problems(graph.load({}))[0] == "the graph has no arrows"


def test_the_older_form_of_a_graph_file_is_read_too():
    raw = graph_file()
    raw["edges"], raw["nodes"] = raw.pop("arrows"), raw.pop("points")
    raw["edges"][0].update(level="执行", mistake_from="我补的")
    g = graph.load(raw)
    assert graph.problems(g) == [] and g["points"] == G["points"]
    assert (g["arrows"][0]["level"], g["arrows"][0]["mistake_from"], g["arrows"][1]["mistake_from"]) == ("do", "inferred", "source")


def test_striking_out_an_arrow_takes_what_only_it_used():
    g = graph.without(G, T)
    assert [a["id"] for a in g["arrows"]] == list(S) and g["ends"] == ["s4", "s5", "s6"] and len(g["points"]) == 7
    assert graph.without(G, [*S, *T])["sources"] == {}


def test_a_path_is_four_to_seven_connected_steps_to_an_end():
    assert graph.is_good(G, S[:4]) and graph.is_good(G, S)
    assert not graph.is_good(G, S[:3])                            # too short
    assert not graph.is_good(G, ("S1", "S2", "S4", "S5"))          # a gap
    assert not graph.is_good(G, ("S1", "S2", "S3", "X9"))          # no such arrow
    no_end = graph.load({**graph_file(), "ends": ["t4"]})
    assert not graph.is_good(no_end, S[:4])
    loud = copy.deepcopy(graph_file())                            # a mistake in the first half must be able to go unnoticed
    for a in loud["arrows"][:2]:
        a["silent"] = False
    assert not graph.is_good(graph.load(loud), S[:4]) and graph.is_good(graph.load(loud), S)
    assert set(graph.all_paths(G)) == {p[i:j] for p in (S, T) for i in range(6) for j in range(i + 4, len(p) + 1) if len(p[i:j]) >= 4}


def test_a_path_does_not_mix_two_situations():
    raw = graph_file()
    raw["arrows"][0]["only_if"], raw["arrows"][2]["only_if"] = "set:train", "need:eval|serve"
    assert not graph.connected(graph.load(raw), S[:4])
    raw["arrows"][2]["only_if"] = "need:train|serve"
    assert graph.connected(graph.load(raw), S[:4]) and not graph.connected(graph.load(raw), S[1:5])      # nothing set it


def test_a_path_never_comes_back_to_a_point():
    raw = graph_file()
    raw["arrows"].append({**raw["arrows"][0], "id": "BACK", "from": ["s4"], "to": "s1"})
    assert not graph.connected(graph.load(raw), ("S2", "S3", "S4", "BACK"))


@pytest.mark.parametrize("a, b, same", [(S[:4], S[:4], True), (S[:4], S[1:5], True), (S, S[1:5], True), (S[:4], S[2:], False),
                                        (S[:4], T[:4], False), (S[:4], ("S1", "S2", "S3", "X"), False)])
def test_when_two_paths_are_the_same_job(a, b, same):
    assert graph.same_job(a, b) is graph.same_job(b, a) is same


def test_two_tasks_per_job_counts_from_both_sides():
    """S1-S4 and S3-S6 are different jobs, but each is the same job as all six steps. A third path may not push any
    of the existing ones over the limit either."""
    assert graph.has_room(S[2:], [S[:4], S], 2) is False           # S would then have S1-S4 and S3-S6 beside it
    assert graph.has_room(S[2:], [S[:4]], 2) and graph.has_room(S, [S[:4]], 2)
    assert not graph.has_room(S, [S[:4], S[:5]], 2) and graph.has_room(T[:4], [S[:4], S[:5]], 2)


def test_picking_paths_spreads_over_the_graph_and_stops_when_it_is_used_up():
    for seed in map(str, range(20)):
        chosen = graph.pick(G, 9, seed=seed)
        assert chosen == graph.pick(G, 9, seed=seed) and 4 <= len(chosen) <= 6
        assert {p[0][0] for p in chosen[:2]} == {"S", "T"}         # the second one uses arrows that were not used yet
        for p in chosen:
            assert sum(graph.same_job(p, q) for q in chosen) <= 2 and graph.is_good(G, p)
    assert graph.pick(G, 5, [S[:4], S[1:5], T[:4], T]) == []
    assert all(p[0].startswith("T") for p in graph.pick(G, 1, [S[:4]], seed="1"))


def test_one_step_harder_and_one_step_easier():
    assert graph.harder(G, S[:4]) == S[:5] and graph.harder(G, S[2:]) == S[1:] and graph.harder(G, S) is None
    assert graph.easier(G, S[:5]) == S[1:5] and graph.easier(G, S[:4]) is None


def test_a_long_document_is_read_in_overlapping_pieces():
    text = "".join(chr(97 + i % 26) for i in range(2 * PIECE))
    parts = pieces(text)
    assert all(len(p) <= PIECE for p in parts) and parts[0][-OVERLAP:] == parts[1][:OVERLAP]
    assert parts[0] + "".join(p[OVERLAP:] for p in parts[1:]) == text and pieces("short") == ["short"]


# ------------------------------------------------------------------------ materials
URL = "https://github.com/example/a/blob/main/log.txt"
FILES = {"runs/a.log": "real\n", "runs/b.log": "changed\n", "old/a.log": "old\n"}


def an_index(**changed):
    rows = [{"path": "runs/a.log", "role": "needed", "origin": "real", "source": URL, "license": "MIT", "note": ""},
            {"path": "runs/b.log", "role": "needed", "origin": "changed", "source": URL, "license": "unknown", "note": "one number"},
            {"path": "old/a.log", "role": "decoy", "origin": "made", "source": "", "license": "", "note": "an older copy"}]
    rows[0].update(changed)
    return {"files": rows, "steps": {"S1": {"files": ["runs/a.log", "/runs/b.log"], "trap": "the first number"}}, "missing": []}


def missing(index, files=FILES, path=("S1",), fetched=(URL,), **kw):
    return materials.parse(index, files, path, fetched, **{"decoys": 1, **kw})[1]


def test_complete_materials_have_no_problems_and_unknown_licenses_stay_visible():
    index, problems = materials.parse(an_index(), FILES, ["S1"], [URL], decoys=1)
    assert problems == [] and index["steps"]["S1"]["files"] == ["runs/a.log", "runs/b.log"]
    assert materials.unknown_licenses(index) == ["runs/b.log"]           # a file the collector wrote needs no license


@pytest.mark.parametrize("change, says", [
    ({"source": "https://github.com/example/other"}, "was not read with fetch_url"), ({"origin": "made", "note": "x"}, "must come from a real one"),
    ({"origin": "changed"}, "'note' must say what was changed"), ({"role": "important"}, "role must be one of"),
    ({"origin": "copied"}, "origin must be one of"), ({"path": "runs/c.log"}, "is not among the files"), ({"role": "decoy"}, "name the needed files")])
def test_incomplete_materials_say_what_is_wrong(change, says):
    assert any(says in p for p in missing(an_index(**change)))


def test_materials_that_do_not_cover_the_path():
    assert missing(None) == ["index.json is missing or is not a JSON object"]
    assert any(p.startswith("step S2: name the needed files") for p in missing(an_index(), path=("S1", "S2")))
    assert missing(an_index(), {**FILES, "extra.txt": "x"}) == ["extra.txt is not listed in index.json"]
    assert missing(an_index(), decoys=2) == ["2 decoy file(s) are asked for"]
    assert missing({**an_index(), "missing": ["a training log"]}) == ["still missing: a training log"]
    assert missing(an_index(origin="made", note="x"), allow_made=True) == []
    assert any("cannot be used: canary" in p for p in missing(an_index(), refuse=lambda t: "canary" if t == "real\n" else None))


# --------------------------------------------------------------- the requirements table
IN_TASK = {
    "instruction.md": "Check the runs. Write **/app/out/report.json**, one line per run; round nothing.\n",
    "environment/Dockerfile": "FROM x\nCOPY app/ /app/\n", "environment/app/docs/rules.md": "A run without a score is not a failed run.\n",
    "tests/test_outputs.py": "def test_r1_missing():\n    open('/app/out/report.json')\n\ndef test_r2_lines():\n    pass\n",
    "solution/solve.sh": "true\n"}
REPLY = {"goal": " a  report ", "deliverables": [{"path": "/app/out/report.json", "what": "one line per run"}],
         "requirements": [{"id": "r1", "step": "S1", "rule": "a run without a score is left out", "where": ["/app/docs/rules.md"], "wrong_way": "0"},
                          {"id": "r2", "step": "S2", "rule": "one line per run", "where": ["instruction"], "wrong_way": "one per try"}]}


def a_task(stated="one line per run; round nothing.", **files):
    table, problems = requirements.parse(REPLY, ["S1", "S2"], ["/app/docs/rules.md"])
    assert problems == [] and table["goal"] == "a report"
    table["requirements"][1]["stated_as"] = stated
    return {**IN_TASK, **files, requirements.FILE: requirements.dumps(table)}


@pytest.mark.parametrize("row, says", [
    ({"id": "R1"}, "'id' must be r1, r2"), ({"id": "r2"}, "used once"), ({"step": "S9"}, "'step' must be one of"), ({"rule": ""}, "'rule' is empty"),
    ({"where": []}, "'where' must name the files"), ({"where": ["/app/none.md"]}, "do not exist"), ({"wrong_way": " "}, "'wrong_way' is empty")])
def test_a_row_of_the_table_must_be_complete(row, says):
    reply = copy.deepcopy(REPLY)
    reply["requirements"][0 if "id" not in row or row["id"] == "R1" else 1].update(row)
    if row.get("id") == "r2":
        reply["requirements"][0]["id"] = "r2"
    problems = requirements.parse(reply, ["S1", "S2"], ["/app/docs/rules.md"])[1]
    assert any(says in p for p in problems) and any("has no requirement, so nothing would check it" in p for p in problems)


def test_every_requirement_is_tested_and_every_test_required():
    assert requirements.check(a_task()) == []
    tests = "def test_r1_missing():\n    pass\n\ndef test_format():\n    pass\n\ndef test_r11_x():\n    pass\n"
    assert requirements.check(a_task(**{"tests/test_outputs.py": tests})) == [
        "requirement r2 has no test (a function called test_r2_...)",
        "test_format belongs to no requirement: call it test_<id>_... with an id of the table",
        "test_r11_x belongs to no requirement: call it test_<id>_... with an id of the table"]
    assert "is not valid Python" in requirements.check(a_task(**{"tests/test_outputs.py": "def test_r1(:\n"}))[0]
    assert requirements.check(IN_TASK) == ["requirements.json is missing"]


def test_whatever_is_tested_can_be_found_out():
    assert "should be stated in the instruction" in requirements.check(a_task(stated="one row per run"))[0]
    gone = {k: v for k, v in a_task().items() if not k.endswith("rules.md")}
    assert requirements.check(gone) == ["requirement r1 is learned from /app/docs/rules.md, which is not in the workspace"]
    secret = {"tests/test_outputs.py": IN_TASK["tests/test_outputs.py"] + "P = '/app/out/index.csv'\nD = '/app/docs'\n"}
    assert requirements.check(a_task(**secret)) == [
        "the tests use /app/out/index.csv, which is neither in the workspace nor mentioned anywhere"]


def test_a_rewritten_instruction_keeps_its_rows_or_asks():
    def after(instruction):
        return requirements.table_of(requirements.restate(a_task(**{"instruction.md": instruction})))["requirements"][1]["stated_as"]
    assert after("Hello. /app/out/report.json gets one line per run. Round nothing.\n") == "/app/out/report.json gets one line per run."
    assert after(IN_TASK["instruction.md"]) == "one line per run; round nothing."                        # nothing changed
    assert after("Something entirely different.\n") == "one line per run; round nothing."                # the gate will ask
    assert requirements.restate(IN_TASK) == IN_TASK                                                       # the other flow has no table


# ---------------------------------------------------------------------- the copy check
A = ("Our team kept the logs of 40 runs in /data/logs. Read every log, drop the runs that stopped before step 100, and write "
     "/app/out/kept.csv with one row for each run that is left. Sort the rows by the final loss and leave the header out.")
B = ("The two services disagree about who may log in. Find out which configuration wins, explain the order in which the files are "
     "read, and correct the one that is wrong. Do not touch the service that is already right, and note your reason in REASON.md.")


def test_a_renamed_copy_is_a_copy():
    renamed = A.replace("40", "17").replace("/data/logs", "/srv/runs").replace("100", "2000").replace("kept.csv", "table.txt")
    assert similarity.copy_score(A, renamed) >= 0.9 and similarity.copy_score(A, B) == 0.0 and similarity.copy_score("", A) == 0.0
    assert similarity.alike(renamed, {"b": B, "a": A}) == [("a", similarity.copy_score(renamed, A))] and similarity.alike(A, {}) == []
    assert [(p["a"], p["b"]) for p in similarity.copies({"a": A, "b": B, "c": renamed})] == [("a", "c")]


def test_the_same_steps_in_other_words_and_in_order():
    ours = ["drop the runs that never started", "merge repeated submissions", "compute the share per model", "rank the models"]
    theirs = ["remove runs that never started", "install the tool", "merge the repeated submissions into one", "share per model is computed"]
    assert similarity.steps_score(ours, theirs) == 0.75 and similarity.steps_score(ours, list(reversed(theirs))) < 0.5
    assert similarity.steps_score(ours, []) == 0.0


def test_a_benchmark_is_compared_by_text_and_by_steps_when_somebody_wrote_them_down(tmp_path):
    for name, text in (("one", A), ("two", B)):
        (tmp_path / name / "item").mkdir(parents=True)
        (tmp_path / name / "item" / "instruction.md").write_text(text)
    both = BenchmarkIndex.from_dirs([tmp_path / "one", tmp_path / "two"])
    assert both.check(A).status == both.check(B).status == "OVERLAP" and both.check("nothing of the kind is here at all").status == "CLEAN"
    assert both.check_steps(["x"]) is None                                 # not compared is not the same as clean
    (tmp_path / "two" / "steps.json").write_text(json.dumps({"item": ["read the files", "find the winning configuration", "correct it"]}))
    both = BenchmarkIndex.from_dirs([tmp_path / "one", tmp_path / "two"])
    assert both.check_steps(["read the files", "find which configuration wins", "correct the wrong one"]).status in ("GREY", "CLEAN")
    assert both.check_steps(["read the files", "find the winning configuration", "correct it"]).status == "GREY"
    (tmp_path / "empty").mkdir()
    with pytest.raises(ContaminationError):
        BenchmarkIndex.from_dirs([tmp_path / "one", tmp_path / "empty"])


# --------------------------------------------------------------------------- sources
def test_a_folder_of_documents_needs_a_license_and_stays_in_the_folder(tmp_path):
    folder = write_sources(tmp_path / "docs")
    docs = sources.load_folder(folder)
    assert [d["source_id"] for d in docs] == ["notes_S", "notes_T", "copied"] and docs[2]["license"] == "unconfirmed"
    listed = json.loads((folder / "sources.json").read_text())
    for change, says in (({"license": ""}, "no license"), ({"file": "../secret.md"}, "outside the folder")):
        (tmp_path / "secret.md").write_text("x")
        (folder / "sources.json").write_text(json.dumps({"notes_S": {**listed["notes_S"], **change}}))
        with pytest.raises(sources.SourceError, match=says):
            sources.load_folder(folder)


@pytest.mark.parametrize("url", ["http://github.com/a", "https://example.com/a", "https://github.com.example.com/a", "file:///etc/hosts",
                                 "https://user@github.com/a", "https://github.com:8443/a", "https://169.254.169.254/latest"])
def test_only_listed_hosts_can_be_read(url):
    with pytest.raises(sources.SourceError, match="only https pages of"):
        sources.WebFetcher()._check(url)
    sources.WebFetcher()._check("https://raw.githubusercontent.com/a/b/main/c.txt")


# ------------------------------------------------------------- checks inside the authors
def test_copies_of_the_starting_files_under_inputs_are_not_a_leak():
    log = "a line of the log that is long enough to be looked at\n" * 3
    task = {**IN_TASK, "environment/app/runs/a.log": log}
    assert gate_leak({**task, "tests/inputs/runs/a.log": log}).passed
    for other in ("tests/a.log", "tests/inputs/other.log"):
        assert gate_leak({**task, other: log}).reasons == ("hidden_test_in_workspace",)


def test_a_builder_hears_when_a_starting_file_is_already_the_answer():
    table = {"deliverables": [{"path": "/app/out.txt", "what": "x"}], "requirements": [{"where": ["/app/a.txt"]}]}
    answer = "the finished table with every number in its place\n"
    files = {"environment/Dockerfile": "FROM x\nCOPY app/ /app/\n", "environment/app/a.txt": "raw\n", "solution/solve.sh": "true\n",
             "solution/files/out.txt": answer}
    assert layout_problems(files, table, ["a.txt"]) == [] and try_solution(FakeSandbox(), files, table)[0] == []
    given = {**files, "environment/app/old/table.txt": answer.replace(" ", "  ")}
    assert try_solution(FakeSandbox(), given, table)[0] == ["the starting file old/table.txt already is the finished /app/out.txt"]
    problems = layout_problems({**files, "environment/app/expected_a.txt": "", "tests/x.py": ""}, table, ["a.txt", "b.txt"])
    assert len(problems) == 3 and any("tells the solver something" in p for p in problems)


# ----------------------------------------------------------------- settings and starting a run
def test_accept_rules_from_the_environment():
    assert accept_rule("") is None and accept_rule("train:mid_solver:2") == AcceptRule("train", "mid_solver", low=2)
    assert accept_rule("eval:frontier_solver:0.3") == AcceptRule("eval", "frontier_solver", max_rate=0.3)
    for bad in ("train", "eval:strong_solver:0.5", "exam:weak_solver:1"):
        with pytest.raises(SystemExit):
            accept_rule(bad)


def test_settings_can_be_changed_from_the_environment():
    def of(**env):
        return with_changes(PILOT, Settings.from_env(env))
    assert of() == PILOT
    changed = of(TASKFORGE_CONFIG='{"move_rounds": 0}', TASKFORGE_ACCEPT="eval:mid_solver:0.4")
    assert (changed.move_rounds, changed.accept) == (0, AcceptRule("eval", "mid_solver", max_rate=0.4))
    assert changed.model_copy(update={"move_rounds": PILOT.move_rounds, "accept": None}) == PILOT
    with pytest.raises(SystemExit):
        of(TASKFORGE_CONFIG='{"move_round": 0}')
    with pytest.raises(ValueError):
        of(TASKFORGE_CONFIG='{"solver_wall_s": 99999}')


def test_the_paid_profile_knows_every_role_of_both_flows():
    roles = set(TaskgenConfig().models)
    assert set(PILOT.max_tokens) <= roles and set(PILOT.role_params) <= roles
    assert roles - set(PILOT.role_params) == {"weak_solver"}               # its sampling is in solver_params
    assert all("fable" not in m for m in PILOT.models.values())


def test_the_open_set_cannot_spend_anything_at_anthropic():
    from taskforge.runtime import Settings, model_set, real_providers, with_changes
    from taskforge.taskgen.config import OPEN, OPUS, QWEN, ROUTES
    assert Settings.from_env({}).models == "open" and model_set("claude") == PILOT
    assert set(OPEN.models) == set(PILOT.models) and OPEN.models["weak_solver"] == QWEN and not OPEN.measure_all
    assert {m.split("/", 1)[1] for r, m in OPEN.models.items() if r != "weak_solver"} <= set(ROUTES)
    keys = {"ANTHROPIC_API_KEY": "a", "OPENROUTER_API_KEY": "b"}
    assert set(real_providers(OPEN.models.values(), keys)) == {"openrouter"}
    one = with_changes(OPEN, Settings.from_env({"TASKFORGE_CONFIG": json.dumps({"models": {"solution_judge": OPUS}})}))
    assert one.models == {**OPEN.models, "solution_judge": OPUS}           # the other roles stay as they are
    assert set(real_providers(one.models.values(), keys)) == {"anthropic", "openrouter"}
    with pytest.raises(SystemExit):
        real_providers(one.models.values(), {"OPENROUTER_API_KEY": "b"})
    with pytest.raises(SystemExit):
        model_set("fable")


def test_a_flow_cannot_leave_out_a_gate():
    with pytest.raises(ValueError, match="leaves out"):
        Flow("short", "x", tuple(c for c in GRAPH.checks if c != "gate_leak"))
    assert set(BASE_GATES) < set(GRAPH.gates) and FAILURES.gates == BASE_GATES
    assert next_step(GRAPH, "gate_initial", {}) == "write_wrong_solutions"
    assert next_step(GRAPH, "gate_initial", {"wrong_set_id": "x"}) == "gate_coverage"


def test_a_run_of_the_graph_flow_starts_from_exactly_one_thing(tmp_path):
    path = str(write_graph(tmp_path))
    assert start(graph_file=path, n=3)[0] == "read_sources" and start(graph_id="workflow_graph:x")[0] == "make_tasks"
    assert start(folder=str(tmp_path), domain="d")[1]["domain"] == "d"
    for kw, says in (({}, "give one of"), ({"graph_file": path, "graph_id": "x"}, "give one of"), ({"folder": "x"}, "need a domain"),
                     ({"graph_file": path, "paths": [["S1", "S9"]]}, "not a path that can be used: S1 S9")):
        with pytest.raises(ValueError, match=says):
            start(**kw)
    (tmp_path / "bad.json").write_text(json.dumps({**graph_file(), "ends": []}))
    with pytest.raises(ValueError, match="no point is marked as an end"):
        start(graph_file=str(tmp_path / "bad.json"))


# -------------------------------------------------------------- what a judge is shown
def test_long_files_are_shortened_and_no_file_is_missing():
    from taskforge.taskgen.coverage import dumps
    given = {"a.log": "x\n" * 40_000, "b.log": "first\n" + "y" * 50_000 + "\nlast", "notes/z.md": "Ask Kim about the 0.223.\n", "gone.txt": None}
    text = dumps(given, 10_000)
    shown = json.loads(text)
    assert len(text) <= 10_000 and list(shown) == list(given)
    assert shown["notes/z.md"] == given["notes/z.md"] and shown["gone.txt"] is None                # short, and last: still whole
    assert shown["b.log"].startswith("first") and shown["b.log"].endswith("last") and "characters of this file are left out" in shown["b.log"]
    assert dumps({"a": "b"}, 100) == json.dumps({"a": "b"}, indent=1)
    assert "cut here" in dumps({f"f{i}": "x" * 500 for i in range(300)}, 10_000)                  # too many files for a share each


def test_a_referee_without_a_usable_verdict_is_asked_once_more():
    from taskforge.core.errors import ModelOutputError
    from taskforge.core.gateway import FakeProvider, Gateway, PromptRegistry, tool_reply
    from taskforge.core.sandbox import FakeSandbox
    from taskforge.core.scope import CallScope
    from taskforge.cli import _Cap
    from taskforge.taskgen.agents import tester
    from taskforge.taskgen.agents.llm import RoleLLM
    from taskforge.taskgen.config import TaskgenConfig
    from taskforge.taskgen.workflow import PROMPTS_DIR
    task = {"environment/Dockerfile": "FROM x\nCOPY app/ /app/\n", "environment/app/a.txt": "1\n", "tests/test_outputs.py": "def test_r1(): pass\n", "solution/solve.sh": "true\n"}

    def settle(*verdicts):
        said, n = list(verdicts), iter(range(1, 100))
        def script(role, request):
            if request.messages[-1]["role"] == "user":              # a new assignment: write the next verdict
                return tool_reply(("write_file", {"path": "/home/agent/dispute/verdict.json", "content": said.pop(0)}))
            return tool_reply(("finish", {}))
        llm = RoleLLM(Gateway({"anthropic": FakeProvider(script)}, budget=_Cap(1)), PromptRegistry(PROMPTS_DIR), TaskgenConfig().models,
                      lambda: CallScope("r", "r", "r/x", next(n)))
        return tester.referee(llm, FakeSandbox(), task, {"requirements": []}, "FAILED test_r1", max_steps=5, wall_s=60)
    good = '{"side": "solution", "requirement": "r1", "evidence": "a.txt says 1", "note": "Read it again."}'
    assert settle(good) == ("solution", "r1", "Read it again.", "a.txt says 1")
    assert settle('{"side": "nobody", "note": "x"}', good)[0] == "solution" and settle("I think", good)[0] == "solution"
    with pytest.raises(ModelOutputError, match="no usable verdict"):
        settle("I think", "I still think")


# --------------------------------------------------------------------- found by the first real runs (2026-12-29)
def test_a_deliverable_may_be_named_by_its_folder_and_its_name():
    listed = "Write everything to /app/analysis/.\n\n- scores.csv: model, score\n- decision.json: cause, evidence\n"
    assert _mentions(listed, "/app/analysis/scores.csv") and _mentions("Put it in /app/analysis/scores.csv.", "/app/analysis/scores.csv")
    assert not _mentions(listed, "/app/analysis/costs.csv") and not _mentions("Send me scores.csv.", "/app/analysis/scores.csv")


def test_formats_that_cannot_fit_into_the_instruction_are_refused():
    def problems(words):
        reply = {"goal": "g", "deliverables": [{"path": "/app/r.json", "what": "word " * words}],
                 "requirements": [{"id": "r1", "step": "A", "rule": "x", "where": ["/app/a"], "wrong_way": "y"}]}
        return requirements.parse(reply, ["A"], ["/app/a"])[1]
    assert problems(requirements.FORMAT_WORDS) == [] and "ask for fewer fields" in problems(requirements.FORMAT_WORDS + 1)[0]


# ----------------------------------------------------------------------- rules that nothing decides (D-051)
TWO_ROWS = {"goal": "g", "path": ["A", "B"], "deliverables": [{"path": "/app/r.json", "what": "a number"}], "requirements": [
    {"id": "r1", "step": "A", "rule": "the first", "where": ["/app/a.md"], "wrong_way": "x", "stated_as": ""},
    {"id": "r11", "step": "B", "rule": "the count", "where": ["/app/a.md"], "wrong_way": "x", "stated_as": ""},
    {"id": "r2", "step": "B", "rule": "the third", "where": ["instruction"], "wrong_way": "x", "stated_as": "Third."}]}
TWO_TESTS = """import pytest

LIMIT = 3


def test_r1_first():
    assert LIMIT


# r11: the count
@pytest.mark.parametrize("n", [1,
                               2])
def test_r11_count(n):
    text = \"\"\"
def test_r1_in_a_string():
\"\"\"
    assert n and text


class TestMore:
    def test_r2_third(self):
        assert True

    def test_r11_again(self):
        assert True
"""


def test_a_row_leaves_the_task_with_all_its_tests():
    task = {"instruction.md": "Third.\n", requirements.FILE: requirements.dumps(TWO_ROWS), "tests/test_outputs.py": TWO_TESTS, "tests/test.sh": "x"}
    new = requirements.drop_rows(task, ["r11"])
    assert requirements.test_names(new) == (["test_r1_first", "test_r2_third"], []) and "LIMIT = 3" in new["tests/test_outputs.py"]
    assert "parametrize" not in new["tests/test_outputs.py"] and "in_a_string" not in new["tests/test_outputs.py"]
    assert {p for p in task if task[p] != new[p]} == {requirements.FILE, "tests/test_outputs.py"}
    with pytest.raises(ValueError, match="no row would be left for A"):
        requirements.drop_rows(task, ["r1"])
    only = {**task, "tests/test_outputs.py": "class T:\n    def test_r11_a(self):\n        pass\n\n\ndef test_r1_a():\n    pass\n\n\ndef test_r2_a():\n    pass\n"}
    with pytest.raises(ValueError, match="nothing would be left of T"):
        requirements.drop_rows(only, ["r11"])


def test_a_rule_is_decided_only_with_a_line_that_is_really_there():
    files = {"/app/a.md": "Attempts that  crashed\ndo not count.\n"}
    def row(rid, **kw):
        return {"id": rid, "decided": True, "other": "count them", "file": "/app/a.md", "quote": "crashed do not count", "why": "w", **kw}
    found, problems = rule_check.read({"rules": [row("r1"), row("r2", quote="crashed do count"), row("r3", file="/app/b.md"),
                                                 row("r4", file="instruction", quote="rounded to two digits"), row("r5", decided=False, quote=""),
                                                 row("r6", quote="do"), row("r7", decided="yes"), row("r9")]},
                                      [f"r{n}" for n in range(1, 9)], "Give the mean, rounded to two digits.", files)
    assert {i: v["decided"] for i, v in found.items()} == {"r1": True, "r2": False, "r3": False, "r4": True, "r5": False, "r6": False}
    assert rule_check.undecided(found) == ["r2", "r3", "r5", "r6"]
    assert problems == ["r2: the quote is not in /app/a.md", "r3: there is no file '/app/b.md'", "r6: the quote is not in /app/a.md",
                        "r7: 'decided' must be true or false", "r7: no entry", "r8: no entry"]


def test_what_the_solver_will_be_told_holds_the_formats_and_the_stated_rules():
    told = rule_check.told_before_it_is_written(TWO_ROWS)
    assert told == "g\n- /app/r.json: a number\n- the third"


def test_the_author_may_only_change_the_rows_that_nothing_decides():
    sent, replies = [], [
        {"requirements": [{"id": "r1", "rule": "something else"}], "drop": []},
        {"requirements": [{"id": "r11", "rule": "the count of lines"}], "drop": [], "deliverables": [{"path": "/app/r.json", "what": "the number of lines"}]}]

    class Author:
        def ask_json(self, role, **values):
            sent.append(values)
            return replies[len(sent) - 1]
    table, changed = designer.mend(Author(), TWO_ROWS, {"r11": {"other": "7", "why": "nobody says", "file": ""}}, {"a.md": "text"})
    assert changed == ["r11"] and [r["rule"] for r in table["requirements"]] == ["the first", "the count of lines", "the third"]
    assert table["deliverables"][0]["what"] == "the number of lines" and '"other_result": "7"' in sent[0]["undecided"]
    assert "r1 is not one of the rules to correct" in sent[1]["problems"] and "r11 is neither changed nor dropped" in sent[1]["problems"]
