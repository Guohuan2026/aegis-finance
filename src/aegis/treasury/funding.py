"""Cash conversion cycle and the fiscal-year-end no-rollover funding stress (M4 slice 4b; Codex KKK, MMM; D-150).

Everything here is read from a slice-4a ``Extract``: only ``reported`` and ``off_statement`` values are used, and
every figure carries how it was found, so a gap stays a gap. These are modelled estimates from filed figures for
one fiscal year, never a rating, advice or a compliance conclusion.

* Cash conversion cycle (MMM1 B): DSO, DIO and DPO from the average of the two balance sheet dates and the fiscal
  year's actual days; exact measures only. Any part unavailable, including inventory ``absent`` (no separate line
  proves no inventory), leaves the cycle unavailable; DSO less DPO is shown on its own when both exist.
* Debt due within twelve months (MMM2 A amended): one non-overlapping decomposition (short-term borrowings,
  commercial paper only when it is its own line beside them, and current maturities, scheduled principal first),
  or a presented ``DebtCurrent`` line alone as a labelled proxy; anything unresolved is unavailable.
* Usable cash (MMM3 B amended): unrestricted cash plus short-term investments, counted once; cash that includes
  restricted cash is only an upper-bound sensitivity and can never show that there is no gap.
* Funding need (MMM4 A amended): debt due + capital expenditure - operating cash flow (the fiscal year as a run
  rate), then + dividends; buybacks are excluded. Shortfall = max(0, need - usable cash); coverage only for a
  positive need; a need of zero or less is "run-rate self-funded".
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from aegis.treasury.inputs import ON_STATEMENT, USABLE, Extract, Value

STRESS = "fiscal-year-end no-rollover stress"


@dataclass(frozen=True)
class Figure:
    """One derived figure: its value (None when unavailable), how it was found, and why when unavailable."""

    name: str
    value: Decimal | None
    source: str = ""
    why: str = ""
    proxy: bool = False

    @property
    def available(self) -> bool:
        return self.value is not None


@dataclass
class Funding:
    """The 4b figures for one issuer's latest fiscal year."""

    figures: dict[str, Figure] = field(default_factory=dict)

    def __getitem__(self, name: str) -> Figure:
        return self.figures[name]

    def add(self, f: Figure) -> Figure:
        self.figures[f.name] = f
        return f


def _v(got: Extract, measure: str, offset: int = 0) -> Value | None:
    return got.get(measure, offset)


def _usable(v: Value | None) -> bool:
    return v is not None and v.status in USABLE and v.value is not None


def _src(v: Value) -> str:
    where = "debt note" if v.measure.startswith("maturity_") else (
        "statement" if v.status in ON_STATEMENT else "note")  # fmt: skip
    names = " + ".join(c.split(":")[-1] for c in v.concept.split(" + "))  # every part of a summed issuer row
    return f"{v.measure} ({names}, {where}, {v.end})"


def _why(v: Value | None, measure: str) -> str:
    if v is None:
        return f"{measure}: no value for the period"
    return f"{measure}: {v.status}" + (f" ({v.detail})" if v.detail else "")


def fiscal_days(got: Extract) -> int | None:
    """The latest fiscal year's actual days, from the revenue or cost of sales period."""
    for m in ("revenue", "cost_of_sales", "cfo"):
        v = _v(got, m)
        if v is not None and v.start is not None and v.end is not None:
            return (v.end - v.start).days + 1
    return None


def _days(name: str, got: Extract, balance: str, flow: str, days: int | None) -> Figure:
    now, prior, base = _v(got, balance, 0), _v(got, balance, -1), _v(got, flow, 0)
    for v, m in ((now, balance), (prior, f"{balance} (prior year end)"), (base, flow)):
        if not _usable(v):
            return Figure(name, None, why=_why(v, m))
    if days is None:
        return Figure(name, None, why="the fiscal year's days are unknown")
    if base.value <= 0:
        return Figure(name, None, why=f"{flow} is not positive")
    average = (now.value + prior.value) / 2
    return Figure(name, average / base.value * days,
                  source=f"average of {_src(now)} and {prior.end} / {_src(base)} x {days} days")  # fmt: skip


def cash_cycle(got: Extract, out: Funding) -> None:
    days = fiscal_days(got)
    dso = out.add(_days("dso", got, "receivables", "revenue", days))
    dio = out.add(_days("dio", got, "inventory", "cost_of_sales", days))
    dpo = out.add(_days("dpo", got, "payables", "cost_of_sales", days))
    parts = (dso, dio, dpo)
    if all(p.available for p in parts):
        out.add(Figure("ccc", dso.value + dio.value - dpo.value, source="DSO + DIO - DPO"))
    else:
        out.add(Figure("ccc", None, why="; ".join(f"{p.name.upper()} unavailable: {p.why}" for p in parts
                                                     if not p.available)))  # fmt: skip
    if dso.available and dpo.available:
        out.add(Figure("dso_less_dpo", dso.value - dpo.value, source="DSO - DPO, without inventory"))
    else:
        out.add(Figure("dso_less_dpo", None, why="DSO or DPO unavailable"))


