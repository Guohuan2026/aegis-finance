"""Debt schedule for the projection: dated notes by instrument plus three short-term tiers (M2).

Decision J5 (D-032, amended by Codex in D-039; built in D-042): the schedule is anchored to the
opening balance sheet. Notes and debentures come by instrument from the cited debt table, at the snapshot
whose balances come from the same filing as the model's opening balance sheet. If no such snapshot exists,
the schedule is refused: a later snapshot would leak information the model's date did not have. Finance
leases and the carrying adjustment are held flat as `other_debt`.

Short-term debt is tracked in three tiers:
- revolver draws: the only discretionary source. Cash below the minimum draws them at a year end;
- commercial paper: backstopped by the revolver, so it shares the revolver's committed capacity;
- bank borrowings: drawn on bank lines that the filing gives no commitment or term for, so they never
  count as committed capacity or liquidity (L54).
A short-term row's tier comes from its cited description; a row that names no tier, or more than one,
is refused.

The committed capacity counts only before the revolver's cited maturity (D-033). At that date, under
J9, the draws are repaid unless a refinancing is assumed, and commercial paper unless a rollover is
assumed. Bank borrowings are not tied to that date: they roll per their own yearly share (L2, D-042;
`aegis.model.engine`). With several facilities, all of the
capacity ends at the earliest maturity: that understates capacity and never overstates it.

At the base date (Guohuan's decision O8 B, D-056): revolver draws above their own commitment are refused, since a
lender does not lend past it and such inputs are wrong. Commercial paper above the backstop the commitment leaves
after those draws is accepted as cited and flagged as unbacked (`unbacked_cp`); it leaves no capacity to draw.

Later snapshots available at the model's date are diagnostics only (`later_snapshots`): they are
printed beside the model and never used (L4; J2's annual-only forecast).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date

import pandas as pd

from aegis import debt
from aegis.model.history import MILLION, History

BALANCE_KINDS = ("note", "debenture", "finance_lease", "carrying_adjustment", "short_term_borrowing")
TIERS = {"commercial paper": "cp", "bank": "bank", "revolv": "revolver"}  # description keyword -> tier
LATER_COLUMNS = ["as_of", "accession", "commercial_paper", "bank_borrowings", "revolver_draws", "revolver_commitment",
                 "revolver_maturity", "notes_principal"]  # fmt: skip


@dataclass(frozen=True)
class Tranche:
    instrument_id: str
    principal: float  # $ millions outstanding at the base date
    coupon: float  # decimal: 0.023 is 2.3%
    maturity: date


@dataclass(frozen=True)
class DebtSchedule:
    base_date: date  # the opening balance-sheet date
    source: str  # the filing the balances come from
    tranches: tuple[Tranche, ...]
    cp_opening: float  # commercial paper at the base date ($m)
    bank_opening: float  # bank borrowings at the base date ($m)
    revolver_opening: float  # revolver draws at the base date ($m)
    capacity: float  # committed revolver ($m), shared by its draws and the commercial paper it backstops
    other_debt: float  # finance leases + carrying adjustment, held flat ($m)
    expiry: date | None = None  # the revolver's maturity; None: no facility with an end date
    bank_limit: float | None = None  # bank lines ($m): never committed capacity, never liquidity

    def __post_init__(self) -> None:
        for name in ("cp_opening", "bank_opening", "revolver_opening", "capacity"):
            if getattr(self, name) < 0:
                raise ValueError(f"debt schedule: {name} is negative ({getattr(self, name)!r})")
        if self.expiry is not None and self.expiry <= self.base_date and (self.revolver_opening or self.cp_opening):
            raise ValueError(f"debt schedule: revolver draws or commercial paper at {self.base_date}, but the revolver "
                             f"ended on {self.expiry}")  # fmt: skip
        if self.revolver_opening > self.capacity:  # O8 B (D-056): a lender does not lend past its commitment
            raise ValueError(f"debt schedule: revolver draws of {self.revolver_opening!r} $m at {self.base_date} are "
                             f"above the {self.capacity!r} $m commitment: wrong inputs (O8, D-056)")  # fmt: skip

    @property
    def short_term_opening(self) -> float:
        """All short-term debt at the base date: the balance sheet's short_term_debt."""
        return self.cp_opening + self.bank_opening + self.revolver_opening

    @property
    def unbacked_cp(self) -> float:
        """Commercial paper at the base date above the backstop the commitment leaves after the revolver's own
        draws (O8 B, D-056): accepted as cited, flagged, and with no capacity left to draw."""
        return max(0.0, self.cp_opening - (self.capacity - self.revolver_opening))

    def capacity_at(self, close: date) -> float:
        """Committed capacity at a year-end close: none on or after the revolver's maturity."""
        if self.expiry is not None and close >= self.expiry:
            return 0.0
        return self.capacity

    def expires_within(self, start: date, end: date) -> bool:
        """Whether the revolver's maturity falls in the year (start, end]."""
        return self.expiry is not None and start < self.expiry <= end

    def fingerprint(self) -> str:
        text = repr((self.base_date, self.source, self.tranches, self.cp_opening, self.bank_opening,
                     self.revolver_opening, self.capacity, self.other_debt, self.expiry, self.bank_limit))  # fmt: skip
        return hashlib.sha256(text.encode()).hexdigest()


