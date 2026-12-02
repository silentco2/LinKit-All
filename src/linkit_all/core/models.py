"""SQLAlchemy models. `jobs.state` is the single source of truth for the pipeline."""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, ClassVar

from sqlalchemy import JSON, Enum, ForeignKey, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    # ponytail: naive UTC everywhere, SQLite has no timezone type.
    return datetime.now(UTC).replace(tzinfo=None)


class Base(DeclarativeBase):
    type_annotation_map: ClassVar[dict[Any, Any]] = {
        dict[str, Any]: JSON,
        list[str]: JSON,
        list[dict[str, Any]]: JSON,
    }


class JobState(StrEnum):
    discovered = "discovered"
    enriched = "enriched"
    filtered_out = "filtered_out"
    ranked = "ranked"
    scored = "scored"
    below_threshold = "below_threshold"
    awaiting_review = "awaiting_review"
    queued_apply = "queued_apply"
    tailored = "tailored"
    applying = "applying"
    needs_user = "needs_user"
    applied = "applied"
    failed = "failed"
    skipped = "skipped"


class Outcome(StrEnum):
    """What happened after applying. Beside the state machine: the job stays `applied`."""

    no_reply = "no_reply"
    rejected = "rejected"
    interview = "interview"
    offer = "offer"
    hired = "hired"
    declined = "declined"  # the user turned the offer down


class JobKind(StrEnum):
    """Which workspace a row belongs to (CLAUDE.md §4): a job, or a freelance gig (§5.6)."""

    job = "job"
    gig = "gig"


class GigPay(StrEnum):
    fixed = "fixed"
    hourly = "hourly"


class Difficulty(StrEnum):
    """How hard a gig is for this user's CV (AI score, §5.6)."""

    easy = "easy"
    mid = "mid"
    hard = "hard"


class Tier(StrEnum):
    high = "high"
    mid = "mid"
    low = "low"


class RunStatus(StrEnum):
    running = "running"
    paused = "paused"
    done = "done"
    failed = "failed"
    cancelled = "cancelled"


def _enum(cls: type[StrEnum]) -> Enum:
    # VARCHAR without CHECK constraint, so adding a member needs no migration.
    return Enum(cls, native_enum=False, length=32)


class Run(Base):
    __tablename__ = "runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    status: Mapped[RunStatus] = mapped_column(_enum(RunStatus), default=RunStatus.running)
    pause_reason: Mapped[str | None] = mapped_column(Text)  # English; the code below is translated
    reason_code: Mapped[str | None] = mapped_column(String(48))  # why paused / last failed
    reason_params: Mapped[dict[str, Any]] = mapped_column(default=dict)
    stages: Mapped[list[str]] = mapped_column(default=list)  # stages started on this run
    started_at: Mapped[datetime] = mapped_column(default=utcnow)
    finished_at: Mapped[datetime | None]
    stats: Mapped[dict[str, Any]] = mapped_column(default=dict)


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("runs.id"), index=True)
    source: Mapped[str] = mapped_column(String(64))
    url: Mapped[str] = mapped_column(Text, unique=True)  # normalized
    title: Mapped[str] = mapped_column(Text)
    company: Mapped[str] = mapped_column(Text)
    location: Mapped[str] = mapped_column(Text, default="")
    description: Mapped[str] = mapped_column(Text, default="")
    posted_at: Mapped[datetime | None]
    ats: Mapped[str | None] = mapped_column(String(32))
    dedupe_hash: Mapped[str] = mapped_column(String(64), index=True)
    kind: Mapped[JobKind] = mapped_column(
        _enum(JobKind), default=JobKind.job, server_default=JobKind.job, index=True
    )
    state: Mapped[JobState] = mapped_column(
        _enum(JobState), default=JobState.discovered, index=True
    )
    tier: Mapped[Tier | None] = mapped_column(_enum(Tier))
    score: Mapped[int | None]
    outcome: Mapped[Outcome | None] = mapped_column(_enum(Outcome))  # after `applied` only
    outcome_at: Mapped[datetime | None]
    data: Mapped[dict[str, Any]] = mapped_column(default=dict)  # source extras, AI reasons
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)

    events: Mapped[list["JobEvent"]] = relationship(
        back_populates="job", cascade="all, delete-orphan", order_by="JobEvent.id"
    )
    gig: Mapped["Gig | None"] = relationship(cascade="all, delete-orphan")  # kind = gig only


