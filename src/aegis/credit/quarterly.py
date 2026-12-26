"""Four-quarter covenant inputs from 10-K and 10-Q facts (M3 increment 1, slice 1a; Codex DD, D-064).

Point in time: a filing counts only once it is available at the NYSE close of the cutoff date (EDGAR acceptance
time, D-022), as for the annual statements.

The inputs come from a cited map of their own, `data/curated/covenant_inputs.csv` (DD4): gross interest,
capitalized interest and interest income are not annual line items, and keeping them apart leaves the annual
standardization, the model's history fingerprint and the G1 and G2 evidence unchanged. Amounts are positive as
printed (expenses and income alike), except where the map's sign says otherwise.

The four quarters to a test date T inside fiscal year Y (DD2): FY(Y-1) from the latest eligible 10-K, plus Y's
year-to-date to T, less Y-1's year-to-date to the comparable date, both year-to-date columns from the same 10-Q
(its current and comparative columns). Before the sum, alignment checks: the comparative year-to-date starts
where FY(Y-1) starts, ends a fiscal year before T and runs as long as the current one, within a week. A basis
check: the comparative column equals the prior-year 10-Q's own year-to-date where that filing is eligible, since
a restated comparative would mix accounting bases (it is "unchecked" where no such filing is eligible). At a
fiscal year end the four quarters are the 10-K's fiscal year. Filing tie-outs run on every column used: income
before taxes less tax (and any noncontrolling interest) equals net income, and gross interest less capitalized
interest and interest income equals interest expense, net, each within display rounding (M1's rule). The
four-quarter sums themselves add up by construction, so they are not counted as evidence.

Quarters after the approved annual window need their own approval (DD5): `data/curated/quarterly_windows.csv`
lists each approved period end with its QA evidence, and `require_approved` refuses any period end used that is
neither listed there nor a fiscal-year end inside the annual window.
"""

from __future__ import annotations

import csv
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import duckdb

from aegis import market_calendar
from aegis.model import history as hist
from aegis.qa.checks import display_unit
from aegis.standardize.statements import fiscal_year_label

INPUTS = Path("data/curated/covenant_inputs.csv")
QUARTER_WINDOWS = Path("data/curated/quarterly_windows.csv")
MILLION = Decimal(1_000_000)
ANNUAL_DAYS = (350, 380)  # 52/53-week fiscal years
YTD_DAYS = (80, 290)  # a 10-Q's year-to-date column: one to three quarters
COMPARATIVE_LAG = (357, 371)  # a fiscal year back, 52 or 53 weeks
SAME_LENGTH = 7  # days a comparative year-to-date may differ in length from the current one
ANCHOR = "pretax_income"  # the input that locates a filing's columns
FORMS = ("10-K", "10-K/A", "10-Q", "10-Q/A")


@dataclass(frozen=True)
class InputDef:
    name: str
    priority: int
    concept: str
    sign: int
    required: bool
    caption: str
    source: str


def load_inputs(path: str | Path = INPUTS) -> dict[str, list[InputDef]]:
    """Input name -> its candidate concepts, by priority, from the cited map."""
    out: dict[str, list[InputDef]] = {}
    with open(path, newline="") as fh:
        for r in csv.DictReader(fh):
            d = InputDef(r["input"], int(r["priority"]), r["concept"], int(r["sign"]), r["required"] == "1",
                         r["caption"], r["source"])  # fmt: skip
            if d.sign not in (1, -1) or not d.caption or not d.source:
                raise ValueError(f"{path}: input {d.name} needs a sign of 1 or -1, a caption and a source")
            out.setdefault(d.name, []).append(d)
    for name, defs in out.items():
        defs.sort(key=lambda d: d.priority)
        if len({d.required for d in defs}) != 1:
            raise ValueError(f"{path}: input {name} is required in some rows and optional in others")
    if ANCHOR not in out:
        raise ValueError(f"{path}: the anchor input {ANCHOR} is missing")
    return out


@dataclass(frozen=True)
class Filing:
    accession: str
    form: str
    filed: date
    available_at: datetime


