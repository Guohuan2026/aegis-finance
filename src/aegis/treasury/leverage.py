"""Own-history target leverage and signed net-debt headroom (M4 slice 4e; Codex KKK, PPP; D-153).

Each fiscal year is measured from its own 10-K as filed (the latest usable at the as-of date and the two before,
from the gate's own zips): that 10-K's latest year-end balance sheet and that year's flows. Only ``reported`` and
``off_statement`` values are used. A year that cannot be measured is kept, with its reason.

* EBITDA = operating income + depreciation and amortization (the cash flow measure), no adjustments.
* Net debt (PPP2) = carrying amounts of debt, current and noncurrent, with one lease scope - usable cash
  (unrestricted cash and short-term investments; restricted cash never). Current = short-term borrowings (commercial
  paper only as its own line beside them, or standing in for them) + current maturities in the same lease scope as
  the noncurrent debt; or the statement's single ``DebtCurrent`` line (scope unverified, a labelled proxy). A line
  that is absent is never counted as zero: the year is unavailable. Scheduled principal is not used here.
* Comparability (PPP1): each newer 10-K's prior-year comparatives are checked against the older 10-K's own figures;
  a difference beyond rounding, or a figure usable in one and not the other, is a break that withholds the median.
* The own median of net debt / EBITDA needs three distinct, available, comparable years with positive EBITDA.
* Targets: the median -1.0, -0.5, 0, +0.5 and +1.0x (negative targets kept). Signed net-debt headroom = target x
  latest EBITDA - latest net debt; positive means net debt could rise that much, not that it can be borrowed
  (borrowing and keeping the cash leaves net debt unchanged). Free cash flow less dividends (CFO - capex -
  dividends) is shown beside it, never added.

An own-history target: not a rating, a recommendation or a covenant.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from itertools import pairwise

from aegis.treasury import funding as tfu
from aegis.treasury.inputs import ON_STATEMENT, Extract

STEPS = (Decimal("-1.0"), Decimal("-0.5"), Decimal("0"), Decimal("0.5"), Decimal("1.0"))
YEARS = 3
LABEL = "own-history target leverage: not a rating, a recommendation or a covenant; modelled from filed figures"


@dataclass
class Leverage:
    figures: dict[str, tfu.Figure] = field(default_factory=dict)
    years: list[tuple[str, dict[str, tfu.Figure]]] = field(default_factory=list)  # (fiscal year end, figures)

    def __getitem__(self, name: str) -> tfu.Figure:
        return self.figures[name]

    def add(self, f: tfu.Figure) -> tfu.Figure:
        self.figures[f.name] = f
        return f


def _get(got: Extract, measure: str, name: str) -> tfu.Figure:
    v = got.get(measure)
    if tfu._usable(v):
        return tfu.Figure(name, v.value, source=tfu._src(v))
    return tfu.Figure(name, None, why=tfu._why(v, measure))


def _need(got: Extract, measure: str) -> tuple[Decimal | None, str]:
    """A usable value with its source, or None with the reason (absent is never zero here)."""
    v = got.get(measure)
    if tfu._usable(v):
        return v.value, tfu._src(v)
    return None, tfu._why(v, measure)


def debt_carrying(got: Extract) -> tuple[tfu.Figure, tfu.Figure]:
    """Current and noncurrent debt at carrying amounts in one lease scope (PPP2); unavailable when unresolved."""
    exact, leases = got.get("long_term_debt_noncurrent"), got.get("long_term_debt_and_leases_noncurrent")
    if tfu._usable(exact):
        noncurrent = tfu.Figure("long_term_debt", exact.value, source=f"{tfu._src(exact)} (excluding finance leases)")
        maturities, scope = "current_long_term_debt", "excluding finance leases"
    elif tfu._usable(leases):
        noncurrent = tfu.Figure("long_term_debt", leases.value,
                                source=f"{tfu._src(leases)} (including finance leases)")  # fmt: skip
        maturities, scope = "current_long_term_debt_and_leases", "including finance leases"
    else:
        why = (
            f"{tfu._why(exact, 'long_term_debt_noncurrent')}; "
            f"{tfu._why(leases, 'long_term_debt_and_leases_noncurrent')}"
        )
        return tfu.Figure("current_debt", None, why="noncurrent debt unavailable"), tfu.Figure(
            "long_term_debt", None, why=why)  # fmt: skip
    line = got.get("debt_current")
    if line is not None and line.status in ON_STATEMENT:
        current = tfu.Figure("current_debt", line.value, source=f"{tfu._src(line)}: the statement's single "
                             "current-debt line (carrying value; lease scope unverified)", proxy=True)  # fmt: skip
        return current, noncurrent
    stb, cp = got.get("short_term_borrowings"), got.get("commercial_paper")
    parts, why = [], []
    if tfu._usable(stb):
        parts.append((stb.value, tfu._src(stb)))
        if cp is not None and cp.status in ON_STATEMENT and stb.status in ON_STATEMENT:
            parts.append((cp.value, f"{tfu._src(cp)} (its own line)"))
    elif cp is not None and cp.status in ON_STATEMENT:
        parts.append((cp.value, f"{tfu._src(cp)}: the statement's short-term line"))
    else:
        why.append(tfu._why(stb, "short_term_borrowings"))
    value, src = _need(got, maturities)
    if value is None:
        why.append(f"{src} (current maturities {scope})")
    else:
        parts.append((value, f"{src} (current maturities {scope})"))
    if why:
        return tfu.Figure("current_debt", None, why="; ".join(why)), noncurrent
    return tfu.Figure("current_debt", sum((v for v, _ in parts), Decimal(0)),
                      source="; ".join(s for _, s in parts)), noncurrent  # fmt: skip


def year(got: Extract) -> dict[str, tfu.Figure]:
    """One fiscal year from its own 10-K: EBITDA, net debt and their ratio."""
    out: dict[str, tfu.Figure] = {}
    ebit = out["operating_income"] = _get(got, "operating_income", "operating_income")
    da = out["depreciation_and_amortization"] = _get(got, "depreciation_and_amortization",
                                                     "depreciation_and_amortization")  # fmt: skip
    if ebit.available and da.available:
        out["ebitda"] = tfu.Figure("ebitda", ebit.value + da.value, source="operating income + D&A")
    else:
        out["ebitda"] = tfu.Figure("ebitda", None, why=ebit.why or da.why)
    due, lt = debt_carrying(got)
    out["current_debt"], out["long_term_debt"] = due, lt
    cash, _ = tfu.usable_cash(got)
    out["usable_cash"] = cash
    parts = (due, lt, cash)
    if all(p.available for p in parts):
        out["net_debt"] = tfu.Figure("net_debt", due.value + lt.value - cash.value,
                                     source="current debt + long-term debt - usable cash (carrying amounts)",
                                     proxy=due.proxy or lt.proxy)  # fmt: skip
    else:
        out["net_debt"] = tfu.Figure("net_debt", None,
                                     why="; ".join(f"{p.name}: {p.why}" for p in parts if not p.available))  # fmt: skip
    ebitda, net = out["ebitda"], out["net_debt"]
    if ebitda.available and net.available and ebitda.value > 0:
        out["ratio"] = tfu.Figure("ratio", net.value / ebitda.value, source="net debt / EBITDA", proxy=net.proxy)
    else:
        out["ratio"] = tfu.Figure("ratio", None, why=net.why or ebitda.why or "EBITDA is not positive")
    return out


def _median(values: list[Decimal]) -> Decimal:
    s = sorted(values)
    mid = len(s) // 2
    return s[mid] if len(s) % 2 else (s[mid - 1] + s[mid]) / 2


COMPARED = ("operating_income", "depreciation_and_amortization", "long_term_debt_noncurrent",
            "long_term_debt_and_leases_noncurrent", "short_term_borrowings", "commercial_paper",
            "current_long_term_debt", "current_long_term_debt_and_leases", "debt_current", "cash",
            "short_term_investments")  # fmt: skip


def _half_unit(decimals: int | None) -> Decimal:
    return Decimal(0) if decimals is None else Decimal(10) ** -decimals / 2


def breaks(newer: Extract, older: Extract) -> list[str]:
    """Where the newer 10-K's prior-year comparatives differ from the older 10-K's own figures (PPP1)."""
    found = []
    for m in COMPARED:
        then, own = newer.get(m, -1), older.get(m, 0)
        used_then, used_own = tfu._usable(then), tfu._usable(own)
        if used_then and used_own:
            if abs(then.value - own.value) > _half_unit(then.decimals) + _half_unit(own.decimals):
                found.append(f"{m}: {older.fiscal_year_end} filed {own.value}, shown {then.value} in the "
                             f"{newer.fiscal_year_end} 10-K")  # fmt: skip
        elif used_then != used_own:
            found.append(f"{m}: usable in only one of the {older.fiscal_year_end} and {newer.fiscal_year_end} 10-Ks")
    return found


def leverage(extracts: list[Extract], one_filing: bool = False) -> Leverage:
    """From the 10-Ks newest first: each year's figures, comparability, the own median, targets and headroom (PPP)."""
    out = Leverage()
    distinct, seen = [], set()
    for got in extracts:
        if got.fiscal_year_end not in seen:
            seen.add(got.fiscal_year_end)
            distinct.append(got)
    out.years = [(str(g.fiscal_year_end), year(g)) for g in distinct]
    found = [b for newer, older in pairwise(distinct[:YEARS]) for b in breaks(newer, older)]
    out.add(tfu.Figure("comparability", None if found else Decimal(len(distinct)),
                       source="" if found else "no break between consecutive 10-Ks",
                       why="; ".join(found)))  # fmt: skip
    ratios = [y["ratio"] for _, y in out.years[:YEARS]]
    if one_filing:
        why = "suppressed: one 10-K verifies one year only (PPP5)"
    elif len(distinct) < YEARS:
        why = f"{len(distinct)} of {YEARS} fiscal years' 10-Ks usable"
    elif not all(r.available for r in ratios):
        why = "; ".join(f"{fy}: {y['ratio'].why}" for fy, y in out.years[:YEARS] if not y["ratio"].available)
    elif found:
        why = "comparability break: " + "; ".join(found)
    else:
        why = ""
    if why:
        median = out.add(tfu.Figure("median_ratio", None, why=why))
    else:
        median = out.add(tfu.Figure("median_ratio", _median([r.value for r in ratios]),
                                    source=f"median of {', '.join(fy for fy, _ in out.years[:YEARS])}",
                                    proxy=any(r.proxy for r in ratios)))  # fmt: skip
    latest = out.years[0][1] if out.years else {}
    ebitda, net = latest.get("ebitda"), latest.get("net_debt")
    for step in STEPS:
        tag = f"{'+' if step >= 0 else '-'}{abs(step):.1f}x"
        if median.available:
            target = out.add(tfu.Figure(f"target_{tag}", median.value + step, source=f"own median {tag}",
                                        proxy=median.proxy))  # fmt: skip
        else:
            target = out.add(tfu.Figure(f"target_{tag}", None, why=median.why))
        if target.available and ebitda is not None and ebitda.available and net is not None and net.available:
            out.add(tfu.Figure(f"net_debt_headroom_{tag}", target.value * ebitda.value - net.value,
                               source="target x latest EBITDA - latest net debt: signed net-debt headroom, not "
                               "borrowing capacity", proxy=target.proxy or net.proxy))  # fmt: skip
        else:
            why = target.why or (ebitda.why if ebitda is not None else "") or (net.why if net is not None else "")
            out.add(tfu.Figure(f"net_debt_headroom_{tag}", None, why=why or "no latest year"))
    if distinct:
        got = distinct[0]
        cfo, capex, divs = tfu._flow(got, "cfo", "cfo"), tfu._flow(got, "capex", "capex"), tfu.dividends(got)
        if all(p.available for p in (cfo, capex, divs)):
            out.add(tfu.Figure("fcf_less_dividends", cfo.value - capex.value - divs.value,
                               source="CFO - capex - dividends (latest year), shown apart and never added",
                               proxy=divs.proxy))  # fmt: skip
        else:
            out.add(tfu.Figure("fcf_less_dividends", None, why="; ".join(
                f"{p.name}: {p.why}" for p in (cfo, capex, divs) if not p.available)))  # fmt: skip
    return out


CSV_FIELDS = ["cik", "name", "accession", "fiscal_year_end", "map_sha256", "label", "figure", "value", "available",
              "proxy", "source", "why"]  # fmt: skip


def csv_rows(cik: int, name: str, extracts: list[Extract], lev: Leverage) -> list[dict[str, str]]:
    """One row per yearly figure (with its own 10-K) and per summary figure (the latest 10-K); PPP5."""
    by_fy = {str(g.fiscal_year_end): g for g in extracts}

    def row(got: Extract, fy: str, x: tfu.Figure) -> dict[str, str]:
        value = "" if x.value is None else str(round(x.value, 4 if "ratio" in x.name or "target" in x.name else 0))
        return {"cik": str(cik), "name": name, "accession": got.accession, "fiscal_year_end": fy,
                "map_sha256": got.map_sha256, "label": LABEL, "figure": x.name, "value": value,
                "available": "yes" if x.available else "no", "proxy": "yes" if x.proxy else "", "source": x.source,
                "why": x.why}  # fmt: skip

    rows = [row(by_fy[fy], fy, x) for fy, figures in lev.years for x in figures.values()]
    if extracts:
        rows += [row(extracts[0], str(extracts[0].fiscal_year_end), x) for x in lev.figures.values()]
    return rows