class Gig(Base):
    """A freelance gig's details beside its `jobs` row (kind = gig). Client facts only when the
    site shows them publicly; difficulty and est_hours come from the AI score."""

    __tablename__ = "gigs"

    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), primary_key=True)
    budget_min: Mapped[float | None]
    budget_max: Mapped[float | None]
    currency: Mapped[str | None] = mapped_column(String(3))  # ISO 4217
    pay: Mapped[GigPay | None] = mapped_column(_enum(GigPay))  # budget is per hour when hourly
    duration: Mapped[str] = mapped_column(Text, default="")  # as the site says it
    proposals: Mapped[int | None]  # how many freelancers already bid
    client_country: Mapped[str | None] = mapped_column(String(64))
    client_rating: Mapped[float | None]  # the site's own scale, usually out of 5
    client_spend: Mapped[float | None]  # in `currency`
    skills: Mapped[list[str]] = mapped_column(default=list)
    language: Mapped[str | None] = mapped_column(String(8))  # ISO 639-1 of the gig text
    difficulty: Mapped[Difficulty | None] = mapped_column(_enum(Difficulty))
    est_hours: Mapped[float | None]


class JobSighting(Base):
    """One row per (job, run) where a source returned the job: repost history."""

    __tablename__ = "job_sightings"
    __table_args__ = (UniqueConstraint("job_id", "run_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("runs.id"))
    seen_at: Mapped[datetime] = mapped_column(default=utcnow)
    url: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(64))


class JobEvent(Base):
    __tablename__ = "job_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    at: Mapped[datetime] = mapped_column(default=utcnow)
    from_state: Mapped[JobState | None] = mapped_column(_enum(JobState))
    to_state: Mapped[JobState] = mapped_column(_enum(JobState))
    message: Mapped[str] = mapped_column(Text, default="")
    code: Mapped[str | None] = mapped_column(String(48))  # stable id the UI translates
    params: Mapped[dict[str, Any]] = mapped_column(default=dict)  # values for that translation
    artifacts: Mapped[list[str]] = mapped_column(default=list)

    job: Mapped[Job] = relationship(back_populates="events")


class LLMCache(Base):
    __tablename__ = "llm_cache"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)  # sha256 of model+prompt
    model: Mapped[str] = mapped_column(String(128))
    response: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Profile(Base):
    """The user's profile. Single row (id=1) for now."""

    __tablename__ = "profile"

    id: Mapped[int] = mapped_column(primary_key=True)
    full_name: Mapped[str] = mapped_column(Text)
    email: Mapped[str] = mapped_column(Text)
    phone: Mapped[str] = mapped_column(Text, default="")
    location: Mapped[str] = mapped_column(Text, default="")  # derived from home_city/country
    address: Mapped[str] = mapped_column(Text, default="")
    postal_code: Mapped[str] = mapped_column(Text, default="")
    home_city: Mapped[str] = mapped_column(Text, default="")
    home_state: Mapped[str] = mapped_column(Text, default="")  # state, governorate or province
    home_country: Mapped[str] = mapped_column(Text, default="")  # ISO2
    skills: Mapped[list[str]] = mapped_column(default=list)  # the only skills tailoring may add
    cv_path: Mapped[str] = mapped_column(Text)  # base DOCX copied into the data dir
    cv_source_format: Mapped[str] = mapped_column(Text, default="docx")  # docx | odt | pdf
    cv_approved: Mapped[bool] = mapped_column(default=True)  # converted PDF bases start False
    answers: Mapped[dict[str, Any]] = mapped_column(
        default=dict
    )  # apply.answers.ApplicationAnswers
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class LockedFact(Base):
    """Exact text tailoring must never change (employers, titles, dates, degrees...)."""

    __tablename__ = "locked_facts"

    id: Mapped[int] = mapped_column(primary_key=True)
    text: Mapped[str] = mapped_column(Text, unique=True)


