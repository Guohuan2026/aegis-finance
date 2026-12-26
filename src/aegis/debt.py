"""Debt instruments and facilities: a cited, curated table tied to the filing's own figures (G1).

The table (data/curated/debt_instruments.csv) is typed from the debt note and the credit agreement,
one snapshot per balance-sheet date. `tieouts` checks a 10-K snapshot against independent figures in
the same filing: the XBRL maturity ladder, the finance-lease liability, and the standardized
balance-sheet debt lines. `quarter_tieouts` does the same for a 10-Q snapshot (no ladder), and
`rollforward` classifies principal movements between snapshots. Nothing is plugged.
"""

from __future__ import annotations

import csv
from datetime import date
from decimal import Decimal
from itertools import pairwise
from pathlib import Path

import duckdb
import pandas as pd

from aegis.standardize import statements as st

KINDS = {
    "note": "senior unsecured note",
    "debenture": "debenture",
    "finance_lease": "finance lease obligations (aggregate)",
    "carrying_adjustment": "difference between principal and carrying amount (swaps, issuance costs, discounts)",
    "short_term_borrowing": "short-term borrowing (commercial paper, bank lines)",
    "revolving_facility": "committed revolving credit facility",
    "credit_lines": "bank lines of credit",
}
FUNDED = ("note", "debenture")  # instruments in the principal maturity ladder
LONG_TERM = ("note", "debenture", "finance_lease", "carrying_adjustment")  # sum = total long-term debt (carrying)
FACILITIES = ("revolving_facility", "credit_lines")
LADDER = {  # years after the balance-sheet date -> XBRL concept for principal due in that year
    1: "LongTermDebtMaturitiesRepaymentsOfPrincipalInNextTwelveMonths",
    2: "LongTermDebtMaturitiesRepaymentsOfPrincipalInYearTwo",
    3: "LongTermDebtMaturitiesRepaymentsOfPrincipalInYearThree",
    4: "LongTermDebtMaturitiesRepaymentsOfPrincipalInYearFour",
    5: "LongTermDebtMaturitiesRepaymentsOfPrincipalInYearFive",
    6: "LongTermDebtMaturitiesRepaymentsOfPrincipalAfterYearFive",
}
FINANCE_LEASE_CONCEPT = "FinanceLeaseLiability"
TOTAL_LTD_CONCEPT = "LongTermDebt"  # total carrying amount, current and non-current
PRINTED_UNIT = Decimal(1000)  # the debt note prints thousands
COLUMNS = ("instrument_id", "cik", "as_of", "accession", "kind", "description", "coupon_pct", "maturity_date", "amount",
           "limit_amount", "terms", "citation", "author", "approved_by")  # fmt: skip
TIEOUT_COLUMNS = ("check_name", "expected", "computed", "residual", "tolerance", "status", "detail")
ROLLFORWARD_COLUMNS = ("instrument_id", "from_date", "to_date", "opening", "closing", "maturity_date", "status")


def _decimal(text: str) -> Decimal | None:
    return Decimal(text) if text.strip() else None


def read_instruments(path: str | Path) -> pd.DataFrame:
    """Read and validate the curated table. Every row needs a citation and a known kind."""
    with open(path, newline="") as fh:
        rows = list(csv.DictReader(fh))
    for r in rows:
        where = f"{r.get('instrument_id')!r}"
        if r["kind"] not in KINDS:
            raise ValueError(f"{where}: unknown kind {r['kind']!r}")
        if not r["citation"].strip() or not r["author"].strip():
            raise ValueError(f"{where}: citation and author are required")
        if r["kind"] in FUNDED and not (r["coupon_pct"] and r["maturity_date"] and r["amount"]):
            raise ValueError(f"{where}: a {r['kind']} needs coupon_pct, maturity_date and amount")
        if r["kind"] in FACILITIES and not r["limit_amount"]:
            raise ValueError(f"{where}: a {r['kind']} needs limit_amount")
        if r["kind"] not in FACILITIES and not r["amount"]:
            raise ValueError(f"{where}: amount is required")
    frame = pd.DataFrame(rows, columns=COLUMNS)
    frame["cik"] = frame.cik.astype(int)
    for column in ("coupon_pct", "amount", "limit_amount"):
        frame[column] = frame[column].map(_decimal)
    for column in ("as_of", "maturity_date"):
        frame[column] = frame[column].map(lambda t: date.fromisoformat(t) if t else None)
    frame["approved_by"] = frame.approved_by.map(lambda t: t or None)
    return frame


