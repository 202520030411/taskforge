"""The console and control API, on both backends (Postgres half skipped without TASKFORGE_PG_DSN)."""
import json

from fastapi.testclient import TestClient

from taskforge.api.app import create_app
from taskforge.runtime import Platform
from taskforge.taskgen.demo import WorldConfig, build_world
from taskforge.taskgen.schemas import DifficultyRecord, GateResult, WorkflowGraph


def make(tmp_path, db, world=WorldConfig()):
    engine, svc, reviewer, provider, jobs = build_world(tmp_path, world, db=db)
    return engine, svc, jobs, TestClient(create_app(Platform(engine, svc, db)), follow_redirects=False)


def drive(engine, client, run, decide):
    """Run to the end, answering every review through the HTTP API."""
    for _ in range(60):
        engine.run_until_idle(run)
        pending = client.get("/api/reviews", params={"run_id": run}).json()
        if not pending:
            return
        for item in pending:
            decision, reason, payload = decide(item)
            r = client.post(f"/api/reviews/{item['review_id']}", json={"decision": decision, "reason_code": reason,
                                                                       "payload": payload, "minutes_spent": 1.5})
            assert r.status_code == 200, r.text
    raise AssertionError("run did not finish")


DEFAULTS = {"H1": ("approve", "patterns_ok"), "H2": ("keep", "on_target"), "H4": ("keep", "looks_fine"),
            "H5": ("clean", "clean"), "H6": ("export", "ready")}


def test_full_run_through_the_api_and_every_page_renders(tmp_path, db):
    engine, svc, jobs, client = make(tmp_path, db)
    run = client.post("/api/runs", json={"demo_jobs": True}).json()["run_id"]
    engine.run_until_idle(run)
    assert client.get(f"/api/runs/{run}").json()["blocked_paid_steps"] == 2        # nothing paid ran yet
    page = client.get(f"/runs/{run}").text
    assert "Approve paid steps" in page and "paid step(s) are waiting for approval" in page

    assert client.post(f"/runs/{run}/approve", data={"budget_usd": "5"}).status_code == 303
    engine.run_until_idle(run)
    [h1] = client.get("/api/reviews", params={"run_id": run, "stage": "H1"}).json()
    html = client.get(f"/reviews/{h1['review_id']}").text
    assert "no-self-check" in html and 'name="keep"' in html and "patterns ok" in html

    drive(engine, client, run, lambda item: (*DEFAULTS[item["stage"]], {}))
    result = client.get(f"/api/runs/{run}").json()
    assert result["finished"] and len(result["export"]["accepted"]) == 3 and not result["failed_steps"]

    task = result["export"]["accepted"][0]
    record_page = client.get(f"/records/{task}").text
    assert "bad pattern" in record_page and "task proposal" in record_page and "instruction.md" in record_page
    for path in ("/", f"/runs/{run}", "/reviews", "/stats"):
        assert client.get(path).status_code == 200
    assert "Accepted tasks" in client.get(f"/runs/{run}").text
    assert "H1" in client.get("/stats").text
    assert client.get("/metrics").status_code == 200


def test_the_console_cannot_submit_what_the_rules_forbid(tmp_path, db):
    engine, svc, jobs, client = make(tmp_path, db)
    run = engine.start_run("ingest", "batch", jobs, paid_approved=True, budget_usd=5)
    engine.run_until_idle(run)
    [h1] = client.get("/api/reviews", params={"run_id": run}).json()
    rid = h1["review_id"]
    assert client.post(f"/api/reviews/{rid}", json={"decision": "reject_everything", "reason_code": "patterns_ok"}).status_code == 409
    assert client.post(f"/api/reviews/{rid}", json={"decision": "approve", "reason_code": "because"}).status_code == 409
    bad = client.post(f"/reviews/{rid}", data={"decision": "approve", "reason_code": "nope"})
    assert bad.status_code == 200 and "unknown reason code" in bad.text            # the form comes back with the error
    assert client.post(f"/reviews/{rid}", data={"decision": "approve", "reason_code": "patterns_ok",
                                                "keep": h1["material"]["patterns"][0]["id"]}).status_code == 303
    assert client.post(f"/api/reviews/{rid}", json={"decision": "approve", "reason_code": "patterns_ok"}).status_code == 409  # once only
    assert client.get("/api/reviews/none").status_code in (404, 405) and client.get("/runs/run-nope").status_code == 404


def test_deleting_every_pattern_at_h1_ends_the_run_without_building_anything(tmp_path, db):
    engine, svc, jobs, client = make(tmp_path, db)
    run = engine.start_run("ingest", "batch", jobs, paid_approved=True, budget_usd=5)
    engine.run_until_idle(run)
    [h1] = client.get("/api/reviews", params={"run_id": run}).json()
    assert client.post(f"/reviews/{h1['review_id']}", data={"decision": "approve", "reason_code": "too_generic"}).status_code == 303
    engine.run_until_idle(run)
    assert engine.summary(run)["finished"] and not engine.find(run, "propose")


