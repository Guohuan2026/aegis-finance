"""The debt maturity ladder at the latest balance-sheet date (M3 increment 2, slice 2d-ii; Codex JJ6, JJ7, JJ9, D-072).

From the cited debt snapshot (`data/curated/debt_instruments.csv`, D-027) whose filing is the latest available at the
cutoff: note and debenture principal by fiscal year of maturity (the rest of the snapshot's fiscal year, the next four,
then later), short-term borrowings in a bucket of their own (no dated maturity), finance leases and carrying
adjustments as memo lines. Beside it, dated liquidity (JJ7 B amended): cash at the date, the revolver's gross
commitment and expiry, commercial paper outstanding (treated as using the revolver's backstop), and the revolver's
draws. The 10-Qs do not state draws, so they are inferred as zero only while every debt tie-out of the snapshot passes
(balance-sheet short-term and long-term debt reconcile to the instruments with no revolver row), and the headroom is
then an estimate before other facility restrictions (JJ9); a failing tie-out leaves both unavailable. No cumulative
funding coverage is computed here: the quarterly schedule places cash and maturities on dates (D-077).

Two checks tie the ladder: the snapshot's own tie-outs to its balance sheet (`debt.quarter_tieouts`), and, at the
latest available fiscal year end, the instruments bucketed by year against the 10-K's tagged maturity schedule
(`debt.tieouts`' ladder checks), exactly as approved for G1.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

import duckdb
import pandas as pd

from aegis import debt
from aegis.credit import quarterly
from aegis.standardize import statements as st

INSTRUMENTS = "data/curated/debt_instruments.csv"
MILLION = Decimal(1_000_000)
ANNUAL_FORMS = ("10-K", "10-K/A")
LATER_YEARS = 5  # buckets: rest of the snapshot's fiscal year, the next four years, then year five and later
DRAWS_INFERRED = "not disclosed; zero inferred within reconciliation tolerance"
HEADROOM = "estimated headroom before other facility restrictions"


@dataclass(frozen=True)
class Bucket:
    label: str
    principal: Decimal  # $
    instruments: tuple[str, ...]


@dataclass(frozen=True)
class Check:
    name: str
    status: str
    detail: str


@dataclass(frozen=True)
class Ladder:
    as_of: date
    accession: str
    form: str
    buckets: tuple[Bucket, ...]
    short_term: tuple[tuple[str, Decimal], ...]  # (description, $) with no dated maturity
    memo: tuple[tuple[str, Decimal], ...]  # finance leases, carrying adjustments
    ties: tuple[Check, ...]  # the snapshot's tie-outs to its own balance sheet
    year_end: tuple[date, str, tuple[Check, ...]] | None  # the latest 10-K snapshot against its tagged schedule
    cash: Decimal | None
    commitment: Decimal | None
    expiry: date | None
    cp: Decimal
    draws: Decimal | None
    draws_label: str
    headroom: Decimal | None

    @property
    def funded(self) -> Decimal:
        return sum((b.principal for b in self.buckets), Decimal(0))

    @property
    def passed(self) -> bool:
        checks = self.ties + (self.year_end[2] if self.year_end else ())
        return all(c.status == "pass" for c in checks)


def fiscal_year(d: date, year_end: date) -> int:
    """The fiscal year a date falls in, for a company whose fiscal year ends on `year_end`'s month and day."""
    return d.year if (d.month, d.day) <= (year_end.month, year_end.day) else d.year + 1


def snapshots(instruments: pd.DataFrame, eligible: dict[str, quarterly.Filing]) -> dict[date, str]:
    """Balance-sheet date -> the filing of its notes and debentures, for snapshots available at the cutoff."""
    funded = instruments[instruments.kind.isin(debt.FUNDED)]
    out = {}
    for as_of, rows in funded.groupby("as_of"):
        accessions = set(rows.accession)
        if len(accessions) != 1:
            raise ValueError(f"the {as_of} snapshot's notes come from {sorted(accessions)}, not one filing")
        (accession,) = accessions
        if accession in eligible:
            out[as_of] = accession
    return out


