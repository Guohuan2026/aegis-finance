"""SEC EDGAR sources: companyfacts, submissions and filing documents (D-029).

SEC's fair-access policy asks automated clients to declare a contact in the User-Agent and to stay
under 10 requests per second. The User-Agent is read from SEC_USER_AGENT when a run starts and is
sent as a request header only; it is never written to a file. Requests are paced at 2 per second.
"""

from __future__ import annotations

import os
import urllib.parse
from collections.abc import Mapping, Sequence

from aegis.ingest.snapshot import Planned

HOSTS = frozenset({"www.sec.gov", "data.sec.gov"})
PACE_SECONDS = 0.5
USER_AGENT_ENV = "SEC_USER_AGENT"
LICENSE_CLASS = "public_filing"
FSDS_GROUP = "fsds"


class MissingUserAgent(RuntimeError):
    """SEC_USER_AGENT is not set, so no SEC request may be made."""


def headers(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    environ = os.environ if environ is None else environ
    user_agent = environ.get(USER_AGENT_ENV, "").strip()
    if not user_agent:
        raise MissingUserAgent(f"set {USER_AGENT_ENV} to '<name> <contact email>' (SEC fair-access policy)")
    return {"User-Agent": user_agent, "Accept-Encoding": "identity"}


def file_name(url: str) -> str:
    """The URL path with '/' replaced by '__', as scripts/sec_fetch.py named files."""
    return urllib.parse.urlparse(url).path.strip("/").replace("/", "__")


def companyfacts_url(cik: int) -> str:
    return f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"


def submissions_url(cik: int) -> str:
    return f"https://data.sec.gov/submissions/CIK{cik:010d}.json"


def submissions_page_url(page: str) -> str:
    """An older page of a company's submissions index, e.g. CIK0000047111-submissions-001.json."""
    return f"https://data.sec.gov/submissions/{page}"


def fsds_url(quarter: str) -> str:
    """One quarter of SEC's Financial Statement Data Sets (as-filed 10-K and 10-Q statement data), e.g. 2025q1."""
    return f"https://www.sec.gov/files/dera/data/financial-statement-data-sets/{quarter}.zip"


def fsds_plan(quarters: Sequence[str]) -> list[Planned]:
    return [Planned("sec.fsds", FSDS_GROUP, url, file_name(url), LICENSE_CLASS) for url in map(fsds_url, quarters)]


def plan(cik: int, ticker: str, *, companyfacts: bool, submissions: bool, documents: Sequence[str],
         submission_pages: Sequence[str] = ()) -> list[Planned]:  # fmt: skip
    """The files for one company, in one group folder named after the ticker."""
    urls = [("sec.companyfacts", companyfacts_url(cik))] if companyfacts else []
    urls += [("sec.submissions", submissions_url(cik))] if submissions else []
    urls += [("sec.submissions", submissions_page_url(page)) for page in submission_pages]
    urls += [("sec.document", f"https://www.sec.gov/{path}") for path in documents]
    return [Planned(source, ticker.lower(), url, file_name(url), LICENSE_CLASS) for source, url in urls]
