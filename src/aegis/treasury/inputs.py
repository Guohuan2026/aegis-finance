"""Treasury inputs from each issuer's own 10-K (M4 increment 4, slice 4a; Codex KKK1-KKK3, LLL1-LLL5; D-149).

One issuer-neutral map (`data/curated/treasury_concepts.csv`) names, for each measure, the us-gaap concepts that
mean exactly that measure, in precedence order, with the statement it belongs to, its period type, its expected
sign and a family pattern. A concept belongs to one measure only: a broader or narrower concept (accounts payable
and accrued liabilities, debt including finance leases, dividends on common stock only) is its own labelled measure,
never a substitute (LLL3). The map is approved by its SHA-256: a universe run refuses any other map (LLL4).

For each measure and each period the filing's primary statement presents (the Reg S-X years the issuer gate checks):

- **reported**: a map concept presented on the statement (its presentation or calculation relationships in the
  filer's own statement role), tagged without dimensions for the period, in USD, by the filer's own entity. When
  several map concepts are presented, the first in precedence is used and the others are named.
- **off_statement**: no map concept is presented, but one is tagged without dimensions for exactly the statement's
  period, in USD, by the filer's entity (a note). Scope is the concept's own (LLL2, amended).
- **other_measure**: neither, and the statement presents a related concept that the map gives another measure (for
  example dividends on common stock only); the related measure says what the filer shows.
- **unmapped**: neither, and the statement presents a concept of the measure's family that the map does not cover;
  absence is not confirmed.
- **absent**: neither, and nothing of the family is presented: the statement confirms there is no such line. It is
  never read as zero.
- **missing**: the statement role is not identified, a presented concept is not tagged for the period (or only by
  member, or only in another unit), or the fact is nil or not convertible. **conflict**: duplicate facts disagree.
- **unexpected_sign**: a measure of positive amounts tagged negative (the value is kept, flagged). Operating income,
  operating cash flow and net interest may be negative (LLL2, amended).
- Note measures (debt maturities) have no statement: **reported** or **not_tagged**, at the latest year end.

Every value carries its concept, period, decimals and, for inline filings, the caption printed in its table row.
Values are as tagged, in USD, never rescaled or sign-normalized.
"""

from __future__ import annotations

import csv
import hashlib
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from aegis import market_calendar
from aegis.qa import footing
from aegis.universe import admit, rank
from aegis.xbrl.filing import Fact, Filing

MAP = Path("data/curated/treasury_concepts.csv")
MAP_FIELDS = ["measure", "rank", "concept", "statement", "period", "sign", "family", "definition"]
# LLL4: the approved map (D-149); a universe run refuses any other
APPROVED_MAP_SHA256 = "826badc8b2684105b0e9fd053f6ae71811d8916e880db4b9802dae676e4e8bc5"
USD = "iso4217:USD"
KINDS = (*footing.STATEMENTS, "note")
PERIOD_OF = {"balance_sheet": "instant", "income_statement": "duration", "cash_flow": "duration"}
NOT_LINES = ("Abstract", "Axis", "Member", "Domain", "LineItems", "Table")
STATUSES = ("reported", "off_statement", "issuer_row", "descriptive", "other_measure", "unmapped", "absent", "missing",
            "conflict", "not_tagged",
            "unexpected_sign")  # fmt: skip
USABLE = ("reported", "off_statement", "issuer_row")
ON_STATEMENT = ("reported", "issuer_row")  # a line of the statement (an issuer row is one too, D-161)
# Issuer-scoped rows (slice 5d-ii; D-161): approved per candidate in docs/reviews/map_revision_2026-12.md, applied
# only where the issuer-neutral map leaves a statement measure unmapped, as another measure, or absent.
ISSUER_ROWS = Path("data/curated/treasury_issuer_rows.csv")
ISSUER_ROW_FIELDS = ["candidate", "cik", "accessions", "measure", "concepts", "use", "reason"]
APPROVED_ISSUER_ROWS_SHA256 = "5c41584865c34ebee93222aa1ed671f5ca85e5e71998cd8db1a6846f9358965c"
GAP_STATUSES = ("unmapped", "other_measure")  # never absent (Codex XXX1)
CSV_FIELDS = ["cik", "name", "accession", "accepted", "usable_from", "fiscal_year_end", "staleness_days",
              "map_sha256", "measure", "offset", "start", "end", "status", "value", "concept", "decimals", "caption",
              "detail"]  # fmt: skip