def eligible_filings(con: duckdb.DuckDBPyConnection, cik: int, cutoff: date | None) -> dict[str, Filing]:
    """10-K and 10-Q filings (and amendments) available at the NYSE close of `cutoff` (no cutoff: all)."""
    rows = con.execute(
        f"""SELECT g.accession, g.form, g.filed_date, a.accepted_at FROM filing g
            LEFT JOIN filing_acceptance a ON a.accession = g.accession
            WHERE g.cik = ? AND g.form IN ({", ".join("?" * len(FORMS))})""",
        [cik, *FORMS],
    ).fetchall()
    limit = None if cutoff is None else market_calendar.cutoff_at(cutoff)
    out = {}
    for accession, form, filed, accepted in rows:
        available = market_calendar.available_at(accepted, filed)[0]
        if limit is None or available <= limit:
            out[accession] = Filing(accession, form, filed, available)
    return out


def _facts(con: duckdb.DuckDBPyConnection, cik: int, concepts: set[str], accessions: Iterable[str]) -> dict:
    keep = set(accessions)
    rows = con.execute(
        """SELECT accession, concept, period_start, period_end, value FROM fact
           WHERE cik = ? AND taxonomy = 'us-gaap' AND unit = 'USD' AND period_start IS NOT NULL""",
        [cik],
    ).fetchall()
    return {(a, c, s, e): v for a, c, s, e, v in rows if a in keep and c in concepts}


@dataclass(frozen=True)
class Column:
    """One filing's duration column: which filing, which period, and each input's signed value in USD."""

    label: str  # "fy" | "ytd" | "ytd_comparative"
    accession: str
    start: date
    end: date
    values: dict[str, Decimal]
    concepts: dict[str, str]


def _column(label: str, accession: str, start: date, end: date, inputs: dict, facts: dict) -> Column:
    values, concepts = {}, {}
    for name, defs in inputs.items():
        for d in defs:
            v = facts.get((accession, d.concept, start, end))
            if v is not None:
                values[name], concepts[name] = v * d.sign, d.concept
                break
        else:
            if defs[0].required:
                raise ValueError(f"{name} is not reported in {accession} for {start} to {end}")
    return Column(label, accession, start, end, values, concepts)


@dataclass(frozen=True)
class Check:
    name: str
    kind: str  # "filing_tie_out" | "alignment" | "basis"
    column: str
    status: str  # "pass" | "fail" | "unchecked"
    residual: float | None  # $ millions
    tolerance: float | None  # $ millions
    detail: str = ""


def _tie_outs(col: Column) -> list[Check]:
    unit = display_unit([abs(v) for v in col.values.values()])
    out = []
    for name, terms, total in (
        ("net_income_identity", ((1, "pretax_income"), (-1, "income_tax"), (-1, "nci_income")), "net_income"),
        ("interest_tie_out", ((1, "gross_interest_expense"), (-1, "capitalized_interest"), (-1, "interest_income")),
         "net_interest_expense"),
    ):  # fmt: skip
        used = [(s, n) for s, n in terms if n in col.values]
        computed = sum((s * col.values[n] for s, n in used), Decimal(0))
        residual = computed - col.values[total]
        tolerance = Decimal("0.5") * unit * (len(used) + 1)
        absent = [n for _, n in terms if n not in col.values]
        out.append(Check(name, "filing_tie_out", col.label, "pass" if abs(residual) <= tolerance else "fail",
                         float(residual / MILLION), float(tolerance / MILLION),
                         "not reported, counted as 0: " + ", ".join(absent) if absent else ""))  # fmt: skip
    return out


@dataclass(frozen=True)
class FourQuarters:
    cik: int
    test_date: date
    cutoff: date | None
    columns: tuple[Column, ...]
    values: dict[str, float]  # input -> four-quarter amount, $ millions
    checks: tuple[Check, ...]

    @property
    def period_ends(self) -> tuple[date, ...]:
        """Every period end the figure reads, for the approval check (DD5)."""
        return tuple(sorted({c.end for c in self.columns}))

    @property
    def fiscal_year_ends(self) -> tuple[date, ...]:
        return tuple(sorted({c.end for c in self.columns if c.label == "fy"}))

    @property
    def failed(self) -> tuple[Check, ...]:
        return tuple(c for c in self.checks if c.status == "fail")

    def require_clean(self) -> FourQuarters:
        if self.failed:
            detail = "; ".join(f"{c.name} ({c.column}) {c.detail}".strip() for c in self.failed)
            raise ValueError(f"four quarters to {self.test_date} fail their checks: {detail}")
        return self


