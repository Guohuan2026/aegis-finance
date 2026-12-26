"""US Treasury, High Quality Market (HQM) corporate bond yield curve: monthly average spot rates, no key (D-236).

The files are on Treasury's page "Corporate Bond Yield Curve Papers and Data" (PAGE), one `.xls` per five years.
Neither that page nor the site's policy page states reuse terms (read on 2026-12-23). The rates are a work of the
US government, which has no copyright in the United States (17 U.S.C. 105); Treasury is named as the source.
"""

from __future__ import annotations

import re

from aegis.ingest.snapshot import Planned

HOSTS = frozenset({"home.treasury.gov"})
PACE_SECONDS = 1.0
HEADERS = {"User-Agent": "aegis-finance/0.1 (educational research)", "Accept-Encoding": "identity"}
SOURCE = "ust.hqm"
GROUP = "hqm"
LICENSE_CLASS = "us_government_work"
FOLDER = "https://home.treasury.gov/system/files/226/"
PAGE = ("https://home.treasury.gov/data/treasury-coupon-issues-and-corporate-bond-yield-curve/"
        "corporate-bond-yield-curve")  # fmt: skip
FILE = re.compile(r"hqm_(\d\d)_(\d\d)\.xls")  # monthly average spot rates, not the end-of-month or par files


def years(name: str) -> tuple[int, ...]:
    """The five years a file covers, from its name: hqm_24_28.xls holds 2024 to 2028 (two digits from 70 are 19xx)."""
    found = FILE.fullmatch(name)
    first, last = (int(y) + (1900 if int(y) >= 70 else 2000) for y in found.groups()) if found else (0, 0)
    if last - first != 4:
        raise ValueError(f"{name!r} is not a monthly average HQM spot-rate file such as hqm_24_28.xls")
    return tuple(range(first, last + 1))


def planned(name: str) -> Planned:
    years(name)
    return Planned(SOURCE, GROUP, FOLDER + name, name, LICENSE_CLASS)