@dataclass(frozen=True)
class Measure:
    name: str
    concepts: tuple[str, ...]  # precedence order
    statement: str  # balance_sheet, income_statement, cash_flow or note
    period: str  # instant or duration
    sign: str  # positive or any
    family: str  # pattern on a concept's local name; empty for notes
    definition: str


def map_sha256(path: Path = MAP) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_map(path: Path = MAP) -> list[Measure]:
    """The concept map, checked: one measure per concept, ranks 1, 2, ..., one statement, period, sign, family and
    definition per measure, the statement's period type, a family pattern for every statement measure."""
    with open(path, newline="") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames != MAP_FIELDS:
            raise ValueError(f"{path}: header must be {','.join(MAP_FIELDS)}")
        rows = list(reader)
    by: dict[str, list[dict[str, str]]] = {}
    seen: set[str] = set()
    for n, r in enumerate(rows, 2):
        where = f"{path} line {n}"
        if not re.fullmatch(r"[a-z][a-z0-9_]*", r["measure"]):
            raise ValueError(f"{where}: measure {r['measure']!r} must be lower_snake_case")
        if not re.fullmatch(r"us-gaap:[A-Za-z0-9]+", r["concept"]):
            raise ValueError(f"{where}: concept {r['concept']!r} must be a us-gaap concept")
        if r["concept"] in seen:
            raise ValueError(f"{where}: {r['concept']} is mapped twice (a concept belongs to one measure, LLL3)")
        seen.add(r["concept"])
        if not r["rank"].isdigit():
            raise ValueError(f"{where}: rank must be a whole number")
        if (
            r["statement"] not in KINDS
            or r["period"] not in ("instant", "duration")
            or r["sign"]
            not in (
                "positive",
                "any",
            )
        ):
            raise ValueError(f"{where}: statement, period or sign not recognized")
        if r["statement"] in PERIOD_OF and r["period"] != PERIOD_OF[r["statement"]]:
            raise ValueError(f"{where}: a {r['statement']} measure is {PERIOD_OF[r['statement']]}")
        if (r["statement"] == "note") == bool(r["family"]):
            raise ValueError(f"{where}: a statement measure needs a family pattern; a note measure has none")
        if r["family"]:
            try:
                re.compile(r["family"])
            except re.error as exc:
                raise ValueError(f"{where}: family pattern does not compile: {exc}") from exc
        if not r["definition"].strip():
            raise ValueError(f"{where}: definition is empty")
        by.setdefault(r["measure"], []).append(r)
    out = []
    for name, rs in by.items():
        if [int(r["rank"]) for r in rs] != list(range(1, len(rs) + 1)):
            raise ValueError(f"{path}: {name}: ranks must run 1, 2, 3, ... in order")
        if len({(r["statement"], r["period"], r["sign"], r["family"], r["definition"]) for r in rs}) != 1:
            raise ValueError(f"{path}: {name}: statement, period, sign, family and definition differ between rows")
        s = rs[0]
        out.append(Measure(name, tuple(r["concept"] for r in rs), s["statement"], s["period"], s["sign"],
                           s["family"], s["definition"]))  # fmt: skip
    return out


@dataclass(frozen=True)
class IssuerRow:
    candidate: str  # the audit package's candidate id (C1, C3, ...)
    cik: int
    accessions: tuple[str, ...]  # the filings reviewed in the audit package; no other filing is touched (XXX1)
    measure: str
    concepts: tuple[str, ...]  # more than one: a sum (criterion 3 of the package, checked per filing)
    use: str  # direct (usable) or descriptive (shown, never usable)
    reason: str


