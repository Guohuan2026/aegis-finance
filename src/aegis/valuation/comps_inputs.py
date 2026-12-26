"""The comps inputs and their QA (M3 increment 8, slice 8c-i; D-106, D-107).

For each peer and cutoff, the numbers comps use, point in time: a filing counts once it is available at the NYSE
close of the cutoff (as `credit.quarterly.eligible_filings`). The latest eligible 10-K or 10-Q is the filing used.

- Durations (revenue, operating income, D&A, diluted EPS) are last twelve months: the filing's own fiscal year when
  it is a 10-K; otherwise the latest eligible 10-K's fiscal year plus the 10-Q's year to date less its comparative
  year to date (both columns from the 10-Q). EPS is combined the same way, an approximation (share counts differ
  between periods).
- Instants (cash, debt, noncontrolling interests) are the filing's balance sheet at its period end; shares are the
  filing's cover-page count (dei, summed over its classes) or, where the map says so, its balance-sheet count.

Which concept carries each number differs between companies, so a cited map gives it per company
(`data/curated/comps_inputs.csv`): for each input, alternatives by priority, and within one priority the parts that
are added (debt, or depreciation plus amortization). The first priority whose parts are all reported wins.

The QA (D-106) gates a peer: every input reported in the filing used (noncontrolling interests may be absent,
counted as 0 and said so); the three quarters of the latest fiscal year covered by 10-Qs add up to the nine-month
year to date, for revenue and operating income, within display rounding; the balance sheet used balances (Assets =
LiabilitiesAndStockholdersEquity). A peer that fails is dropped and recorded, never patched.
"""

from __future__ import annotations

import csv
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from aegis.qa.checks import display_unit

INPUTS = Path("data/curated/comps_inputs.csv")
PEERS_DB = Path("data/local/aegis_peers.duckdb")  # the peers, built apart from Hershey's database (D-105)
FIELDS = ("cik", "input", "priority", "concept", "sign", "citation", "author")
DURATIONS = ("revenue", "operating_income", "d_and_a", "diluted_eps")
INSTANTS = ("cash", "debt", "nci", "shares")
OPTIONAL = ("nci",)  # absent means none reported, counted as 0
YEAR = (350, 380)  # days in a 52/53-week fiscal year
YTD = (80, 290)  # a 10-Q's year to date: one to three quarters
QUARTER = (80, 100)  # one quarter
NINE_MONTHS = (260, 285)
LAG = (357, 371)  # the comparative column, a fiscal year back
SAME_LENGTH = 7  # days the comparative may differ in length from the current year to date


@dataclass(frozen=True)
class Fact:
    accession: str
    concept: str  # "us-gaap:Revenues" or "dei:EntityCommonStockSharesOutstanding"
    unit: str
    start: date | None
    end: date
    value: Decimal


@dataclass(frozen=True)
class Filing:
    accession: str
    form: str  # 10-K or 10-Q (amendments count as their base form)
    period_end: date


@dataclass(frozen=True)
class Source:
    input: str
    priority: int
    parts: tuple[tuple[str, int], ...]  # (concept, sign)


@dataclass(frozen=True)
class Check:
    name: str
    passed: bool
    detail: str


@dataclass(frozen=True)
class Inputs:
    cik: int
    filing: Filing
    values: dict[str, Decimal]  # USD, except diluted_eps (USD a share) and shares
    concepts: dict[str, str]  # which concepts each value came from
    checks: tuple[Check, ...]

    @property
    def passed(self) -> bool:
        return all(c.passed for c in self.checks)


def read_map(path: str | Path = INPUTS) -> dict[int, tuple[Source, ...]]:
    """{cik: sources}; refuses unknown inputs, bad signs, missing citations and an input without priority 1."""
    groups: dict[tuple[int, str, int], list[tuple[str, int]]] = defaultdict(list)
    with open(path, newline="") as fh:
        reader = csv.DictReader(fh)
        if tuple(reader.fieldnames or ()) != FIELDS:
            raise ValueError(f"{path}: columns must be {', '.join(FIELDS)}")
        for n, r in enumerate(reader, start=2):
            where = f"{path} line {n}"
            if None in r or None in r.values() or any(not (r[f] or "").strip() for f in FIELDS):
                raise ValueError(f"{where}: every field is required")
            if r["input"] not in DURATIONS + INSTANTS:
                raise ValueError(f"{where}: unknown input {r['input']!r}")
            if r["sign"] not in ("1", "-1"):
                raise ValueError(f"{where}: sign must be 1 or -1")
            if ":" not in r["concept"]:
                raise ValueError(f"{where}: concept must name its taxonomy, as us-gaap:Revenues")
            key = (int(r["cik"]), r["input"], int(r["priority"]))
            if r["concept"] in {c for c, _ in groups[key]}:
                raise ValueError(f"{where}: {r['concept']} twice for {r['input']} priority {key[2]}")
            groups[key].append((r["concept"], int(r["sign"])))
    out: dict[int, list[Source]] = defaultdict(list)
    for (cik, name, priority), parts in sorted(groups.items()):
        out[cik].append(Source(name, priority, tuple(parts)))
    for cik, sources in out.items():
        for name in {s.input for s in sources}:
            if min(s.priority for s in sources if s.input == name) != 1:
                raise ValueError(f"{path}: CIK {cik} {name} has no priority 1")
    return {cik: tuple(s) for cik, s in out.items()}


