"""Gig proposal drafts (CLAUDE.md §5.6). The app never sends a proposal: the user does.

queued_apply gig -> a short English draft (+ a bid only from the profile's rate) -> needs_user
(`send_proposal`); the user sends it on the site and presses "I sent it" -> applied.

The model writes the middle only; greeting and name are added here. The draft is checked by
rules against the CV, the locked facts, the profile and the gig post: anything it states that
none of them hold (a number, a date, a job title, a name) gets one rewrite, then the draft is
left empty for the user to write.
"""

from datetime import datetime
from pathlib import Path
from typing import Any

from loguru import logger
from pydantic import BaseModel, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from linkit_all.apply.answers import ApplicationAnswers
from linkit_all.apply.prose import clean, retry_note
from linkit_all.core import fx
from linkit_all.core.models import (
    ActionItem,
    ActionKind,
    Gig,
    GigPay,
    Job,
    JobKind,
    JobState,
    LockedFact,
    Profile,
    utcnow,
)
from linkit_all.core.search import SearchConfig
from linkit_all.core.state import transition
from linkit_all.matching.rank import cv_text
from linkit_all.providers.base import LLMProvider, ProviderError, UsageLimitError, render
from linkit_all.tailor.patches import has_arabic
from linkit_all.tailor.verify.facts import new_facts

MAX_WORDS = 150
CV_CHARS = 6000
GIG_CHARS = 3000
# ponytail: from the sites' help pages as of 2026-12; add a platform when its proposals cost.
COSTS_CREDITS = frozenset({"freelancer"})  # free plans get a monthly bid allowance
_PRONOUNS = ("i", "i'm", "i've", "i'd", "i'll", "i’m", "i’ve", "i’d", "i’ll")  # noqa: RUF001
MESSAGE = 'proposal draft ready: open the gig, send it yourself, then press "I sent it"'


