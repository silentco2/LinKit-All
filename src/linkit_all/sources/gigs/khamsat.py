"""Khamsat (khamsat.com) buyer requests: the public list of what buyers ask for. A request's own
page sits behind a bot check we never solve, so a gig has its title and nothing more; the list
has no search, so one task reads the newest requests and our matching narrows them."""

from collections.abc import AsyncIterator
from datetime import datetime

from selectolax.lexbor import LexborHTMLParser

from linkit_all.core.search import SearchConfig
from linkit_all.sources.base import GigInfo, JobStub, Source, Task
from linkit_all.sources.common import fetch_html
from linkit_all.sources.http import Http
from linkit_all.sources.parsing import node_text

BASE = "https://khamsat.com"
LIST = f"{BASE}/community/requests"


def _posted(title: str | None) -> datetime | None:
    try:  # "17/11/2026 18:41:03 GMT"
        return datetime.strptime(title or "", "%d/%m/%Y %H:%M:%S GMT")
    except ValueError:
        return None


def parse_list(page: str) -> list[JobStub]:
    out = []
    for row in LexborHTMLParser(page).css("tr.forum_post"):
        cell = row.css_first("td.details-td")
        link = cell.css_first("h3 a[href]") if cell else None
        href = (link.attributes.get("href") or "") if link else ""
        if cell is None or not href.startswith("/community/requests/"):
            continue
        when = cell.css_first("span[dir=ltr][title]")
        title = node_text(link)
        out.append(JobStub(
            source="khamsat", url=BASE + href, title=title, description=title, remote="remote",
            company=node_text(cell.css_first("a.user")) or "Khamsat buyer",
            posted_at=_posted(when.attributes.get("title")) if when else None,
            extra={"id": href.split("/")[3].split("-")[0]}, gig=GigInfo(language="ar"),
        ))  # fmt: skip
    return out


class Khamsat(Source):
    name = "khamsat"
    kind = "gig"
    label = "Khamsat"

    def tasks(self, cfg: SearchConfig) -> list[Task]:
        return [Task(self.name, f"{self.name}:feed", limit=cfg.search.max_results_per_query)]

    async def search(self, http: Http, task: Task, start_page: int) -> AsyncIterator[list[JobStub]]:
        # ponytail: first page only (~50 newest); more needs the site's "load more" XHR
        if start_page == 0 and (stubs := parse_list(await fetch_html(http, LIST) or "")):
            yield stubs[: task.limit]