def load_instruments(con: duckdb.DuckDBPyConnection, path: str | Path) -> int:
    frame = read_instruments(path)
    con.executemany(
        f"INSERT OR REPLACE INTO debt_instrument VALUES ({', '.join('?' * len(COLUMNS))})",
        frame.astype(object).where(frame.notna(), None).values.tolist(),
    )
    return len(frame)


def _fact(con: duckdb.DuckDBPyConnection, accession: str, concept: str, as_of: date) -> Decimal | None:
    row = con.execute(
        """SELECT value FROM fact WHERE accession = ? AND taxonomy = 'us-gaap' AND concept = ? AND unit = 'USD'
           AND period_start IS NULL AND period_end = ?""",
        [accession, concept, as_of],
    ).fetchone()
    return None if row is None else row[0]


def _check(name: str, expected: Decimal | None, parts: list[Decimal], detail: str, n_expected: int = 1) -> list:
    computed = sum(parts, Decimal(0))
    tolerance = PRINTED_UNIT / 2 * (len(parts) + n_expected)  # each printed value may be off by half a unit
    if expected is None:
        return [name, None, computed, None, tolerance, "missing_input", detail]
    residual = computed - expected
    return [name, expected, computed, residual, tolerance, "pass" if abs(residual) <= tolerance else "fail", detail]


def tieouts(
    con: duckdb.DuckDBPyConnection, instruments: pd.DataFrame, std: pd.DataFrame, accession: str, as_of: date
) -> pd.DataFrame:
    """Tie the instruments reported in `accession` at `as_of` to that filing's own figures.

    `std` holds standardized values; only rows from the same filing and balance-sheet date are used.
    Ladder buckets are years after the balance-sheet date (calendar years for a December year end).
    """
    rows = instruments[(instruments.accession == accession) & (instruments.as_of == as_of)]
    funded = rows[rows.kind.isin(FUNDED)]
    bs = std[(std.accession == accession) & (std.period_end == as_of)].set_index("line_item").value
    checks = []
    ladder_expected = []
    gap = pd.Series([d.year - as_of.year for d in funded.maturity_date], index=funded.index, dtype="int64")
    for years, concept in LADDER.items():
        due = funded[(gap >= years) if years == max(LADDER) else (gap == years)]
        expected = _fact(con, accession, concept, as_of)
        ladder_expected.append(expected)
        label = f"principal due {as_of.year + years}" if years < 6 else f"principal due after {as_of.year + 5}"
        checks.append(_check(f"ladder_year_{years}" if years < 6 else "ladder_after_year_5", expected,
                             list(due.amount), f"{label}: {', '.join(due.instrument_id) or 'none'}"))  # fmt: skip
    total = None if None in ladder_expected else sum(ladder_expected, Decimal(0))
    checks.append(_check("ladder_total", total, list(funded.amount), f"{len(funded)} notes and debentures", 6))
    lease = rows[rows.kind == "finance_lease"]
    checks.append(_check("finance_leases", _fact(con, accession, FINANCE_LEASE_CONCEPT, as_of), list(lease.amount),
                         FINANCE_LEASE_CONCEPT))  # fmt: skip
    checks += _balance_checks(rows, bs)
    return pd.DataFrame(checks, columns=TIEOUT_COLUMNS)


