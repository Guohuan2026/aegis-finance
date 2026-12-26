"""Interest-rate shocks on debt refinanced within a year (M4 slice 4c; Codex KKK, NNN; D-151).

The year-end balances of a slice-4a ``Extract`` are taken, without overlap, from ``funding.debt_split`` (D-150):

* **refinancing** (NNN2): all debt due within twelve months, refinanced at the shocked rate: its rollover part
  (short-term borrowings and commercial paper) and its current maturities (scheduled principal first) are shown
  apart; a ``DebtCurrent`` proxy, when that is all the statement allows, is one labelled bucket, never split;
* **floating outside that bucket** (NNN1 C): only with instrument-level evidence (principal and variable terms
  matched on the same instrument and date). That matching is not built, so it is unavailable for every issuer and
  every result is labelled partial; tagged variable-rate percentages are shown apart, as information only.

Each shock is a full pass-through, full-year effect on constant year-end balances, pre-tax, assuming 100% rollover
and no hedges, floors or timing within the year (NNN3): a sensitivity, not a forecast. Interest income on usable
cash is shown apart under the same pass-through assumption, never netted (NNN4).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from aegis.treasury import funding as tfu
from aegis.treasury.inputs import Extract

SHOCKS_BP = (100, 200, 300, -100)
LABEL = ("constant year-end balances, full pass-through, 100% rollover, annualized, pre-tax; no hedges, floors or "
         "timing; a sensitivity, not a forecast")  # fmt: skip
NOT_MEASURED = ("floating-rate debt outside the twelve-month bucket (term loans, drawn revolvers, notes swapped to "
                "floating) is unavailable: instrument-level matching of principal and variable terms is not "
                "built")  # fmt: skip
PARTIAL = "partial: floating-rate debt outside the twelve-month bucket is unavailable"
PERCENT_CONCEPTS = (
    "ShortTermDebtPercentageBearingVariableInterestRate",
    "LongTermDebtPercentageBearingVariableInterestRate",
    "VariableRateDebtAsPercentageOfLongTermDebtGross",
    "DebtPercentageBearingVariableInterestRate",
)


@dataclass
class Rates:
    """The 4c figures for one issuer: exposure buckets, base interest, and each shock's effect."""

    figures: dict[str, tfu.Figure] = field(default_factory=dict)

    def __getitem__(self, name: str) -> tfu.Figure:
        return self.figures[name]

    def add(self, f: tfu.Figure) -> tfu.Figure:
        self.figures[f.name] = f
        return f


def _bp(shock: int) -> str:
    return f"{'+' if shock > 0 else '-'}{abs(shock)}bp"


def base_interest(got: Extract) -> tfu.Figure:
    """The latest fiscal year's interest expense (interest_expense, else interest_expense_debt, labelled)."""
    for measure, proxy in (("interest_expense", False), ("interest_expense_debt", True)):
        v = got.get(measure)
        if tfu._usable(v):
            src = tfu._src(v) + (": interest on debt only" if proxy else "")
            return tfu.Figure("interest_expense", v.value, source=src, proxy=proxy)
    v = got.get("interest_expense")
    return tfu.Figure("interest_expense", None, why=tfu._why(v, "interest_expense"))


def percentages(filing, got: Extract) -> list[tuple[str, Decimal]]:
    """Tagged variable-rate shares of debt at the fiscal year end, undimensioned, the filer's own: information only."""
    found = []
    for fact in filing.facts:
        local = fact.concept.split(":")[-1]
        if (local in PERCENT_CONCEPTS and not fact.dims and fact.value is not None and fact.start is None
                and fact.end == got.fiscal_year_end and (not got.entity or fact.entity == got.entity)):  # fmt: skip
            found.append((local, fact.value))
    return sorted(set(found))