def _checks(frame: pd.DataFrame) -> tuple[Check, ...]:
    return tuple(Check(r.check_name, r.status, r.detail) for r in frame.itertuples())


def ladder(con: duckdb.DuckDBPyConnection, cik: int, cutoff: date, year_end: date,
           instruments: str = INSTRUMENTS) -> Ladder:  # fmt: skip
    """The ladder at the latest snapshot whose filing is available at the cutoff; `year_end` is any fiscal year end
    of the company, used for the fiscal-year buckets."""
    table = debt.read_instruments(instruments)
    table = table[table.cik == cik]
    eligible = quarterly.eligible_filings(con, cik, cutoff)
    dated = snapshots(table, eligible)
    if not dated:
        raise ValueError(f"no debt snapshot for CIK {cik} comes from a filing available at {cutoff}")
    as_of = max(dated)
    accession = dated[as_of]
    rows = table[(table.as_of == as_of) & (table.accession == accession)]
    first = fiscal_year(as_of, year_end)
    groups: dict[str, list] = {}
    for r in rows[rows.kind.isin(debt.FUNDED)].itertuples():
        if r.amount == 0:
            continue  # matured or repaid before the date
        if r.maturity_date <= as_of:
            raise ValueError(f"{r.instrument_id} is past its maturity {r.maturity_date} with principal at {as_of}")
        offset = min(fiscal_year(r.maturity_date, year_end) - first, LATER_YEARS)
        label = (f"rest of FY{first}" if offset == 0 else f"FY{first + offset}" if offset < LATER_YEARS
                 else f"FY{first + LATER_YEARS} and later")  # fmt: skip
        groups.setdefault(label, []).append(r)
    order = [f"rest of FY{first}"] + [f"FY{first + k}" for k in range(1, LATER_YEARS)]
    order.append(f"FY{first + LATER_YEARS} and later")
    buckets = tuple(Bucket(label, sum((r.amount for r in groups.get(label, [])), Decimal(0)),
                           tuple(r.instrument_id for r in groups.get(label, []))) for label in order)  # fmt: skip
    short = rows[rows.kind == "short_term_borrowing"]
    memo_rows = rows[rows.kind.isin(("finance_lease", "carrying_adjustment"))]
    ties = _checks(debt.quarter_tieouts(con, table, accession, as_of))
    revolver = rows[rows.kind == "revolving_facility"]
    commitment = expiry = None
    if len(revolver) == 1:
        commitment, expiry = revolver.limit_amount.iloc[0], revolver.maturity_date.iloc[0]
    cp = sum((r.amount for r in short.itertuples() if "commercial paper" in r.description.lower()), Decimal(0))
    stated = None if len(revolver) != 1 else revolver.amount.iloc[0]
    if stated is not None:
        draws, label = stated, "as stated in the filing"
    elif commitment is not None and all(c.status == "pass" for c in ties):
        draws, label = Decimal(0), DRAWS_INFERRED
    else:
        draws, label = None, "not disclosed, and the debt tie-outs do not all pass" if commitment else "no revolver"
    headroom = None if commitment is None or draws is None else commitment - cp - draws
    cash = debt._balance_line(con, accession, "cash", as_of, st.load_concept_map())
    annual = [d for d, a in dated.items() if eligible[a].form in ANNUAL_FORMS]
    year_end_check = None
    if annual:
        d = max(annual)
        std = pd.DataFrame(columns=["accession", "period_end", "line_item", "value"])  # only the ladder checks are used
        frame = debt.tieouts(con, table, std, dated[d], d)
        year_end_check = (d, dated[d], _checks(frame[frame.check_name.str.startswith("ladder")]))
    return Ladder(as_of, accession, eligible[accession].form, buckets,
                  tuple((r.description, r.amount) for r in short.itertuples()),
                  tuple((r.description, r.amount) for r in memo_rows.itertuples()), ties, year_end_check, cash,
                  commitment, expiry, cp, draws, label, headroom)  # fmt: skip
