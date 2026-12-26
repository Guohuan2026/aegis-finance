"""The universe treasury table and the Hershey cross-check against M3 (M4 slice 4f; Codex KKK, QQQ; D-154).

The table adds no arithmetic: for each counted issuer it runs slices 4b to 4e on the same extracts and puts their CSV
rows together (the union of the four schemas, with a ``tool`` column), adding each figure's unit and its unrounded
value. The cross-check compares Hershey's 10-K treasury inputs, unrounded, with M1's approved history lines from the
same accession and with M3's derived credit components, each as a written equation with its rounding rule; a missing
comparison or any residual beyond rounding fails.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from aegis.treasury import funding as tfu
from aegis.treasury import fx as tfx
from aegis.treasury import leverage as tle
from aegis.treasury import rates as tra
from aegis.treasury.inputs import Extract

TOOLS = ("funding", "rates", "fx", "leverage")
CSV_FIELDS = [
    "tool",
    "cik",
    "name",
    "accession",
    "fiscal_year_end",
    "map_sha256",
    "label",
    "stress",
    "figure",
    "unit",
    "bucket",
    "overlap",
    "scope",
    "value",
    "value_unrounded",
    "available",
    "proxy",
    "source",
    "why",
]


def unit(tool: str, figure: str) -> str:
    """Each figure's unit, from its slice's naming (QQQ1)."""
    if tool == "funding" and figure in ("dio", "dso", "dpo", "ccc", "dso_less_dpo"):
        return "days"
    if figure.startswith(("coverage_", "cover_", "target_")) or figure in ("ratio", "median_ratio"):
        return "x"
    if figure.startswith("info_"):
        return "percent as tagged"
    if figure == "foreign_share" or figure.startswith("revenue_change_share_"):
        return "fraction"
    if figure == "comparability":
        return "years"
    return "USD"


# (tool, figure, column header, kind): the headline columns; every other figure is in the CSV
HEADLINE = (
    ("funding", "ccc", "CCC days", "days"),
    ("funding", "need_after_dividends", "need after div", "money"),
    ("funding", "coverage_after", "cover", "x"),
    ("rates", "change_+300bp", "+300bp int", "money"),
    ("rates", "cover_+300bp", "cover +300", "x"),
    ("fx", "foreign_share", "non-US", "share"),
    ("fx", "revenue_change_-10pct", "rev -10% FX", "money"),
    ("leverage", "median_ratio", "own median", "x"),
    ("leverage", "net_debt_headroom_+0.0x", "room +0", "money"),
    ("leverage", "fcf_less_dividends", "FCF-div", "money"),
)


def _raw(x: tfu.Figure) -> str:
    return "" if x.value is None else str(x.value)


def issuer_rows(cik: int, name: str, got: Extract, filing, earlier: list[Extract], one_filing: bool = False):
    """The four slices' CSV rows for one issuer, each with its tool, unit and unrounded value."""
    f, r = tfu.funding(got), tra.rates(got)
    shares = tra.percentages(filing, got)
    x = tfx.fx(got, tfx.geography(filing, got))
    lev = tle.leverage([got, *earlier], one_filing=one_filing)
    exact = {("funding", n): _raw(v) for n, v in f.figures.items()} | {
        ("rates", n): _raw(v) for n, v in r.figures.items()
    }
    exact |= {("rates", f"info_{local}"): str(v) for local, v in shares}
    exact |= {("fx", n): _raw(v) for n, v in x.figures.items()} | {
        ("leverage", n): _raw(v) for n, v in lev.figures.items()
    }
    yearly = {(fy, n): _raw(v) for fy, figs in lev.years for n, v in figs.items()}
    parts = (
        ("funding", tfu.csv_rows(cik, name, got, f)),
        ("rates", tra.csv_rows(cik, name, got, r, shares)),
        ("fx", tfx.csv_rows(cik, name, got, x)),
        ("leverage", tle.csv_rows(cik, name, [got, *earlier], lev)),
    )
    out = []
    for tool, rows in parts:
        for row in rows:
            fig = row["figure"]
            if tool == "leverage" and (row["fiscal_year_end"], fig) in yearly and fig not in lev.figures:
                raw = yearly[(row["fiscal_year_end"], fig)]
            else:
                raw = exact.get((tool, fig))
            if raw is None:
                raise ValueError(f"{tool} {fig}: no unrounded value")
            out.append(
                {
                    "tool": tool,
                    **{k: row.get(k, "") for k in CSV_FIELDS if k not in ("tool", "unit", "value_unrounded")},
                    "unit": unit(tool, fig),
                    "value_unrounded": raw,
                }
            )
    return [{k: o[k] for k in CSV_FIELDS} for o in out]


def headline(rows: list[dict[str, str]]) -> dict[tuple[str, str], dict[str, str]]:
    """The headline rows by (tool, figure); each headline figure occurs once per issuer (the latest year's)."""
    wanted = {(t, f) for t, f, _, _ in HEADLINE}
    return {(r["tool"], r["figure"]): r for r in rows if (r["tool"], r["figure"]) in wanted}


