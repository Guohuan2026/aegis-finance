"""Aegis-adjusted operating EBITDA, based on Hershey's segment reconciliation, and the bridges to it and to the
Section 5.03 numerator (M3 increment 2, slice 2c; Codex II, D-070).

Hershey's 10-Ks hold no adjusted EBITDA (its adjusted measures are in earnings releases, not in the snapshot), but
every audited segment note reconciles total segment income, a non-GAAP measure management uses, to operating profit.
The lines between them other than unallocated corporate expense are this measure's candidate adjustments (II2):

- `mtm_commodity_derivatives`: unallocated mark-to-market losses (gains) on commodity derivatives, signed;
- `asset_impairment`: long-lived and intangible asset impairment charges (a line only through FY2020);
- `business_realignment`: costs associated with business realignment activities (no accelerated depreciation in
  FY2019-FY2025, so nothing overlaps D&A).

Unallocated corporate expense stays in (real costs, stock-based compensation included); FY2025's goodwill impairment
sits inside it and so appears only in the covenant bridge. The result is labelled `LABEL`: the model's adjustment
policy applied to Hershey's reconciliation, not a measure Hershey publishes (II1).

Data: `data/curated/segment_reconciliation.csv` stores every line of each year's audited reconciliation once, in
$ thousands as printed (a positive item reduces operating profit), with its 10-K and page. A year counts only from
the filing the history's income statement uses at the cutoff (II5), and only when the note ties: segment income less
corporate expense less the items equals the note's operating profit, which equals the standardized operating income,
within the filing tie-outs' rounding tolerance. `data/curated/ebitda_adjustment_approvals.csv` holds Guohuan's
decision on each item (add back or exclude), bound to the SHA-256 of the exact rows reviewed (II3): a changed or added
row makes the decision stale. While any item lacks a current decision, or the year's tie fails, the year's adjusted
EBITDA is not available, with the reason (II4); an excluded item is shown as an explicit exclusion.
"""

from __future__ import annotations

import csv
import hashlib
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

import duckdb

from aegis.credit import covenants
from aegis.model import history as hist
from aegis.qa.checks import display_unit

RECONCILIATION = Path("data/curated/segment_reconciliation.csv")
APPROVALS = Path("data/curated/ebitda_adjustment_approvals.csv")
LABEL = "Aegis-adjusted operating EBITDA, based on Hershey's segment reconciliation"
REC_FIELDS = ("cik", "fiscal_year", "line", "amount_thousands", "accession", "page", "caption")
REQUIRED = ("total_segment_income", "unallocated_corporate_expense", "operating_profit")
ITEMS = ("mtm_commodity_derivatives", "asset_impairment", "business_realignment")
LINES = (*REQUIRED, *ITEMS)
APPROVAL_FIELDS = ("cik", "item", "decision", "rows_sha256", "rows", "evidence", "approved_by", "approved_in")
DECISIONS = ("add_back", "exclude")
AGREEMENT_DATE = date(2025, 10, 21)  # covenants.SOURCE: the Five Year Credit Agreement's date
THOUSAND = Decimal(1000)
MILLION = Decimal(1_000_000)


@dataclass(frozen=True)
class RecRow:
    cik: int
    fiscal_year: int
    line: str
    amount_thousands: int  # as printed; a positive item reduces operating profit
    accession: str
    page: int
    caption: str


def read_reconciliation(path: str | Path = RECONCILIATION) -> tuple[RecRow, ...]:
    rows, keys = [], set()
    with open(path, newline="") as fh:
        reader = csv.DictReader(fh)
        if tuple(reader.fieldnames or ()) != REC_FIELDS:
            raise ValueError(f"{path}: columns must be {', '.join(REC_FIELDS)}")
        for r in reader:
            row = RecRow(int(r["cik"]), int(r["fiscal_year"]), r["line"], int(r["amount_thousands"]), r["accession"],
                         int(r["page"]), r["caption"])  # fmt: skip
            if row.line not in LINES:
                raise ValueError(f"{path}: unknown line {row.line}; known: {', '.join(LINES)}")
            key = (row.cik, row.fiscal_year, row.accession, row.line)
            if key in keys:
                raise ValueError(f"{path}: {row.line} for FY{row.fiscal_year} from {row.accession} is listed twice")
            if not (row.accession and row.caption):
                raise ValueError(f"{path}: {row.line} for FY{row.fiscal_year} needs an accession and a caption")
            keys.add(key)
            rows.append(row)
    return tuple(rows)