def _days(start: date | None, end: date) -> int:
    return (end - start).days if start else -1


def _within(n: int, bounds: tuple[int, int]) -> bool:
    return bounds[0] <= n <= bounds[1]


def pick(facts: list[Fact], sources: tuple[Source, ...], name: str, start: date | None, end: date):
    """(value, concepts) of input `name` for exactly this period in these facts (one filing's), by the first
    priority whose parts are all reported; None if none is."""
    found = {(f.concept, f.start, f.end): f.value for f in facts}
    for s in sorted((s for s in sources if s.input == name), key=lambda s: s.priority):
        values = [found.get((c, start, end)) for c, _ in s.parts]
        if all(v is not None for v in values):
            total = sum((v * sign for v, (_, sign) in zip(values, s.parts, strict=True)), Decimal(0))
            return total, " + ".join(c for c, _ in s.parts)
    return None


def _columns(facts: list[Fact], bounds: tuple[int, int], end: date | None = None) -> list[tuple[date, date]]:
    """The duration periods in these facts whose length is within bounds (ending on `end` if given)."""
    return sorted({(f.start, f.end) for f in facts if f.start and _within(_days(f.start, f.end), bounds)
                   and (end is None or f.end == end)})  # fmt: skip


def inputs(cik: int, filings: list[Filing], facts: dict[str, list[Fact]], sources: tuple[Source, ...]) -> Inputs:
    """The comps inputs from `filings`, every one already eligible at the cutoff; `facts` by accession."""
    if not filings:
        raise ValueError(f"CIK {cik}: no 10-K or 10-Q is available at the cutoff")
    used = max(filings, key=lambda f: (f.period_end, f.form == "10-K"))
    mine = facts.get(used.accession, [])
    values: dict[str, Decimal] = {}
    concepts: dict[str, str] = {}
    checks: list[Check] = []
    annual = [f for f in filings if f.form == "10-K" and f.period_end <= used.period_end]
    k = max(annual, key=lambda f: f.period_end) if annual else None
    year = _columns(facts.get(k.accession, []), YEAR, k.period_end) if k else []
    for name in DURATIONS:
        got, how = None, ""
        if used.form == "10-K":
            cols = _columns(mine, YEAR, used.period_end)
            got = pick(mine, sources, name, *cols[-1]) if cols else None
        else:
            ytd = [c for c in _columns(mine, YTD, used.period_end) if year and abs(_days(year[-1][1], c[0])) <= 7]
            comp = [c for c in _columns(mine, YTD) if ytd and _within(_days(c[1], ytd[-1][1]), LAG)
                    and abs(_days(*c) - _days(*ytd[-1])) <= SAME_LENGTH]  # fmt: skip
            if year and ytd and comp:
                parts = (pick(facts[k.accession], sources, name, *year[-1]), pick(mine, sources, name, *ytd[-1]),
                         pick(mine, sources, name, *comp[-1]))  # fmt: skip
                if all(parts):
                    got = (parts[0][0] + parts[1][0] - parts[2][0], parts[1][1])
                    how = f" (FY to {year[-1][1]} + YTD to {ytd[-1][1]} - YTD to {comp[-1][1]})"
        if got is None:
            checks.append(Check(f"reported:{name}", False, f"{name} is not reported for the periods used"))
            continue
        values[name], concepts[name] = got[0], got[1] + how
        checks.append(Check(f"reported:{name}", True, concepts[name]))
    for name in INSTANTS:
        if name == "shares":
            got = _shares(mine, sources, used.period_end)
            if got is not None:
                values[name], concepts[name] = got
            checks.append(Check("reported:shares", got is not None, concepts.get(name, "no share count reported")))
            continue
        got = pick(mine, sources, name, None, used.period_end)
        if got is None and name in OPTIONAL:
            values[name], concepts[name] = Decimal(0), "none reported (0)"
            checks.append(Check(f"reported:{name}", True, concepts[name]))
            continue
        if got is not None:
            values[name], concepts[name] = got
        checks.append(Check(f"reported:{name}", got is not None, concepts.get(name, f"{name} is not reported")))
    checks.append(_balances(mine, used.period_end))
    checks.extend(_quarters_add_up(filings, facts, sources, used))
    return Inputs(cik, used, values, concepts, tuple(checks))


