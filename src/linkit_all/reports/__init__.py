"""Reports (CLAUDE.md 5.8): pure functions over a Session, plus CSV and PDF export.

Exports hold job metadata only. Never CV text, answers, passwords or email contents.
"""

import csv
import io
from collections import defaultdict
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from typing import Any

import pymupdf
from sqlalchemy import ColumnElement, Select, func, select
from sqlalchemy.orm import InstrumentedAttribute, Session, selectinload

from linkit_all.core.models import Job, JobEvent, JobKind, JobState, Outcome, Run, utcnow
from linkit_all.matching.trash import visible

# Job states at or past each funnel step.
RANKED = {JobState.ranked, JobState.scored, JobState.below_threshold, JobState.awaiting_review,
          JobState.queued_apply, JobState.tailored, JobState.applying, JobState.needs_user,
          JobState.applied, JobState.failed, JobState.skipped}  # fmt: skip
TO_APPLY = {JobState.queued_apply, JobState.tailored, JobState.applying, JobState.needs_user,
            JobState.applied, JobState.failed}  # fmt: skip
OUTCOMES = (JobState.applied, JobState.failed, JobState.skipped, JobState.needs_user)
OVER_TIME_DAYS = 90
MIN_SAMPLE = 5  # fewer applications than this in a group: no rate, "not enough data"
POSITIVE = {Outcome.interview, Outcome.offer, Outcome.hired, Outcome.declined}
BOARD_LIMIT = 100


def _midnight(d: date) -> datetime:
    return datetime.combine(d, datetime.min.time())


def _conds(
    run_id: int | None, since: date | None, kind: JobKind = JobKind.job
) -> list[ColumnElement[bool]]:
    conds: list[ColumnElement[bool]] = [Job.kind == kind]  # jobs and gigs never mix
    if run_id is not None:
        conds.append(Job.run_id == run_id)
    if since is not None:
        conds.append(Job.created_at >= _midnight(since))
    return conds


def _grouped(
    s: Session,
    key: InstrumentedAttribute[Any],
    conds: Sequence[ColumnElement[bool]],
    limit: int | None,
) -> list[dict[str, Any]]:
    """Per-key found + applied/failed/skipped/needs_user counts, biggest first."""
    rows = s.execute(select(key, Job.state, func.count()).where(*conds).group_by(key, Job.state))
    table: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"found": 0, **{str(o): 0 for o in OUTCOMES}}
    )
    for name, state, n in rows:
        row = table[name or "unknown"]
        row["found"] += n
        if state in OUTCOMES:
            row[str(state)] += n
    out = [{"name": name, **row} for name, row in table.items()]
    if limit:  # a board with no apply outcome yet is just noise
        out = [r for r in out if any(r[str(o)] for o in OUTCOMES)]
    out.sort(key=lambda r: (-r["found"], r["name"]))
    return out[:limit]


