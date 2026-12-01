"""Freelancer.com through its public projects API (no key, no sign-in): budget, fixed/hourly,
bid count, skills and language per project. Client details are not public, so they stay empty.
Proposals are sent from the user's own browser (an assisted host); the app only reads."""

from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

from linkit_all.core.models import utcnow
from linkit_all.core.search import SearchConfig
from linkit_all.sources.base import GigInfo, JobStub, Source, Task, from_epoch_ms
from linkit_all.sources.common import json_or_none
from linkit_all.sources.http import Http
from linkit_all.sources.parsing import clean
from linkit_all.sources.tasks import gig_tasks

BASE = "https://www.freelancer.com"
API = f"{BASE}/api/projects/0.1/projects/active/"
PAGE = 50


def stub(p: dict[str, Any]) -> JobStub | None:
    title, seo = clean(p.get("title")), p.get("seo_url") or ""
    if not title or not seo:
        return None
    budget, hourly = p.get("budget") or {}, p.get("type") == "hourly"
    commit = (p.get("hourly_project_info") or {}).get("commitment") or {}
    return JobStub(
        source="freelancer", url=f"{BASE}/projects/{seo}", title=title,
        company="Freelancer.com client", remote="remote",
        description=(p.get("description") or "").strip(),
        posted_at=from_epoch_ms((p.get("time_submitted") or 0) * 1000),
        extra={"id": p.get("id")},
        gig=GigInfo(
            budget_min=budget.get("minimum"), budget_max=budget.get("maximum"),
            currency=(p.get("currency") or {}).get("code"),
            pay="hourly" if hourly else "fixed",
            duration=f"{commit['hours']} hours/{commit['interval']}" if commit.get("hours") else "",
            proposals=(p.get("bid_stats") or {}).get("bid_count"),
            skills=[j["name"] for j in p.get("jobs") or [] if j.get("name")],
            language=p.get("language"),
        ),
    )  # fmt: skip


class Freelancer(Source):
    name = "freelancer"
    kind = "gig"
    label = "Freelancer.com"

    def tasks(self, cfg: SearchConfig) -> list[Task]:
        return gig_tasks(self.name, cfg)

    async def search(self, http: Http, task: Task, start_page: int) -> AsyncIterator[list[JobStub]]:
        since = int((utcnow() - timedelta(days=task.posted_within_days)).timestamp())
        count, offset = 0, start_page * PAGE
        while count < task.limit:
            params: dict[str, Any] = {
                "limit": PAGE, "offset": offset, "full_description": "true",
                "job_details": "true", "compact": "true", "from_time": since,
            }  # fmt: skip
            if task.query:
                params["query"] = task.query
            data = await json_or_none(http, API, params=params) or {}
            found = (data.get("result") or {}).get("projects") or []
            stubs = [s for p in found if (s := stub(p))][: task.limit - count]
            if not stubs:
                return
            count += len(stubs)
            yield stubs
            if len(found) < PAGE:
                return
            offset += PAGE