def _resolved(v: Value | None) -> bool:
    """Usable, or confirmed as no separate line (counted as none, labelled)."""
    return _usable(v) or (v is not None and v.status == "absent")


def debt_split(got: Extract) -> dict[str, Figure]:
    """Debt due within twelve months in its non-overlapping parts (MMM2): {"short", "maturities"} when the
    decomposition resolves, else {"current"} (the DebtCurrent line or fact, a labelled proxy that cannot be split),
    else {"unresolved"} (value None, with the reasons)."""
    current = _v(got, "debt_current")
    if current is not None and current.status in ON_STATEMENT:
        return {"current": Figure("current_debt", current.value, source=f"{_src(current)}: the statement's single "
                                  "current-debt line (carrying value; may include leases and commercial paper)",
                                  proxy=True)}  # fmt: skip
    stb, cp = _v(got, "short_term_borrowings"), _v(got, "commercial_paper")
    sched, cltd, leases = _v(got, "maturity_year_1"), _v(got, "current_long_term_debt"), _v(
        got, "current_long_term_debt_and_leases")  # fmt: skip
    short, maturities, unresolved = [], [], []
    # short-term borrowings and commercial paper
    if _usable(stb):
        short.append((stb.value, _src(stb)))
        if cp is not None and cp.status in ON_STATEMENT and stb.status in ON_STATEMENT:
            short.append((cp.value, f"{_src(cp)} (its own line beside short-term borrowings)"))
        elif _usable(cp):
            short.append((Decimal(0), f"commercial paper {cp.value} not added: not a separate statement line, "
                                      "taken as inside short-term borrowings"))  # fmt: skip
    elif cp is not None and cp.status in ON_STATEMENT and stb is not None and stb.status in ("absent", "other_measure"):
        short.append((cp.value, f"{_src(cp)}: the statement's short-term line"))  # no short-term borrowings line
    elif stb is not None and stb.status == "absent":
        if cp is None or cp.status == "absent":
            short.append((Decimal(0), "no short-term borrowings line (none counted; zero not proven)"))
        else:
            unresolved.append(_why(cp, "commercial_paper"))
    else:
        unresolved.append(_why(stb, "short_term_borrowings"))
    # current maturities: scheduled principal first, then carrying value, then including finance leases
    if _usable(sched):
        maturities.append((sched.value, f"{_src(sched)}: scheduled principal"))
    elif _usable(cltd):
        maturities.append((cltd.value, f"{_src(cltd)}: carrying value"))
    elif _usable(leases):
        maturities.append((leases.value, f"{_src(leases)}: carrying value, includes finance leases"))
    elif _resolved(cltd) and _resolved(leases):
        maturities.append((Decimal(0), "no current-maturities line (none counted; zero not proven)"))
    else:
        unresolved.append(_why(cltd, "current_long_term_debt"))
    if not unresolved:
        return {name: Figure(name, sum((v for v, _ in parts), Decimal(0)), source="; ".join(s for _, s in parts))
                for name, parts in (("short", short), ("maturities", maturities))}  # fmt: skip
    if _usable(current):
        return {"current": Figure("current_debt", current.value, source=f"{_src(current)}: DebtCurrent alone, the "
                                  f"decomposition being unresolved ({'; '.join(unresolved)})", proxy=True)}  # fmt: skip
    return {"unresolved": Figure("current_debt", None, why="; ".join(unresolved))}


def debt_due(got: Extract) -> Figure:
    """Debt due within twelve months, from one non-overlapping decomposition or the DebtCurrent line (MMM2)."""
    split = debt_split(got)
    if "short" in split:
        short, mat = split["short"], split["maturities"]
        return Figure("debt_due_12m", short.value + mat.value, source=f"{short.source}; {mat.source}")
    one = next(iter(split.values()))
    return Figure("debt_due_12m", one.value, source=one.source, why=one.why, proxy=one.proxy)


def usable_cash(got: Extract) -> tuple[Figure, Figure]:
    """Unrestricted cash plus short-term investments once (MMM3), and the restricted-inclusive upper bound."""
    cash, sti, both = _v(got, "cash"), _v(got, "short_term_investments"), _v(got, "cash_and_short_term_investments")
    restricted = _v(got, "cash_including_restricted")
    if _usable(sti):
        sti_part, sti_src = sti.value, _src(sti)
    elif sti is not None and sti.status == "absent":
        sti_part, sti_src = Decimal(0), "no short-term investments line (none counted)"
    else:
        sti_part, sti_src = None, _why(sti, "short_term_investments")
    if _usable(cash) and sti_part is not None:
        main = Figure("usable_cash", cash.value + sti_part, source=f"{_src(cash)} + {sti_src}")
    elif _usable(both) and both.status in ON_STATEMENT:
        main = Figure("usable_cash", both.value, source=f"{_src(both)}: the statement's combined line")
    elif _usable(cash):
        main = Figure("usable_cash", cash.value, source=f"{_src(cash)}; short-term investments not counted ({sti_src})")
    else:
        main = Figure("usable_cash", None, why=_why(cash, "cash"))
    if _usable(restricted):
        upper = Figure("cash_upper_bound", restricted.value + (sti_part or Decimal(0)),
                       source=f"{_src(restricted)}" + (f" + {sti_src}" if sti_part else "") +
                       ": includes restricted cash, an upper bound only", proxy=True)  # fmt: skip
    else:
        upper = Figure("cash_upper_bound", main.value, source=main.source or "", why=main.why)
    return main, upper