def _shares(facts: list[Fact], sources: tuple[Source, ...], end: date):
    """Shares outstanding by the map's priority: a dei cover-page count at its latest date in the filing, summed over
    the classes listed (each class its own fact), or a us-gaap balance-sheet count at the period end."""
    for s in sorted((s for s in sources if s.input == "shares"), key=lambda s: s.priority):
        concept = s.parts[0][0]
        if concept.startswith("dei:"):
            cover = [f for f in facts if f.concept == concept]
            if cover:
                day = max(f.end for f in cover)
                same = [f.value for f in cover if f.end == day]
                return sum(same, Decimal(0)), f"{concept} at {day} ({len(same)} class(es))"
            continue
        got = pick(facts, (s,), "shares", None, end)
        if got is not None:
            return got
    return None


def _balances(facts: list[Fact], end: date) -> Check:
    found = {f.concept: f.value for f in facts if f.start is None and f.end == end}
    a, c = found.get("us-gaap:Assets"), found.get("us-gaap:LiabilitiesAndStockholdersEquity")
    if a is None or c is None:
        return Check("balance_sheet_balances", False, "Assets or LiabilitiesAndStockholdersEquity not reported")
    return Check("balance_sheet_balances", a == c, f"assets {a:,} against liabilities and equity {c:,}")


def _quarters_add_up(filings, facts, sources, used: Filing) -> list[Check]:
    """For revenue and operating income: in the latest fiscal year whose third-quarter 10-Q is eligible, the three
    quarters (each from its own 10-Q) add up to the nine months in the third-quarter 10-Q."""
    out = []
    tens = sorted((f for f in filings if f.form == "10-Q" and f.period_end <= used.period_end),
                  key=lambda f: f.period_end)  # fmt: skip
    for q3 in reversed(tens):
        nine = _columns(facts.get(q3.accession, []), NINE_MONTHS, q3.period_end)
        if not nine:
            continue
        start = nine[-1][0]
        qs = [f for f in tens if start < f.period_end <= q3.period_end]
        for name in ("revenue", "operating_income"):
            total = pick(facts[q3.accession], sources, name, *nine[-1])
            quarters = []
            for f in qs:
                col = _columns(facts.get(f.accession, []), QUARTER, f.period_end)
                quarters.append(pick(facts[f.accession], sources, name, *col[-1]) if col else None)
            if total is None or len(quarters) != 3 or not all(quarters):
                out.append(Check(f"quarters_add_up:{name}", False,
                                 f"the three quarters to {q3.period_end} are not all reported"))  # fmt: skip
                continue
            parts = [q[0] for q in quarters]
            unit = display_unit([total[0], *parts])
            gap = sum(parts, Decimal(0)) - total[0]
            out.append(Check(f"quarters_add_up:{name}", abs(gap) <= 2 * unit,
                             f"three quarters to {q3.period_end} sum to {sum(parts, Decimal(0)):,} against nine months "
                             f"{total[0]:,} (gap {gap:,}, display unit {unit:,})"))  # fmt: skip
        return out
    return [
        Check(f"quarters_add_up:{n}", False, "no third-quarter 10-Q is eligible")
        for n in ("revenue", "operating_income")
    ]


def for_peers(
    con, peers, sources: dict[int, tuple[Source, ...]], cutoff: date
) -> list[tuple[object, Inputs | None, str]]:
    """Each peer's inputs at the cutoff, or None and why (no map rows, no filing)."""
    out: list[tuple[object, Inputs | None, str]] = []
    for p in peers:
        if p.cik not in sources:
            out.append((p, None, "no map rows"))
            continue
        filings, facts = load(con, p.cik, cutoff)
        try:
            out.append((p, inputs(p.cik, filings, facts, sources[p.cik]), ""))
        except ValueError as exc:
            out.append((p, None, str(exc)))
    return out


def load(con, cik: int, cutoff: date) -> tuple[list[Filing], dict[str, list[Fact]]]:
    """The 10-K and 10-Q filings available at the NYSE close of `cutoff`, and their facts, from the store."""
    from aegis.credit import quarterly

    eligible = quarterly.eligible_filings(con, cik, cutoff)
    if not eligible:
        return [], {}
    rows = con.execute(
        """SELECT accession, taxonomy, concept, unit, period_start, period_end, value FROM fact
           WHERE cik = ? AND taxonomy IN ('us-gaap', 'dei')""", [cik]).fetchall()  # fmt: skip
    facts: dict[str, list[Fact]] = defaultdict(list)
    for acc, tax, concept, unit, start, end, value in rows:
        if acc in eligible:
            facts[acc].append(Fact(acc, f"{tax}:{concept}", unit, start, end, Decimal(value)))
    filings = []
    for acc, f in eligible.items():
        end = period_end(facts.get(acc, []))
        if end is not None:
            filings.append(Filing(acc, f.form.removesuffix("/A"), end))
    return filings, dict(facts)


def period_end(facts: list[Fact]) -> date | None:
    """A filing's balance sheet date: the latest us-gaap instant carrying at least a fifth as many facts as the
    busiest one. A few later instants (subsequent events) do not move it."""
    counts: dict[date, int] = defaultdict(int)
    for f in facts:
        if f.start is None and f.concept.startswith("us-gaap:"):
            counts[f.end] += 1
    if not counts:
        return None
    most = max(counts.values())
    return max(d for d, n in counts.items() if n * 5 >= most)
