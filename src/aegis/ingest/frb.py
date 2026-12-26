"""Federal Reserve Board, H.15 Selected Interest Rates: the release page's own XML file, no key needed (D-236).

Terms (https://www.federalreserve.gov/disclaimer.htm): unless otherwise indicated, information on the Board's site
is in the public domain and may be copied and distributed without permission; the Board asks to be cited as the
source. The file holds every H.15 series with its whole history, so one request is enough. The Board posts it each
business day at 16:15 Eastern. It keeps this file when its Data Download Program closes on 2027-07-01.
"""

from __future__ import annotations

from aegis.ingest.snapshot import Planned

HOSTS = frozenset({"www.federalreserve.gov"})
PACE_SECONDS = 1.0
HEADERS = {"User-Agent": "aegis-finance/0.1 (educational research)", "Accept-Encoding": "identity"}
SOURCE = "frb.h15"
GROUP = "h15"
LICENSE_CLASS = "public_domain"
URL = "https://www.federalreserve.gov/releases/h15/data/FRB_h15_xml.zip"
TERMS_URL = "https://www.federalreserve.gov/disclaimer.htm"


def planned() -> Planned:
    return Planned(SOURCE, GROUP, URL, URL.rpartition("/")[2], LICENSE_CLASS)