def _m(x) -> float:
    return 0.0 if x is None else float(x) / MILLION


def tier(description: str) -> str:
    """The short-term tier a cited row's description names: exactly one of TIERS, else refused."""
    found = {name for keyword, name in TIERS.items() if keyword in (description or "").lower()}
    if len(found) != 1:
        raise ValueError(f"short-term borrowing {description!r} names {sorted(found) or 'no'} tier; expected one of "
                         "commercial paper, bank borrowings or revolver draws")  # fmt: skip
    return found.pop()


def _short_term(rows: pd.DataFrame) -> dict[str, float]:
    out = {"cp": 0.0, "bank": 0.0, "revolver": 0.0}
    for r in rows[rows.kind == "short_term_borrowing"].itertuples():
        out[tier(r.description)] += _m(r.amount)
    return out


def from_instruments(frame: pd.DataFrame, history: History) -> DebtSchedule:
    """The schedule at the history's opening balance sheet, from `aegis.debt.read_instruments` rows."""
    base_date = history.period_end[history.base_year]
    bs_filing = history.accession[("BS", history.base_year)]
    snap = frame[(frame.cik == history.cik) & (frame.as_of == base_date)]
    if snap.empty:
        raise ValueError(f"no cited debt snapshot at {base_date} (the FY{history.base_year} balance sheet); "
                         "a later snapshot is not used because the model's date did not have it")  # fmt: skip
    balances = snap[snap.kind.isin(BALANCE_KINDS)]
    wrong = sorted(set(balances.accession) - {bs_filing})
    if wrong:
        raise ValueError(f"debt balances at {base_date} cite {wrong}, not the opening balance sheet's filing "
                         f"{bs_filing}")  # fmt: skip
    tranches = tuple(
        Tranche(r.instrument_id, _m(r.amount), float(r.coupon_pct) / 100, r.maturity_date)
        for r in balances[balances.kind.isin(debt.FUNDED)].sort_values(["maturity_date", "instrument_id"]).itertuples()
    )
    if any(t.maturity <= base_date for t in tranches):
        raise ValueError("a note in the snapshot matures on or before the base date")
    other = sum(_m(a) for a in balances[balances.kind.isin(("finance_lease", "carrying_adjustment"))].amount)
    short = _short_term(balances)
    facilities = snap[snap.kind == "revolving_facility"]
    if facilities.maturity_date.isna().any():
        raise ValueError(f"a revolving facility at {base_date} has no maturity date")
    capacity = sum(_m(a) for a in facilities.limit_amount)
    expiry = min(facilities.maturity_date) if len(facilities) else None
    if (short["cp"] or short["revolver"]) and facilities.empty:
        raise ValueError(f"commercial paper or revolver draws at {base_date} without a cited revolving facility")
    lines = snap[snap.kind == "credit_lines"]
    bank_limit = sum(_m(a) for a in lines.limit_amount) if len(lines) else None
    return DebtSchedule(base_date, bs_filing, tranches, short["cp"], short["bank"], short["revolver"], capacity, other,
                        expiry, bank_limit)  # fmt: skip


def later_snapshots(frame: pd.DataFrame, history: History, usable: set[str]) -> pd.DataFrame:
    """Snapshots after the opening balance sheet whose filing the model's date allows (`usable`: the
    accessions accepted by the close of D). Diagnostics only: the projection never reads them."""
    rows = []
    snaps = frame[(frame.cik == history.cik) & (frame.as_of > history.period_end[history.base_year])]
    for as_of, snap in sorted(snaps.groupby("as_of"), key=lambda item: item[0]):
        accessions = set(snap.accession)
        if not accessions <= usable:
            continue  # some row's filing was not available at D
        short = _short_term(snap)
        facilities = snap[snap.kind == "revolving_facility"]
        notes = snap[snap.kind.isin(debt.FUNDED)]
        rows.append([as_of, ", ".join(sorted(accessions)), short["cp"], short["bank"], short["revolver"],
                     sum(_m(a) for a in facilities.limit_amount),
                     min(facilities.maturity_date) if len(facilities) else None,
                     sum(_m(a) for a in notes.amount)])  # fmt: skip
    return pd.DataFrame(rows, columns=LATER_COLUMNS)
