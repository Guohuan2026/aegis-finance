"""Bank of Canada Valet API: observations of daily series as JSON, no key needed (D-029).

Terms (https://www.bankofcanada.ca/terms/): free to use, copy and distribute with the attribution
"Source: Bank of Canada" and a note of any changes, without implying endorsement; request limits
must not be circumvented. Requests send a generic User-Agent with no personal data, one per series,
paced one per second.
"""

from __future__ import annotations

import urllib.parse
from datetime import date

from aegis.ingest.snapshot import Planned

HOSTS = frozenset({"www.bankofcanada.ca"})
PACE_SECONDS = 1.0
HEADERS = {"User-Agent": "aegis-finance/0.1 (educational research)", "Accept-Encoding": "identity"}
SOURCE = "boc.valet"
GROUP = "valet"
LICENSE_CLASS = "attribution_required"


def observations_url(series_id: str, start: date | None = None) -> str:
    url = f"https://www.bankofcanada.ca/valet/observations/{urllib.parse.quote(series_id)}/json"
    return f"{url}?start_date={start.isoformat()}" if start else url


def planned(series_id: str, start: date | None) -> Planned:
    return Planned(SOURCE, GROUP, observations_url(series_id, start), f"{series_id}.json", LICENSE_CLASS)
