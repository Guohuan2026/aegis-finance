"""The weighted average cost of capital (M3 increment 6, slice 6b-i; D-091 QQ1 A, D-093).

WACC = E/V x ke + D/V x kd x (1 - t), with
- ke = rf + beta_L x ERP (CAPM); rf = the latest DGS10 observation usable at the close of the cutoff (the Federal
  Reserve Board's H.15 release, D-236);
- beta_L = beta_U x (1 + (1 - t) x D/E) (Hamada), the cited unlevered industry beta relevered at the cited peer
  target D/E, never at Hershey's own market weights, so the observed price does not feed its own discount rate
  (D-003);
- kd = HQMCB10YR usable at the cutoff (the US Treasury's HQM curve, D-236), labelled a proxy (no dated issuer yield
  is in the store); the weighted coupon of the cited notes outstanding at the latest usable debt snapshot is shown as
  a historical comparison only;
- D/V = (D/E) / (1 + D/E) and E/V = 1 / (1 + D/E) from the same target D/E; t = the cited marginal tax rate.

The ERP, unlevered beta, target D/E and marginal tax rate come from the curated cited table
`data/curated/valuation_inputs.csv`: each row with its source, a publication date on or before the cutoff (point in
time: a later row is never read), and who approved it. Slice 6b-ii fills it.
"""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pandas as pd

INPUTS = Path("data/curated/valuation_inputs.csv")
FIELDS = ("input_id", "value", "unit", "source", "published", "approved_by", "note")
REQUIRED = {  # id: (unit, low, high)
    "erp": ("ratio", 0.0, 0.15),
    "beta_unlevered": ("x", 0.1, 3.0),
    "target_debt_to_equity": ("x", 0.0, 5.0),
    "marginal_tax_rate": ("ratio", 0.0, 0.5),
}
RF, KD = "DGS10", "HQMCB10YR"


@dataclass(frozen=True)
class Input:
    input_id: str
    value: float
    unit: str
    source: str
    published: date
    approved_by: str
    note: str


@dataclass(frozen=True)
class Wacc:
    rf: float
    erp: float
    beta_unlevered: float
    target_debt_to_equity: float
    tax_rate: float
    kd: float  # pre-tax
    beta_levered: float
    ke: float
    kd_after_tax: float
    debt_weight: float
    equity_weight: float
    wacc: float


def relever(beta_unlevered: float, debt_to_equity: float, tax_rate: float) -> float:
    """Hamada: beta_L = beta_U x (1 + (1 - t) x D/E)."""
    return beta_unlevered * (1 + (1 - tax_rate) * debt_to_equity)


def compute(rf: float, erp: float, beta_unlevered: float, debt_to_equity: float, tax_rate: float, kd: float) -> Wacc:
    """All rates as decimals (0.05 for 5%)."""
    beta = relever(beta_unlevered, debt_to_equity, tax_rate)
    ke = rf + beta * erp
    wd = debt_to_equity / (1 + debt_to_equity)
    we = 1 - wd
    kd_after = kd * (1 - tax_rate)
    return Wacc(rf, erp, beta_unlevered, debt_to_equity, tax_rate, kd, beta, ke, kd_after, wd, we,
                we * ke + wd * kd_after)  # fmt: skip


def read_inputs(cutoff: date, path: str | Path = INPUTS) -> dict[str, Input]:
    """The latest row per required input published on or before the cutoff; refuses a missing input, a row with no
    source or approver, a wrong unit or a value outside its range."""
    path = Path(path)
    if not path.exists():
        raise ValueError(f"{path} does not exist yet: the cited ERP, beta, target D/E and tax rate come in slice 6b-ii")
    best: dict[str, Input] = {}
    with open(path, newline="") as fh:
        reader = csv.DictReader(fh)
        if tuple(reader.fieldnames or ()) != FIELDS:
            raise ValueError(f"{path}: columns must be {', '.join(FIELDS)}")
        for r in reader:
            if None in r or None in r.values():
                raise ValueError(f"{path}: a row has the wrong number of fields")
            i = r["input_id"]
            if i not in REQUIRED:
                raise ValueError(f"{path}: unknown input {i!r}")
            unit, low, high = REQUIRED[i]
            value = float(r["value"])
            if r["unit"] != unit or not (math.isfinite(value) and low <= value <= high):
                raise ValueError(f"{path}: {i} {r['value']} {r['unit']} is not a {unit} in [{low}, {high}]")
            if not r["source"].strip() or not r["approved_by"].strip():
                raise ValueError(f"{path}: {i} needs its source and who approved it")
            row = Input(i, value, unit, r["source"], date.fromisoformat(r["published"]), r["approved_by"], r["note"])
            if row.published > cutoff:
                continue  # not yet published at the cutoff
            if i in best and best[i].published == row.published:
                raise ValueError(f"{path}: two {i} rows published on {row.published}")
            if i not in best or row.published > best[i].published:
                best[i] = row
    missing = sorted(set(REQUIRED) - set(best))
    if missing:
        raise ValueError(f"{path}: no {', '.join(missing)} published on or before {cutoff}")
    return best


def market_rates(latest: pd.DataFrame) -> dict[str, tuple[float, date]]:
    """rf and kd as decimals with their observation dates, from `macro.latest_values` at the cutoff."""
    out = {}
    for series in (RF, KD):
        rows = latest[latest.series_id == series]
        if rows.empty or rows.iloc[0]["units"] != "Percent":
            raise ValueError(f"no {series} observation in percent usable at the cutoff")
        out[series] = (float(rows.iloc[0]["value"]) / 100, pd.Timestamp(rows.iloc[0]["obs_date"]).date())
    return out


def weighted_coupon(instruments: pd.DataFrame, cik: int, usable: set[str]) -> tuple[float, date, float] | None:
    """The amount-weighted coupon of the notes in the latest debt snapshot whose filing was accepted by the cutoff:
    (coupon as a decimal, snapshot date, notes in $m); None without one. A comparison, never an input."""
    notes = instruments[(instruments.cik == cik) & (instruments.kind == "note") & instruments.accession.isin(usable)]
    if notes.empty:
        return None
    latest = max(notes.as_of)
    snap = notes[notes.as_of == latest]
    amounts = [float(a) for a in snap.amount]
    coupons = [float(c) / 100 for c in snap.coupon_pct]
    total = sum(amounts)
    return sum(c * a for c, a in zip(coupons, amounts, strict=True)) / total, latest, total / 1e6