# The Hershey cross-check (QQQ3, QQQ4). Each check is an equation: the sum of signed treasury measures equals the sum
# of signed M3 terms, where a term is an M1 history line ("line") or an M3 credit component ("component", from
# credit.metrics.components). Rounding rule: the residual may not exceed the sum of each treasury fact's half unit
# plus M3's half unit (500 USD, $ millions to three decimals) for every M1 line behind the M3 side.
@dataclass(frozen=True)
class Check:
    name: str
    treasury: tuple[tuple[str, int], ...]
    m3: tuple[tuple[str, str, int], ...]  # (kind, name, sign)
    note: str = ""


def _one(measure, line, sign=1, note=""):
    return Check(measure, ((measure, 1),), (("line", line, sign),), note)


DEBT = (
    ("short_term_borrowings", 1),
    ("current_long_term_debt_and_leases", 1),
    ("long_term_debt_and_leases_noncurrent", 1),
)
CHECKS = (
    _one("revenue", "revenue"),
    _one("operating_income", "operating_income"),
    _one("depreciation_and_amortization", "d_and_a"),
    _one("short_term_borrowings", "short_term_debt"),
    _one("current_long_term_debt_and_leases", "current_ltd", note="both include finance leases, as presented"),
    _one("long_term_debt_and_leases_noncurrent", "long_term_debt", note="both include finance leases, as presented"),
    _one(
        "cash_including_restricted",
        "cash",
        note="M3's cash is the statement's total including restricted cash; treasury never counts it as usable (D-150)",
    ),
    _one("interest_expense_net", "interest_net", note="net interest to net interest"),
    _one("cfo", "cfo"),
    _one("capex", "capex", -1, "M3 shows the outflow negative"),
    _one("dividends_common", "dividends", -1, "M3 shows the outflow negative"),
    Check(
        "ebitda",
        (("operating_income", 1), ("depreciation_and_amortization", 1)),
        (("component", "ebitda", 1),),
        "operating income + D&A, as both define it",
    ),
    Check("total_debt", DEBT, (("component", "total_debt", 1),), "short-term + current + long-term, leases included"),
    Check(
        "net_debt_restricted_inclusive",
        (*DEBT, ("cash_including_restricted", -1)),
        (("component", "net_debt", 1),),
        "M3 nets cash including restricted cash; same scope here, not treasury's usable-cash net debt",
    ),
    Check(
        "net_interest",
        (("interest_expense_net", -1),),
        (("component", "net_interest", 1),),
        "M3 shows net interest cost positive",
    ),
    Check("fcf", (("cfo", 1), ("capex", -1)), (("component", "fcf", 1),), "CFO - capex"),
)
COMPONENT_LINES = {"ebitda": 2, "total_debt": 3, "net_debt": 4, "net_interest": 1, "fcf": 2, "cash": 1}
M3_HALF_UNIT = Decimal("500")
STATEMENTS = ("IS", "BS", "CF")


@dataclass(frozen=True)
class Compared:
    name: str
    treasury: Decimal | None
    m3: Decimal | None
    passed: bool
    note: str
    equation: str


def _equation(c: Check) -> str:
    left = " ".join(f"{'+' if s > 0 else '-'} {m}" for m, s in c.treasury).lstrip("+ ")
    right = " ".join(f"{'+' if s > 0 else '-'} M3 {k} {n}" for k, n, s in c.m3).lstrip("+ ")
    return f"{left} = {right}"


def cross_check(got: Extract, m3_line, m3_component, accessions: dict[str, str]) -> list[Compared]:
    """Every CHECKS equation, unrounded. ``m3_line(name)`` and ``m3_component(name)`` give $ millions or None;
    ``accessions`` maps each M1 statement to the filing it came from, which must be the treasury extract's."""
    other = {s: a for s, a in accessions.items() if a != got.accession}
    missing = [s for s in STATEMENTS if s not in accessions]
    out = []
    for c in CHECKS:
        eq = _equation(c)
        if other or missing:
            why = "; ".join(
                [f"M1 {s} from {a}, not {got.accession}" for s, a in sorted(other.items())]
                + [f"no M1 {s} accession" for s in missing]
            )
            out.append(Compared(c.name, None, None, False, why, eq))
            continue
        total, tol, why = Decimal(0), Decimal(0), []
        for measure, sign in c.treasury:
            v = got.get(measure)
            if v is None or v.status not in ("reported", "off_statement") or v.value is None:
                why.append(f"{measure}: {v.status if v else 'missing'}")
                continue
            total += sign * v.value
            tol += Decimal(10) ** -v.decimals / 2 if v.decimals is not None else 0
        m3, lines = Decimal(0), 0
        for kind, name, sign in c.m3:
            got_m3 = m3_line(name) if kind == "line" else m3_component(name)
            if got_m3 is None:
                why.append(f"M3 {kind} {name}: missing")
                continue
            m3 += sign * Decimal(str(got_m3)) * 1_000_000
            lines += 1 if kind == "line" else COMPONENT_LINES[name]
        if why:
            out.append(Compared(c.name, None, None, False, "; ".join(why), eq))
            continue
        tol += M3_HALF_UNIT * lines
        ok = abs(total - m3) <= tol
        out.append(Compared(c.name, total, m3, ok, c.note if ok else f"residual {total - m3} beyond {tol}", eq))
    return out