def _latest(filings: dict[str, Filing], accessions: Iterable[str]) -> str | None:
    found = [filings[a] for a in accessions]
    return max(found, key=lambda f: (f.available_at, f.accession)).accession if found else None


def _anchor_periods(facts: dict, concepts: set[str], accession: str) -> list[tuple[date, date]]:
    return sorted({(s, e) for (a, c, s, e) in facts if a == accession and c in concepts})


def four_quarters(
    con: duckdb.DuckDBPyConnection, cik: int, test_date: date, cutoff: date | None, inputs_path: str | Path = INPUTS
) -> FourQuarters:
    """The four-quarter amount of each covenant input to `test_date`, from filings available at `cutoff`."""
    inputs = load_inputs(inputs_path)
    filings = eligible_filings(con, cik, cutoff)
    concepts = {d.concept for defs in inputs.values() for d in defs}
    facts = _facts(con, cik, concepts, filings)
    anchor = {d.concept for d in inputs[ANCHOR]}

    def days(s: date, e: date) -> int:
        return (e - s).days

    def reports(accession: str, ok) -> list[tuple[date, date]]:
        return [(s, e) for s, e in _anchor_periods(facts, anchor, accession) if ok(s, e)]

    annual = [a for a, f in filings.items() if f.form.startswith("10-K")]
    quarterly = [a for a, f in filings.items() if f.form.startswith("10-Q")]

    def fiscal_year_column(end: date, label: str) -> Column | None:
        hits = [
            a for a in annual if reports(a, lambda s, e: e == end and ANNUAL_DAYS[0] <= days(s, e) <= ANNUAL_DAYS[1])
        ]
        accession = _latest(filings, hits)
        if accession is None:
            return None
        ((start, _),) = reports(accession, lambda s, e: e == end and ANNUAL_DAYS[0] <= days(s, e) <= ANNUAL_DAYS[1])
        return _column(label, accession, start, end, inputs, facts)

    fy = fiscal_year_column(test_date, "fy")
    if fy is not None:  # a fiscal-year end: the 10-K's year is the four quarters
        values = {n: float(v / MILLION) for n, v in fy.values.items()}
        return FourQuarters(cik, test_date, cutoff, (fy,), values, tuple(_tie_outs(fy)))

    def is_ytd(s: date, e: date) -> bool:
        return e == test_date and YTD_DAYS[0] <= days(s, e) <= YTD_DAYS[1]

    accession = _latest(filings, [a for a in quarterly if reports(a, is_ytd)])
    if accession is None:
        raise ValueError(f"no 10-Q available at {cutoff} reports a year-to-date column ending {test_date}")
    ytd_start, _ = min(reports(accession, is_ytd))  # the longest year-to-date column ending at the test date
    length = days(ytd_start, test_date)
    comparatives = reports(accession, lambda s, e: COMPARATIVE_LAG[0] <= days(e, test_date) <= COMPARATIVE_LAG[1]
                           and abs(days(s, e) - length) <= SAME_LENGTH)  # fmt: skip
    if len(comparatives) != 1:
        raise ValueError(f"{accession} has {len(comparatives)} comparative year-to-date columns for {test_date}")
    ((cmp_start, cmp_end),) = comparatives
    prior = fiscal_year_column(ytd_start - timedelta(days=1), "fy")
    if prior is None:
        raise ValueError(
            f"no 10-K available at {cutoff} reports the fiscal year ending {ytd_start - timedelta(days=1)}"
        )
    ytd = _column("ytd", accession, ytd_start, test_date, inputs, facts)
    comparative = _column("ytd_comparative", accession, cmp_start, cmp_end, inputs, facts)
    checks = [
        Check("comparative_starts_with_prior_year", "alignment", "ytd_comparative",
              "pass" if cmp_start == prior.start else "fail", None, None,
              f"comparative starts {cmp_start}, FY starts {prior.start}"),
        Check("same_length_a_year_apart", "alignment", "ytd_comparative", "pass", None, None,
              f"{length} and {days(cmp_start, cmp_end)} days; ends {days(cmp_end, test_date)} days apart"),
    ]  # fmt: skip
    own = [a for a in quarterly if a != accession and (cmp_start, cmp_end) in reports(a, lambda s, e: True)
           and filings[a].available_at < filings[accession].available_at]  # fmt: skip
    if own:
        first = min(own, key=lambda a: (filings[a].available_at, a))
        earlier = _column("ytd_comparative", first, cmp_start, cmp_end, inputs, facts)
        unit = display_unit([abs(v) for v in (*earlier.values.values(), *comparative.values.values())])
        moved = {n: v - earlier.values[n] for n, v in comparative.values.items() if n in earlier.values
                 and abs(v - earlier.values[n]) > unit / 2}  # fmt: skip
        detail = f"against {first}" + (f"; restated: {sorted(moved)}" if moved else "")
        checks.append(Check("comparative_as_first_reported", "basis", "ytd_comparative",
                            "fail" if moved else "pass", None, None, detail))  # fmt: skip
    else:
        checks.append(Check("comparative_as_first_reported", "basis", "ytd_comparative", "unchecked", None, None,
                            "no earlier 10-Q reporting the comparative period is available"))  # fmt: skip
    for col in (prior, ytd, comparative):
        checks.extend(_tie_outs(col))
    values = {}
    for name in inputs:
        parts = [col.values.get(name) for col in (prior, ytd, comparative)]
        if all(p is None for p in parts):
            continue
        if any(p is None for p in parts):
            raise ValueError(f"{name} is reported in some but not all of the three columns for {test_date}")
        values[name] = float((parts[0] + parts[1] - parts[2]) / MILLION)
    return FourQuarters(cik, test_date, cutoff, (prior, ytd, comparative), values, tuple(checks))