def issuer_rows_sha256(path: Path = ISSUER_ROWS) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_issuer_rows(path: Path, measures: list[Measure]) -> list[IssuerRow]:
    """The issuer-scoped rows, checked: known statement measures, one row per issuer and measure, direct or
    descriptive, distinct concepts that the issuer-neutral map does not give to this measure."""
    with open(path, newline="") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames != ISSUER_ROW_FIELDS:
            raise ValueError(f"{path}: header must be {','.join(ISSUER_ROW_FIELDS)}")
        rows = list(reader)
    by = {m.name: m for m in measures}
    out, seen = [], set()
    for n, r in enumerate(rows, 2):
        where = f"{path} line {n}"
        if not re.fullmatch(r"C\d+", r["candidate"]) or not r["cik"].isdigit():
            raise ValueError(f"{where}: candidate must be C<number> and cik a whole number")
        accessions = tuple(r["accessions"].split())
        if not accessions or not all(re.fullmatch(r"\d{10}-\d{2}-\d{6}", a) for a in accessions):
            raise ValueError(f"{where}: accessions must be space-separated accession numbers")
        m = by.get(r["measure"])
        if m is None or m.statement == "note":
            raise ValueError(f"{where}: {r['measure']!r} is not a statement measure of the map")
        concepts = tuple(c.strip() for c in r["concepts"].split(" + "))
        if len(set(concepts)) != len(concepts) or not all(re.fullmatch(r"[a-z][a-z0-9-]*:[A-Za-z0-9]+", c)
                                                         for c in concepts):  # fmt: skip
            raise ValueError(f"{where}: concepts must be distinct prefix:Name entries joined by ' + '")
        if set(concepts) & set(m.concepts):
            raise ValueError(f"{where}: the map already gives {r['measure']} these concepts")
        if r["use"] not in ("direct", "descriptive"):
            raise ValueError(f"{where}: use must be direct or descriptive")
        if (int(r["cik"]), r["measure"]) in seen:
            raise ValueError(f"{where}: one row per issuer and measure")
        if not r["reason"].strip():
            raise ValueError(f"{where}: reason is empty")
        seen.add((int(r["cik"]), r["measure"]))
        out.append(IssuerRow(r["candidate"], int(r["cik"]), accessions, r["measure"], concepts, r["use"],
                             r["reason"].strip()))  # fmt: skip
    return out


@dataclass(frozen=True)
class Value:
    measure: str
    offset: int  # 0 = the latest fiscal year (or year end) the statement presents, -1 the one before, ...
    start: date | None
    end: date
    status: str
    value: Decimal | None = None
    concept: str = ""
    decimals: int | None = None
    caption: str = ""
    detail: str = ""


@dataclass
class Extract:
    source: str
    accession: str
    entity: str
    fiscal_year_end: date | None
    map_sha256: str
    values: list[Value] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    def get(self, measure: str, offset: int = 0) -> Value | None:
        return next((v for v in self.values if v.measure == measure and v.offset == offset), None)


def _local(concept: str) -> str:
    return concept.split(":", 1)[-1]


def _lines(filing: Filing, role: str) -> set[str]:
    arcs = filing.presentation.get(role, []) + [(p, c) for p, c, _ in filing.calculation.get(role, [])]
    return {c for a in arcs for c in a if not c.endswith(NOT_LINES)}


def _entity(filing: Filing, cik: int | None) -> str:
    if cik is not None:
        return f"{cik:010d}"
    anchors = Counter(f.entity for f in filing.facts if f.concept == "us-gaap:Assets" and not f.dims)
    return anchors.most_common(1)[0][0] if anchors else ""


