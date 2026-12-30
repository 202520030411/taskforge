"""Shared fixtures. Tests that take `db` run twice: once on memory (db is None) and once on Postgres.
The Postgres half is skipped unless TASKFORGE_PG_DSN is set (the development laptop has no Postgres)."""
import os
import uuid

import pytest

PG_DSN = os.environ.get("TASKFORGE_PG_DSN")


@pytest.fixture
def new_pg_db():
    """new_pg_db() -> a Database with a schema of its own, dropped after the test."""
    if not PG_DSN:
        pytest.skip("set TASKFORGE_PG_DSN to run the Postgres tests")
    from taskforge.core.pg import Database
    made = []

    def make():
        made.append(Database(PG_DSN, schema=f"t_{uuid.uuid4().hex[:12]}", max_size=40))
        made[-1].init_schema()
        return made[-1]
    yield make
    for db in made:
        db.close()
        db.drop_schema()


@pytest.fixture
def pg_db(new_pg_db):
    return new_pg_db()


@pytest.fixture(params=["memory", "postgres"])
def db(request):
    """None for the in-memory backend, a fresh Database (its own schema) for Postgres."""
    return None if request.param == "memory" else request.getfixturevalue("pg_db")


@pytest.fixture
def make_engine(db):
    """make_engine(workflow, services=None) -> an engine on the current backend."""
    def make(workflow, services=None, **kw):
        if db is None:
            from taskforge.core.engine import InMemoryEngine
            return InMemoryEngine(workflow, services, **kw)
        from taskforge.core.engine.postgres import PgEngine
        return PgEngine(workflow, services, db, **kw)
    return make


@pytest.fixture
def graph_world(tmp_path, db, request):
    """graph_world(GraphWorld(...), **kw) -> a finished scripted run of the graph flow on the current backend.

    Each run has its own database, as each has its own files: this flow looks for tasks that earlier runs made for
    the same job, and would find the ones of the run before without their files."""
    from taskforge.taskgen.demo_graph import GraphWorld, run_graph_world
    counter = iter(range(1000))

    def run(world_config=None, **kw):
        n = next(counter)
        mine = db if n == 0 or db is None else request.getfixturevalue("new_pg_db")()
        return run_graph_world(tmp_path / f"g{n}", world_config or GraphWorld(), db=mine, **kw)
    return run


@pytest.fixture
def world(tmp_path, db):
    """world(WorldConfig(...), **kw) -> a finished scripted run on the current backend."""
    from taskforge.taskgen.demo import WorldConfig, run_world
    counter = iter(range(1000))

    def run(world_config=None, **kw):
        return run_world(tmp_path / f"w{next(counter)}", world_config or WorldConfig(), db=db, **kw)
    return run
