"""Track D step 5: the Gigs workspace in the API (list, status, "I sent it") and LinKit Fill
filling the proposal box from the saved draft."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from linkit_all.api.app import create_app
from linkit_all.api.assist import ControlIn, proposal_fill
from linkit_all.core.config import Settings
from linkit_all.core.models import (
    ActionItem,
    ActionKind,
    Difficulty,
    Gig,
    GigPay,
    Job,
    JobEvent,
    JobKind,
    JobState,
    Profile,
)
from linkit_all.core.search import SearchConfig, save_search

BASE = "http://127.0.0.1:8765"
EXT = {"origin": "chrome-extension://abcdefghijklmnop"}
GIG = "https://mostaql.com/project/123-python-api"
DRAFT = {"text": "Hello,\n\nI can build it.\n\nJ", "problem": None,
         "bid": {"amount": 25, "currency": "USD"}, "arabic": True}  # fmt: skip


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    app = create_app(Settings(data_dir=tmp_path / "data"))
    db = app.state.db
    save_search(db, SearchConfig.model_validate({"gig_search": {"platforms": ["mostaql"]}}))
    with db.begin() as s:
        s.add(Profile(full_name="J", email="j@x.io", cv_path=""))
        gig = Job(source="mostaql", url=GIG, title="Python API", company="Client", location="",
                  description="Build an API", dedupe_hash="g", kind=JobKind.gig,
                  state=JobState.needs_user, score=9, data={"proposal": DRAFT})  # fmt: skip
        gig.gig = Gig(budget_min=250, budget_max=750, currency="USD", pay=GigPay.fixed,
                      proposals=4, difficulty=Difficulty.easy, est_hours=12)  # fmt: skip
        s.add(gig)
        s.add(Job(source="t", url="https://x/j", title="Backend Engineer", company="Acme",
                  location="Cairo", description="", dedupe_hash="j", state=JobState.scored))  # fmt: skip
        s.flush()
        s.add(ActionItem(job_id=gig.id, kind=ActionKind.send_proposal, code="send_proposal",
                         params={"platform": "mostaql"}))  # fmt: skip
    with TestClient(app, base_url=BASE) as c:
        yield c


def test_gig_list_status_and_card(client: TestClient) -> None:
    gigs = client.get("/api/jobs?kind=gig").json()
    assert [g["title"] for g in gigs] == ["Python API"]
    assert (
        gigs[0]["gig"].items() >= {"budget_max": 750, "proposals": 4, "difficulty": "easy"}.items()
    )
    assert [j["title"] for j in client.get("/api/jobs").json()] == ["Backend Engineer"]
    assert "gig" not in client.get("/api/jobs").json()[0]
    st = client.get("/api/status").json()
    assert st["gigs_on"] is True and st["proposals_open"] == st["actions_open"] == 1
    assert st["gig_states"] == {"needs_user": 1} and "needs_user" not in st["states"]
    (card,) = client.get("/api/actions").json()
    assert card["proposal"] == DRAFT and card["job"]["kind"] == "gig"


def test_i_sent_it(client: TestClient) -> None:
    (card,) = client.get("/api/actions").json()
    r = client.post(f"/api/actions/{card['id']}", json={"decision": "sent"})
    assert r.status_code == 200, r.text
    with client.app.state.db() as s:  # type: ignore[attr-defined]
        job = s.scalars(select(Job).filter_by(kind=JobKind.gig)).one()
        codes = [e.code for e in s.scalars(select(JobEvent).filter_by(job_id=job.id))]
        assert job.state == JobState.applied and codes == ["proposal_sent"]
    assert client.get("/api/status").json()["proposals_open"] == 0


def test_sent_is_for_proposals_only(client: TestClient) -> None:
    with client.app.state.db.begin() as s:  # type: ignore[attr-defined]
        job = s.scalars(select(Job).filter_by(kind=JobKind.job)).one()
        job.state = JobState.needs_user
        s.add(ActionItem(job_id=job.id, kind=ActionKind.apply_by_hand))
    card = next(a for a in client.get("/api/actions").json() if a["kind"] == "apply_by_hand")
    assert client.post(f"/api/actions/{card['id']}", json={"decision": "sent"}).status_code == 422


def ctl(id: str, kind: str, name: str = "", empty: bool = True) -> ControlIn:
    return ControlIn(id=id, kind=kind, name=name, empty=empty)


def test_proposal_fill_finds_the_box_and_the_bid() -> None:
    job = Job(kind=JobKind.gig, data={"proposal": DRAFT})
    controls = [ctl("a", "textarea", "Search"), ctl("b", "textarea", "تفاصيل العرض"),
                ctl("c", "number", "قيمة العرض"), ctl("d", "number", "مدة التسليم")]  # fmt: skip
    assert proposal_fill(job, controls) == {"b": DRAFT["text"], "c": "25"}
    # two boxes and neither is named for a proposal: no guess
    assert proposal_fill(job, [ctl("a", "textarea"), ctl("b", "textarea")]) == {}
    assert proposal_fill(job, [ctl("a", "textarea")]) == {"a": DRAFT["text"]}
    no_bid = Job(kind=JobKind.gig, data={"proposal": {**DRAFT, "bid": {}}})
    assert proposal_fill(no_bid, [ctl("c", "number", "Bid amount")]) == {}
    assert proposal_fill(Job(kind=JobKind.job, data={"proposal": DRAFT}), controls) is None
    assert proposal_fill(Job(kind=JobKind.gig, data={}), controls) is None


def test_linkit_fill_plans_the_proposal_without_ai(client: TestClient) -> None:
    t = {"x-linkit-token": client.get("/api/assist/token").json()["token"]}
    assert client.get("/api/assist/hosts", headers=t).json() == {"hosts": ["mostaql.com"]}
    found = client.post("/api/assist/match", json={"url": GIG}, headers={**EXT, **t}).json()
    body: dict[str, Any] = {"job_id": found["job_id"], "controls": [
        {"id": "p", "kind": "textarea", "name": "Proposal details"},
        {"id": "b", "kind": "number", "name": "Your bid"},
    ]}  # fmt: skip
    got = client.post("/api/assist/plan", json=body, headers={**EXT, **t}).json()
    assert got == {"fill": {"p": DRAFT["text"], "b": "25"},
                   "sources": {"p": "proposal", "b": "proposal"}, "missing": [], "asked": []}  # fmt: skip


def test_edited_proposal_is_what_linkit_fill_types(client: TestClient) -> None:
    (card,) = client.get("/api/actions").json()
    r = client.put(f"/api/actions/{card['id']}/proposal", json={"text": "My own words."})
    assert r.status_code == 200 and r.json()["problem"] is None and r.json()["edited"] is True
    t = {"x-linkit-token": client.get("/api/assist/token").json()["token"]}
    body = {"job_id": card["job"]["id"], "controls": [{"id": "p", "kind": "textarea"}]}
    got = client.post("/api/assist/plan", json=body, headers={**EXT, **t}).json()
    assert got["fill"] == {"p": "My own words."}
    assert client.put("/api/actions/999/proposal", json={"text": "x"}).status_code == 404


def test_gig_exports(client: TestClient) -> None:
    csv = client.get("/api/report/export.csv?kind=gig")
    assert csv.headers["content-disposition"].endswith('"linkit-gigs.csv"')
    head, row = csv.text.splitlines()[:2]
    assert head.endswith("budget_min,budget_max,currency,pay,proposals,difficulty,est_hours")
    assert "Python API" in row and row.endswith(",250,750,USD,fixed,4,easy,12")
    assert "Python API" not in client.get("/api/report/export.csv").text  # jobs only
    pdf = client.get("/api/report/export.pdf?kind=gig")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
