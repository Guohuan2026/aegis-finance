"""The download plan for the ranked universe's 10-K XBRL packages (D-131 GGG3, slice 3d).

For each issuer of one release (the 30 primary candidates, one reserve batch of ten, or design v2's extension) from
the approved order in `data/curated/universe_ranked.csv` (v2: `universe_ranked_v2.csv`): the 10-Ks of its latest
three fiscal years usable by the cutoff, read from its own submissions index, each as the filing's `-xbrl.zip` from
its EDGAR folder. The issuer gate (`aegis qa gate`) then reads the downloaded snapshot folder, one company folder
per issuer.
"""

from __future__ import annotations

import csv
import hashlib
import re
from pathlib import Path

from aegis.universe import pool, rank

RANKED = Path("data/curated/universe_ranked.csv")
APPROVALS = Path("data/curated/universe_approved.csv")
APPROVAL_FIELDS = ["file", "sha256", "approved_by", "approved_on", "decision"]
RANKED_V2 = Path("data/curated/universe_ranked_v2.csv")  # design v2's 170 places (D-221); used only when named
APPROVALS_V2 = Path("data/curated/universe_approved_v2.csv")  # its approval, so v1's file stays as it was (BAD3)
TIERS = {"primary": "primary", **{f"reserve-{n}": f"reserve {n}" for n in range(1, rank.RESERVE_BATCHES + 1)},
         "extension-1": "extension 1"}  # fmt: skip
YEARS = 3
ACCESSION = re.compile(r"\d{10}-\d{2}-\d{6}")


def read_ranked(path: Path = RANKED) -> list[dict[str, str]]:
    """The ranked places (exclusion rows dropped); each must be verified."""
    with open(path, newline="") as fh:
        rows = [r for r in csv.DictReader(fh) if r.get("position")]
    if [int(r["position"]) for r in rows] != list(range(1, len(rows) + 1)):
        raise ValueError(f"{path}: positions must run 1, 2, 3, ...")
    if bad := [r["position"] for r in rows if r["status"] != "verified"]:
        raise ValueError(f"{path}: places not verified: {', '.join(bad)}")
    return rows


def require_approved(ranked: Path = RANKED, approvals: Path = APPROVALS) -> str:
    """The ranked list's SHA-256, refused unless Guohuan approved exactly this file (D-136)."""
    digest = hashlib.sha256(ranked.read_bytes()).hexdigest()
    with open(approvals, newline="") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames != APPROVAL_FIELDS:
            raise ValueError(f"{approvals}: header must be {','.join(APPROVAL_FIELDS)}")
        rows = list(reader)
    if any(not (r["sha256"] and r["approved_by"] and r["approved_on"] and r["decision"]) for r in rows):
        raise ValueError(f"{approvals}: every approval needs sha256, approved_by, approved_on and decision")
    if not any(r["sha256"] == digest for r in rows):
        raise ValueError(f"{ranked} (sha256 {digest[:12]}) is not the list Guohuan approved in {approvals}")
    return digest


def zip_path(cik: int, accession: str) -> str:
    if not ACCESSION.fullmatch(accession):
        raise ValueError(f"CIK {cik}: {accession!r} is not an accession number")
    return f"Archives/edgar/data/{cik}/{accession.replace('-', '')}/{accession}-xbrl.zip"


def issuer_ten_ks(cik: int, raw_sec: Path) -> list[rank.TenK]:
    """An issuer's latest three 10-Ks usable by the cutoff, newest first, from its own downloaded index."""
    submissions, pages = pool.submissions_of(raw_sec, cik)
    if submissions is None:
        raise ValueError(f"CIK {cik}: submissions index not downloaded")
    ten_ks = rank.ten_ks([submissions, *pages.values()])[:YEARS]
    if len(ten_ks) < YEARS:
        raise ValueError(f"CIK {cik}: {len(ten_ks)} 10-K fiscal years usable by the cutoff, not {YEARS}")
    return ten_ks


def plan_text(tier: str, ranked: list[dict[str, str]], raw_sec: Path, source: Path = RANKED) -> str:
    """The plan for one release: each issuer's latest three 10-K XBRL zips, newest first."""
    chosen = [r for r in ranked if r["tier"] == TIERS[tier]]
    if not chosen:
        raise ValueError(f"no ranked places in {TIERS[tier]}")
    body = []
    for r in chosen:
        cik = int(r["cik"])
        ten_ks = issuer_ten_ks(cik, raw_sec)
        docs = "".join(
            f'    "{zip_path(cik, k.accession)}",  # FY ending {k.year_end}, filed {k.filed}\n' for k in ten_ks
        )
        name = " ".join(r["name"].split())[:60]
        body.append(f'\n[[sec.company]]  # {r["position"]}. {name}\ncik = {cik}\nticker = "CIK{cik}"\n'
                    f"companyfacts = false\nsubmissions = false\ndocuments = [\n{docs}]\n")  # fmt: skip
    head = (
        f"# Universe 10-K XBRL download plan, {TIERS[tier]} (M4 slice 3d; D-131, D-136): for each issuer of this\n"
        f"# release of data/curated/{source.name}, the 10-Ks of its latest three fiscal years usable by the\n"
        "# 2026-11-28 cutoff, one -xbrl.zip per filing. Written by `aegis universe xbrl-plan`. `aegis ingest` admits\n"
        "# only companies Guohuan approved in data/curated/universe_pool.csv. The SEC User-Agent is read from\n"
        "# SEC_USER_AGENT at run time and never written to disk.\n\n"
        'raw_root = "data/raw"\nmanifest_root = "data/manifests"\n'
    )
    return head + "".join(body)
