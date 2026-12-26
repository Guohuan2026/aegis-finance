"""Issuer-neutral footing of the three primary statements by the filer's own calculation relationships (D-127).

Company facts say nothing about which lines sit on a filer's face, so M1's Hershey-shaped checks cannot judge a
peer (D-124). Each filing's calculation linkbase does: for every total on the balance sheet, income statement and
cash flow statement it lists the lines that add up to it, with their signs. A total foots when its lines, as tagged
for the same period and unit, add to it within the rounding the filer declared.

Rules (Codex BBB, CCC, DDD):
- No residual allowance. Each fact stands for the interval its decimals allow (XBRL Calculations 1.1); a total
  foots when the weighted sum of its lines' intervals overlaps its own. Duplicate facts are intersected; an empty
  intersection is a disagreement, not a value.
- A line the filer did not tag is never read as zero: the total is `missing_input`, naming the line. A line tagged
  only by member is summed only for a pair on `data/curated/member_sum_pairs.csv`, and only when the members the
  statement lists are exactly those a dated disclosure (the pair's `verify_with`) reports at the same date, and
  those disclosed amounts add exactly to its own total there (DDD6); the cover page only corroborates.
- A 10-K statement presents the Reg S-X periods (FFF1, amended): the income and cash flow statements the three
  latest fiscal years (annual durations of 340 to 380 days, read from where either statement's anchor is tagged),
  the balance sheet the two latest of those years' ends. An expected period whose anchor is not tagged, or (inline
  XBRL) whose anchor does not sit in the same HTML table as the other expected periods' anchors, is
  `missing_input`; fewer fiscal years than required is `missing_input`. A total reported for any other period (a
  quarter, or an opening balance) is `not_presented`: recorded, never a pass. Within a presented period every line
  must be tagged, even when none is.
- A line tagged xsi:nil is `missing_input`, except a concept on the reviewed `data/curated/nil_captions.csv`
  (FFF2, amended) whose every fact there is nil and displayed blank or as a dash in the inline document: that
  caption has no amount and is left out of the sum, with a note on the row.
- Only the three primary statements gate. A statement is the filer's own Statement role whose title names it and
  whose lines include its anchor (total assets; net income or profit; operating cash flow) with the right period
  type; anything other than exactly one such role is `missing_input`.
"""

from __future__ import annotations

import csv
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import pandas as pd

from aegis.xbrl.filing import DIMENSION_DOMAIN, DOMAIN_MEMBER, Fact, Filing

STATEMENTS = ("balance_sheet", "income_statement", "cash_flow")
PAIRS = Path("data/curated/member_sum_pairs.csv")
NIL_CAPTIONS = Path("data/curated/nil_captions.csv")
BLANK = frozenset({"", "-", "\u2010", "\u2012", "\u2013", "\u2014", "\u2015", "\u2212"})  # no amount shown
YEAR_DAYS = (340, 380)  # a fiscal year: 52 or 53 weeks, or a calendar year
REQUIRED_YEARS = {"balance_sheet": 2, "income_statement": 3, "cash_flow": 3}  # Reg S-X 3-01, 3-02
# statement -> (anchor concepts, whether the anchor is an instant)
ANCHORS = {
    "balance_sheet": (("us-gaap:Assets",), True),
    "income_statement": (("us-gaap:NetIncomeLoss", "us-gaap:ProfitLoss"), False),
    "cash_flow": (("us-gaap:NetCashProvidedByUsedInOperatingActivities",
                   "us-gaap:NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"), False),
}  # fmt: skip
COLUMNS = ["statement", "role", "total", "start", "end", "unit", "expected", "computed", "residual", "tolerance",
           "status", "detail"]  # fmt: skip


@dataclass(frozen=True)
class Pair:
    concept: str
    axis: str
    verify_with: str  # dated: by member at the same date, adding exactly to its own undimensioned total
    corroborate_with: str  # undated (the cover page): a difference is noted, never gating


def load_pairs(path: Path = PAIRS) -> dict[tuple[str, str], Pair]:
    with path.open(newline="") as fh:
        rows = list(csv.DictReader(fh))
    return {(r["concept"], r["axis"]): Pair(r["concept"], r["axis"], r["verify_with"], r["corroborate_with"])
            for r in rows}  # fmt: skip