@dataclass(frozen=True)
class QuarterWindow:
    cik: int
    period_ends: frozenset[date]
    approvals: dict[date, tuple[str, str]]  # period end -> (approved in, QA evidence)


def read_quarter_windows(path: str | Path = QUARTER_WINDOWS) -> dict[int, QuarterWindow]:
    rows: dict[int, dict[date, tuple[str, str]]] = {}
    with open(path, newline="") as fh:
        for r in csv.DictReader(fh):
            cik, end = int(r["cik"]), date.fromisoformat(r["period_end"])
            if not r["approved_in"] or not r["qa_evidence"] or not r["source_ref"]:
                raise ValueError(f"{path}: period end {end} for CIK {cik} needs an approval, QA evidence and a source")
            if end in rows.setdefault(cik, {}):
                raise ValueError(f"{path}: period end {end} for CIK {cik} is listed twice")
            rows[cik][end] = (r["approved_in"], r["qa_evidence"])
    return {cik: QuarterWindow(cik, frozenset(ends), ends) for cik, ends in rows.items()}


def require_approved(
    cik: int,
    period_ends: Iterable[date],
    fiscal_year_ends: Iterable[date] = (),
    path: str | Path = QUARTER_WINDOWS,
    windows: str | Path = hist.WINDOWS,
) -> None:
    """Refuse any period end that is neither an approved quarter (DD5) nor a fiscal-year end inside the approved
    annual window (J14, K3). `fiscal_year_ends` names which of the period ends are fiscal-year ends."""
    approved = read_quarter_windows(path).get(cik)
    annual = hist.read_windows(windows).get(cik)
    year_ends = set(fiscal_year_ends)
    missing = []
    for end in sorted(set(period_ends)):
        if approved is not None and end in approved.period_ends:
            continue
        if end in year_ends and annual is not None and annual.first_year <= fiscal_year_label(end) <= annual.last_year:
            continue
        missing.append(end)
    if missing:
        listed = ", ".join(map(str, missing))
        raise ValueError(f"period ends not approved for CIK {cik}: {listed}; a quarter needs its own approval "
                         f"with QA evidence in {path} before a credit output reads it (DD5)")  # fmt: skip
