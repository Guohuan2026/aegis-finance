"""Hershey's maintenance covenant, Section 5.03, reconstructed from the filings (M3 increment 1, slice 1b-i;
Codex EE, D-065).

The contract is the Five Year Credit Agreement of 2025-10-21 (8-K 0001628280-25-045714, exhibit 10.1). At each
fiscal quarter end, Pre-Tax Income from Continuing Operations (PTI) for the four quarters then ended must be at
least 2.0 times Consolidated Interest Expense (CIE) for those quarters. `DEFINITION` holds the defined terms as
the contract states them and the formula each becomes here.

Arithmetic is exact (EE5): the inputs are the filings' own amounts in USD (`Decimal`), and the test compares
PTI >= 2 x CIE, so a ratio of exactly 2.0 passes and a dollar less fails. CIE of zero or less makes the ratio
indeterminate, neither pass nor fail. Headroom is PTI - 2 x CIE; the fall in PTI that would breach is shown only
when PTI is positive and the test passes.

Adjustments (the non-recurring items the PTI definition removes or adds back) come only from the cited table
`data/curated/covenant_adjustments.csv`, one row per item and quarter. Only rows Guohuan approved are counted;
pending rows are listed with their signed effect and never counted (EE2). A row counts only if its filing is
available at the cutoff and its period lies inside the four quarters (EE7). Clause (c) covers non-cash charges, so
a cash amount needs a contractual basis of its own (EE4). Until the adjustments for a test date are researched and
reviewed, a result is an "unadjusted reconstruction — adjustments pending" and carries no compliance conclusion
(EE3): removing a non-recurring gain can lower PTI, so the unadjusted ratio is not a bound. A row whose period
overlaps the four quarters without lying inside them (its quarter is not stated) is unresolved there and not counted
(Codex FF1).

A compliance conclusion needs Guohuan's review (slice 1b-ii; Codex FF5): a row of
`data/curated/covenant_reviews.csv` for the test date and cutoff that carries the bridge's hash (its filing columns,
lines and every adjustment's disposition). `covenant_test` gives the conclusion only when that hash matches, no
pending or unresolved row remains and the ratio is determinate; any later change to the bridge leaves the review
stale and the conclusion withheld.

`covenant_test` refuses any quarter that is not approved (DD5, EE6). `analysis` runs the same calculator without
that check, labelled analysis only, for Guohuan's hand check before the quarters are approved.
"""

from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import duckdb

from aegis.credit import quarterly

ADJUSTMENTS = Path("data/curated/covenant_adjustments.csv")
REVIEWS = Path("data/curated/covenant_reviews.csv")
THRESHOLD = Decimal("2.0")
UNADJUSTED = "unadjusted reconstruction — adjustments pending"
ANALYSIS_ONLY = "unapproved quarters, analysis only"
ADJUSTED = "reconstruction with approved adjustments — review pending"
REVIEWED = "covenant measure, reviewed"
SOURCE = "Five Year Credit Agreement dated 2025-10-21, 8-K 0001628280-25-045714, exhibit 10.1"


@dataclass(frozen=True)
class Term:
    term: str
    clause: str
    contract: str  # the contract's words, abridged only where marked
    formula: str  # as computed here, from the covenant input map


DEFINITION = (
    Term("Financial covenant", "Section 5.03",
         "a ratio of (a) Pre-Tax Income from Continuing Operations for the four fiscal quarters then ended to (b) "
         "Consolidated Interest Expense for such four fiscal quarters of not less than 2.0 to 1.0",
         "PTI >= 2.0 x CIE at each fiscal quarter end, four quarters"),
    Term("Consolidated Net Interest Expense", "Section 1.01",
         "interest expense minus capitalized interest and interest income",
         "gross_interest_expense - capitalized_interest - interest_income"),
    Term("Consolidated Interest Expense", "Section 1.01",
         "net interest expense plus capitalized interest",
         "Consolidated Net Interest Expense + capitalized_interest"),
    Term("Pre-Tax Income from Continuing Operations", "Section 1.01",
         "net income (or net loss) from operations (determined without giving effect to extraordinary or "
         "non-recurring gains or losses) plus the sum of (a) Consolidated Net Interest Expense, (b) income tax "
         "expense and (c) non-recurring non-cash charges (including the cumulative effect of accounting changes, "
         "restructuring charges and gains or losses from the sale of businesses) [...]; the LIFO adjustment for "
         "quarterly statements and the compliance certificate is made at the Company's best estimation",
         "net_income + nci_income + Consolidated Net Interest Expense + income_tax + approved adjustments"),
)  # fmt: skip

