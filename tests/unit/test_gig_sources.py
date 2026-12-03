"""Track D step 2: gig sources (Mostaql, Freelancer.com, Khamsat) and how their gigs are stored."""

import asyncio
import json
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select

from linkit_all.core.db import init_db
from linkit_all.core.models import Gig, GigPay, Job, JobKind
from linkit_all.core.runs import current_run
from linkit_all.core.search import SearchConfig
from linkit_all.sources import registry
from linkit_all.sources.base import JobStub, Source, Task
from linkit_all.sources.gigs import freelancer, khamsat, mostaql
from linkit_all.sources.http import Http
from linkit_all.sources.store import Deduper, store_page

FIX = Path(__file__).parents[1] / "fixtures" / "gigs"
M_LIST = (FIX / "mostaql_list.html").read_text("utf-8")
M_PROJECT = (FIX / "mostaql_project.html").read_text("utf-8")
K_LIST = (FIX / "khamsat_list.html").read_text("utf-8")
F_JSON = json.loads((FIX / "freelancer.json").read_text("utf-8"))


def crawl(
    source: Source, task: Task, handler: Callable[[httpx.Request], httpx.Response]
) -> tuple[list[JobStub], list[httpx.Request]]:
    asked: list[httpx.Request] = []

    def wrapped(req: httpx.Request) -> httpx.Response:
        asked.append(req)
        return httpx.Response(404) if req.url.path == "/robots.txt" else handler(req)

    async def go() -> list[JobStub]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(wrapped)) as client:
            http = Http(client, default_rate=1000, attempts=1)
            return [s async for page in source.search(http, task, 0) for s in page]

    stubs, asked = asyncio.run(go()), [r for r in asked if r.url.path != "/robots.txt"]
    return stubs, asked


def test_gig_sources_register_and_follow_gig_search_platforms() -> None:
    found = {n: s for n, s in registry().items() if s.kind == "gig"}
    assert set(found) == {"mostaql", "freelancer", "khamsat", "ureed", "bahr"}
    cfg = SearchConfig()
    cfg.sources.enabled = ["mostaql"]  # the job sources list does not switch gig sites on
    assert not any(s.is_enabled(cfg) for s in found.values())
    cfg.gig_search.platforms = ["mostaql", "upwork"]
    assert [n for n, s in found.items() if s.is_enabled(cfg)] == ["mostaql"]
    cfg.gig_search.skills = ["logo design", "python"]
    assert [t.query for t in found["mostaql"].tasks(cfg)] == ["logo design", "python"]
    assert [t.key for t in found["khamsat"].tasks(cfg)] == ["khamsat:feed"]  # no search there


def test_mostaql_list_reads_bids_dates_and_clients() -> None:
    stubs = mostaql.parse_list(M_LIST)
    assert [s.gig.proposals for s in stubs if s.gig] == [0, 2, 14]
    first = stubs[0]
    assert first.extra["id"] == "1296448" and first.company == "M A S."
    assert first.posted_at == datetime(2026, 12, 1, 16, 12, 58)
    assert first.description.startswith("مطلوب مستقل") and first.gig and first.gig.language == "ar"
    assert [mostaql.proposals(t) for t in ("عرض واحد", "3 عروض", "")] == [1, 3, None]


def test_mostaql_project_page_adds_budget_duration_and_skills() -> None:
    st = mostaql.with_details(mostaql.parse_list(M_LIST)[0], M_PROJECT)
    assert st.gig is not None
    assert (st.gig.budget_min, st.gig.budget_max, st.gig.currency, st.gig.pay) == (
        50.0, 50.0, "USD", "fixed")  # fmt: skip
    assert st.gig.duration == "30 يوما" and st.gig.proposals == 0  # list facts kept
    assert st.gig.skills[0] == "إدارة المبيعات" and len(st.gig.skills) == 5
    assert "B2B" in st.description and len(st.description) > 500


def test_mostaql_search_fetches_new_project_pages_only() -> None:
    src = mostaql.Mostaql()
    known = mostaql.parse_list(M_LIST)[1].url
    src.seen_url = lambda url: url == known

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/projects":
            page = req.url.params.get("page")
            return httpx.Response(200, text=M_LIST if page is None else "<html></html>")
        return httpx.Response(200, text=M_PROJECT)

    stubs, asked = crawl(src, Task("mostaql", "k", query="email marketing", limit=50), handler)
    assert asked[0].url.params["keyword"] == "email marketing"
    assert len(stubs) == 3 and sum(r.url.path.startswith("/project/") for r in asked) == 2
    assert [bool(s.gig and s.gig.budget_min) for s in stubs] == [True, False, True]


def test_freelancer_api_projects_become_gigs() -> None:
    stubs = [s for p in F_JSON["result"]["projects"] if (s := freelancer.stub(p))]
    assert len(stubs) == 3
    first, inr, hourly = stubs
    assert (
        first.url
        == "https://www.freelancer.com/projects/chatbot-development/Social-Media-Auto-Reply-Chatbot"
    )
    assert first.gig and (first.gig.budget_min, first.gig.proposals, first.gig.language) == (
        250.0, 137, "en")  # fmt: skip
    assert "Python" in first.gig.skills and first.posted_at is not None
    assert inr.gig and inr.gig.currency == "INR"
    assert hourly.gig and (hourly.gig.pay, hourly.gig.duration) == ("hourly", "40 hours/week")
    assert freelancer.stub({"title": "x"}) is None  # no address to open


def test_freelancer_search_asks_the_api_and_stops_on_a_short_page() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=F_JSON)

    stubs, asked = crawl(freelancer.Freelancer(), Task("freelancer", "k", query="chatbot"), handler)
    assert len(stubs) == 3 and len(asked) == 1  # 3 < one page of 50: nothing more to ask
    params = asked[0].url.params
    assert (params["query"], params["offset"], params["job_details"]) == ("chatbot", "0", "true")
    assert int(params["from_time"]) > 0


def test_khamsat_requests_are_title_only_gigs() -> None:
    stubs = khamsat.parse_list(K_LIST)
    assert [s.extra["id"] for s in stubs] == ["800829", "801607", "801594"]
    st = stubs[0]
    assert st.url.startswith("https://khamsat.com/community/requests/800829-")
    assert st.company == ".Soha M" and st.description == st.title
    assert st.posted_at == datetime(2026, 11, 17, 18, 41, 3)
    got, asked = crawl(khamsat.Khamsat(), Task("khamsat", "khamsat:feed", limit=2),
                       lambda _: httpx.Response(200, text=K_LIST))  # fmt: skip
    assert len(got) == 2 and len(asked) == 1


def test_store_files_gig_stubs_as_gigs_with_their_details(tmp_path: Path) -> None:
    db = init_db(tmp_path / "db.sqlite")
    gig = mostaql.with_details(mostaql.parse_list(M_LIST)[0], M_PROJECT)
    job = JobStub(source="t", url="https://x.io/1", title="Dev", company="Acme")
    with db() as s:
        deduper = Deduper(s)
    assert store_page(db, current_run(db, True), "k", 0, [gig, job], deduper) == 2
    with db() as s:
        kinds: dict[str, Any] = {r.source: r.kind for r in s.execute(select(Job.source, Job.kind))}
        row = s.scalars(select(Gig)).one()
        assert kinds == {"mostaql": JobKind.gig, "t": JobKind.job}
        assert (row.pay, row.budget_max, row.duration) == (GigPay.fixed, 50.0, "30 يوما")
