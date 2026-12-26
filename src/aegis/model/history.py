"""Historical base for the three-statement model (M2).

A model stamped with date D starts from the standardized statements on the `as_of:D` basis, so it uses
only filings accepted by the NYSE close of D (METHODOLOGY §4.1). Values are converted here, once, from
USD (DECIMAL) to floats in $ millions (ARCHITECTURE §5). Signs stay as standardized: income-statement
lines carry their effect on income, cash-flow lines their effect on cash, balance-sheet lines are
positive balances.

Which years the model may read (J14 and K3; D-039, D-040). A cited record, `WINDOWS`, names each
company's approved first and last fiscal year and the gate decision behind them. Earlier years are
dropped. A later year is refused, because the model must not start from a year nobody approved. M1's
accounting checks then run again on the model's own basis for every year kept, and a year that fails
or lacks an input is refused. The earliest stored fact sets storage coverage; the approved window sets
model eligibility (HSY FY2011's stray revenue fact, L49, is outside it).
"""

from __future__ import annotations

import csv
import hashlib
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import duckdb
import pandas as pd

from aegis.qa import checks
from aegis.standardize import statements as st

MILLION = 1_000_000
WINDOWS = Path("data/curated/history_windows.csv")


@dataclass(frozen=True)
class HistoryWindow:
    cik: int
    first_year: int
    last_year: int
    approved_in: str  # the gate decision that approved these years, e.g. "G1 (D-031)"
    source_ref: str


def read_windows(path: str | Path = WINDOWS) -> dict[int, HistoryWindow]:
    """CIK -> its approved history window, from the cited record."""
    windows: dict[int, HistoryWindow] = {}
    with open(path, newline="") as fh:
        for r in csv.DictReader(fh):
            w = HistoryWindow(int(r["cik"]), int(r["first_fiscal_year"]), int(r["last_fiscal_year"]),
                              r["approved_in"], r["source_ref"])  # fmt: skip
            if w.first_year > w.last_year or w.cik in windows or not w.approved_in:
                raise ValueError(f"{path}: an inverted, duplicate or unapproved window for CIK {w.cik}")
            windows[w.cik] = w
    return windows


@dataclass(frozen=True)
class History:
    cik: int
    as_of: date
    basis: str
    years: tuple[int, ...]  # fiscal years that have all three statements, ascending
    values: dict[tuple[str, int], float]  # (line_item, fiscal_year) -> $ millions, standardized sign
    period_end: dict[int, date]  # balance-sheet date of each fiscal year
    accession: dict[tuple[str, int], str]  # (statement, fiscal_year) -> the filing it comes from

    @property
    def base_year(self) -> int:
        """The last fiscal year with all three statements: the model's opening balance sheet."""
        return self.years[-1]

    def value(self, line_item: str, year: int, default: float | None = None) -> float | None:
        return self.values.get((line_item, year), default)

    def require(self, line_item: str, year: int) -> float:
        if (line_item, year) not in self.values:
            raise KeyError(f"{line_item} is not reported for FY{year} on basis {self.basis}")
        return self.values[(line_item, year)]

    def fingerprint(self) -> str:
        """A hash of every value, so a model run can name the exact history it used."""
        text = "\n".join(f"{k[0]}|{k[1]}|{v!r}" for k, v in sorted(self.values.items()))
        return hashlib.sha256(f"{self.cik}|{self.basis}\n{text}".encode()).hexdigest()


def from_frame(std: pd.DataFrame, cik: int, as_of: date) -> History:
    """Build a History from rows shaped like `std_financials` for one company and one basis."""
    rows = std[std.cik == cik]
    if rows.empty:
        raise ValueError(f"no standardized statements for CIK {cik} as of {as_of}")
    bases = set(rows.basis)
    if len(bases) != 1:
        raise ValueError(f"expected one basis, got {sorted(bases)}")
    statements: dict[int, set[str]] = {}
    for year, statement in zip(rows.fiscal_year, rows.statement, strict=True):
        statements.setdefault(int(year), set()).add(statement)
    years = tuple(sorted(y for y, s in statements.items() if s >= set(st.STATEMENTS)))
    if not years:
        raise ValueError(f"no fiscal year with all three statements for CIK {cik} as of {as_of}")
    values = {(r.line_item, int(r.fiscal_year)): float(r.value) / MILLION for r in rows.itertuples()}
    period_end = {int(r.fiscal_year): r.period_end for r in rows[rows.statement == "BS"].itertuples()}
    accession = {(r.statement, int(r.fiscal_year)): r.accession for r in rows.itertuples()}
    return History(cik, as_of, bases.pop(), years, values, period_end, accession)


def load_history(con: duckdb.DuckDBPyConnection, cik: int, as_of: date, windows: str | Path = WINDOWS) -> History:
    """Standardized statements available at the NYSE close of `as_of` (basis `as_of:D`), inside the
    company's approved history window, once M1's accounting checks pass on that basis for every year kept."""
    window = read_windows(windows).get(cik)
    if window is None:
        raise ValueError(f"no approved history window for CIK {cik} in {windows}: the model reads approved years "
                         "only (J14)")  # fmt: skip
    std = st.standardize(con, cik, st.Basis("as_of", as_of))
    later = sorted({int(y) for y in std.fiscal_year if y > window.last_year})
    if later:
        raise ValueError(f"FY{later[0]} is available as of {as_of} but outside the approved window "
                         f"FY{window.first_year}-FY{window.last_year} ({window.approved_in}); approve it before the "
                         "model starts from it (J14)")  # fmt: skip
    kept = std[std.fiscal_year >= window.first_year].reset_index(drop=True)
    qa = checks.run_checks(kept)
    failed = qa[qa.status != "pass"]
    if not failed.empty:
        detail = "; ".join(f"FY{r.fiscal_year} {r.check_name} {r.status}" for r in failed.itertuples())
        raise ValueError(f"accounting QA on the model's basis fails for years it would read: {detail} (J14)")
    return from_frame(kept, cik, as_of)