def extract(filing: Filing, measures: list[Measure], *, cik: int | None = None, accession: str = "",
            map_digest: str = "", issuer_rows: list[IssuerRow] | tuple = ()) -> Extract:  # fmt: skip
    """Every measure for every period the filing's statements present (see the module notes)."""
    idx = footing._Index(filing, {})
    entity = _entity(filing, cik)
    out = Extract(str(filing.folder), accession, entity, None, map_digest)
    if not entity or not any(f.entity == entity for f in filing.facts):
        out.problems.append(f"no fact is tagged by the filer's entity {entity or '(unknown)'}")
    periods: dict[str, list] = {}
    for kind in footing.STATEMENTS:
        got, why = idx.expected_periods(kind)
        periods[kind] = sorted(got, key=lambda p: p[1], reverse=True)
        out.problems += [f"{kind}: {w}" for w in why]
    ends = [p[1] for k in ("income_statement", "cash_flow") for p in periods[k]]
    out.fiscal_year_end = max(ends) if ends else None
    lines: dict[str, set[str]] = {}
    tables: dict[tuple, set[str]] = {}
    for kind, roles in footing.primary_roles(filing).items():
        if len(roles) == 1:
            lines[kind] = _lines(filing, roles[0])
            for f in idx._anchors(kind):
                if f.table:
                    tables.setdefault((kind, f.period), set()).add(f.table)
        else:
            out.problems.append(f"{kind}: " + ("no anchored statement role" if not roles else
                                               f"{len(roles)} candidate statement roles"))  # fmt: skip
    mapped = {c: m.name for m in measures for c in m.concepts}
    other_unit = {(k[0], k[1]) for k in idx.plain if k[2] != USD}

    def plain(concept: str, period) -> list[Fact]:
        return [f for f in idx.plain.get((concept, period, USD), []) if f.entity == entity]

    def from_facts(m: Measure, off: int, period, concept: str, status: str, detail: str, kind: str) -> Value:
        facts = plain(concept, period)
        got = footing._Index.merge(facts)
        if isinstance(got, str):
            bad = "missing" if got.startswith("no usable value") else "conflict"
            return Value(m.name, off, period[0], period[1], bad, None, concept, detail=got)
        decimals = min((f.decimals for f in facts), key=lambda d: -(10**9) if d is None else -d)
        on_table = tables.get((kind, period), set())
        caption = next((f.caption for f in facts if f.caption and f.table in on_table), None)
        caption = caption or next((f.caption for f in facts if f.caption), "")
        if m.sign == "positive" and got.point < 0:
            status, detail = "unexpected_sign", "; ".join(x for x in (detail, "negative, but the measure is an "
                                                                      "amount that is positive") if x)  # fmt: skip
        return Value(m.name, off, period[0], period[1], status, got.point, concept, decimals, caption, detail)

    own_rows = {r.measure: r for r in issuer_rows
                if entity.isdigit() and r.cik == int(entity) and accession in r.accessions}  # fmt: skip
    ancestors: dict[str, set[str]] = {}
    for arcs in filing.calculation.values():
        for parent, child, _w in arcs:
            ancestors.setdefault(child, set()).add(parent)

    def above(concept: str) -> set[str]:
        seen, todo = set(), [concept]
        while todo:
            for p in ancestors.get(todo.pop(), ()):
                if p not in seen:
                    seen.add(p)
                    todo.append(p)
        return seen

    def issuer_value(row: IssuerRow, m: Measure, off: int, period, kind: str, near: list[str]):
        """An issuer row's value for one period, or (None, why): every concept a plain statement line; for a sum,
        the statement's family-matching lines exactly the summed set, no line above another, one sign (WWW2)."""
        for c in row.concepts:
            if c not in lines[kind]:
                return None, f"{c} is not a line of the statement"
            if not plain(c, period):
                return None, f"{c} is not tagged for this period without dimensions"
        if len(row.concepts) > 1:
            if set(near) != set(row.concepts):
                return (
                    None,
                    f"the statement's {m.name} lines are {', '.join(near) or 'none'}, not exactly the summed set",
                )
            if any(set(row.concepts) & above(c) for c in row.concepts):
                return None, "one summed line is a calculation total of another"
        parts = [from_facts(m, off, period, c, "reported", "", kind) for c in row.concepts]
        if any(p.status not in ("reported", "unexpected_sign") for p in parts):
            return None, "; ".join(f"{p.concept}: {p.status} {p.detail}" for p in parts if p.status != "reported")
        if len({p.value > 0 for p in parts if p.value}) > 1:
            return None, "the summed lines differ in sign"
        total = sum((p.value for p in parts), Decimal(0))
        decimals = min((p.decimals for p in parts), key=lambda d: -(10**9) if d is None else -d)
        summed = " (summed)" if len(parts) > 1 else ""
        status = "issuer_row" if row.use == "direct" else "descriptive"
        detail = f"issuer row {row.candidate}{summed}: {row.reason}"
        if m.sign == "positive" and total < 0:
            status, detail = "unexpected_sign", f"{detail}; negative, but the measure is an amount that is positive"
        return Value(m.name, off, period[0], period[1], status, total, " + ".join(row.concepts), decimals,
                     " + ".join(p.caption for p in parts if p.caption), detail), ""  # fmt: skip

    for m in measures:
        if m.statement == "note":
            per = periods["balance_sheet"][:1] if m.period == "instant" else periods["income_statement"]
            for off, period in enumerate(per):
                hit = next((c for c in m.concepts if plain(c, period)), None)
                if hit:
                    out.values.append(from_facts(m, -off, period, hit, "reported", "", "note"))
                else:
                    elsewhere = any((c, period) in other_unit for c in m.concepts)
                    out.values.append(Value(m.name, -off, period[0], period[1], "not_tagged",
                                            detail="tagged only in another unit" if elsewhere else ""))  # fmt: skip
            continue
        kind = m.statement
        for off, period in enumerate(periods[kind]):
            off = -off
            if kind not in lines:
                out.values.append(Value(m.name, off, period[0], period[1], "missing",
                                        detail="the statement role is not identified"))  # fmt: skip
                continue
            presented = [c for c in m.concepts if c in lines[kind]]
            if presented:
                c, also = presented[0], presented[1:]
                note = f"also presented: {', '.join(also)}" if also else ""
                if plain(c, period):
                    out.values.append(from_facts(m, off, period, c, "reported", note, kind))
                    continue
                if (c, period) in other_unit:
                    why = "presented, but tagged for this period only in a unit other than USD"
                elif (c, period) in idx.tagged:
                    why = "presented, but tagged for this period only by member or by another entity"
                else:
                    why = "presented on the statement but not tagged for this period"
                out.values.append(Value(m.name, off, period[0], period[1], "missing", None, c,
                                        detail="; ".join(x for x in (why, note) if x)))  # fmt: skip
                continue
            hit = next((c for c in m.concepts if plain(c, period)), None)
            if hit:
                why = "tagged without dimensions, not a line of the statement"
                out.values.append(from_facts(m, off, period, hit, "off_statement", why, kind))
                continue
            if any((c, period) in other_unit for c in m.concepts):
                out.values.append(Value(m.name, off, period[0], period[1], "missing",
                                        detail="tagged only in a unit other than USD"))  # fmt: skip
                continue
            family = re.compile(m.family)
            near = sorted(c for c in lines[kind] if family.search(_local(c)))
            unmapped = [c for c in near if c not in mapped]
            others = sorted({mapped[c] for c in near if c in mapped and mapped[c] != m.name})
            if unmapped:
                status = "unmapped"
                detail = f"the statement presents {', '.join(unmapped)}, which the map does not cover"
            elif others:
                status, detail = "other_measure", f"the statement presents {', '.join(others)} instead"
            else:
                status, detail = "absent", "the statement presents no line of this kind"
            row = own_rows.get(m.name)
            if row is not None and status in GAP_STATUSES:
                applied, why_not = issuer_value(row, m, off, period, kind, near)
                if applied is not None:
                    out.values.append(applied)
                    continue
                detail = f"{detail}; issuer row {row.candidate} not applied: {why_not}"
            out.values.append(Value(m.name, off, period[0], period[1], status, detail=detail))
    return out


