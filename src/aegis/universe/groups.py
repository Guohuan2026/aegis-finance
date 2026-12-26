"""One business counts once (design v2, Amendment 1; D-223, D-224).

The ranking takes filers, so a parent and a subsidiary it consolidates can both be listed. The register
`data/curated/universe_groups.csv` holds one row per consolidation, each citing the issuer's own 10-K usable at the
cutoff. Rows join into groups, also through a parent that is not listed or not eligible (Codex BAE4), and of each
group only the highest-ranked eligible issuer counts. The rule can only lower the count. The register is written
before the gate runs and used only when Guohuan has approved its SHA-256.
"""

from __future__ import annotations

import csv
from pathlib import Path

from aegis.universe import filings, rank

REGISTER = Path("data/curated/universe_groups.csv")
MERGED = [(1802974, 1133470), (1090012, 858470)]  # Mission-Calavo, Devon-Coterra: closed by the cutoff, but no 10-K
# usable then shows it, so they are not in the register; reported as information only (Codex BAF1, L149)
FIELDS = ["parent_cik", "parent_name", "subsidiary_cik", "subsidiary_name", "accession", "evidence"]


def read(path: Path = REGISTER) -> list[tuple[int, int]]:
    """The (parent, subsidiary) CIKs of an evidenced register."""
    with open(path, newline="") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames != FIELDS:
            raise ValueError(f"{path}: header must be {','.join(FIELDS)}")
        rows = list(reader)
    out = []
    for n, r in enumerate(rows, 2):
        if not all(r[f] for f in FIELDS) or not filings.ACCESSION.fullmatch(r["accession"]):
            raise ValueError(f"{path} line {n}: every field is required, with a 10-K accession")
        if not (r["parent_cik"].isdigit() and r["subsidiary_cik"].isdigit()) or r["parent_cik"] == r["subsidiary_cik"]:
            raise ValueError(f"{path} line {n}: two different CIKs are required")
        out.append((int(r["parent_cik"]), int(r["subsidiary_cik"])))
    if len(set(out)) != len(out):
        raise ValueError(f"{path}: a pair appears twice")
    return out


def business_of(pairs: list[tuple[int, int]]) -> dict[int, int]:
    """Each CIK in the register -> its group's smallest CIK, joined through every shared parent or subsidiary."""
    root: dict[int, int] = {}

    def find(c: int) -> int:
        while root.setdefault(c, c) != c:
            c = root[c]
        return c

    for a, b in pairs:
        lo, hi = sorted((find(a), find(b)))
        root[hi] = lo
    return {c: find(c) for c in list(root)}


def one_per_business(eligible: list[rank.Ranked], pairs: list[tuple[int, int]]) -> list[rank.Ranked]:
    """The eligible issuers, keeping only the highest-ranked of each business."""
    business, seen, out = business_of(pairs), set(), []
    for r in sorted(eligible, key=lambda r: r.position):
        key = business.get(r.candidate.cik, r.candidate.cik)
        if key not in seen:
            seen.add(key)
            out.append(r)
    return out