def _flow(got: Extract, measure: str, name: str) -> Figure:
    v = _v(got, measure)
    if _usable(v):
        return Figure(name, v.value, source=_src(v))
    return Figure(name, None, why=_why(v, measure))


def dividends(got: Extract) -> Figure:
    total, common = _v(got, "dividends"), _v(got, "dividends_common")
    if _usable(total):
        return Figure("dividends", total.value, source=_src(total))
    if _usable(common):
        return Figure("dividends", common.value, source=f"{_src(common)}: common only (partial)", proxy=True)
    if (total is not None and total.status == "absent") and (common is None or common.status == "absent"):
        return Figure("dividends", Decimal(0), source="no dividend line (none counted; zero not proven)")
    return Figure("dividends", None, why=f"{_why(total, 'dividends')}; {_why(common, 'dividends_common')}")


def funding(got: Extract) -> Funding:
    """All 4b figures for one extract."""
    out = Funding()
    cash_cycle(got, out)
    debt = out.add(debt_due(got))
    capex = out.add(_flow(got, "capex", "capex"))
    cfo = out.add(_flow(got, "cfo", "cfo"))
    divs = out.add(dividends(got))
    cash, upper = usable_cash(got)
    out.add(cash)
    out.add(upper)
    parts = (debt, capex, cfo)
    if all(p.available for p in parts):
        before = out.add(Figure("need_before_dividends", debt.value + capex.value - cfo.value,
                                source="debt due + capex - CFO", proxy=any(p.proxy for p in parts)))  # fmt: skip
    else:
        before = out.add(Figure("need_before_dividends", None,
                                why="; ".join(f"{p.name}: {p.why}" for p in parts if not p.available)))  # fmt: skip
    if before.available and divs.available:
        after = out.add(Figure("need_after_dividends", before.value + divs.value,
                               source="need before dividends + dividends",
                               proxy=before.proxy or divs.proxy))  # open issue 13, D-218  # fmt: skip
    else:
        after = out.add(Figure("need_after_dividends", None,
                               why=before.why or f"dividends: {divs.why}"))  # fmt: skip
    for need, label in ((before, "before"), (after, "after")):
        _gap(out, need, cash, f"shortfall_{label}", f"coverage_{label}")
        _gap(out, need, upper, f"shortfall_{label}_upper_bound", None)
    return out


def _gap(out: Funding, need: Figure, cash: Figure, shortfall: str, coverage: str | None) -> None:
    if need.available and need.value <= 0:
        out.add(Figure(shortfall, Decimal(0), source="run-rate self-funded (need of zero or less)", proxy=need.proxy))
        if coverage:
            out.add(Figure(coverage, None, why="run-rate self-funded (need of zero or less)"))
        return
    if not (need.available and cash.available):
        why = need.why if not need.available else cash.why
        out.add(Figure(shortfall, None, why=why))
        if coverage:
            out.add(Figure(coverage, None, why=why))
        return
    out.add(Figure(shortfall, max(Decimal(0), need.value - cash.value), source=f"max(0, need - {cash.name})",
                   proxy=need.proxy or cash.proxy))  # fmt: skip
    if coverage:
        out.add(Figure(coverage, cash.value / need.value, source=f"{cash.name} / need", proxy=need.proxy or cash.proxy))


def self_funded(f: Funding, label: str) -> bool:
    need = f[f"need_{label}_dividends"]
    return need.available and need.value <= 0


CSV_FIELDS = ["cik", "name", "accession", "fiscal_year_end", "map_sha256", "stress", "figure", "value", "available",
              "proxy", "source", "why"]  # fmt: skip
DAYS = ("dso", "dio", "dpo", "ccc", "dso_less_dpo")
RATIOS = ("coverage_before", "coverage_after")


def csv_rows(cik: int, name: str, got: Extract, f: Funding) -> list[dict[str, str]]:
    """One row per figure, with its availability, source, proxy flag and the reason it is unavailable (MMM5)."""
    return [{"cik": str(cik), "name": name, "accession": got.accession, "fiscal_year_end": str(got.fiscal_year_end),
             "map_sha256": got.map_sha256, "stress": STRESS, "figure": x.name,
             "value": "" if x.value is None else str(round(x.value, 4 if x.name in DAYS + RATIOS else 0)),
             "available": "yes" if x.available else "no", "proxy": "yes" if x.proxy else "", "source": x.source,
             "why": x.why} for x in f.figures.values()]  # fmt: skip