class TailoredCV(Base):
    __tablename__ = "tailored_cvs"

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    docx_path: Mapped[str] = mapped_column(Text)
    pdf_path: Mapped[str] = mapped_column(Text)
    applied: Mapped[list[dict[str, Any]]] = mapped_column(default=list)  # patches, for red-line UI
    rejected: Mapped[list[dict[str, Any]]] = mapped_column(default=list)  # patch + reason
    verify: Mapped[dict[str, Any]] = mapped_column(default=dict)
    # SHA-256 of the CV file it was tailored from; a retry after a new CV tailors again.
    # None on versions made before 2026-11-21: those are reused as before.
    base_sha: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class SearchConfigRow(Base):
    """The imported search.toml (validated by core.search.SearchConfig). Single row."""

    __tablename__ = "search_config"

    id: Mapped[int] = mapped_column(primary_key=True)
    data: Mapped[dict[str, Any]] = mapped_column(default=dict)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class SourceCheckpoint(Base):
    """Discovery progress per run and task, saved with every page so runs resume."""

    __tablename__ = "source_checkpoints"
    __table_args__ = (UniqueConstraint("run_id", "key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    key: Mapped[str] = mapped_column(Text)  # e.g. "greenhouse:stripe"
    next_page: Mapped[int] = mapped_column(default=0)
    done: Mapped[bool] = mapped_column(default=False)
    error: Mapped[str | None] = mapped_column(Text)


class Board(Base):
    """A company's job board on an ATS: found in Common Crawl, listed by the user, or detected
    on a careers page. Discovery crawls the active ones in rotation (oldest crawl first)."""

    __tablename__ = "boards"
    __table_args__ = (UniqueConstraint("ats", "slug"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    ats: Mapped[str] = mapped_column(String(32))
    slug: Mapped[str] = mapped_column(String(255))  # the plugin's board slug, e.g. "stripe"
    source: Mapped[str] = mapped_column(String(16))  # "commoncrawl" | "user" | "detected"
    active: Mapped[bool] = mapped_column(default=True, index=True)
    discovered_at: Mapped[datetime] = mapped_column(default=utcnow)
    last_crawled_at: Mapped[datetime | None]
    last_jobs: Mapped[int] = mapped_column(default=0)
    failures: Mapped[int] = mapped_column(default=0)  # failed crawls in a row


class SourceHealth(Base):
    """How a source did last time, from a run or a live check (sources/health.py). `key` is a
    plugin name ("remotive") or "company:" + an entry of your company list."""

    __tablename__ = "source_health"

    key: Mapped[str] = mapped_column(String(512), primary_key=True)
    at: Mapped[datetime] = mapped_column(default=utcnow)
    via: Mapped[str] = mapped_column(String(8))  # "run" | "check"
    jobs: Mapped[int] = mapped_column(default=0)
    error: Mapped[str | None] = mapped_column(Text)
    zero_streak: Mapped[int] = mapped_column(default=0)  # error-free runs in a row with no jobs
    ever_found: Mapped[bool] = mapped_column(default=False)


class AnswerEntry(Base):
    """Answer bank: questions answered before, reused when a new form asks the same thing."""

    __tablename__ = "answer_bank"

    id: Mapped[int] = mapped_column(primary_key=True)
    question: Mapped[str] = mapped_column(Text)
    answer: Mapped[Any] = mapped_column(JSON)  # str, list[str] or bool
    source: Mapped[str] = mapped_column(String(8))  # "user" or "ai"
    sensitive: Mapped[bool] = mapped_column(default=False)
    # "general", or only for one "role" / "company" (named in scope_name)
    scope: Mapped[str] = mapped_column(String(8), default="general", server_default="general")
    scope_name: Mapped[str] = mapped_column(Text, default="", server_default="")
    uses: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class ActionKind(StrEnum):
    unknown_question = "unknown_question"
    confirm_submit = "confirm_submit"
    confirm_email = "confirm_email"
    captcha = "captcha"
    validation_error = "validation_error"
    login_issue = "login_issue"
    two_factor = "two_factor"
    apply_by_hand = "apply_by_hand"  # the app got stuck: the user finishes it in their browser
    apply_in_browser = "apply_in_browser"  # ban-risk site: the extension fills, the user submits
    knockout = "knockout"  # the form asks a question whose honest answer rejects the application
    send_proposal = "send_proposal"  # gig: the draft is ready, the user sends it on the site


class ActionStatus(StrEnum):
    open = "open"
    resolved = "resolved"
    dismissed = "dismissed"


class ActionItem(Base):
    """Action Center: a parked job waiting for the user (CLAUDE.md §5.7)."""

    __tablename__ = "action_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    kind: Mapped[ActionKind] = mapped_column(_enum(ActionKind))
    status: Mapped[ActionStatus] = mapped_column(
        _enum(ActionStatus), default=ActionStatus.open, index=True
    )
    message: Mapped[str] = mapped_column(Text, default="")
    code: Mapped[str | None] = mapped_column(String(48))  # stable id the UI translates
    params: Mapped[dict[str, Any]] = mapped_column(default=dict)  # values for that translation
    questions: Mapped[list[dict[str, Any]]] = mapped_column(default=list)  # asked of the user
    answers: Mapped[dict[str, Any]] = mapped_column(
        default=dict
    )  # the user's replies, or filled values
    artifacts: Mapped[list[str]] = mapped_column(default=list)  # screenshots
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    resolved_at: Mapped[datetime | None]


class VaultMeta(Base):
    """The vault's single row: KDF salt and params plus an encrypted check value (CLAUDE.md §6)."""

    __tablename__ = "vault_meta"

    id: Mapped[int] = mapped_column(primary_key=True)
    salt: Mapped[bytes] = mapped_column(LargeBinary)
    kdf: Mapped[dict[str, Any]] = mapped_column(default=dict)  # time_cost, memory_cost, parallelism
    check_nonce: Mapped[bytes] = mapped_column(LargeBinary)
    check_ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class VaultRow(Base):
    """One AES-GCM encrypted secret. `meta` is plaintext: never put secrets in it."""

    __tablename__ = "vault_entries"
    __table_args__ = (UniqueConstraint("kind", "site", "username"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(32))  # e.g. "account", "imap"
    site: Mapped[str] = mapped_column(String(255))
    username: Mapped[str] = mapped_column(String(255))
    nonce: Mapped[bytes] = mapped_column(LargeBinary)
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    meta: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class Device(Base):
    """A paired phone (api/devices.py, docs/phone.md). Only the token's SHA-256 is kept."""

    __tablename__ = "devices"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), default="")
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    peer: Mapped[str | None] = mapped_column(String(64))  # the phone's iroh id (64 hex chars)
    created: Mapped[datetime] = mapped_column(default=utcnow)
    last_seen: Mapped[datetime] = mapped_column(default=utcnow)
    revoked: Mapped[bool] = mapped_column(default=False)


class PushSubscription(Base):
    """A paired phone's web push subscription (api/push.py). Deleted with the phone's pairing."""

    __tablename__ = "push_subscriptions"

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"), index=True)
    endpoint: Mapped[str] = mapped_column(String(1024), unique=True)
    p256dh: Mapped[str] = mapped_column(String(255))
    auth: Mapped[str] = mapped_column(String(255))
    created: Mapped[datetime] = mapped_column(default=utcnow)
