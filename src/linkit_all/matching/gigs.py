"""Gig matching (CLAUDE.md §5.6): the rank and score stages for kind = gig rows.

rank:  enriched -> filtered_out (a gig rule or a scam) | ranked | below_threshold (low local match)
score: ranked -> scored -> queued_apply (high: a proposal is drafted first, never sent by us)
       | awaiting_review (mid) | below_threshold (low)

Same tiers and trust thresholds as jobs. No one-per-company rule (a client posts many gigs), no
ghost score (a gig's life is days, not months), no low-tier opt-in (gigs are never auto-sent).
"""

import re
from pathlib import Path
from typing import Any, Literal

from loguru import logger
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from linkit_all.core import fx
from linkit_all.core.models import Difficulty, Job, JobKind, JobState, Profile, Tier
from linkit_all.core.runs import pause_run
from linkit_all.core.search import GigSearchSection, SearchConfig
from linkit_all.core.state import transition
from linkit_all.matching.rank import Embed, cv_text, skill_overlap
from linkit_all.matching.score import _NEXT, MAX_TRUST_FLAGS, tier_for
from linkit_all.matching.trust import Verdict
from linkit_all.matching.trust.normalize import fold_arabic, light
from linkit_all.matching.trust.scam import HIGH_FROM, MEDIUM_FROM, score_scam
from linkit_all.matching.trust_stage import add_ai_flag, allowed, top_codes
from linkit_all.providers.base import LLMProvider, UsageLimitError, render
from linkit_all.sources.text import norm, norm_company

CV_CHARS = 6000
GIG_CHARS = 1500

# Gig-site scams beyond the job ones (score_scam already reads fees and Telegram/WhatsApp/chat).
# ponytail: no negation check ("never pay outside the site" would count); add if it misfires.
_GIG_SIGNALS = (
    ("free_sample", 20, re.compile(
        r"(?<![a-z])(?:free|unpaid)\s+(?:sample|test|trial|demo)s?(?![a-z])"
        r"|(?<![a-z])(?:sample|test task|trial task)s?\s+(?:for\s+free|at\s+no\s+cost|unpaid)"
        + "|" + fold_arabic(r"(?:عين[ةه]|تجرب[ةه]|اختبار|نموذج)\s+مجاني|عمل\s+مجاني"))),
    ("pay_off_platform", 26, re.compile(
        r"(?<![a-z])(?:pay|paid|payment|deal|work)\s+(?:\w+\s+){0,3}(?:outside|off)\s+(?:of\s+)?"
        r"(?:the\s+)?(?:platform|site|website|freelancer|mostaql|khamsat|upwork)(?![a-z])"
        + "|" + fold_arabic(r"(?:الدفع|التعامل|التواصل|العمل)\s+(?:\S+\s+){0,2}خارج\s+"
                            r"(?:المنص[ةه]|الموقع|مستقل|خمسات)"))),
)  # fmt: skip


class GigScore(BaseModel):
    job_id: int
    fit: int = Field(ge=1, le=10)
    difficulty: Literal["easy", "mid", "hard"] = "mid"  # for this CV, not in general
    est_hours: float | None = Field(None, ge=0)
    reasons: list[str] = []
    missing_skills: list[str] = []
    red_flags: list[str] = []
    legit: Literal["ok", "suspicious", "scam"] = "ok"
    trust_flags: list[str] = []

    @field_validator("difficulty", mode="before")
    @classmethod
    def _known_difficulty(cls, v: Any) -> Any:
        return v if v in ("easy", "mid", "hard") else "mid"

    @field_validator("legit", mode="before")
    @classmethod
    def _known_legit(cls, v: Any) -> Any:
        return v if v in ("ok", "suspicious", "scam") else "ok"

    @field_validator("trust_flags")
    @classmethod
    def _cap(cls, v: list[str]) -> list[str]:
        return v[:MAX_TRUST_FLAGS]


class GigBatch(BaseModel):
    results: list[GigScore]