def _kind(definition: str) -> str | None:
    d = definition.upper()
    if " - STATEMENT - " not in d or "PARENTHETICAL" in d:
        return None
    if "CASH FLOW" in d:
        return "cash_flow"
    if any(k in d for k in ("BALANCE SHEET", "FINANCIAL POSITION", "FINANCIAL CONDITION")):
        return "balance_sheet"
    if any(k in d for k in ("EQUITY", "STOCKHOLDERS", "SHAREHOLDERS", "PARTNERS", "CAPITAL")):
        return None
    if any(k in d for k in ("INCOME", "OPERATIONS", "EARNINGS")):
        return "income_statement"
    return None


def _anchored(filing: Filing, role: str, kind: str) -> bool:
    concepts = {c for p, ch, _ in filing.calculation.get(role, []) for c in (p, ch)}
    anchors, instant = ANCHORS[kind]
    return any(
        a in concepts and any(f.concept == a and not f.dims and (f.start is None) == instant for f in filing.facts)
        for a in anchors
    )


def primary_roles(filing: Filing) -> dict[str, list[str]]:
    """Each primary statement's roles: titled for it among the filer's own Statement roles and anchored by its lines."""
    found: dict[str, list[tuple[bool, str]]] = defaultdict(list)
    for role in filing.roles:
        kind = _kind(role.definition) if role.own else None
        if kind and _anchored(filing, role.uri, kind):
            found[kind].append(("COMPREHENSIVE" in role.definition.upper(), role.uri))
    out = {}
    for kind in STATEMENTS:
        cands = sorted(set(found.get(kind, [])))
        plain = [uri for comp, uri in cands if not comp]
        # a separate comprehensive income statement is not the income statement; a combined one (anchored by
        # net income) is
        out[kind] = plain if plain or kind != "income_statement" else [uri for _, uri in cands]
    return out


def _half(decimals: int | None) -> Decimal:
    return Decimal(0) if decimals is None else Decimal(5) * Decimal(10) ** (-decimals - 1)


@dataclass(frozen=True)
class Interval:
    lo: Decimal
    hi: Decimal
    point: Decimal  # the most precise reported value
    note: str = ""

    @classmethod
    def of(cls, fact: Fact) -> Interval:
        h = _half(fact.decimals)
        return cls(fact.value - h, fact.value + h, fact.value)

    def scaled(self, weight: Decimal) -> Interval:
        a, b = weight * self.lo, weight * self.hi
        return Interval(min(a, b), max(a, b), weight * self.point, self.note)

    def __add__(self, other: Interval) -> Interval:
        return Interval(self.lo + other.lo, self.hi + other.hi, self.point + other.point)

    def overlaps(self, other: Interval) -> bool:
        return self.lo <= other.hi and other.lo <= self.hi


ZERO = Interval(Decimal(0), Decimal(0), Decimal(0))