DIRECTIONS = {"add": 1, "remove": -1}  # add back a charge or loss; remove a gain
CLAUSES = ("non-recurring gains or losses", "(c) non-recurring non-cash charges")
NATURES = ("non-cash", "cash")
FIELDS = ("adjustment_id", "cik", "period_start", "period_end", "accession", "locator", "caption", "amount_usd",
          "direction", "clause", "nature", "contract_basis", "reason", "approved_by", "approved_in")  # fmt: skip


@dataclass(frozen=True)
class Adjustment:
    adjustment_id: str
    cik: int
    period_start: date
    period_end: date
    accession: str
    locator: str  # where in the filing: statement or note and line
    caption: str
    amount_usd: Decimal  # positive, as disclosed
    direction: str
    clause: str
    nature: str
    contract_basis: str
    reason: str
    approved_by: str
    approved_in: str

    @property
    def approved(self) -> bool:
        return bool(self.approved_by)

    @property
    def effect_usd(self) -> Decimal:
        """The signed change to PTI."""
        return self.amount_usd * DIRECTIONS[self.direction]


def read_adjustments(path: str | Path = ADJUSTMENTS) -> tuple[Adjustment, ...]:
    rows, ids, items = [], set(), set()
    with open(path, newline="") as fh:
        reader = csv.DictReader(fh)
        if tuple(reader.fieldnames or ()) != FIELDS:
            raise ValueError(f"{path}: columns must be {', '.join(FIELDS)}")
        for r in reader:
            a = Adjustment(r["adjustment_id"], int(r["cik"]), date.fromisoformat(r["period_start"]),
                           date.fromisoformat(r["period_end"]), r["accession"], r["locator"], r["caption"],
                           Decimal(r["amount_usd"]), r["direction"], r["clause"], r["nature"], r["contract_basis"],
                           r["reason"], r["approved_by"], r["approved_in"])  # fmt: skip
            where = f"{path}: adjustment {a.adjustment_id or '(no id)'}"
            if not all((a.adjustment_id, a.accession, a.locator, a.caption, a.contract_basis, a.reason)):
                raise ValueError(f"{where} needs an id, filing, locator, caption, contractual basis and reason")
            if a.adjustment_id in ids:
                raise ValueError(f"{where} is listed twice")
            item = (a.cik, a.accession, a.locator, a.period_start, a.period_end)
            if item in items:
                raise ValueError(f"{where} repeats an item already listed (would be counted twice)")
            if a.amount_usd <= 0 or a.direction not in DIRECTIONS or a.clause not in CLAUSES or a.nature not in NATURES:
                raise ValueError(f"{where}: amount must be positive, direction add or remove, clause one of "
                                 f"{CLAUSES}, nature one of {NATURES}")  # fmt: skip
            if a.clause == CLAUSES[1] and (a.nature != "non-cash" or a.direction != "add"):
                raise ValueError(f"{where}: clause (c) adds back non-cash charges only (EE4)")
            if a.period_end < a.period_start:
                raise ValueError(f"{where}: period ends before it starts")
            if bool(a.approved_by) != bool(a.approved_in):
                raise ValueError(f"{where}: an approval needs both who approved it and where")
            ids.add(a.adjustment_id)
            items.add(item)
            rows.append(a)
    return tuple(rows)


@dataclass(frozen=True)
class CovenantResult:
    cik: int
    test_date: date
    cutoff: date | None
    label: str  # UNADJUSTED, and ANALYSIS_ONLY where the quarters are not approved
    lines: dict[str, Decimal]  # each bridge line, USD
    pti_usd: Decimal
    cie_usd: Decimal
    ratio: Decimal | None  # None when indeterminate
    outcome: str  # arithmetic only: "pass" | "fail" | "indeterminate"
    headroom_usd: Decimal | None  # PTI - 2.0 x CIE
    decline_to_threshold: Decimal | None  # share of PTI that could fall before a breach, when PTI > 0 and passing
    counted: tuple[Adjustment, ...]
    pending: tuple[Adjustment, ...]
    unresolved: tuple[Adjustment, ...]  # overlap the four quarters without lying inside them: timing not stated
    compliance: str | None  # withheld (None) unless a matching review exists (FF5)
    bridge_sha256: str
    four_quarters: quarterly.FourQuarters

    @property
    def pending_effect_usd(self) -> Decimal:
        return sum((a.effect_usd for a in self.pending), Decimal(0))