def gig_rule(
    job: Job, gs: GigSearchSection, data_dir: Path | None = None
) -> tuple[str, str] | None:
    """(event code, reason) of the first gig rule this gig breaks; None when it passes. A fact the
    site does not show (no budget, no bid count) never drops a gig."""
    g = job.gig
    if g is None:
        return None
    if g.pay and g.pay not in gs.pay:
        return "gig_pay_type", f"{g.pay} pay is not on your list"
    if g.language and gs.languages and g.language not in gs.languages:
        return "gig_language", f"written in {g.language}"
    if g.client_country and norm(g.client_country) in {norm(c) for c in gs.block_client_countries}:
        return "gig_client_country", f"client in {g.client_country}"
    if gs.max_proposals and g.proposals is not None and g.proposals > gs.max_proposals:
        return "gig_too_many_bids", f"{g.proposals} proposals already"
    floor = gs.min_hourly_usd if g.pay == "hourly" else gs.min_fixed_usd
    top = g.budget_max or g.budget_min
    if floor and top and g.currency:
        usd = fx.convert(top, g.currency, "USD", data_dir)
        if usd is not None and usd < floor:
            return "gig_budget_low", f"budget about {usd:,.0f} USD, under {floor}"
    return None


def gig_scam(job: Job) -> dict[str, Any]:
    """The job scam verdict plus the gig-site signals, as stored in data["trust"]["scam"]."""
    v: Verdict = score_scam(job.title, job.company, job.description, None, None)
    signals = [{"code": s.code, "weight": s.weight, "evidence": s.evidence} for s in v.signals]
    text = fold_arabic(light(f"{job.title}\n{job.description}"))
    score = v.score
    for code, weight, rx in _GIG_SIGNALS:
        if m := rx.search(text):
            signals.append({"code": code, "weight": weight, "evidence": m.group()[:80]})
            score = min(100, score + weight)
    band = "low" if score < MEDIUM_FROM else "medium" if score < HIGH_FROM else "high"
    return {"score": score, "band": band, "signals": signals}


def rank_gigs(
    db: sessionmaker[Session], cfg: SearchConfig, embed: Embed, data_dir: Path | None = None
) -> dict[str, int]:
    """enriched gigs -> filtered_out | ranked | below_threshold. No-op when there are none."""
    counts = {"ranked": 0, "filtered_out": 0, "low": 0}
    gs, t = cfg.gig_search, cfg.trust
    with db.begin() as s:
        gigs = list(s.scalars(select(Job).filter_by(kind=JobKind.gig, state=JobState.enriched)))
        if not gigs:
            return counts
        profile = s.get(Profile, 1)
        if profile is None:
            raise ValueError("No profile yet: run `linkit profile import profile.json`")
        keep = []
        for job in gigs:
            if broken := gig_rule(job, gs, data_dir):
                transition(s, job, JobState.filtered_out, broken[1], code=broken[0])
                counts["filtered_out"] += 1
                continue
            if t.enabled:
                scam = gig_scam(job)
                job.data = {**job.data, "trust": {"scam": scam}}
                trust_ok = norm_company(job.company) in allowed(cfg)
                if scam["score"] >= t.scam_threshold and not trust_ok:
                    job.data = {**job.data, "trust_filter": "scam"}
                    transition(
                        s, job, JobState.filtered_out,
                        f"looks like a scam (score {scam['score']}): "
                        f"{top_codes(job.data['trust'], 'scam')}",
                        code="scam_suspected", params={"score": scam["score"]},
                    )  # fmt: skip
                    counts["filtered_out"] += 1
                    continue
            keep.append(job)
        if not keep:
            return counts
        vecs = embed([cv_text(profile)] + [f"{j.title}\n{j.description}" for j in keep])
        for job, cos in zip(keep, vecs[1:] @ vecs[0], strict=True):
            skills = " ".join(job.gig.skills) if job.gig else ""
            overlap = skill_overlap(profile.skills, f"{job.title} {job.description} {skills}")
            rank = round(0.8 * float(cos) + 0.2 * overlap if profile.skills else float(cos), 4)
            job.data = {**job.data, "rank": rank, "skill_overlap": round(overlap, 3)}
            transition(s, job, JobState.ranked, f"local rank {rank:.3f}", code="local_rank",
                       params={"rank": rank})  # fmt: skip
            if rank < gs.min_rank:
                job.tier = Tier.low
                transition(s, job, JobState.below_threshold, "weak local match: no AI rating",
                           code="gig_below_rank", params={"rank": rank})  # fmt: skip
                counts["low"] += 1
            else:
                counts["ranked"] += 1
    return counts


