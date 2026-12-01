"""Track D step 3: gig rules, gig scam signals, local rank and the AI score for gigs."""

import asyncio
import json
import re
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from test_matching import db, fake_embed, job  # noqa: F401 - db is a fixture

from linkit_all.core.models import Difficulty, Gig, GigPay, Job, JobEvent, JobKind, JobState, Tier
from linkit_all.core.search import SearchConfig
from linkit_all.matching.gigs import GigScore, gig_rule, gig_scam, rank_gigs, score_gigs
from linkit_all.providers.base import LLMProvider

BACKEND = "Build backend services in Python and Go: scalable APIs for 2M users"


def gig(title: str = "Python API", description: str = BACKEND, **g: Any) -> Job:
    row = job(title=title, company="Client", description=description, kind=JobKind.gig)
    row.gig = Gig(**{"pay": GigPay.fixed, **g})
    return row


def cfg(**gs: Any) -> SearchConfig:
    return SearchConfig.model_validate({"gig_search": {"platforms": ["mostaql"], **gs}})


@pytest.mark.parametrize(
    ("g", "gs", "code"),
    [
        ({}, {}, None),
        ({"pay": GigPay.hourly}, {"pay": ["fixed"]}, "gig_pay_type"),
        ({"language": "fr"}, {}, "gig_language"),
        ({"client_country": "Narnia"}, {"block_client_countries": ["narnia"]}, "gig_client_country"),
        ({"proposals": 40}, {"max_proposals": 30}, "gig_too_many_bids"),
        ({"proposals": 40}, {}, None),  # 0 = no cap
        ({"budget_max": 50, "currency": "USD"}, {"min_fixed_usd": 100}, "gig_budget_low"),
        ({"budget_max": 37500, "currency": "INR"}, {"min_fixed_usd": 100}, None),  # ~400 USD
        ({"budget_max": 20, "currency": "USD", "pay": GigPay.hourly}, {"min_fixed_usd": 100}, None),
        ({"budget_max": 20, "currency": "USD", "pay": GigPay.hourly}, {"min_hourly_usd": 25},
         "gig_budget_low"),
        ({}, {"min_fixed_usd": 100}, None),  # no budget shown: never dropped for it
    ],
)  # fmt: skip
def test_gig_rules(g: dict[str, Any], gs: dict[str, Any], code: str | None) -> None:
    got = gig_rule(gig(**g), cfg(**gs).gig_search)
    assert (got[0] if got else None) == code


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("Send a free sample logo first, then we talk", "free_sample"),
        ("Unpaid test task before hiring", "free_sample"),
        ("أريد عينة مجانية قبل الاتفاق", "free_sample"),
        ("Payment will be outside the platform via bank", "pay_off_platform"),
        ("نفضل الدفع خارج الموقع لتوفير العمولة", "pay_off_platform"),
        ("Contact me on Telegram for details", "off_platform_telegram"),  # the job scorer's rule
    ],
)
def test_gig_scam_signals(text: str, code: str) -> None:
    scam = gig_scam(gig(description=text))
    assert code in {s["code"] for s in scam["signals"]}
    assert scam["score"] > gig_scam(gig())["score"]