def rows_hash(rows: tuple[RecRow, ...], cik: int, item: str) -> tuple[str, int]:
    """The SHA-256 of an item's rows for one company (year, filing, amount, page), and how many there are."""
    mine = sorted((r.fiscal_year, r.accession, r.amount_thousands, r.page) for r in rows
                  if r.cik == cik and r.line == item)  # fmt: skip
    text = "\n".join("|".join(map(str, m)) for m in mine)
    return hashlib.sha256(f"{cik}|{item}\n{text}".encode()).hexdigest(), len(mine)


@dataclass(frozen=True)
class Approval:
    cik: int
    item: str
    decision: str
    rows_sha256: str
    rows: int
    evidence: str
    approved_by: str
    approved_in: str


def read_approvals(path: str | Path = APPROVALS) -> tuple[Approval, ...]:
    out, keys = [], set()
    with open(path, newline="") as fh:
        reader = csv.DictReader(fh)
        if tuple(reader.fieldnames or ()) != APPROVAL_FIELDS:
            raise ValueError(f"{path}: columns must be {', '.join(APPROVAL_FIELDS)}")
        for r in reader:
            a = Approval(int(r["cik"]), r["item"], r["decision"], r["rows_sha256"], int(r["rows"]), r["evidence"],
                         r["approved_by"], r["approved_in"])  # fmt: skip
            if a.item not in ITEMS or a.decision not in DECISIONS:
                raise ValueError(f"{path}: {a.item} {a.decision}: items are {ITEMS}, decisions {DECISIONS}")
            if not (a.approved_by and a.approved_in and a.evidence and len(a.rows_sha256) == 64):
                raise ValueError(f"{path}: {a.item} needs a row hash, evidence, approved_by and approved_in")
            if (a.cik, a.item) in keys:
                raise ValueError(f"{path}: {a.item} has two decisions")
            keys.add((a.cik, a.item))
            out.append(a)
    return tuple(out)


@dataclass(frozen=True)
class Tie:
    name: str
    status: str  # "pass" | "fail" | "not available"
    detail: str


@dataclass(frozen=True)
class Item:
    item: str
    caption: str
    amount: float  # $ millions, the add-back (positive adds to EBITDA)
    decision: str  # "add_back" | "exclude" | "pending" | "stale"
    page: int | None


@dataclass(frozen=True)
class AdjustedYear:
    fiscal_year: int
    accession: str  # the income statement's filing at the cutoff
    gaap_ebitda: float  # $ millions: operating income + D&A
    items: tuple[Item, ...]
    adj_ebitda: float | None
    ties: tuple[Tie, ...]
    reasons: tuple[str, ...]  # why adj_ebitda is not available


def _tie(name: str, parts: list[tuple[int, Decimal]], total: Decimal, what: str) -> Tie:
    residual = sum((s * v for s, v in parts), Decimal(0)) - total
    tolerance = Decimal("0.5") * display_unit([abs(v) for _, v in parts] + [abs(total)]) * (len(parts) + 1)
    return Tie(name, "pass" if abs(residual) <= tolerance else "fail",
               f"{what}: residual {residual / MILLION:.3f} $m (tolerance {tolerance / MILLION:.3f})")  # fmt: skip


def decisions(rows: tuple[RecRow, ...], approvals: tuple[Approval, ...], cik: int) -> dict[str, tuple[str, str]]:
    """Each item's current decision for a company ("add_back", "exclude", "pending" or "stale") and its reason."""
    out = {}
    for item in ITEMS:
        sha, n = rows_hash(rows, cik, item)
        (a,) = [x for x in approvals if x.cik == cik and x.item == item] or [None]
        if a is None:
            out[item] = ("pending", f"{item}: pending Guohuan's decision")
        elif a.rows_sha256 != sha:
            out[item] = ("stale", f"{item}: its {n} rows changed since {a.approved_by} decided on {a.rows} rows")
        else:
            out[item] = (a.decision, "")
    return out