def four_quarter_amounts(fq: quarterly.FourQuarters) -> dict[str, Decimal]:
    """Exact four-quarter sums in USD from the filing columns (the float values are for display)."""
    cols = {c.label: c for c in fq.columns}
    names = {n for c in fq.columns for n in c.values}
    if set(cols) == {"fy"}:
        return {n: cols["fy"].values.get(n, Decimal(0)) for n in names}
    fy, ytd, cmp_ = cols["fy"], cols["ytd"], cols["ytd_comparative"]
    return {n: fy.values.get(n, Decimal(0)) + ytd.values.get(n, Decimal(0)) - cmp_.values.get(n, Decimal(0))
            for n in names}  # fmt: skip


def quarters_span(fq: quarterly.FourQuarters) -> tuple[date, date]:
    """First and last day of the four quarters."""
    cols = {c.label: c for c in fq.columns}
    if set(cols) == {"fy"}:
        return cols["fy"].start, cols["fy"].end
    return cols["ytd_comparative"].end + timedelta(days=1), fq.test_date


REVIEW_FIELDS = ("cik", "test_date", "cutoff", "bridge_sha256", "reviewed_by", "reviewed_in", "evidence")


@dataclass(frozen=True)
class Review:
    cik: int
    test_date: date
    cutoff: date
    bridge_sha256: str
    reviewed_by: str
    reviewed_in: str
    evidence: str


def read_reviews(path: str | Path = REVIEWS) -> tuple[Review, ...]:
    rows, keys = [], set()
    with open(path, newline="") as fh:
        reader = csv.DictReader(fh)
        if tuple(reader.fieldnames or ()) != REVIEW_FIELDS:
            raise ValueError(f"{path}: columns must be {', '.join(REVIEW_FIELDS)}")
        for r in reader:
            v = Review(int(r["cik"]), date.fromisoformat(r["test_date"]), date.fromisoformat(r["cutoff"]),
                       r["bridge_sha256"], r["reviewed_by"], r["reviewed_in"], r["evidence"])  # fmt: skip
            if not all((v.bridge_sha256, v.reviewed_by, v.reviewed_in, v.evidence)):
                raise ValueError(
                    f"{path}: the review of {v.test_date} needs the bridge hash, reviewer, record and evidence"
                )
            if (v.cik, v.test_date, v.cutoff) in keys:
                raise ValueError(f"{path}: the review of {v.test_date} at cutoff {v.cutoff} is listed twice")
            keys.add((v.cik, v.test_date, v.cutoff))
            rows.append(v)
    return tuple(rows)