@dataclass(frozen=True)
class Choice:
    cik: int
    name: str
    zip: Path | None = None
    accession: str = ""
    accepted: datetime | None = None
    filed: date | None = None
    usable_from: datetime | None = None
    why: str = ""


def choose(cik: int, name: str, zips: list[Path], ten_ks: list[rank.TenK], as_of: date) -> Choice:
    """The latest of the gate's own zips (LLL1) whose 10-K is usable at the as-of cutoff (KKK3): the first close at
    or after its EDGAR acceptance (D-022) no later than the last close on or before `as_of`."""
    deadline = market_calendar.cutoff_at(as_of)
    by_accession = {k.accession: k for k in ten_ks}
    usable = []
    for z in zips:
        k = by_accession.get(admit.accession_of(z))
        if k is None:
            return Choice(cik, name, why=f"{z.name} is not among the issuer's 10-Ks usable by the cutoff")
        at, _ = market_calendar.available_at(k.accepted, k.filed)
        if at <= deadline:
            usable.append((k.year_end, at, k, z))
    if not usable:
        return Choice(cik, name, why=f"none of its gated 10-Ks is usable at {as_of}")
    _, at, k, z = max(usable, key=lambda u: (u[0], u[1]))
    return Choice(cik, name, z, k.accession, k.accepted, k.filed, at)