def _per_run(s: Session, since: date | None, kind: JobKind) -> list[dict[str, Any]]:
    q = select(Run).order_by(Run.id.desc()).limit(50)
    if since is not None:
        q = q.where(Run.started_at >= _midnight(since))
    runs = list(s.scalars(q))
    ids = [r.id for r in runs]
    counts: dict[int, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for run_id, state, n in s.execute(
        select(Job.run_id, Job.state, func.count())
        .where(Job.run_id.in_(ids), Job.kind == kind)
        .group_by(Job.run_id, Job.state)
    ):
        if run_id is not None:
            counts[run_id][str(state)] = n
    return [
        {
            "run_id": r.id,
            "status": str(r.status),
            "started_at": r.started_at.isoformat(),
            "found": sum(counts[r.id].values()),
            **{str(o): counts[r.id][str(o)] for o in OUTCOMES},
        }
        for r in runs
    ]


def _over_time(
    s: Session, run_id: int | None, since: date | None, kind: JobKind
) -> list[dict[str, Any]]:
    today = utcnow().date()
    first = today - timedelta(days=OVER_TIME_DAYS - 1)
    if since:
        first = max(since, first)
    q: Select[Any] = (
        select(func.date(JobEvent.at), JobEvent.to_state, func.count())
        .join(Job, Job.id == JobEvent.job_id)
        .where(JobEvent.to_state.in_(OUTCOMES), JobEvent.at >= _midnight(first), Job.kind == kind)
        .group_by(func.date(JobEvent.at), JobEvent.to_state)
    )
    if run_id is not None:
        q = q.where(Job.run_id == run_id)
    days: dict[str, dict[str, int]] = {}
    for i in range((today - first).days + 1):
        days[(first + timedelta(days=i)).isoformat()] = {str(o): 0 for o in OUTCOMES}
    for day, state, n in s.execute(q):
        if day in days:
            days[day][str(state)] = n
    return [{"date": d, **v} for d, v in days.items()]


def _band(score: int | None) -> str:
    if score is None:
        return "unscored"
    return "strong" if score >= 8 else "possible" if score >= 5 else "weak"


def _calibration(s: Session, conds: Sequence[ColumnElement[bool]]) -> dict[str, Any]:
    """Do higher scores lead to interviews for you? Interview-or-better per applied job, by
    score band, ATS and source. Advisory only: it never changes thresholds or scores.
    Logic adapted from career-ops (MIT)."""
    rows = s.execute(
        select(Job.score, Job.ats, Job.source, Job.outcome).where(
            Job.state == JobState.applied, *conds
        )
    ).all()
    groups: dict[str, dict[str, list[bool]]] = {"band": {}, "ats": {}, "source": {}}
    for score, ats, source, outcome in rows:
        good = outcome in POSITIVE
        for kind, key in (("band", _band(score)), ("ats", ats or "unknown"), ("source", source)):
            groups[kind].setdefault(key, []).append(good)

    def table(kind: str) -> list[dict[str, Any]]:
        out = []
        for name, hits in groups[kind].items():
            enough = len(hits) >= MIN_SAMPLE
            out.append({"name": name, "applied": len(hits), "interviews": sum(hits),
                        "rate": round(sum(hits) / len(hits), 3) if enough else None,
                        "enough": enough})  # fmt: skip
        return sorted(out, key=lambda r: (-r["applied"], r["name"]))

    return {"min_sample": MIN_SAMPLE, "by_band": table("band"), "by_ats": table("ats"),
            "by_source": table("source")}  # fmt: skip


def build_report(
    s: Session,
    run_id: int | None = None,
    since: date | None = None,
    kind: JobKind = JobKind.job,
) -> dict[str, Any]:
    conds = _conds(run_id, since, kind)
    states = dict(
        s.execute(select(Job.state, func.count()).where(*conds).group_by(Job.state)).all()
    )
    tiers = dict(
        s.execute(
            select(Job.tier, func.count())
            .where(Job.tier.is_not(None), visible(kind), *conds)
            .group_by(Job.tier)
        ).all()
    )
    scored = s.scalar(select(func.count()).where(Job.score.is_not(None), *conds)) or 0
    by_source = s.execute(
        select(Job.source, Job.state, func.count()).where(*conds).group_by(Job.source, Job.state)
    ).all()
    sources: dict[str, dict[str, int]] = {}
    for source, state, count in by_source:
        row = sources.setdefault(source, {"total": 0})
        row["total"] += count
        row[str(state)] = count
    return {
        "funnel": [
            {"step": "Found", "count": sum(states.values())},
            {"step": "Passed filters", "count": sum(states.get(x, 0) for x in RANKED)},
            {"step": "AI scored", "count": scored},
            {"step": "Queued to apply", "count": sum(states.get(x, 0) for x in TO_APPLY)},
            {"step": "Applied", "count": states.get(JobState.applied, 0)},
        ],
        "tiers": {str(k): v for k, v in tiers.items()},
        "states": {str(k): v for k, v in states.items()},
        "sources": sources,
        "per_platform": {
            "source": _grouped(s, Job.source, conds, None),
            "ats": _grouped(s, Job.ats, conds, None),
        },
        "per_board": _grouped(s, Job.company, conds, BOARD_LIMIT),
        "per_run": _per_run(s, since, kind),
        "over_time": _over_time(s, run_id, since, kind),
        "calibration": _calibration(s, conds),
        "filter": {"run_id": run_id, "since": since.isoformat() if since else None},
    }


# --- exports ---------------------------------------------------------------------------

CSV_COLUMNS = ["job_id", "title", "company", "source", "ats", "state", "score", "tier",
               "applied_at", "last_event_at", "url"]  # fmt: skip
# gigs: "applied_at" is when the user said "I sent it"
GIG_COLUMNS = ["budget_min", "budget_max", "currency", "pay", "proposals", "difficulty",
               "est_hours"]  # fmt: skip


def _safe(v: Any) -> Any:
    """Stop spreadsheets running a job title that starts with = + - @ as a formula."""
    return "'" + v if isinstance(v, str) and v[:1] in ("=", "+", "-", "@") else v


def export_csv(
    s: Session, run_id: int | None = None, since: date | None = None, kind: JobKind = JobKind.job
) -> str:
    last = (
        select(func.max(JobEvent.at))
        .where(JobEvent.job_id == Job.id)
        .correlate(Job)
        .scalar_subquery()
    )
    applied_at = (
        select(func.max(JobEvent.at))
        .where(JobEvent.job_id == Job.id, JobEvent.to_state == JobState.applied)
        .correlate(Job)
        .scalar_subquery()
    )
    q = (
        select(Job, applied_at, last)
        .where(Job.state.in_(TO_APPLY | {JobState.skipped}), *_conds(run_id, since, kind))
        .order_by(Job.id)
    )
    gigs = kind == JobKind.gig
    if gigs:
        q = q.options(selectinload(Job.gig))
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(CSV_COLUMNS + (GIG_COLUMNS if gigs else []))
    for job, applied, last_at in s.execute(q):
        extra = [_cell(getattr(job.gig, c, None)) for c in GIG_COLUMNS] if gigs else []
        w.writerow([
            job.id, _safe(job.title), _safe(job.company), job.source, job.ats or "",
            str(job.state), "" if job.score is None else job.score,
            str(job.tier) if job.tier else "",
            applied.isoformat() if applied else "", last_at.isoformat() if last_at else "",
            job.url, *extra,
        ])  # fmt: skip
    return buf.getvalue()


def _cell(v: Any) -> Any:
    if v is None:
        return ""
    return f"{v:g}" if isinstance(v, float) else str(v) if hasattr(v, "value") else v


def _table(header: list[str], rows: list[list[Any]]) -> list[str]:
    cells = [header] + [[str(c) for c in r] for r in rows]
    widths = [max(len(r[i]) for r in cells) for i in range(len(header))]
    return [
        "  ".join(
            c.ljust(w) if i == 0 else c.rjust(w)
            for i, (c, w) in enumerate(zip(r, widths, strict=True))
        )
        for r in cells
    ]


def export_pdf(
    s: Session, run_id: int | None = None, since: date | None = None, kind: JobKind = JobKind.job
) -> bytes:
    rep = build_report(s, run_id, since, kind)
    scope = f"run #{run_id}" if run_id is not None else "all runs"
    gigs = kind == JobKind.gig
    noun = "Gigs" if gigs else "Jobs"
    lines = [
        "LinKit All - gig proposal report" if gigs else "LinKit All - application report",
        f"Generated {utcnow():%Y-%m-%d %H:%M} UTC. Scope: {scope}"
        + (f", since {since.isoformat()}" if since else ", all time"),
        "",
        "Funnel",
        *_table(["Step", noun], [[f["step"], f["count"]] for f in rep["funnel"]]),
        "",
        "By platform (gig site)" if gigs else "By platform (job source)",
        *_table(
            ["Source", "Found", "Applied", "Failed", "Skipped", "Needs you"],
            [
                [r["name"], r["found"], r["applied"], r["failed"], r["skipped"], r["needs_user"]]
                for r in rep["per_platform"]["source"]
            ],
        ),
    ]
    if not gigs:  # a gig site has no ATS
        lines += [
            "",
            "By ATS",
            *_table(
                ["ATS", "Found", "Applied", "Failed", "Skipped", "Needs you"],
                [
                    [
                        r["name"],
                        r["found"],
                        r["applied"],
                        r["failed"],
                        r["skipped"],
                        r["needs_user"],
                    ]
                    for r in rep["per_platform"]["ats"]
                ],
            ),
        ]
    doc = pymupdf.open()
    page = doc.new_page()
    y = 50.0
    for i, line in enumerate(lines):
        if y > 790:
            page, y = doc.new_page(), 50.0
        size = 15 if i == 0 else 9
        page.insert_text((40, y), line[:110], fontname="cour", fontsize=size)
        y += size + 5
    data = bytes(doc.tobytes())
    doc.close()
    return data