def test_rank_gigs_leaves_jobs_alone(db: sessionmaker[Session]) -> None:  # noqa: F811
    with db.begin() as s:
        s.add(job(state=JobState.enriched))  # a job: rank_jobs' business
        for g in (
            gig("Python Go backend API"),
            gig("Logo for a bakery", "Design a cute logo with pastel colours"),
            gig("Python Go API", language="fr"),
            gig("Python Go backend", BACKEND + " Send a free sample first. Pay outside the site."),
        ):
            g.state = JobState.enriched
            s.add(g)
    counts = rank_gigs(db, cfg(), fake_embed)
    assert counts == {"ranked": 1, "filtered_out": 2, "low": 1}
    with db() as s:
        by_title = {j.title: j for j in s.scalars(select(Job).filter_by(kind=JobKind.gig))}
        codes = {
            t: [e.code for e in s.scalars(select(JobEvent).filter_by(job_id=j.id))]
            for t, j in by_title.items()
        }
        assert s.scalars(select(Job.state).filter_by(kind=JobKind.job)).one() == JobState.enriched
    assert by_title["Python Go backend API"].state == JobState.ranked
    assert by_title["Logo for a bakery"].state == JobState.below_threshold
    assert by_title["Logo for a bakery"].tier == Tier.low
    assert codes["Logo for a bakery"] == ["local_rank", "gig_below_rank"]
    assert codes["Python Go API"] == ["gig_language"]
    assert codes["Python Go backend"] == ["scam_suspected"]
    assert rank_gigs(db, cfg(), fake_embed) == {"ranked": 0, "filtered_out": 0, "low": 0}


class FakeGigAI(LLMProvider):
    name = "fake"

    def __init__(self, results: dict[str, dict[str, Any]]) -> None:
        super().__init__("fake")
        self.results = results  # by gig title
        self.prompts: list[str] = []

    async def _call(self, prompt: str) -> str:
        self.prompts.append(prompt)
        ids = re.findall(r"=== job_id (\d+) ===\n(.+)\n", prompt)
        out = [{"job_id": int(i), **self.results[t]} for i, t in ids if t in self.results]
        return json.dumps({"results": out})


def test_score_gigs_sets_tier_difficulty_and_hours(db: sessionmaker[Session]) -> None:  # noqa: F811
    with db.begin() as s:
        for title, rank in (("Go API", 0.9), ("Python bot", 0.8), ("Odd one", 0.7)):
            g = gig(title, budget_min=250, budget_max=750, currency="USD", duration="7 days",
                    skills=["Go"])  # fmt: skip
            g.state, g.data = JobState.ranked, {"rank": rank}
            s.add(g)
        s.add(job(title="A job", state=JobState.ranked, data={"rank": 1.0}))
    ai = FakeGigAI({
        "Go API": {"fit": 9, "difficulty": "easy", "est_hours": 12, "reasons": ["Go"]},
        "Python bot": {"fit": 9, "difficulty": "nope", "legit": "scam"},
        "Odd one": {"fit": 3},
    })  # fmt: skip
    counts = asyncio.run(score_gigs(db, cfg(skills=["golang"]), ai))
    assert counts == {"high": 1, "mid": 1, "low": 1, "not_scored": 0}
    prompt = ai.prompts[0]
    assert "Budget: 250-750 USD" in prompt and "Duration: 7 days" in prompt and "golang" in prompt
    assert "A job" not in prompt and "Built scalable" in prompt  # gigs only; the CV is there
    with db() as s:
        rows = {j.title: j for j in s.scalars(select(Job).filter_by(kind=JobKind.gig))}
        go, bot, odd = rows["Go API"], rows["Python bot"], rows["Odd one"]
        assert (go.state, go.tier, go.score) == (JobState.queued_apply, Tier.high, 9)
        assert go.gig and (go.gig.difficulty, go.gig.est_hours) == (Difficulty.easy, 12)
        assert (bot.state, bot.tier) == (JobState.awaiting_review, Tier.mid)  # a person decides
        assert bot.gig and bot.gig.difficulty == Difficulty.mid
        assert odd.state == JobState.below_threshold
        assert s.scalars(select(Job.state).filter_by(kind=JobKind.job)).one() == JobState.ranked


def test_gig_score_reads_unknown_values_safely() -> None:
    r = GigScore.model_validate({"job_id": 1, "fit": 5, "difficulty": "x", "legit": "?",
                                 "trust_flags": ["a", "b", "c", "d"]})  # fmt: skip
    assert (r.difficulty, r.legit, len(r.trust_flags), r.est_hours) == ("mid", "ok", 3, None)