def staleness_days(fiscal_year_end: date | None, as_of: date) -> int | None:
    """Days from the fiscal year end to the as-of cutoff (KKK3)."""
    if fiscal_year_end is None:
        return None
    return (market_calendar.cutoff_at(as_of).date() - fiscal_year_end).days


def csv_rows(choice: Choice, got: Extract, as_of: date) -> list[dict[str, str]]:
    stale = staleness_days(got.fiscal_year_end, as_of)
    head = {"cik": str(choice.cik), "name": choice.name, "accession": choice.accession,
            "accepted": choice.accepted.isoformat() if choice.accepted else "",
            "usable_from": choice.usable_from.isoformat() if choice.usable_from else "",
            "fiscal_year_end": str(got.fiscal_year_end or ""), "staleness_days": "" if stale is None else str(stale),
            "map_sha256": got.map_sha256}  # fmt: skip
    return [{**head, "measure": v.measure, "offset": str(v.offset), "start": str(v.start or ""), "end": str(v.end),
             "status": v.status, "value": "" if v.value is None else format(v.value, "f"), "concept": v.concept,
             "decimals": "INF" if v.value is not None and v.decimals is None else str(v.decimals or ""),
             "caption": v.caption, "detail": v.detail} for v in got.values]  # fmt: skip


def coverage(extracts: list[Extract], measures: list[Measure]) -> dict[str, Counter]:
    """Per measure, how many issuers have each status at the latest fiscal year (KKK1: coverage per measure)."""
    out = {m.name: Counter() for m in measures}
    for got in extracts:
        for v in got.values:
            if v.offset == 0:
                out[v.measure][v.status] += 1
    return out


def reconcile(got: Extract, db: Path, cik: int) -> list[tuple[Value, str]]:
    """Each usable value against M1's company facts of the same accession, concept, period and unit (LLL5): match,
    differs, or not in M1. Values are compared as tagged, before any sign convention."""
    import duckdb

    con = duckdb.connect(str(db), read_only=True)
    out = []
    try:
        for v in got.values:
            if v.status not in USABLE:
                continue
            parts = []  # one concept, or each part of a summed issuer row, with its own taxonomy prefix
            for concept in v.concept.split(" + "):
                prefix, name = concept.split(":", 1)
                parts.append(con.execute(
                    "select value from fact where cik = ? and taxonomy = ? and concept = ? and unit = 'USD' "
                    "and period_start is not distinct from ? and period_end = ? and accession = ?",
                    [cik, prefix, name, v.start, v.end, got.accession],
                ).fetchall())  # fmt: skip
            if not all(parts):
                out.append((v, "not in M1"))
            elif len(parts) == 1 and all(Decimal(r[0]) == v.value for r in parts[0]):
                out.append((v, "match"))
            elif len(parts) > 1 and all(len({r[0] for r in rows}) == 1 for rows in parts) and sum(
                    Decimal(rows[0][0]) for rows in parts) == v.value:  # fmt: skip
                out.append((v, "match (sum of parts)"))
            else:
                shown = " + ".join(", ".join(format(Decimal(r[0]), "f") for r in rows) for rows in parts)
                out.append((v, "differs: M1 " + shown))
    finally:
        con.close()
    return out
