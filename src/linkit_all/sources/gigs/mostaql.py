"""Mostaql (mostaql.com), the largest Arabic freelance site. The public project list is searched
by keyword (25 a page); each new project's public page adds the full text, budget, duration and
skills. The client's name is the only client fact shown without signing in."""

import re
from collections.abc import AsyncIterator
from urllib.parse import urlencode

from aiolimiter import AsyncLimiter
from selectolax.lexbor import LexborHTMLParser, LexborNode

from linkit_all.core.search import SearchConfig
from linkit_all.sources.base import GigInfo, JobStub, Source, Task
from linkit_all.sources.common import fetch_html, page_text
from linkit_all.sources.http import Http
from linkit_all.sources.parsing import clean, node_text, safe_date
from linkit_all.sources.tasks import all_older, gig_tasks

BASE = "https://mostaql.com"
MAX_PAGES = 20
INTERVAL = 1.0  # seconds between requests


def proposals(text: str) -> int | None:
    """The list's bid count: "14 عرض", "عرضان" (two), "عرض واحد" (one), "أضف أول عرض" (none)."""
    if m := re.search(r"\d+", text):
        return int(m.group())
    if "عرضان" in text:
        return 2
    if "واحد" in text:
        return 1
    return 0 if "أول" in text else None


def parse_list(page: str) -> list[JobStub]:
    out = []
    for row in LexborHTMLParser(page).css("tr.project-row"):
        link = row.css_first("h2 a[href]")
        url = (link.attributes.get("href") or "") if link else ""
        if not url.startswith(f"{BASE}/project/"):
            continue
        meta = row.css("ul.project__meta li")
        client = node_text(row.css_first("ul.project__meta bdi")) or "Mostaql client"
        when = row.css_first("time[datetime]")
        out.append(JobStub(
            source="mostaql", url=url, title=node_text(link), company=client, remote="remote",
            description=node_text(row.css_first(".project__brief")),
            posted_at=safe_date(when.attributes.get("datetime")) if when else None,
            extra={"id": url.split("/project/")[1].split("-")[0]},
            gig=GigInfo(language="ar", proposals=proposals(node_text(meta[-1])) if meta else None),
        ))  # fmt: skip
    return out


def _meta(page: LexborHTMLParser) -> dict[str, LexborNode]:
    rows = {}
    for r in page.css("#project-meta-panel .meta-row"):
        label, value = r.css_first(".meta-label"), r.css_first(".meta-value")
        if label is not None and value is not None:
            rows[clean(label.text())] = value
    return rows


def with_details(stub: JobStub, page: str) -> JobStub:
    """The stub with the project page's full text, budget, duration and skills."""
    doc = LexborHTMLParser(page)
    meta = _meta(doc)
    budget = [float(n.replace(",", "")) for n in
              re.findall(r"\d[\d,]*(?:\.\d+)?", node_text(meta.get("الميزانية")))]  # fmt: skip
    kind = node_text(meta.get("نوع المشروع"))
    gig = (stub.gig or GigInfo()).model_copy(update={
        "budget_min": budget[0] if budget else None,
        "budget_max": budget[-1] if budget else None,
        "currency": "USD" if budget else None,  # Mostaql prices everything in dollars
        "pay": "hourly" if "ساع" in kind else "fixed" if kind else None,
        "duration": node_text(meta.get("مدة التنفيذ")),
        "skills": [clean(b.text()) for b in doc.css("ul.skills bdi")],
    })  # fmt: skip
    body = node_text(doc.css_first("#project-brief .carda__content"))
    return stub.model_copy(update={"description": body or stub.description, "gig": gig})


class Mostaql(Source):
    name = "mostaql"
    kind = "gig"
    label = "Mostaql"

    def __init__(self) -> None:
        self._pace = AsyncLimiter(1, INTERVAL)

    def tasks(self, cfg: SearchConfig) -> list[Task]:
        return gig_tasks(self.name, cfg)

    async def search(self, http: Http, task: Task, start_page: int) -> AsyncIterator[list[JobStub]]:
        count = 0
        for page in range(start_page + 1, MAX_PAGES + 1):
            query = {k: v for k, v in (("keyword", task.query), ("page", page)) if v and v != 1}
            async with self._pace:
                html = await fetch_html(http, f"{BASE}/projects?{urlencode(query)}")
            listed = parse_list(html or "")[: task.limit - count]
            if not listed:
                return
            stubs = []
            for st in listed:
                if not self.is_known(st.url):
                    async with self._pace:
                        detail = await page_text(http, st.url)
                    st = with_details(st, detail) if detail else st
                stubs.append(st)
            count += len(stubs)
            yield stubs
            if count >= task.limit or all_older(stubs, task):
                return
