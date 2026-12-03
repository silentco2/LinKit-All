"""Track D step 1: `jobs.kind` keeps jobs and gigs apart; the `gigs` side table; `gig_search`."""

from pathlib import Path

import pytest
from alembic import command
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import inspect, select, text
from test_api import client  # noqa: F401 - the fixture

from linkit_all.core.db import alembic_config, init_db, make_engine
from linkit_all.core.models import Difficulty, Gig, GigPay, Job, JobKind, JobState, Tier
from linkit_all.core.search import SearchConfig
from linkit_all.matching.trash import not_trash, visible
from linkit_all.reports import build_report

BEFORE = "c5f7b9d1e3a4"  # the head before Track D
GIGS = "d6a8c0e2f4b5"


def add(db, kind: JobKind, n: int, state: JobState = JobState.scored) -> int:  # type: ignore[no-untyped-def]
    with db.begin() as s:
        j = Job(source="t", url=f"https://x.io/{kind}/{n}", title=f"{kind} {n}", company="Acme",
                dedupe_hash=f"{kind}{n}", kind=kind, state=state, tier=Tier.high, score=9)  # fmt: skip
        s.add(j)
        s.flush()
        return j.id


def test_migration_marks_old_rows_as_jobs_and_downgrades(tmp_path: Path) -> None:
    engine = make_engine(tmp_path / "old.db")
    cfg = alembic_config()
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, BEFORE)
        conn.execute(
            text(
                "INSERT INTO jobs (source, url, title, company, location, description,"
                " dedupe_hash, state, data, created_at, updated_at) VALUES"
                " ('x', 'https://x/1', 'Dev', 'Acme', '', '', 'h', 'scored',"
                " '{}', '2026-11-01', '2026-11-01')"
            )
        )
        command.upgrade(cfg, GIGS)
        assert conn.execute(text("SELECT kind FROM jobs")).scalar() == "job"
        assert "gigs" in inspect(conn).get_table_names()
        command.downgrade(cfg, BEFORE)
        assert "kind" not in {c["name"] for c in inspect(conn).get_columns("jobs")}
        assert "gigs" not in inspect(conn).get_table_names()


def test_gig_details_live_beside_the_job_row_and_go_with_it(tmp_path: Path) -> None:
    db = init_db(tmp_path / "db.sqlite")
    with db.begin() as s:
        job = Job(source="mostaql", url="https://mostaql.com/project/1", title="Logo",
                  company="", dedupe_hash="g", kind=JobKind.gig)  # fmt: skip
        job.gig = Gig(budget_min=25, budget_max=50, currency="USD", pay=GigPay.fixed,
                      proposals=12, skills=["Illustrator"], language="ar",
                      difficulty=Difficulty.easy, est_hours=4)  # fmt: skip
        s.add(job)
    with db() as s:
        gig = s.scalars(select(Gig)).one()
        assert (gig.pay, gig.difficulty, gig.skills) == (
            GigPay.fixed,
            Difficulty.easy,
            ["Illustrator"],
        )
        assert s.get_one(Job, gig.job_id).state == JobState.discovered  # same state machine
    with db.begin() as s:
        s.delete(s.scalars(select(Job)).one())
    with db() as s:
        assert s.scalars(select(Gig)).first() is None


def test_lists_and_counts_never_mix_jobs_and_gigs(tmp_path: Path) -> None:
    db = init_db(tmp_path / "db.sqlite")
    job, gig = add(db, JobKind.job, 1), add(db, JobKind.gig, 1)
    with db() as s:
        for kind, want in ((JobKind.job, job), (JobKind.gig, gig)):
            assert list(s.scalars(select(Job.id).where(visible(kind)))) == [want]
            assert list(s.scalars(select(Job.id).where(not_trash(kind)))) == [want]
        jobs, gigs = build_report(s), build_report(s, kind=JobKind.gig)
    assert jobs["funnel"][0]["count"] == 1 and jobs["tiers"] == {"high": 1}
    assert gigs["funnel"][0]["count"] == 1 and [r["name"] for r in gigs["per_platform"]["source"]]


def test_jobs_api_lists_one_workspace(client: TestClient) -> None:  # noqa: F811 - pytest fixture
    db = client.app.state.db  # type: ignore[attr-defined]
    add(db, JobKind.job, 1)
    add(db, JobKind.gig, 1)
    assert [j["title"] for j in client.get("/api/jobs").json()] == ["job 1"]
    assert [j["title"] for j in client.get("/api/jobs?kind=gig").json()] == ["gig 1"]
    assert client.get("/api/report?kind=gig").json()["funnel"][0]["count"] == 1
    assert client.get("/api/jobs?kind=nope").status_code == 422


def test_gig_search_defaults_and_validation() -> None:
    gs = SearchConfig().gig_search
    assert gs.platforms == [] and gs.pay == ["fixed", "hourly"] and gs.min_fixed_usd == 0
    cfg = SearchConfig.model_validate({"gig_search": {"platforms": ["upwork", "mostaql"]}})
    assert cfg.gig_search.platforms == ["upwork", "mostaql"]
    with pytest.raises(ValidationError):
        SearchConfig.model_validate({"gig_search": {"platforms": ["fiverr"]}})  # out of v1
    with pytest.raises(ValidationError):
        SearchConfig.model_validate({"gig_search": {"min_hourly_usd": -1}})