def _balance_checks(rows: pd.DataFrame, bs) -> list:
    """Carrying amounts against the balance sheet: long-term (current + non-current), short-term, total."""
    checks = []
    long_term = rows[rows.kind.isin(LONG_TERM)]
    carrying = bs.get("current_ltd", None), bs.get("long_term_debt", None)
    checks.append(_check("long_term_carrying", None if None in carrying else sum(carrying), list(long_term.amount),
                         "instruments + finance leases + adjustments = current_ltd + long_term_debt", 2))  # fmt: skip
    short = rows[rows.kind == "short_term_borrowing"]
    checks.append(_check("short_term_debt", bs.get("short_term_debt", None), list(short.amount), "short_term_debt"))
    debt = rows[rows.kind.isin((*LONG_TERM, "short_term_borrowing"))]
    checks.append(_check("total_debt", bs.get("total_debt", None), list(debt.amount), "total_debt (derived)", 3))
    return checks


def _balance_line(con: duckdb.DuckDBPyConnection, accession: str, line_item: str, as_of: date, cmap: dict):
    """The first concept in the concept map's priority order that the filing reports at `as_of`."""
    for concept, sign in cmap[line_item]:
        value = _fact(con, accession, concept, as_of)
        if value is not None:
            return sign * value
    return None


def quarter_tieouts(con: duckdb.DuckDBPyConnection, instruments: pd.DataFrame, accession: str, as_of: date):
    """Tie a quarter-end snapshot (from a 10-Q debt note) to the same 10-Q's XBRL balance sheet.

    10-Qs carry no principal maturity ladder, so the ladder checks of `tieouts` do not apply. The
    balance-sheet lines are resolved from facts with the concept map (the standardizer reads 10-Ks
    only), and the long-term total is also compared with the filing's LongTermDebt fact.
    """
    cmap = st.load_concept_map()
    rows = instruments[(instruments.accession == accession) & (instruments.as_of == as_of)]
    lines = ("short_term_debt", "current_ltd", "long_term_debt")
    bs = {li: _balance_line(con, accession, li, as_of, cmap) for li in lines}
    parts = list(bs.values())
    bs["total_debt"] = None if None in parts else sum(parts, Decimal(0))
    long_term = rows[rows.kind.isin(LONG_TERM)]
    lease = rows[rows.kind == "finance_lease"]
    checks = [
        _check("finance_leases", _fact(con, accession, FINANCE_LEASE_CONCEPT, as_of), list(lease.amount),
               FINANCE_LEASE_CONCEPT),
        _check("long_term_total", _fact(con, accession, TOTAL_LTD_CONCEPT, as_of), list(long_term.amount),
               f"instruments + finance leases + adjustments = {TOTAL_LTD_CONCEPT}"),
        *_balance_checks(rows, bs),
    ]  # fmt: skip
    return pd.DataFrame(checks, columns=TIEOUT_COLUMNS)


def rollforward(instruments: pd.DataFrame) -> pd.DataFrame:
    """Principal movements of each note or debenture between consecutive snapshot dates.

    A movement to zero with a maturity date inside the interval is classified `matured`; any other
    change is `unexplained` (issuances, repurchases or a transcription error) and needs review. An
    instrument absent from a later snapshot is `missing`, not assumed repaid.
    """
    funded = instruments[instruments.kind.isin(FUNDED)]
    dates = sorted(funded.as_of.unique())
    out = []
    for before, after in pairwise(dates):
        prior = funded[funded.as_of == before].set_index("instrument_id")
        later = funded[funded.as_of == after].set_index("instrument_id")
        for instrument_id, row in prior.iterrows():
            opening = row.amount
            closing = later.amount.get(instrument_id)
            if closing is None:
                status = "missing"
            elif closing == opening:
                status = "unchanged"
            elif closing == 0 and before < row.maturity_date <= after:
                status = "matured"
            else:
                status = "unexplained"
            out.append([instrument_id, before, after, opening, closing, row.maturity_date, status])
        for instrument_id in later.index.difference(prior.index):
            out.append([instrument_id, before, after, None, later.amount[instrument_id],
                        later.maturity_date[instrument_id], "unexplained"])  # fmt: skip
    return pd.DataFrame(out, columns=ROLLFORWARD_COLUMNS)