def rates(got: Extract) -> Rates:
    out = Rates()
    split = tfu.debt_split(got)
    if "short" in split:
        rollover = out.add(tfu.Figure("rollover", split["short"].value, source=split["short"].source))
        maturities = out.add(tfu.Figure("current_maturities", split["maturities"].value,
                                        source=split["maturities"].source))  # fmt: skip
        refinancing = out.add(tfu.Figure("refinancing", rollover.value + maturities.value,
                                         source="rollover + current maturities: all debt due within twelve "
                                         "months"))  # fmt: skip
    else:
        one = next(iter(split.values()))
        why = "the current debt is one DebtCurrent figure and cannot be split" if one.available else one.why
        out.add(tfu.Figure("rollover", None, why=why))
        out.add(tfu.Figure("current_maturities", None, why=why))
        refinancing = out.add(tfu.Figure("refinancing", one.value, source=one.source and f"{one.source}; not split",
                                         why=one.why, proxy=one.proxy))  # fmt: skip
    out.add(tfu.Figure("floating_outside", None, why=NOT_MEASURED))
    interest = out.add(base_interest(got))
    ebit = got.get("operating_income")
    ebit = (tfu.Figure("operating_income", ebit.value, source=tfu._src(ebit)) if tfu._usable(ebit) else
            tfu.Figure("operating_income", None, why=tfu._why(ebit, "operating_income")))  # fmt: skip
    out.add(ebit)
    cash, _ = tfu.usable_cash(got)
    out.add(cash)
    if ebit.available and interest.available and interest.value > 0:
        out.add(tfu.Figure("cover_base", ebit.value / interest.value, source="operating income / interest expense",
                           proxy=interest.proxy))  # fmt: skip
    else:
        out.add(tfu.Figure("cover_base", None, why=ebit.why or interest.why or "interest expense is not positive"))
    for shock in SHOCKS_BP:
        bp = _bp(shock)
        rate = Decimal(shock) / Decimal(10_000)
        if refinancing.available:
            change = out.add(tfu.Figure(f"change_{bp}", refinancing.value * rate or Decimal(0),
                                        source=f"refinancing x {bp}; {PARTIAL}", proxy=refinancing.proxy))  # fmt: skip
        else:
            change = out.add(tfu.Figure(f"change_{bp}", None, why=refinancing.why))
        if change.available and interest.available:
            shocked = out.add(tfu.Figure(f"interest_{bp}", interest.value + change.value,
                                         source=f"interest expense + change at {bp}; {PARTIAL}",
                                         proxy=interest.proxy or change.proxy))  # fmt: skip
        else:
            shocked = out.add(tfu.Figure(f"interest_{bp}", None, why=change.why or interest.why))
        if shocked.available and ebit.available and shocked.value > 0:
            out.add(tfu.Figure(f"cover_{bp}", ebit.value / shocked.value,
                               source=f"operating income / interest at {bp}; {PARTIAL}",
                               proxy=shocked.proxy))  # fmt: skip
        else:
            out.add(tfu.Figure(f"cover_{bp}", None, why=shocked.why or ebit.why or "shocked interest is not positive"))
        if cash.available:
            out.add(tfu.Figure(f"cash_offset_{bp}", cash.value * rate or Decimal(0),
                               source=f"usable cash x {bp}, full pass-through; shown apart, not netted"))  # fmt: skip
        else:
            out.add(tfu.Figure(f"cash_offset_{bp}", None, why=cash.why))
    return out


BUCKET = {
    "rollover": "refinancing: rollover part",
    "current_maturities": "refinancing: current maturities",
    "refinancing": "refinancing (all debt due within twelve months)",
    "floating_outside": "floating outside",
}
OVERLAP = {
    "rollover": "inside refinancing",
    "current_maturities": "inside refinancing",
    "refinancing": "counted once",
    "floating_outside": "would be outside refinancing only",
}


CSV_FIELDS = ["cik", "name", "accession", "fiscal_year_end", "map_sha256", "label", "figure", "bucket", "overlap",
              "scope", "value", "available", "proxy", "source", "why"]  # fmt: skip


def _scope(name: str) -> str:
    return PARTIAL if name.startswith(("change_", "interest_", "cover_")) and name != "interest_expense" else ""


def csv_rows(cik: int, name: str, got: Extract, r: Rates, shares: list | None = None) -> list[dict[str, str]]:
    """One row per figure with bucket, overlap treatment, scope, availability, source, proxy and reason (NNN5);
    tagged variable-rate percentages follow as information rows."""
    info = [
        {
            "cik": str(cik),
            "name": name,
            "accession": got.accession,
            "fiscal_year_end": str(got.fiscal_year_end),
            "map_sha256": got.map_sha256,
            "label": LABEL,
            "figure": f"info_{local}",
            "bucket": "",
            "overlap": "",
            "scope": "information only",
            "value": str(v),
            "available": "yes",
            "proxy": "",
            "source": f"us-gaap or filer concept {local}, undimensioned, at the fiscal year end",
            "why": "",
        }
        for local, v in shares or []
    ]
    return [{"cik": str(cik), "name": name, "accession": got.accession, "fiscal_year_end": str(got.fiscal_year_end),
             "map_sha256": got.map_sha256, "label": LABEL, "figure": x.name, "bucket": BUCKET.get(x.name, ""),
             "overlap": OVERLAP.get(x.name, ""), "scope": _scope(x.name),
             "value": "" if x.value is None else str(round(x.value, 4 if x.name.startswith("cover") else 0)),
             "available": "yes" if x.available else "no", "proxy": "yes" if x.proxy else "", "source": x.source,
             "why": x.why} for x in r.figures.values()] + info  # fmt: skip
