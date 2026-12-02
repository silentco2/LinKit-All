"""Track D step 7: Ureed and Bahr readers, and gigs saved from a page the user has open (Upwork)."""

import json
from pathlib import Path

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_gig_sources import crawl

from linkit_all.api.app import create_app
from linkit_all.core.config import Settings
from linkit_all.core.models import ActionItem, ActionKind, Job, JobEvent, JobKind, JobState
from linkit_all.sources.base import Task
from linkit_all.sources.gigs import bahr, ureed
from linkit_all.sources.gigs.page import gig_from_page

FIX = Path(__file__).parents[1] / "fixtures" / "gigs"
U_JSON = json.loads((FIX / "ureed.json").read_text("utf-8"))
B_JSON = json.loads((FIX / "bahr.json").read_text("utf-8"))
UPWORK = (
    "Python script to clean CSV files\nPosted 2 hours ago\nWorldwide\n"
    "I need a small Python tool that cleans our sales CSVs.\n"
    "Hourly: $15.00 - $35.00\nIntermediate\nProposals: 20 to 50\nAbout the client"
)


def test_ureed_projects_become_gigs() -> None:
    projects = U_JSON["data"]["allProjects"]["projects"]
    stubs = [s for p in projects if (s := ureed.stub(p))]
    first = stubs[0]
    assert first.url == "https://app.ureed.com/project/forward-deployed-engineer-fde-107528"
    assert first.company == "Client A" and first.posted_at is not None
    assert first.gig and (first.gig.budget_max, first.gig.currency, first.gig.pay) == (
        3000, "USD", None)  # fmt: skip
    assert first.gig.duration == "per month, over three months"
    assert first.gig.client_country == "Saudi Arabia" and first.gig.language == "en"
    assert "<p>" not in first.description and "AI and data projects" in first.description
    hourly = ureed.stub({**projects[0], "budgetType": 2, "name": "تصميم شعار"})
    assert hourly and hourly.gig and (hourly.gig.pay, hourly.gig.language) == ("hourly", "ar")
    assert hourly.url.startswith("https://app.ureed.com/project/تصميم-شعار-")


def test_ureed_search_posts_the_page_query() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=U_JSON)

    stubs, asked = crawl(ureed.Ureed(), Task("ureed", "k", query="python"), handler)
    assert len(stubs) == 3 and len(asked) == 1  # 3 < a page of 20: nothing more to ask
    body = json.loads(asked[0].content)
    assert asked[0].method == "POST" and body["variables"]["filters"] == {
        "page": 1, "size": 20, "text": "python"}  # fmt: skip


def test_bahr_recruitments_become_gigs() -> None:
    stubs = [s for r in B_JSON["data"]["recruitments"] if (s := bahr.stub(r))]
    first, single = stubs[0], stubs[1]
    assert first.url == "https://bahr.sa/projects/recruitments/01a22da2-a1d5-7375-af61-253bfe54968f"
    assert first.gig and (first.gig.budget_max, first.gig.currency, first.gig.language) == (
        1500, "SAR", "ar")  # fmt: skip
    assert first.gig.skills == ["Exhibition and Event Management"] and first.remote == "remote"
    assert single.gig and (single.gig.pay, single.gig.budget_max) == ("fixed", None)
    assert first.posted_at is not None


def test_bahr_search_asks_open_recruitments_newest_first() -> None:
    stubs, asked = crawl(bahr.Bahr(), Task("bahr", "k", query="تصميم"),
                         lambda _: httpx.Response(200, json=B_JSON))  # fmt: skip
    assert len(stubs) == 3 and len(asked) == 1
    p = asked[0].url.params
    assert (p["projectSearchPhrase"], p["recruitmentStatus[]"], p["page"]) == ("تصميم", "Open", "1")


def test_a_gig_page_is_read_by_rules() -> None:
    st = gig_from_page("https://www.upwork.com/jobs/~01abc#x", "Upwork", "Python script to clean"
                       " CSV files | About the client", UPWORK)  # fmt: skip
    assert st and (st.source, st.title, st.url) == (
        "upwork",
        "Python script to clean CSV files",
        "https://www.upwork.com/jobs/~01abc",
    )
    assert st.gig and (st.gig.pay, st.gig.budget_min, st.gig.budget_max, st.gig.proposals) == (
        "hourly", 15.0, 35.0, 20)  # fmt: skip
    fixed = gig_from_page("https://www.upwork.com/jobs/~02", "", "Logo", "$500.00\nFixed-price")
    assert fixed and fixed.gig and (fixed.gig.pay, fixed.gig.budget_max, fixed.gig.budget_min) == (
        "fixed", 500.0, None)  # fmt: skip
    assert gig_from_page("https://example.com/jobs/1", "", "A job", "text") is None


def test_save_gig_from_page_and_match_a_ureed_page(tmp_path: Path) -> None:
    app = create_app(Settings(data_dir=tmp_path / "data"))
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        t = {"x-linkit-token": c.get("/api/assist/token").json()["token"]}
        ext = {"origin": "chrome-extension://abcdefghijklmnop", **t}
        page = {"url": "https://www.upwork.com/jobs/~01abc", "title": "Upwork",
                "heading": "Python script to clean CSV files", "text": UPWORK}  # fmt: skip
        r = c.post("/api/assist/gigs", json=page, headers=ext).json()
        assert (r["status"], r["site"]) == ("added", "upwork")
        assert c.post("/api/assist/gigs", json=page, headers=ext).json()["status"] == "duplicate"
        bad = c.post("/api/assist/gigs", json={**page, "url": "https://example.com/x"}, headers=ext)
        assert bad.status_code == 422
        with app.state.db.begin() as s:
            job = s.scalars(select(Job)).one()
            assert (job.kind, job.state, job.source) == (JobKind.gig, JobState.enriched, "upwork")
            assert job.gig and job.gig.proposals == 20
            assert [e.code for e in s.scalars(select(JobEvent))] == ["gig_saved", None]
            # a Ureed gig waiting for its proposal: the user's page has Ureed's own slug
            u = Job(source="ureed", url=ureed.page_url("107528", "Forward Deployed Engineer (FDE)"),
                    title="Forward Deployed Engineer (FDE)", company="Client A", location="",
                    description="", dedupe_hash="u", kind=JobKind.gig, state=JobState.needs_user,
                    data={"proposal": {"text": "Hi", "bid": {}}})  # fmt: skip
            s.add(u)
            s.flush()
            s.add(ActionItem(job_id=u.id, kind=ActionKind.send_proposal))
        other_slug = {"url": "https://app.ureed.com/project/x-107528?ref=card"}
        assert c.post("/api/assist/match", json=other_slug, headers=ext).json()["title"] == (
            "Forward Deployed Engineer (FDE)"
        )


def test_gig_pages_match_by_the_sites_project_id() -> None:
    from linkit_all.api.assist import _site_job_id

    short = "https://mostaql.com/project/1296519"
    slug = "https://mostaql.com/project/1296519-%D8%AA%D8%B5%D9%85%D9%8A%D9%85"
    assert _site_job_id(short) == _site_job_id(slug) == "1296519"
    assert _site_job_id("https://khamsat.com/community/requests/800829-logo?x=1") == "800829"
    assert _site_job_id("https://app.ureed.com/project/a-107528") == "107528"