class _Index:
    def __init__(self, filing: Filing, pairs: dict[tuple[str, str], Pair]) -> None:
        self.plain: dict[tuple, list[Fact]] = defaultdict(list)
        self.by_axis: dict[tuple, list[Fact]] = defaultdict(list)
        self.tagged: set[tuple] = set()  # (concept, period) with any fact, plain or by member
        for f in filing.facts:
            self.tagged.add((f.concept, f.period))
            if not f.dims:
                self.plain[(f.concept, f.period, f.unit)].append(f)
            elif len(f.dims) == 1:
                self.by_axis[(f.concept, f.period, f.unit, f.dims[0][0])].append(f)
        self.facts = filing.facts
        self.domains = filing.domains
        self.pairs = pairs

    def _anchors(self, kind: str) -> list[Fact]:
        names, instant = ANCHORS[kind]
        return [f for f in self.facts if f.concept in names and not f.dims and f.value is not None
                and (f.start is None) == instant]  # fmt: skip

    def expected_periods(self, kind: str) -> tuple[set, list[str]]:
        """The periods the statement presents (FFF1, amended), and why any expected one cannot be used."""
        years = {f.period for k in ("income_statement", "cash_flow") for f in self._anchors(k)
                 if YEAR_DAYS[0] <= (f.end - f.start).days <= YEAR_DAYS[1]}  # fmt: skip
        need = REQUIRED_YEARS[kind]
        ends = sorted({p[1] for p in years})[-need:]
        problems = [] if len(ends) == need else [f"only {len(ends)} of the {need} fiscal years a 10-K presents found"]
        instant = ANCHORS[kind][1]
        expected = {(None, e) for e in ends} if instant else {p for p in years if p[1] in ends}
        anchors = self._anchors(kind)
        have = {f.period for f in anchors}
        name = " or ".join(ANCHORS[kind][0])
        problems += [f"{name} not tagged for the expected period {_when(p)}" for p in sorted(expected - have, key=_key)]
        usable = expected & have
        tables = {p: {f.table for f in anchors if f.period == p and f.table} for p in usable}
        if tables and all(tables.values()) and not set.intersection(*tables.values()):
            count = defaultdict(int)
            for ts in tables.values():
                for t in ts:
                    count[t] += 1
            best = max(sorted(count), key=lambda t: count[t])
            for p in sorted(usable, key=_key):
                if best not in tables[p]:
                    problems.append(f"{name} for {_when(p)} is not in the statement's table with the other years")
            usable = {p for p in usable if best in tables[p]}
        return usable, problems

    def nil_caption(self, concept: str, period, unit: str, captions: frozenset[str]) -> str | None:
        """A note when `concept` is a reviewed caption tagged nil and shown with no amount here (FFF2)."""
        facts = self.plain.get((concept, period, unit), [])
        if concept in captions and facts and all(f.nil and f.shown is not None and f.shown in BLANK for f in facts):
            return f"{concept} is a caption with no amount (nil, shown blank), left out of the sum"
        return None

    @staticmethod
    def merge(facts: list[Fact]) -> Interval | str:
        """Duplicate facts intersected (Calc 1.1); a reason string when they disagree or carry no value."""
        if any(f.value is None for f in facts):
            return "no usable value (nil or not convertible)"
        ivs = [Interval.of(f) for f in facts]
        lo, hi = max(i.lo for i in ivs), min(i.hi for i in ivs)
        if lo > hi:
            return "duplicate facts disagree: " + ", ".join(str(f.value) for f in facts)
        best = min(facts, key=lambda f: -(10**9) if f.decimals is None else -f.decimals)
        return Interval(lo, hi, best.value)

    def plain_value(self, concept: str, period, unit: str) -> Interval | str | None:
        facts = self.plain.get((concept, period, unit), [])
        return self.merge(facts) if facts else None

    def listed_members(self, role: str, axis: str) -> tuple[list[str], bool]:
        arcs = self.domains.get(role, [])
        children = defaultdict(list)
        for a, frm, to in arcs:
            if a == DOMAIN_MEMBER:
                children[frm].append(to)
        listed, flat = [], True
        for dom in (to for a, frm, to in arcs if a == DIMENSION_DOMAIN and frm == axis):
            for m in children.get(dom, []):
                listed.append(m)
                flat = flat and not children.get(m)
        return sorted(set(listed)), flat

    def member_sum(self, role: str, concept: str, period, unit: str) -> Interval | str:
        axes = sorted({k[3] for k in self.by_axis if k[:3] == (concept, period, unit)})
        if not axes:
            return "not tagged"
        if len(axes) > 1:
            return "tagged only by member, on several axes"
        axis = axes[0]
        pair = self.pairs.get((concept, axis))
        if pair is None:
            return f"tagged only by member of {axis}, a pair not on the member-sum list"
        listed, flat = self.listed_members(role, axis)
        if not listed or not flat:
            return f"the statement does not list a flat member set for {axis}"
        dated = [f for f in self.facts if f.concept == pair.verify_with and f.period == period]
        by_member: dict[str, Fact] = {}
        for f in (f for f in dated if len(f.dims) == 1 and f.dims[0][0] == axis):
            m = f.dims[0][1]
            if m in by_member and by_member[m].value != f.value:  # Codex BAB3, D-219: never let one overwrite another
                return f"{pair.verify_with} reports conflicting values for member {m} of {axis} at {period[1]}"
            by_member[m] = f
        if sorted(by_member) != listed:
            return (f"members of {axis} listed ({', '.join(listed)}) differ from those {pair.verify_with} reports at "
                    f"{period[1]} ({', '.join(sorted(by_member)) or 'none'})")  # fmt: skip
        totals = {f.value for f in dated if not f.dims}
        parts = [f.value for f in by_member.values()]
        if len(totals) != 1 or None in totals or None in parts:
            return f"no single {pair.verify_with} total at {period[1]} to show the members of {axis} are complete"
        if sum(parts, Decimal(0)) != totals.pop():
            return f"{pair.verify_with} by member of {axis} does not add to its total at {period[1]}"
        on_axis = [f for f in self.facts if len(f.dims) == 1 and f.dims[0][0] == axis]
        cover = sorted({f.dims[0][1] for f in on_axis if f.concept == pair.corroborate_with})
        named = ", ".join(cover) or "none"
        aside = "" if cover == listed else f" (the cover page's {pair.corroborate_with} names {named})"
        facts = defaultdict(list)
        for f in self.by_axis[(concept, period, unit, axis)]:
            facts[f.dims[0][1]].append(f)
        if extra := sorted(set(facts) - set(listed)):  # Codex BAB3, D-219: the member sets must be equal
            return f"{concept} is also tagged for members of {axis} the statement does not list ({', '.join(extra)})"
        total = ZERO
        for m in listed:
            if not facts.get(m):
                return f"no value for member {m} of {axis}"
            got = self.merge(facts[m])
            if isinstance(got, str):
                return f"member {m}: {got}"
            total = total + got
        note = f"{concept} = sum of {len(listed)} members of {axis}, complete by {pair.verify_with}{aside}"
        return Interval(total.lo, total.hi, total.point, note)