async def score_gigs(
    db: sessionmaker[Session], cfg: SearchConfig, provider: LLMProvider, run_id: int | None = None
) -> dict[str, int]:
    """ranked gigs -> scored -> a tier, in batches through `gig_score.j2`."""
    counts = {"high": 0, "mid": 0, "low": 0, "not_scored": 0}
    with db.begin() as s:
        ranked = list(s.scalars(select(Job).filter_by(kind=JobKind.gig, state=JobState.ranked)))
        if not ranked:
            return counts
        profile = s.get(Profile, 1)
        if profile is None:
            raise ValueError("No profile yet: run `linkit profile import profile.json`")
        ranked.sort(key=lambda j: -j.data.get("rank", 0))
        top, rest = ranked[: cfg.matching.ai_max_jobs], ranked[cfg.matching.ai_max_jobs :]
        for job in rest:
            job.tier = Tier.low
            transition(s, job, JobState.below_threshold, "outside the top ranked gigs",
                       code="below_top")  # fmt: skip
        counts["low"] += len(rest)
        size = min(cfg.matching.batch_size, provider.max_batch or cfg.matching.batch_size)
        items = [_item(j) for j in top]
        batches = [items[i : i + size] for i in range(0, len(items), size)]
        cv = cv_text(profile)[:CV_CHARS]
    skills = ", ".join(cfg.gig_search.skills)

    for n, batch in enumerate(batches, 1):
        try:
            result = await provider.complete(
                render("gig_score.j2", cv=cv, skills=skills, gigs=batch), GigBatch
            )
        except UsageLimitError as e:  # pause cleanly; ranked gigs are scored on resume
            logger.bind(code=e.code, params={"batches": n - 1}).warning(
                "AI stopped after {} gig batches: {}", n - 1, e
            )
            if run_id is not None:
                pause_run(db, run_id, e.message, e.code,
                          {"provider": e.provider, "until": e.until})  # fmt: skip
            counts["not_scored"] += sum(len(b) for b in batches[n - 1 :])
            break
        scores = {r.job_id: r for r in result.results}
        with db.begin() as s:
            for item in batch:
                job = s.get_one(Job, item["id"])
                if (r := scores.get(job.id)) is None:
                    counts["not_scored"] += 1  # stays ranked; the next score run retries it
                    continue
                job.score, job.tier = r.fit, tier_for(r.fit, cfg)
                job.data = {**job.data, "ai": r.model_dump(exclude={"job_id"})}
                if job.gig is not None:
                    job.gig.difficulty, job.gig.est_hours = Difficulty(r.difficulty), r.est_hours
                if add_ai_flag(job, r.legit) and job.tier == Tier.high:
                    job.tier = Tier.mid  # the AI calls it a scam: a person decides
                transition(s, job, JobState.scored, f"AI score {r.fit}", code="ai_scored",
                           params={"score": r.fit})  # fmt: skip
                transition(s, job, _NEXT[job.tier], f"tier {job.tier}", code="tier_set",
                           params={"tier": str(job.tier)})  # fmt: skip
                counts[job.tier] += 1
    return counts


def _item(job: Job) -> dict[str, Any]:
    g = job.gig
    budget = ""
    if g and (g.budget_min or g.budget_max):
        low, high = g.budget_min or g.budget_max, g.budget_max or g.budget_min
        span = f"{low:g}" if low == high else f"{low:g}-{high:g}"
        budget = f"{span} {g.currency or ''}{' per hour' if g.pay == 'hourly' else ''}".strip()
    return {"id": job.id, "title": job.title, "description": job.description[:GIG_CHARS],
            "budget": budget, "duration": g.duration if g else "",
            "skills": ", ".join(g.skills) if g else ""}  # fmt: skip
