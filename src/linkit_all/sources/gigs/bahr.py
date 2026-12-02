"""Bahr (bahr.sa, Saudi freelancers) through the public JSON its project list loads (no key, no
sign-in): open recruitments, newest first, with budget (SAR), skills and accepted proposals.
Proposals are sent on the site by the user; the app only reads."""

import re
from collections.abc import AsyncIterator
from typing import Any

from linkit_all.core.search import SearchConfig
from linkit_all.sources.base import GigInfo, JobStub, Source, Task
from linkit_all.sources.common import json_or_none
from linkit_all.sources.http import Http
from linkit_all.sources.parsing import clean, safe_date
from linkit_all.sources.tasks import all_older, gig_tasks

BASE = "https://bahr.sa"
API = f"{BASE}/api/recruitments"
PAGE = 20
_ARABIC = re.compile(r"[؀-ۿ]")
_MODE = {"Remote": "remote", "On-site": "onsite", "Onsite": "onsite", "Hybrid": "hybrid"}


def stub(r: dict[str, Any]) -> JobStub | None:
    p = r.get("project") or {}
    rid, title = r.get("id") or "", clean(p.get("title"))
    if not rid or not title:
        return None
    where = r.get("workLocation") or {}
    budget = r.get("budget") if p.get("isBudgetVisible", True) else None
    position = r.get("jobPosition")
    if isinstance(position, dict):
        position = position.get("nameAr") or position.get("nameEn")
    role = clean(r.get("jobPositionOther") or position)
    body = "\n\n".join(x for x in (p.get("description"), r.get("description")) if x)
    # ponytail: publish times are read as UTC; Bahr may write Riyadh time (3 h off at most)
    return JobStub(
        source="bahr", url=f"{BASE}/projects/recruitments/{rid}", title=title,
        company=clean((p.get("partner") or {}).get("name")) or "Bahr client",
        location=clean(where.get("workLocationCity")),
        remote=_MODE.get(where.get("workLocation") or ""),
        description=(f"{role}\n\n{body}" if role else body).strip(),
        posted_at=safe_date(p.get("publishDate")), extra={"id": rid},
        gig=GigInfo(
            budget_max=budget or None, currency="SAR" if budget else None,
            pay="fixed" if r.get("paymentStructure") == "Single payment" else None,
            proposals=r.get("acceptedProposals"),
            skills=[s.get("nameEn") or s.get("nameAr") for s in r.get("skills") or []
                    if s.get("nameEn") or s.get("nameAr")],
            language="ar" if _ARABIC.search(title) else "en",
        ),
    )  # fmt: skip


class Bahr(Source):
    name = "bahr"
    kind = "gig"
    label = "Bahr"

    def tasks(self, cfg: SearchConfig) -> list[Task]:
        return gig_tasks(self.name, cfg)

    async def search(self, http: Http, task: Task, start_page: int) -> AsyncIterator[list[JobStub]]:
        count, page = 0, start_page + 1
        while count < task.limit:
            params = {
                "offset": PAGE, "page": page, "projectSearchPhrase": task.query, "sort": "DESC",
                "sortBy": "project.publishDate", "recruitmentStatus[]": "Open",
            }  # fmt: skip
            data = await json_or_none(http, API, params=params) or {}
            found = (data.get("data") or {}).get("recruitments") or []
            stubs = [s for r in found if (s := stub(r))][: task.limit - count]
            if not stubs:
                return
            count += len(stubs)
            yield stubs
            if len(found) < PAGE or all_older(stubs, task):
                return
            page += 1