def _when(period) -> str:
    return f"{period[0]}..{period[1]}" if period[0] is not None else str(period[1])


def _key(period):
    return (period[1], str(period[0]))


def load_nil_captions(path: Path = NIL_CAPTIONS) -> frozenset[str]:
    """Reviewed concepts whose nil fact on a primary statement is a caption with no amount (FFF2)."""
    with open(path, newline="") as fh:
        rows = list(csv.DictReader(fh))
    for r in rows:
        if not (r.get("concept") or "").strip() or not (r.get("approved_by") or "").strip():
            raise ValueError(f"{path}: every row needs a concept and approved_by")
    return frozenset(r["concept"].strip() for r in rows)


def foot(
    filing: Filing, pairs: dict[tuple[str, str], Pair] | None = None, captions: frozenset[str] | None = None
) -> pd.DataFrame:
    """One row per primary-statement total and period: pass, fail, missing_input or not_presented."""
    idx = _Index(filing, load_pairs() if pairs is None else pairs)
    captions = load_nil_captions() if captions is None else captions
    rows = []
    for kind, roles in primary_roles(filing).items():
        if len(roles) != 1:
            why = "no anchored statement role" if not roles else f"{len(roles)} candidate roles: " + ", ".join(roles)
            rows.append([kind, "", "", None, None, "", None, None, None, None, "missing_input", why])
            continue
        role = roles[0]
        children: dict[str, list[tuple[str, Decimal]]] = defaultdict(list)
        for parent, child, weight in filing.calculation.get(role, []):
            children[parent].append((child, weight))
        presented, problems = idx.expected_periods(kind)
        for why in problems:
            rows.append([kind, role, " or ".join(ANCHORS[kind][0]), None, None, "", None, None, None, None,
                         "missing_input", why])  # fmt: skip
        for total, parts in children.items():
            keys = sorted(
                {(k[1], k[2]) for k in idx.plain if k[0] == total}, key=lambda k: (k[0][1], str(k[0][0]), k[1])
            )
            for period, unit in keys:
                row = [kind, role, total, period[0], period[1], unit]
                if period not in presented:
                    rows.append([*row, None, None, None, None, "not_presented",
                                 "not a period the statement presents (FFF1)"])  # fmt: skip
                    continue
                head = idx.plain_value(total, period, unit)
                if isinstance(head, str):
                    rows.append([*row, None, None, None, None, "missing_input", f"total: {head}"])
                    continue
                computed, missing, notes = ZERO, [], []
                for child, weight in parts:
                    got = idx.plain_value(child, period, unit)
                    if got is None:
                        got = idx.member_sum(role, child, period, unit)
                    caption = idx.nil_caption(child, period, unit, captions) if isinstance(got, str) else None
                    if caption:
                        notes.append(caption)
                        continue
                    if isinstance(got, str):
                        missing.append(f"{child} ({got})")
                        continue
                    computed = computed + got.scaled(weight)
                    if got.note:
                        notes.append(got.note)
                if missing:
                    rows.append([*row, head.point, None, None, None, "missing_input", "missing: " + "; ".join(missing)])
                    continue
                tolerance = (head.hi - head.lo) / 2 + (computed.hi - computed.lo) / 2
                status = "pass" if computed.overlaps(head) else "fail"
                rows.append([*row, head.point, computed.point, computed.point - head.point, tolerance, status,
                                   "; ".join(notes)])  # fmt: skip
    return pd.DataFrame(rows, columns=COLUMNS)