def test_failed_step_can_be_run_again_from_the_console(tmp_path, db):
    engine, svc, jobs, client = make(tmp_path, db)
    run = engine.start_run("ingest", "batch", {"strong_jobs": ["/nonexistent"], "weak_jobs": ["/nonexistent"]})
    engine.run_until_idle(run)
    assert engine.summary(run)["finished"]                                   # no trajectories -> no pairs -> ends
    assert client.post("/steps/sr-nope/requeue").status_code == 404
    done = engine.get(run, "pair", "batch")
    assert client.post(f"/steps/{done.id}/requeue").status_code == 409        # only FAILED steps can be requeued


# ------------------------------------------------------------------- the graph flow
def make_graph(tmp_path, db, world=None, **kw):
    from taskforge.taskgen.demo_graph import GraphWorld, build_graph_world
    engine, svc, reviewer, provider, _ = build_graph_world(tmp_path, world or GraphWorld(), db=db, **kw)
    return engine, svc, TestClient(create_app(Platform(engine, svc, db)), follow_redirects=False)


GRAPH_DEFAULTS = {**DEFAULTS, "H0": ("approve", "graph_ok"), "H3": ("drop", "cannot_fix")}


def test_a_graph_run_through_the_api_with_the_h0_page(tmp_path, db):
    engine, svc, client = make_graph(tmp_path, db)
    started = client.post("/api/runs", json={"demo_graph": True, "paths": [["S1", "S2", "S3", "S4"]], "paid_approved": True, "budget_usd": 20})
    run = started.json()["run_id"]
    engine.run_until_idle(run)
    [h0] = client.get("/api/reviews", params={"run_id": run, "stage": "H0"}).json()
    html = client.get(f"/reviews/{h0['review_id']}").text
    assert "11 arrows" in html and "has not looked the quotes up" in html and "the records after step 0" in html
    every = [a["id"] for a in h0["material"]["arrows"]]
    assert client.post(f"/reviews/{h0['review_id']}", data={"decision": "approve", "reason_code": "graph_ok",
                                                            "keep": [i for i in every if i != "S6"]}).status_code == 303
    drive(engine, client, run, lambda item: (*GRAPH_DEFAULTS[item["stage"]], {}))
    result = client.get(f"/api/runs/{run}").json()
    assert result["finished"] and len(result["export"]["accepted"]) == 1 and not result["failed_steps"]
    reviewed = [g for g in svc.store.all(WorkflowGraph) if g.reviewed]
    assert [g.n_arrows for g in reviewed] == [10]                                  # the unticked arrow is gone
    page = client.get(f"/records/{result['export']['accepted'][0]}").text
    assert "requirements.json" in page and "task path" in page
    for path in (f"/runs/{run}", "/stats", f"/records/{reviewed[0].id}"):
        assert client.get(path).status_code == 200


def test_a_graph_run_that_cannot_work_is_refused_at_once(tmp_path, db):
    engine, svc, client = make_graph(tmp_path, db)
    for body, says in (({"demo_graph": True, "paths": [["S1", "S9"]]}, "not a path"), ({"graph_file": "/nonexistent.json"}, "No such file"),
                       ({"sources_dir": str(tmp_path)}, "need a domain"), ({}, "strong_jobs")):
        r = client.post("/api/runs", json=body)
        assert r.status_code == 422 and says in r.text
    assert engine.list_runs() == []


def test_a_person_changes_the_instruction_and_the_table_together(tmp_path, db):
    """The new text says one requirement in words the program does not find again, so the person corrects the table."""
    from taskforge.taskgen.demo_graph import GraphWorld, write_graph
    engine, svc, client = make_graph(tmp_path, db, GraphWorld(strong_right=(0,)))
    run = client.post("/api/runs", json={"graph_file": str(write_graph(tmp_path)), "paths": [["S1", "S2", "S3", "S4"]],
                                         "paid_approved": True, "budget_usd": 20}).json()["run_id"]
    for _ in range(10):
        engine.run_until_idle(run)
        pending = client.get("/api/reviews", params={"run_id": run}).json()
        if pending[0]["stage"] == "H3":
            break
        for item in pending:
            decision, reason = GRAPH_DEFAULTS[item["stage"]]
            client.post(f"/api/reviews/{item['review_id']}", json={"decision": decision, "reason_code": reason})
    [h3] = pending
    page = client.get(f"/reviews/{h3['review_id']}").text
    assert "Requirements table" in page and "stated_as" in page
    table = json.loads(h3["material"]["requirements_json"])
    said = "Explain your sources in /app/out/notes.txt."
    text = f"Edition 1 of the records is in /app/data. Give me /app/out/s1.txt, /app/out/s2.txt, /app/out/s3.txt, /app/out/s4.txt. {said}\n"
    table["requirements"][-1]["stated_as"] = said
    form = {"decision": "edit_instruction", "reason_code": "ambiguous_spec", "edit_path": "instruction.md", "edit_content": text}
    broken = client.post(f"/reviews/{h3['review_id']}", data={**form, "edit_table": "{"})
    assert broken.status_code == 200 and "not valid JSON" in broken.text
    assert client.post(f"/reviews/{h3['review_id']}", data={**form, "edit_table": json.dumps(table)}).status_code == 303
    engine.run_until_idle(run)
    [d] = [d for d in svc.store.all(DifficultyRecord) if d.by == "human"]
    assert d.changed_files == ("instruction.md", "requirements.json")
    assert [g.passed for g in svc.store.find(GateResult, task_id=d.child_task, gate="requirements")] == [True]