def bridge_hash(fq: quarterly.FourQuarters, lines: dict, pti: Decimal, cie: Decimal, dispositions: list) -> str:
    """SHA-256 of what a review signs: the filing columns, the bridge and each adjustment's disposition."""
    data = {"cik": fq.cik, "test_date": str(fq.test_date), "cutoff": str(fq.cutoff),
            "columns": [[c.label, c.accession, str(c.start), str(c.end)] for c in fq.columns],
            "lines": {k: str(v) for k, v in sorted(lines.items())}, "pti": str(pti), "cie": str(cie),
            "adjustments": sorted(dispositions)}  # fmt: skip
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def calculate(
    fq: quarterly.FourQuarters,
    adjustments: tuple[Adjustment, ...],
    eligible: set[str],
    label: str = UNADJUSTED,
    reviews: tuple[Review, ...] = (),
) -> CovenantResult:
    """The covenant bridge for checked four quarters. `eligible`: accessions available at the cutoff. `reviews`
    are consulted only by `covenant_test` (approved quarters); a matching one allows the compliance conclusion."""
    v = four_quarter_amounts(fq)
    first, last = quarters_span(fq)
    mine = [a for a in adjustments if a.cik == fq.cik and a.accession in eligible]
    inside = [a for a in mine if first <= a.period_start and a.period_end <= last]
    unresolved = tuple(a for a in mine if a not in inside and a.period_start <= last and a.period_end >= first)
    counted = tuple(a for a in inside if a.approved)
    pending = tuple(a for a in inside if not a.approved)
    cnie = v["gross_interest_expense"] - v["capitalized_interest"] - v["interest_income"]
    lines = {
        "net_income": v["net_income"],
        "nci_income": v.get("nci_income", Decimal(0)),
        "consolidated_net_interest_expense": cnie,
        "income_tax": v["income_tax"],
        "approved_adjustments": sum((a.effect_usd for a in counted), Decimal(0)),
        "capitalized_interest": v["capitalized_interest"],
    }
    pti = lines["net_income"] + lines["nci_income"] + cnie + lines["income_tax"] + lines["approved_adjustments"]
    cie = cnie + v["capitalized_interest"]
    if cie <= 0:
        ratio, outcome, headroom, decline = None, "indeterminate", None, None
    else:
        ratio = pti / cie
        outcome = "pass" if pti >= THRESHOLD * cie else "fail"
        headroom = pti - THRESHOLD * cie
        decline = headroom / pti if pti > 0 and outcome == "pass" else None
    dispositions = [[a.adjustment_id, kind, str(a.effect_usd), a.approved_by]
                    for kind, rows in (("counted", counted), ("pending", pending), ("unresolved", unresolved))
                    for a in rows]  # fmt: skip
    digest = bridge_hash(fq, lines, pti, cie, dispositions)
    if counted and label.startswith(UNADJUSTED):
        label = ADJUSTED + label[len(UNADJUSTED) :]
    compliance = None
    match = [r for r in reviews if (r.cik, r.test_date, r.cutoff) == (fq.cik, fq.test_date, fq.cutoff)]
    if match and match[0].bridge_sha256 == digest and not pending and not unresolved and outcome != "indeterminate":
        compliance, label = outcome, REVIEWED
    return CovenantResult(fq.cik, fq.test_date, fq.cutoff, label, lines, pti, cie, ratio, outcome, headroom, decline,
                          counted, pending, unresolved, compliance, digest, fq)  # fmt: skip


def _run(con, cik, test_date, cutoff, inputs_path, adjustments_path, approve, windows_path, annual_path, label,
         reviews_path=None):  # fmt: skip
    fq = quarterly.four_quarters(con, cik, test_date, cutoff, inputs_path).require_clean()
    if approve:
        quarterly.require_approved(cik, fq.period_ends, fq.fiscal_year_ends, windows_path, annual_path)
    eligible = set(quarterly.eligible_filings(con, cik, cutoff))
    reviews = read_reviews(reviews_path) if approve and reviews_path is not None else ()
    return calculate(fq, read_adjustments(adjustments_path), eligible, label, reviews)


def covenant_test(
    con: duckdb.DuckDBPyConnection,
    cik: int,
    test_date: date,
    cutoff: date | None,
    inputs_path: str | Path = quarterly.INPUTS,
    adjustments_path: str | Path = ADJUSTMENTS,
    windows_path: str | Path = quarterly.QUARTER_WINDOWS,
    annual_path: str | Path = quarterly.hist.WINDOWS,
    reviews_path: str | Path = REVIEWS,
) -> CovenantResult:
    """Section 5.03 at a fiscal quarter end. Refuses unapproved quarters (DD5) and failed checks; gives a compliance
    conclusion only with a matching review (FF5)."""
    return _run(con, cik, test_date, cutoff, inputs_path, adjustments_path, True, windows_path, annual_path,
                UNADJUSTED, reviews_path)  # fmt: skip


def analysis(
    con: duckdb.DuckDBPyConnection,
    cik: int,
    test_date: date,
    cutoff: date | None,
    inputs_path: str | Path = quarterly.INPUTS,
    adjustments_path: str | Path = ADJUSTMENTS,
) -> CovenantResult:
    """The same calculator without the quarter approval, for review only (EE6); never a published output."""
    return _run(con, cik, test_date, cutoff, inputs_path, adjustments_path, False, None, None,
                f"{UNADJUSTED}; {ANALYSIS_ONLY}")  # fmt: skip