def adjusted_years(h: hist.History, reconciliation: str | Path = RECONCILIATION,
                   approvals: str | Path = APPROVALS) -> tuple[AdjustedYear, ...]:  # fmt: skip
    rows = read_reconciliation(reconciliation)
    current = decisions(rows, read_approvals(approvals), h.cik)
    out = []
    for y in h.years:
        accession = h.accession[("IS", y)]
        gaap = h.require("operating_income", y) + h.require("d_and_a", y)
        mine = {r.line: r for r in rows if r.cik == h.cik and r.fiscal_year == y and r.accession == accession}
        reasons = [why for _, why in current.values() if why]
        ties: list[Tie] = []
        if not mine:
            other = sorted({r.accession for r in rows if r.cik == h.cik and r.fiscal_year == y})
            reasons.insert(0, f"no reconciliation rows from {accession}, the income statement's filing at {h.as_of}"
                              + (f" (rows exist from {', '.join(other)})" if other else ""))  # fmt: skip
        elif missing := [n for n in REQUIRED if n not in mine]:
            reasons.insert(0, f"the reconciliation from {accession} lacks {', '.join(missing)}")
        else:
            usd = {n: Decimal(r.amount_thousands) * THOUSAND for n, r in mine.items()}
            parts = [(1, usd["total_segment_income"]), (-1, usd["unallocated_corporate_expense"])]
            parts += [(-1, usd[i]) for i in ITEMS if i in usd]
            operating = Decimal(round(h.require("operating_income", y) * 1_000_000))
            ties = [_tie("note", parts, usd["operating_profit"],
                         "segment income - corporate expense - items = the note's operating profit"),
                    _tie("statements", [(1, usd["operating_profit"])], operating,
                         "the note's operating profit = standardized operating income")]  # fmt: skip
            reasons[:0] = [f"tie-out fails ({t.detail})" for t in ties if t.status != "pass"]
        items = tuple(Item(i, mine[i].caption if i in mine else "", mine[i].amount_thousands / 1000 if i in mine
                           else 0.0, current[i][0], mine[i].page if i in mine else None) for i in ITEMS)  # fmt: skip
        adj = None if reasons else gaap + sum(it.amount for it in items if it.decision == "add_back")
        out.append(AdjustedYear(y, accession, gaap, items, adj, tuple(ties), tuple(reasons)))
    return tuple(out)


@dataclass(frozen=True)
class CovenantBridge:
    fiscal_year: int
    test_date: date
    lines: tuple[tuple[str, float], ...]  # signed $ millions, in order, ending with the bridge's PTI
    pti: float  # the covenant calculator's PTI, $ millions
    residual: float  # bridge PTI - calculator PTI
    label: str
    compliance: str | None


def covenant_bridge(con: duckdb.DuckDBPyConnection, h: hist.History, year: int, cutoff: date,
                    **paths: str | Path) -> CovenantBridge | None:  # fmt: skip
    """GAAP-derived EBITDA to the Section 5.03 numerator at the fiscal year end, for years ending on or after the
    agreement's date (II7); the PTI and its status come from `covenants.covenant_test` itself."""
    end = h.period_end[year]
    if end < AGREEMENT_DATE:
        return None
    r = covenants.covenant_test(con, h.cik, end, cutoff, **paths)
    m = lambda usd: float(usd / MILLION)  # noqa: E731
    d_and_a, operating = h.require("d_and_a", year), h.require("operating_income", year)
    other = h.value("other_nonoperating", year, 0.0)  # its effect on income: an expense is negative
    lines = [("GAAP-derived operating EBITDA", operating + d_and_a), ("less D&A", -d_and_a),
             ("= operating income", operating), ("less other (income) expense, net", other),
             ("plus net income attributable to noncontrolling interests", m(r.lines["nci_income"]))]  # fmt: skip
    lines += [(f"plus approved adjustment {a.adjustment_id}", m(a.effect_usd)) for a in r.counted]
    bridge = operating + other + m(r.lines["nci_income"]) + sum(m(a.effect_usd) for a in r.counted)
    lines.append(("= Section 5.03 PTI (bridge)", bridge))
    return CovenantBridge(year, end, tuple(lines), m(r.pti_usd), bridge - m(r.pti_usd), r.label, r.compliance)
