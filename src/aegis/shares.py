"""Share counts by class: a cited table from the printed balance sheet, tied to the filing's XBRL (D-026).

The table (data/curated/share_counts.csv, written by scripts/make_share_counts.py) holds issued and
treasury shares per class as printed in the equity captions. companyfacts carries entity-level
totals only (no class dimension), so `tieouts` compares class sums with those totals, in the same
filing and at the same balance-sheet date, exactly (share counts are printed unrounded). A
mismatch is reported as a failure, never adjusted. Cover-page counts (dei) are a different date and
are not mixed in.
"""

from __future__ import annotations

import csv
from datetime import date
from pathlib import Path

import duckdb
import pandas as pd

CLASSES = ("common", "class_b")
KINDS = ("issued", "treasury")
COLUMNS = ("cik", "as_of", "accession", "share_class", "kind", "shares", "citation", "author", "approved_by")
ISSUED = ("CommonStockSharesIssued",)
TREASURY = ("TreasuryStockCommonShares", "TreasuryStockShares")  # first one present in the filing is used
OUTSTANDING = ("CommonStockSharesOutstanding",)
TIEOUT_COLUMNS = ("as_of", "accession", "check_name", "expected", "computed", "residual", "status", "detail")


def read_counts(path: str | Path) -> pd.DataFrame:
    """Read and validate the curated table: known class and kind, a citation, one row per key."""
    with open(path, newline="") as fh:
        rows = list(csv.DictReader(fh))
    for r in rows:
        where = f"{r.get('as_of')} {r.get('share_class')} {r.get('kind')}"
        if r["share_class"] not in CLASSES or r["kind"] not in KINDS:
            raise ValueError(f"{where}: unknown share_class or kind")
        if not r["citation"].strip() or not r["author"].strip():
            raise ValueError(f"{where}: citation and author are required")
        if not r["shares"].isdigit():
            raise ValueError(f"{where}: shares must be a whole, non-negative number")
    frame = pd.DataFrame(rows, columns=COLUMNS)
    if frame.duplicated(["cik", "as_of", "share_class", "kind"]).any():
        raise ValueError("duplicate (cik, as_of, share_class, kind) rows")
    frame["cik"] = frame.cik.astype(int)
    frame["shares"] = frame.shares.map(int)
    frame["as_of"] = frame.as_of.map(date.fromisoformat)
    frame["approved_by"] = frame.approved_by.map(lambda t: t or None)
    return frame


def _fact(con: duckdb.DuckDBPyConnection, accession: str, concepts: tuple[str, ...], as_of: date):
    """(concept, value) for the first concept the filing reports in shares at `as_of`, else (None, None)."""
    for concept in concepts:
        row = con.execute(
            """SELECT value FROM fact WHERE accession = ? AND taxonomy = 'us-gaap' AND concept = ?
               AND unit = 'shares' AND period_start IS NULL AND period_end = ?""",
            [accession, concept, as_of],
        ).fetchone()
        if row is not None:
            return concept, int(row[0])
    return None, None


def _check(as_of, accession, name, expected, computed, concept, formula) -> list:
    detail = f"{formula} vs {concept}"
    if expected is None:
        return [as_of, accession, name, None, computed, None, "missing_input", detail]
    residual = computed - expected
    return [as_of, accession, name, expected, computed, residual, "pass" if residual == 0 else "fail", detail]


def tieouts(con: duckdb.DuckDBPyConnection, counts: pd.DataFrame) -> pd.DataFrame:
    """Three checks per balance-sheet date: issued total, treasury, and outstanding (issued - treasury)."""
    out = []
    for (as_of, accession), rows in counts.groupby(["as_of", "accession"], sort=True):
        shares = rows.set_index(["share_class", "kind"]).shares
        issued = [shares.get((c, "issued")) for c in CLASSES]
        treasury = [shares.get((c, "treasury"), 0) for c in CLASSES]
        if None in issued:
            raise ValueError(f"{as_of} {accession}: issued shares missing for a class")
        concept, value = _fact(con, accession, ISSUED, as_of)
        out.append(_check(as_of, accession, "issued_total", value, sum(issued), concept or ISSUED[0],
                          " + ".join(f"{c} issued" for c in CLASSES)))  # fmt: skip
        concept, value = _fact(con, accession, TREASURY, as_of)
        out.append(_check(as_of, accession, "treasury", value, sum(treasury), concept or " / ".join(TREASURY),
                          " + ".join(f"{c} treasury" for c in CLASSES)))  # fmt: skip
        concept, value = _fact(con, accession, OUTSTANDING, as_of)
        out.append(_check(as_of, accession, "outstanding", value, sum(issued) - sum(treasury),
                          concept or OUTSTANDING[0], "issued - treasury"))  # fmt: skip
    frame = pd.DataFrame(out, columns=TIEOUT_COLUMNS)
    for column in ("expected", "residual"):
        frame[column] = frame[column].astype("Int64")
    return frame


def outstanding_by_class(counts: pd.DataFrame) -> pd.DataFrame:
    """Issued, treasury and outstanding shares per class and date (inputs to per-share values)."""
    wide = counts.pivot_table(index=["as_of", "share_class"], columns="kind", values="shares", aggfunc="sum")
    wide = wide.reindex(columns=list(KINDS), fill_value=0).fillna(0).astype("int64")
    wide["outstanding"] = wide.issued - wide.treasury
    return wide.reset_index()
