"""A gig read from a page the user has open (CLAUDE.md §5.6): sign-in sites such as Upwork are
never opened by the app; LinKit Fill sends the page's text to `POST /api/assist/gigs` and this
turns it into a gig. Rules only, no AI.

ponytail: budget and bid count are read from the page text by pattern ("Hourly: $15.00 - $35.00",
"$500.00 Fixed-price", "Proposals: 20 to 50"). A site that words them otherwise keeps the gig
without them (a missing fact never drops a gig); add its wording here.
"""

import re
from urllib.parse import urlparse

from linkit_all.sources.base import GigInfo, JobStub
from linkit_all.sources.parsing import clean

# host -> source name; the gig sites LinKit knows. Others are not gig pages.
SITES = {
    "upwork.com": "upwork", "freelancer.com": "freelancer", "mostaql.com": "mostaql",
    "khamsat.com": "khamsat", "ureed.com": "ureed", "bahr.sa": "bahr",
}  # fmt: skip
LABELS = {"upwork": "Upwork", "freelancer": "Freelancer.com", "mostaql": "Mostaql",
          "khamsat": "Khamsat", "ureed": "Ureed", "bahr": "Bahr"}  # fmt: skip
MAX_TEXT = 12000
_MONEY = r"\$\s?([\d,]+(?:\.\d+)?)"
_RANGE = re.compile(_MONEY + r"(?:\s*(?:-|–|to)\s*" + _MONEY + ")?")  # noqa: RUF001
_HOURLY = re.compile(r"\bhourly\b|/\s?hr\b|per hour", re.IGNORECASE)
_FIXED = re.compile(r"fixed[- ]price|\bfixed\b", re.IGNORECASE)
_BIDS = re.compile(r"proposals?\s*:?\s*(less than\s*)?(\d+)", re.IGNORECASE)
_ARABIC = re.compile(r"[؀-ۿ]")


def site_of(url: str) -> str | None:
    host = (urlparse(url).hostname or "").lower()
    return next((name for h, name in SITES.items() if host == h or host.endswith("." + h)), None)


def _amount(raw: str | None) -> float | None:
    return float(raw.replace(",", "")) if raw else None


def gig_from_page(url: str, title: str, heading: str, text: str) -> JobStub | None:
    """The gig on this page, or None when the address is not a known gig site or has no title."""
    site = site_of(url)
    name = clean(heading.split(" | ")[0]) or clean(title).split(" - ")[0]  # LinKit Fill joins h1/h2
    if site is None or not name:
        return None
    body = text[:MAX_TEXT].strip()
    pay = "hourly" if _HOURLY.search(body) else "fixed" if _FIXED.search(body) else None
    low = high = None
    if m := _RANGE.search(body):
        low, high = _amount(m[1]), _amount(m[2])
    bids = None
    if b := _BIDS.search(body):
        bids = 0 if b[1] else int(b[2])  # "Less than 5": maybe none yet
    return JobStub(
        source=site, url=url.split("#")[0], title=name, company=f"{LABELS[site]} client",
        remote="remote", description=body,
        gig=GigInfo(
            budget_min=low if high is not None else None, budget_max=high or low,
            currency="USD" if low is not None else None, pay=pay, proposals=bids,
            language="ar" if _ARABIC.search(name) else "en",
        ),
    )  # fmt: skip
