"""Ureed through the public GraphQL query its "Find jobs" page uses (no key, no sign-in):
budget (USD), fixed/hourly, proposals so far, skills and the client's country. Proposals are sent
on the site by the user; the app only reads."""

import re
from collections.abc import AsyncIterator
from typing import Any

from linkit_all.core.search import SearchConfig
from linkit_all.sources.base import GigInfo, JobStub, Source, Task
from linkit_all.sources.http import Http
from linkit_all.sources.parsing import clean, text_of, when
from linkit_all.sources.tasks import all_older, gig_tasks

API = "https://graphql.ureed.com/graphql"
BASE = "https://app.ureed.com"
PAGE = 20
QUERY = """query allProjects($filters: AllProjectsFiltersInput) {
  allProjects(filters: $filters) {
    count
    projects {
      id name budget budgetType publishedOn description pitchesCount projectDuration
      skills { name } employer { name country { name } }
    }
  }
}"""
# Ureed's own enums (app.ureed.com bundle): budgetType 1 fixed, 2 hourly, 3 per word, 4 monthly,
# 5 per task; projectDuration 1 one month, 2 over a month, 3 over three months.
_PAY = {1: "fixed", 2: "hourly"}
_PER = {3: "per word", 4: "per month", 5: "per task"}
_DURATION = {1: "up to a month", 2: "over a month", 3: "over three months"}
_ARABIC = re.compile(r"[؀-ۿ]")
_NON_WORD = re.compile(r"\W+")


def page_url(project_id: str, name: str) -> str:
    """The address Ureed's own cards link to: the first 30 characters of the name as a slug, then
    the id (/project/forward-deployed-engineer-fde-107528). LinKit Fill matches pages by it."""
    return f"{BASE}/project/{_NON_WORD.sub('-', name[:30].lower())}-{project_id}"


def stub(p: dict[str, Any]) -> JobStub | None:
    pid, name = str(p.get("id") or ""), clean(p.get("name"))
    if not pid or not name:
        return None
    kind = int(p.get("budgetType") or 0)
    employer = p.get("employer") or {}
    parts = (_PER.get(kind, ""), _DURATION.get(int(p.get("projectDuration") or 0), ""))
    duration = ", ".join(x for x in parts if x)
    return JobStub(
        source="ureed", url=page_url(pid, name), title=name,
        company=clean(employer.get("name")) or "Ureed client", remote="remote",
        description=text_of(p.get("description")), posted_at=when(p.get("publishedOn")),
        extra={"id": pid},
        gig=GigInfo(
            budget_max=p.get("budget") or None, currency="USD" if p.get("budget") else None,
            pay=_PAY.get(kind), duration=duration, proposals=p.get("pitchesCount"),
            client_country=clean((employer.get("country") or {}).get("name")),
            skills=[s["name"] for s in p.get("skills") or [] if s.get("name")],
            language="ar" if _ARABIC.search(name) else "en",
        ),
    )  # fmt: skip


class Ureed(Source):
    name = "ureed"
    kind = "gig"
    label = "Ureed"

    def tasks(self, cfg: SearchConfig) -> list[Task]:
        return gig_tasks(self.name, cfg)

    async def search(self, http: Http, task: Task, start_page: int) -> AsyncIterator[list[JobStub]]:
        count, page = 0, start_page + 1  # newest first
        while count < task.limit:
            filters = {"page": page, "size": PAGE, **({"text": task.query} if task.query else {})}
            data = await http.post_json(API, {"query": QUERY, "variables": {"filters": filters}})
            found = ((data.get("data") or {}).get("allProjects") or {}).get("projects") or []
            stubs = [s for p in found if (s := stub(p))][: task.limit - count]
            if not stubs:
                return
            count += len(stubs)
            yield stubs
            if len(found) < PAGE or all_older(stubs, task):
                return
            page += 1
