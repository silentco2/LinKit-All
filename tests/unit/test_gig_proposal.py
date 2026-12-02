"""Track D step 4: gig proposal drafts (never sent by the app), bids only from the profile rate."""

import asyncio
import json
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from test_matching import db, job  # noqa: F401 - db is a fixture

from linkit_all.apply.answers import ApplicationAnswers
from linkit_all.core.models import (
    ActionItem,
    ActionKind,
    Gig,
    GigPay,
    Job,
    JobKind,
    JobState,
    Profile,
)
from linkit_all.core.search import SearchConfig
from linkit_all.gigs.proposal import bid, draft_proposals, unchecked
from linkit_all.providers.base import LLMProvider

GOOD = (
    "You need a Python API for your shop. I built scalable backend services in Python and Go "
    "and improved latency by 40% for 2M users.\n\nI would start by reading your current endpoints."
)
INVENTED = "I spent 10 years at Google as a Senior Architect building Python APIs."
CV = "Software Engineer at Acme, 2019-2023\nBuilt scalable backend services in Python and Go"


class FakeAI(LLMProvider):
    name = "fake"

    def __init__(self, *texts: str) -> None:
        super().__init__("fake")
        self.texts, self.prompts = list(texts), []  # one answer per call, the last one repeats

    async def _call(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return json.dumps({"text": self.texts.pop(0) if len(self.texts) > 1 else self.texts[0]})


def cfg(**gs: Any) -> SearchConfig:
    return SearchConfig.model_validate({"gig_search": {"platforms": ["mostaql"], **gs}})


def gig(title: str = "Python API", source: str = "mostaql", **g: Any) -> Job:
    row = job(title=title, company="Client", description="Build a Python API for my shop",
              kind=JobKind.gig, source=source, state=JobState.queued_apply, score=9)  # fmt: skip
    row.gig = Gig(**{"pay": GigPay.fixed, **g})
    return row


@pytest.mark.parametrize(
    ("g", "rate", "want"),
    [
        ({"pay": GigPay.hourly, "currency": "USD"}, 30, {"amount": 30, "currency": "USD"}),
        ({"pay": GigPay.hourly, "currency": "EUR"}, 30, {"currency": "EUR"}),  # converted
        ({"pay": GigPay.hourly}, 30, {"amount": 30, "currency": "USD"}),  # gig shows no currency
        ({"pay": GigPay.fixed, "currency": "USD"}, 30, {}),  # a fixed price is the user's call
        ({"pay": GigPay.hourly, "currency": "USD"}, None, {}),  # no rate: no bid
    ],
)
def test_bid_only_from_the_profile_rate(g: dict[str, Any], rate: float | None,
                                        want: dict[str, Any]) -> None:  # fmt: skip
    got = bid(Gig(**g), ApplicationAnswers(gig_hourly_rate=rate))
    assert got.items() >= want.items() and bool(got) == bool(want)
    if g.get("currency") == "EUR":
        assert got["amount"] != 30


def test_unchecked_claims() -> None:
    sources = CV + "\nBuild a Python API for my shop\nImproved latency by 40% for 2M users"
    assert unchecked(GOOD, sources, ["Python", "Go"]) == []
    found = unchecked(INVENTED, sources, ["Python", "Go"])
    assert {"10", "Google"} <= set(found) and any("Architect" in f for f in found)
    assert unchecked("Happy to help. I've done this before and I'm free now.", sources, []) == []


def _set_rate(db: sessionmaker[Session], rate: float) -> None:  # noqa: F811
    with db.begin() as s:
        p = s.get_one(Profile, 1)
        p.answers = {**p.answers, "gig_hourly_rate": rate}


def test_draft_parks_send_proposal(db: sessionmaker[Session]) -> None:  # noqa: F811
    _set_rate(db, 25)
    with db.begin() as s:
        s.add(gig("Python API", "freelancer", pay=GigPay.hourly, currency="USD", language="en"))
        s.add(gig("واجهة Python", "mostaql", language="ar"))
        s.add(job(title="A job", state=JobState.queued_apply))  # jobs are the apply runner's
    ai = FakeAI(INVENTED, GOOD)  # first draft invents things: one rewrite fixes it
    counts = asyncio.run(draft_proposals(db, cfg(), ai))
    assert counts == {"drafted": 2, "capped": 0, "not_drafted": 0}
    assert "Google" in ai.prompts[1] and "Build a Python API" in ai.prompts[0]
    with db() as s:
        rows = {j.source: j for j in s.scalars(select(Job).filter_by(kind=JobKind.gig))}
        items = {i.job_id: i for i in s.scalars(select(ActionItem))}
        assert (
            s.scalars(select(Job.state).filter_by(kind=JobKind.job)).one() == JobState.queued_apply
        )
    fl, mq = rows["freelancer"], rows["mostaql"]
    assert fl.state == mq.state == JobState.needs_user
    draft = fl.data["proposal"]
    assert draft["text"].startswith("Hello,\n\n") and draft["text"].endswith("\n\nJ")
    assert "improved latency by 40%" in draft["text"] and draft["problem"] is None
    assert draft["bid"] == {"amount": 25, "currency": "USD"}
    assert mq.data["proposal"]["bid"] == {} and mq.data["proposal"]["arabic"] is True
    assert items[fl.id].kind == ActionKind.send_proposal
    assert items[fl.id].params["credits"] is True and items[mq.id].params["credits"] is False


def test_daily_cap_per_platform(db: sessionmaker[Session]) -> None:  # noqa: F811
    with db.begin() as s:
        s.add_all([gig("Python API one"), gig("Python API two"), gig("Python API", "freelancer")])
    counts = asyncio.run(draft_proposals(db, cfg(daily_drafts=1), FakeAI(GOOD)))
    assert counts == {"drafted": 2, "capped": 1, "not_drafted": 0}
    again = asyncio.run(draft_proposals(db, cfg(daily_drafts=1), FakeAI(GOOD)))
    assert again == {"drafted": 0, "capped": 1, "not_drafted": 0}  # still today: waits


def test_invented_twice_leaves_the_draft_empty(db: sessionmaker[Session]) -> None:  # noqa: F811
    with db.begin() as s:
        s.add(gig())
    asyncio.run(draft_proposals(db, cfg(), FakeAI(INVENTED)))
    with db() as s:
        row = s.scalars(select(Job).filter_by(kind=JobKind.gig)).one()
        assert row.state == JobState.needs_user
        assert row.data["proposal"]["text"] == ""
        assert row.data["proposal"]["problem"] == "unchecked_claims"
