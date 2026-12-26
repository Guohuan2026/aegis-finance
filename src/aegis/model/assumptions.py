"""Assumption sets: one value per driver and forecast year, each with a stated basis (M2).

A set is complete (every driver present), so bear, base and bull are whole sets, never multipliers on
another set's outputs (ARCHITECTURE §5). Each assumption names its basis:

- `hist_avg_<N>y`: the average of the last N historical values of the same driver, computed from the
  history the model is stamped with. `hist_avg_<N>y:<driver>` names another historical driver.
- `hist_last` (or `hist_last:<driver>`): the last historical value.
- `guidance:<accession>`: company guidance in the named filing.
- `macro_link:<series_id>`: a series of `aegis macro` read point-in-time. Optionally a spread and a first
  year, `macro_link:<series_id>+<n>bp@FY<year>`; verified against the series by `verify_macro_links` (D-086).
- `judgment:<approver>`: a judgment. `judgment:pending` marks a placeholder nobody has approved yet.

Historical bases are verified against the history (`verify_history_bases`), so a set cannot claim a
historical average it does not equal. The set id is a content hash of the values and bases; approval
status is not part of it. A set with any pending judgment is a draft and cannot be approved (H5).
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import tomllib
from dataclasses import dataclass
from datetime import date
from pathlib import Path

INF = math.inf


@dataclass(frozen=True)
class Spec:
    unit: str  # ratio (0.25, not 25%) | usd_m | days | years
    low: float
    high: float
    description: str


KEYS: dict[str, Spec] = {
    "revenue_growth": Spec("ratio", -0.9, 2.0, "Revenue growth over the prior year"),
    "gross_margin": Spec("ratio", -1.0, 1.0, "Gross profit / revenue (cost of goods sold includes its D&A)"),
    "sga_pct_revenue": Spec("ratio", 0.0, 2.0, "SG&A expense / revenue, as a positive ratio"),
    "restructuring": Spec(
        "usd_m",
        -INF,
        INF,
        "Restructuring (business realignment) costs, paid in cash in the same year ($m, signed: a cost is negative)",
    ),
    "impairment_goodwill": Spec(
        "usd_m",
        0.0,
        INF,
        "Goodwill impairment charge ($m, non-cash: reduces goodwill, added back in operating cash flow)",
    ),
    "impairment_intangibles": Spec(
        "usd_m",
        0.0,
        INF,
        "Intangibles impairment charge ($m, non-cash: reduces intangibles, added back in operating cash flow)",
    ),
    "impairment_ppe": Spec(
        "usd_m", 0.0, INF, "PP&E impairment charge ($m, non-cash: reduces net PP&E, added back in operating cash flow)"
    ),
    "other_operating": Spec(
        "usd_m",
        -INF,
        INF,
        "Other operating items between SG&A and operating income, cash in the same year ($m, signed)",
    ),
    "other_nonoperating": Spec("usd_m", -INF, INF, "Other non-operating income or expense ($m, signed)"),
    "tax_rate": Spec("ratio", 0.0, 0.6, "Income tax / pre-tax income, in a year with pre-tax income"),
    "loss_tax_benefit_rate": Spec(
        "ratio",
        0.0,
        0.6,
        "Tax benefit / pre-tax loss in a loss year, received in cash the same year (0: no benefit, the default; J7)",
    ),
    "dso_days": Spec("days", 0.0, 365.0, "Receivables / revenue x 365, year-end balance"),
    "dio_days": Spec("days", 0.0, 730.0, "Inventory / cost of goods sold x 365, year-end balance"),
    "dpo_days": Spec("days", 0.0, 730.0, "Payables / cost of goods sold x 365, year-end balance"),
    "prepaid_pct_revenue": Spec("ratio", 0.0, 1.0, "Prepaid expenses and other current assets / revenue"),
    "accrued_pct_revenue": Spec("ratio", 0.0, 1.0, "Accrued liabilities / revenue"),
    "capex_pct_revenue": Spec("ratio", 0.0, 1.0, "Capital expenditure / revenue"),
    "depreciation_rate": Spec("ratio", 0.0, 1.0, "Depreciation / opening net PP&E"),
    "amortization": Spec("usd_m", 0.0, INF, "Amortization of intangibles ($m)"),
    "stock_comp_pct_revenue": Spec("ratio", 0.0, 0.2, "Stock-based compensation / revenue (non-cash, in equity)"),
    "dividend_growth": Spec("ratio", -1.0, 2.0, "Growth of dividends paid over the prior year"),
    "buybacks_program": Spec(
        "usd_m",
        0.0,
        INF,
        "Share repurchases under Board authorizations ($m; capped by the remaining authorization, K4, L5)",
    ),
    "buybacks_offset": Spec(
        "usd_m", 0.0, INF, "Share repurchases offsetting incentive-plan issuance ($m; outside any authorization, L5)"
    ),
    "buyback_new_authorization": Spec(
        "usd_m",
        0.0,
        INF,
        "New repurchase authorization assumed each year ($m; added to the budget at the start of the year, L5)",
    ),
    "min_cash": Spec("usd_m", 0.0, INF, "Minimum cash balance held at each year end ($m)"),
    "valve_rate": Spec("ratio", 0.0, 0.5, "Interest rate on revolver draws, on opening balances"),
    "cp_rate": Spec("ratio", 0.0, 0.5, "Interest rate on commercial paper, on opening balances"),
    "bank_rate": Spec("ratio", 0.0, 0.5, "Interest rate on bank borrowings, on opening balances"),
    "cash_rate": Spec("ratio", 0.0, 0.5, "Interest income rate on opening cash"),
    "refinance_share": Spec("ratio", 0.0, 1.0, "Share of each maturing note re-issued at its maturity date"),
    "refinance_coupon": Spec("ratio", 0.0, 0.5, "Coupon on re-issued notes"),
    "refinance_tenor_years": Spec("years", 1.0, 40.0, "Tenor of re-issued notes in whole years"),
    "revolver_refinance_share": Spec(
        "ratio",
        0.0,
        1.0,
        "Share of revolver draws refinanced as a new note at the revolver's expiry (J9; the rest is repaid that day)",
    ),
    "cp_rollover_after_expiry": Spec(
        "ratio",
        0.0,
        1.0,
        "Share of commercial paper rolled over at the revolver's expiry, without its backstop (J9; "
        "the rest is repaid that day)",
    ),
    "bank_rollover_share": Spec(
        "ratio",
        0.0,
        1.0,
        "Share of each year's opening bank borrowings rolled over at the year end; the rest is repaid then (J9, "
        "D-042: the lines have no disclosed term)",
    ),
}
BASIS = re.compile(r"^(hist_avg_[1-9]\d*y(:[a-z_]+)?|hist_last(:[a-z_]+)?|guidance:\S+|macro_link:\S+|judgment:\S+)$")
STATUSES = ("draft", "approved")
PENDING = "judgment:pending"
MAX_HORIZON = 10


@dataclass(frozen=True)
class Assumption:
    key: str
    values: tuple[float, ...]  # one per forecast year
    basis: str
    source_ref: str = ""
    rationale: str = ""


@dataclass(frozen=True)
class AssumptionSet:
    cik: int
    scenario: str
    as_of: date
    horizon_years: int
    assumptions: tuple[Assumption, ...]  # sorted by key
    status: str = "draft"
    approved_by: str | None = None
    label: str = ""

    @property
    def set_id(self) -> str:
        """Content hash of what the model uses: company, scenario, date, horizon, values and bases."""
        payload = {
            "cik": self.cik, "scenario": self.scenario, "as_of": self.as_of.isoformat(),
            "horizon_years": self.horizon_years,
            "assumptions": [[a.key, [repr(v) for v in a.values], a.basis, a.source_ref] for a in self.assumptions],
        }  # fmt: skip
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()

    def get(self, key: str) -> Assumption:
        for a in self.assumptions:
            if a.key == key:
                return a
        raise KeyError(key)

    def value(self, key: str, t: int) -> float:
        """The value for forecast year t (1-based)."""
        return self.get(key).values[t - 1]

    def pending_judgments(self) -> list[str]:
        return [a.key for a in self.assumptions if a.basis == PENDING]


def build(
    *,
    cik: int,
    scenario: str,
    as_of: date,
    horizon_years: int,
    items: dict[str, dict],
    status: str = "draft",
    approved_by: str | None = None,
    label: str = "",
) -> AssumptionSet:
    """Validate and freeze a set. `items` maps each driver to {values, basis, source_ref?, rationale?};
    `values` is one number (used for every year) or one per forecast year."""
    if not 1 <= horizon_years <= MAX_HORIZON:
        raise ValueError(f"horizon_years must be 1..{MAX_HORIZON}, got {horizon_years}")
    missing, unknown = sorted(set(KEYS) - set(items)), sorted(set(items) - set(KEYS))
    if missing or unknown:
        raise ValueError(f"an assumption set must cover exactly the known drivers; missing {missing}, "
                         f"unknown {unknown}")  # fmt: skip
    if status not in STATUSES:
        raise ValueError(f"status must be one of {STATUSES}, got {status!r}")
    assumptions = []
    for key in sorted(items):
        item, spec = items[key], KEYS[key]
        raw = item["values"]
        values = tuple(float(v) for v in raw) if isinstance(raw, list | tuple) else (float(raw),) * horizon_years
        if len(values) != horizon_years:
            raise ValueError(f"{key}: {len(values)} values for a {horizon_years}-year horizon")
        for v in values:
            if not math.isfinite(v) or not spec.low <= v <= spec.high:
                raise ValueError(f"{key}: value {v} outside [{spec.low}, {spec.high}] ({spec.unit})")
            if spec.unit == "years" and v != int(v):
                raise ValueError(f"{key}: {v} is not a whole number of years")
        basis = str(item.get("basis", ""))
        if not BASIS.match(basis):
            raise ValueError(f"{key}: basis {basis!r} is not one of hist_avg_<N>y, hist_last, guidance:<accession>, "
                             "macro_link:<series>, judgment:<approver>")  # fmt: skip
        assumptions.append(Assumption(key, values, basis, str(item.get("source_ref", "")),
                                      str(item.get("rationale", ""))))  # fmt: skip
    aset = AssumptionSet(cik, scenario, as_of, horizon_years, tuple(assumptions), status, approved_by or None, label)
    if status == "approved":
        if not aset.approved_by:
            raise ValueError("an approved set needs approved_by (H5)")
        if aset.pending_judgments():
            raise ValueError(f"an approved set cannot hold pending judgments: {aset.pending_judgments()}")
    return aset


def load_toml(path: str | Path) -> AssumptionSet:
    """Read a set from TOML: a [set] table (cik, scenario, as_of, horizon_years, status, approved_by, label)
    and one [assumptions.<driver>] table per driver."""
    with open(path, "rb") as fh:
        doc = tomllib.load(fh)
    head = doc.get("set", {})
    as_of = head.get("as_of")
    return build(
        cik=int(head["cik"]),
        scenario=str(head["scenario"]),
        as_of=as_of if isinstance(as_of, date) else date.fromisoformat(str(as_of)),
        horizon_years=int(head["horizon_years"]),
        items=doc.get("assumptions", {}),
        status=str(head.get("status", "draft")),
        approved_by=head.get("approved_by") or None,
        label=str(head.get("label", "")),
    )


def historical_basis(basis: str, key: str) -> tuple[str, int, str] | None:
    """('avg', N, driver) or ('last', 1, driver) for a historical basis, else None."""
    head, _, driver = basis.partition(":")
    if head == "hist_last":
        return "last", 1, driver or key
    if head.startswith("hist_avg_"):
        return "avg", int(head.removeprefix("hist_avg_").removesuffix("y")), driver or key
    return None


MACRO_LINK = re.compile(r"^macro_link:(?P<series>[A-Za-z0-9_.]+)(?:(?P<spread>[+-]\d+)bp)?(?:@FY(?P<start>\d{4}))?$")


def verify_macro_links(aset: AssumptionSet, levels: dict[str, float], years: tuple[int, ...],
                       tol: float = 1e-12) -> list[str]:  # fmt: skip
    """Problems with macro-linked bases (D-086): each value from the named first year (default the first forecast
    year) must equal the series' level usable at the cutoff, a percent, plus the stated spread in basis points.
    `levels`: series id -> value in percent; `years`: the forecast fiscal years, in order."""
    problems = []
    for a in aset.assumptions:
        if not a.basis.startswith("macro_link:"):
            continue
        m = MACRO_LINK.match(a.basis)
        if m is None:
            problems.append(f"{a.key}: {a.basis} is not macro_link:<series>[+/-<n>bp][@FY<year>]")
            continue
        level = levels.get(m["series"])
        if level is None:
            problems.append(f"{a.key}: no percent value of {m['series']} is usable at the cutoff")
            continue
        start = int(m["start"]) if m["start"] else years[0]
        if start not in years:
            problems.append(f"{a.key}: {a.basis} starts in FY{start}, outside the forecast FY{years[0]}-FY{years[-1]}")
            continue
        expected = level / 100 + int(m["spread"] or 0) / 10_000
        linked = [v for y, v in zip(years, a.values, strict=True) if y >= start]
        if any(abs(v - expected) > tol * max(1.0, abs(expected)) for v in linked):
            problems.append(f"{a.key}: {a.basis} is {expected!r} from FY{start}, set says {a.values}")
    return problems


def verify_history_bases(aset: AssumptionSet, drivers: dict[str, dict[int, float]], tol: float = 1e-12) -> list[str]:
    """Problems with historical bases: each must equal the stated statistic of the history the model is
    stamped with (`drivers`: driver -> fiscal year -> value, from `aegis.model.drivers.driver_history`)."""
    problems = []
    for a in aset.assumptions:
        parsed = historical_basis(a.basis, a.key)
        if parsed is None:
            continue
        _, n, driver = parsed  # hist_last is the average of the last 1 year
        series = drivers.get(driver)
        if series is None:
            problems.append(f"{a.key}: no historical driver {driver!r}")
            continue
        years = sorted(series)[-n:]
        if len(years) < n or any(series[y] is None for y in years):
            problems.append(f"{a.key}: {a.basis} needs {n} defined years of {driver}, history has {years}")
            continue
        expected = sum(series[y] for y in years) / n
        if any(abs(v - expected) > tol * max(1.0, abs(expected)) for v in a.values):
            problems.append(f"{a.key}: {a.basis} is {expected!r} over FY{years[0]}-FY{years[-1]}, set says {a.values}")
    return problems