class ProposalText(BaseModel):
    text: str

    @field_validator("text")
    @classmethod
    def _text(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("text is empty")
        if len(v.split()) > MAX_WORDS:
            raise ValueError(f"text is longer than {MAX_WORDS} words")
        return v


def bid(gig: Gig, answers: ApplicationAnswers, data_dir: Path | None = None) -> dict[str, Any]:
    """{"amount", "currency"} from the profile's hourly rate, for hourly gigs only; {} otherwise.
    Never a guess: a fixed-price bid is the user's call (est_hours is the AI's estimate)."""
    rate, own = answers.gig_hourly_rate, answers.gig_rate_currency.strip().upper() or "USD"
    if gig.pay != GigPay.hourly or not rate:
        return {}
    cur = (gig.currency or "").strip().upper()
    if cur and cur != own and (amount := fx.convert(rate, own, cur, data_dir)) is not None:
        return {"amount": round(amount), "currency": cur}
    return {"amount": rate, "currency": own}


def unchecked(text: str, sources: str, skills: list[str]) -> list[str]:
    """What `text` states that `sources` (CV, locked facts, profile, gig post) do not hold."""
    return new_facts(sources, text, (), [*skills, *_PRONOUNS])


async def write(
    provider: LLMProvider, gig: dict[str, str], cv: str, profile: str, sources: str,
    skills: list[str],
) -> tuple[str, str | None]:  # fmt: skip
    """(body, problem). problem "arabic" | "unchecked_claims" leaves the body empty."""
    prompt = render("gig_proposal.j2", gig=gig, cv=cv[:CV_CHARS], profile=profile)
    out = await provider.complete(prompt, ProposalText)
    note = retry_note(out.text)
    if has_arabic(out.text):
        note = "\n\nYour previous answer contained Arabic script. Write in English only." + note
    if found := unchecked(out.text, sources, skills):
        note += (
            "\n\nYour previous answer stated things the CV does not show: "
            f"{', '.join(found[:8])}. Write it again without them."
        )
    if note:  # one rewrite, uncached
        out = await provider.complete(prompt + note, ProposalText, use_cache=False)
        if has_arabic(out.text):
            return "", "arabic"
        if found := unchecked(out.text, sources, skills):
            logger.info("proposal draft dropped: {} unchecked claims", len(found))
            return "", "unchecked_claims"
    return clean(out.text), None


def _profile_facts(profile: Profile, a: ApplicationAnswers) -> str:
    """Non-sensitive facts the model may use (no pay, visa or demographics)."""
    facts = {
        "Name": profile.full_name,
        "Current title": a.current_title,
        "Years of experience": a.years_experience,
        "GitHub": a.github,
        "Portfolio": a.portfolio,
        "LinkedIn": a.linkedin,
    }
    return "\n".join(f"{k}: {v}" for k, v in facts.items() if v not in (None, ""))


def _drafts_today(s: Session) -> dict[str, int]:
    midnight = datetime.combine(utcnow().date(), datetime.min.time())
    rows = s.execute(
        select(Job.source, func.count())
        .join(ActionItem, ActionItem.job_id == Job.id)
        .where(ActionItem.kind == ActionKind.send_proposal, ActionItem.created_at >= midnight)
        .group_by(Job.source)
    )
    return {source: n for source, n in rows}


async def draft_proposals(
    db: sessionmaker[Session],
    cfg: SearchConfig,
    provider: LLMProvider,
    data_dir: Path | None = None,
) -> dict[str, int]:
    """queued_apply gigs -> needs_user (`send_proposal`), best score first, at most
    `gig_search.daily_drafts` per platform per day. Gigs over the cap wait for tomorrow."""
    counts = {"drafted": 0, "capped": 0, "not_drafted": 0}
    with db() as s:
        gigs = list(
            s.scalars(
                select(Job)
                .filter_by(kind=JobKind.gig, state=JobState.queued_apply)
                .order_by(Job.score.desc().nulls_last(), Job.id)
            )
        )
        if not gigs:
            return counts
        profile = s.get(Profile, 1)
        if profile is None:
            raise ValueError("No profile yet: run `linkit profile import profile.json`")
        answers = ApplicationAnswers.model_validate(profile.answers)
        cv = cv_text(profile)
        facts = _profile_facts(profile, answers)
        locked = "\n".join(s.scalars(select(LockedFact.text)))
        used = _drafts_today(s)
        name, skills = profile.full_name, list(profile.skills)
        todo = [(j.id, j.source, j.title, j.description, j.gig) for j in gigs]

    for job_id, source, title, description, gig in todo:
        if used.get(source, 0) >= cfg.gig_search.daily_drafts:
            counts["capped"] += 1
            continue
        post = {"title": title, "description": description[:GIG_CHARS],
                "skills": ", ".join(gig.skills) if gig else ""}  # fmt: skip
        sources = "\n".join([cv, locked, facts, title, description, post["skills"]])
        try:
            body, problem = await write(provider, post, cv, facts, sources, skills)
        except UsageLimitError:  # the stage pauses the run; queued gigs are drafted on resume
            raise
        except ProviderError as e:  # stays queued; the next apply run tries again
            logger.warning("proposal draft failed for job {}: {}", job_id, type(e).__name__)
            counts["not_drafted"] += 1
            continue
        arabic = bool(gig and gig.language == "ar")
        draft = {
            "text": f"Hello,\n\n{body}\n\n{name}" if body else "",
            "problem": problem,
            "bid": bid(gig, answers, data_dir) if gig else {},
            "arabic": arabic,
        }
        params = {"platform": source, "arabic": arabic, "credits": source in COSTS_CREDITS,
                  "problem": problem}  # fmt: skip
        with db.begin() as s:
            job = s.get_one(Job, job_id)
            if job.state != JobState.queued_apply:  # the user moved it meanwhile
                continue
            job.data = {**job.data, "proposal": draft}
            s.add(ActionItem(job_id=job_id, kind=ActionKind.send_proposal, message=MESSAGE,
                             code="send_proposal", params=params))  # fmt: skip
            transition(s, job, JobState.needs_user, MESSAGE, code="send_proposal", params=params)
        used[source] = used.get(source, 0) + 1
        counts["drafted"] += 1
    return counts
