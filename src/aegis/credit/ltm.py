"""Credit metrics over the last twelve months (LTM) at an approved quarter end, and the bridge from LTM EBITDA to the
Section 5.03 covenant's pretax income (M3 increment 2, slice 2e; Codex KK1-KK5, D-073).

The four quarters come from `quarterly.four_quarters` with a cited map of their own (`data/curated/ltm_inputs.csv`,
KK1): the covenant map's anchor and tie-out rows repeated, plus operating profit, D&A, CFO, capex, other non-operating
income and interest paid. The covenant map and its reviewed bridge hash are not touched. Debt and cash are the same
10-Q's balance sheet at the quarter end, through the concept map (KK2). Only the six reported ratios are computed;
the lease-adjusted, Aegis-adjusted and CFADS families have no approved quarterly inputs and are not available.

Checks (KK3): every four-quarter check (alignment, basis, tie-outs), plus, in each filing column, operating profit -
net interest + other non-operating = pretax income within display rounding. A failed check withholds every ratio; an
unapproved period end refuses the request (DD5); a basis check that could not be made prints "unchecked".

The covenant comparison (KK4) bridges LTM EBITDA to the covenant calculator's pretax income (PTI) in exact source
amounts: - D&A = operating profit; - net interest + other non-operating, + the operating identity's residual = pretax
income; + the net income identity's residual (net income + NCI + tax - pretax, the NCI treatment); + the covenant's
net interest (gross - capitalized - interest income); + the counted covenant adjustments. Every line is read from the
LTM map's own columns except the adjustments, so the tie to `covenants.covenant_test` checks two separate readings
of the same filings; both must also use the same filing columns.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

import duckdb

from aegis import debt
from aegis.credit import covenants, metrics, quarterly
from aegis.qa.checks import display_unit
from aegis.standardize import statements as st

INPUTS = Path("data/curated/ltm_inputs.csv")
MILLION = Decimal(1_000_000)
TIE_TOLERANCE = Decimal(500)  # $: half of the filings' $ thousands (0.0005 $m), KK4
WITHHELD = "withheld: a check fails"
OPERATING_TERMS = ((1, "operating_income"), (-1, "net_interest_expense"), (1, "other_nonoperating"))
BALANCE = ("short_term_debt", "current_ltd", "long_term_debt", "cash")
OPTIONAL_BALANCE = ("short_term_debt", "current_ltd")  # absent from a balance sheet: zero, as in history


@dataclass(frozen=True)
class Ltm:
    cik: int
    test_date: date
    cutoff: date
    four_quarters: quarterly.FourQuarters
    amounts: dict[str, Decimal]  # input -> exact four-quarter amount, $
    balance: dict[str, Decimal]  # balance-sheet line at the test date, $
    components: dict[str, float]  # $ millions
    checks: tuple[quarterly.Check, ...]  # the four-quarter checks, the operating identities and the covenant tie
    ratios: tuple[metrics.MetricValue, ...]
    bridge: tuple[tuple[str, Decimal], ...]  # (line, $), ending with the bridged PTI
    covenant: covenants.CovenantResult

    @property
    def failed(self) -> tuple[quarterly.Check, ...]:
        return tuple(c for c in self.checks if c.status == "fail")

    @property
    def label(self) -> str:
        return f"LTM to {self.test_date}"


def operating_identities(fq: quarterly.FourQuarters) -> tuple[quarterly.Check, ...]:
    """Operating profit - net interest + other non-operating = pretax income, in each filing column (KK3)."""
    out = []
    for col in fq.columns:
        unit = display_unit([abs(v) for v in col.values.values()])
        used = [(s, n) for s, n in OPERATING_TERMS if n in col.values]
        residual = sum((s * col.values[n] for s, n in used), Decimal(0)) - col.values[quarterly.ANCHOR]
        tolerance = Decimal("0.5") * unit * (len(used) + 1)
        absent = [n for _, n in OPERATING_TERMS if n not in col.values]
        out.append(quarterly.Check("operating_identity", "filing_tie_out", col.label,
                                   "pass" if abs(residual) <= tolerance else "fail", float(residual / MILLION),
                                   float(tolerance / MILLION),
                                   "not reported, counted as 0: " + ", ".join(absent) if absent else ""))  # fmt: skip
    return tuple(out)


def bridge_lines(v: dict[str, Decimal], counted: Decimal) -> tuple[tuple[str, Decimal], ...]:
    """LTM EBITDA to the covenant's PTI, in exact four-quarter amounts (KK4)."""
    ebitda = v["operating_income"] + v["d_and_a"]
    operating = sum((s * v.get(n, Decimal(0)) for s, n in OPERATING_TERMS), Decimal(0))
    nci = v.get("nci_income", Decimal(0))
    cnie = v["gross_interest_expense"] - v["capitalized_interest"] - v["interest_income"]
    lines = [
        ("LTM EBITDA", ebitda),
        ("less D&A", -v["d_and_a"]),
        ("= operating profit (EBIT)", v["operating_income"]),
        ("less net interest expense, as reported", -v["net_interest_expense"]),
        ("plus other non-operating income", v["other_nonoperating"]),
        ("plus operating identity residual", v["pretax_income"] - operating),
        ("= pretax income", v["pretax_income"]),
        ("plus net income identity residual (net income + NCI + tax - pretax)",
         v["net_income"] + nci + v["income_tax"] - v["pretax_income"]),
        ("plus consolidated net interest expense (covenant definition)", cnie),
        ("plus counted covenant adjustments", counted),
    ]  # fmt: skip
    total = sum((x for name, x in lines[1:] if not name.startswith("=")), ebitda)  # the printed steps, summed
    return (*lines, ("= bridged PTI", total))


def latest_quarter(con: duckdb.DuckDBPyConnection, cik: int, cutoff: date,
                   windows: str | Path = quarterly.QUARTER_WINDOWS) -> date:  # fmt: skip
    """The latest approved quarter end (DD5) whose 10-Q is available at the cutoff."""
    approved = quarterly.read_quarter_windows(windows).get(cik)
    filings = quarterly.eligible_filings(con, cik, cutoff)
    tenqs = [a for a, f in filings.items() if f.form.startswith("10-Q")]
    for end in sorted(approved.period_ends if approved and tenqs else (), reverse=True):
        found = con.execute(
            f"""SELECT 1 FROM fact WHERE cik = ? AND period_end = ? AND period_start IS NOT NULL
                  AND accession IN ({", ".join("?" * len(tenqs))}) LIMIT 1""",
            [cik, end, *tenqs],
        ).fetchone()
        if end <= cutoff and found:
            return end
    raise ValueError(f"no approved quarter end for CIK {cik} has a 10-Q available at {cutoff}")


def ltm(
    con: duckdb.DuckDBPyConnection,
    cik: int,
    test_date: date,
    cutoff: date,
    inputs_path: str | Path = INPUTS,
    covenant_inputs: str | Path = quarterly.INPUTS,
    adjustments_path: str | Path = covenants.ADJUSTMENTS,
    windows_path: str | Path = quarterly.QUARTER_WINDOWS,
    annual_path: str | Path = quarterly.hist.WINDOWS,
    reviews_path: str | Path = covenants.REVIEWS,
    policy: tuple[metrics.MetricDef, ...] | None = None,
) -> Ltm:
    """The LTM metrics and covenant bridge at `test_date` from filings available at `cutoff`. Refuses unapproved
    period ends; a failed check withholds the ratios (the result says which check)."""
    fq = quarterly.four_quarters(con, cik, test_date, cutoff, inputs_path)
    quarterly.require_approved(cik, fq.period_ends, fq.fiscal_year_ends, windows_path, annual_path)
    covenant = covenants.covenant_test(con, cik, test_date, cutoff, covenant_inputs, adjustments_path, windows_path,
                                       annual_path, reviews_path)  # fmt: skip
    v = covenants.four_quarter_amounts(fq)
    latest = fq.columns[1] if len(fq.columns) == 3 else fq.columns[0]  # the filing that states the test date
    cmap = st.load_concept_map()
    balance = {}
    for line in BALANCE:
        value = debt._balance_line(con, latest.accession, line, test_date, cmap)
        if value is None and line not in OPTIONAL_BALANCE:
            raise ValueError(f"{line} is not reported in {latest.accession} at {test_date}")
        balance[line] = Decimal(0) if value is None else value
    comp = metrics.components(*(float(x / MILLION) for x in (
        v["operating_income"], v["d_and_a"], balance["short_term_debt"], balance["current_ltd"],
        balance["long_term_debt"], balance["cash"], -v["net_interest_expense"], v["cfo"], v["capex"])))  # fmt: skip
    counted = covenant.lines["approved_adjustments"]
    bridge = bridge_lines(v, counted)
    residual = bridge[-1][1] - covenant.pti_usd
    same = [(c.label, c.accession, c.start, c.end) for c in fq.columns] == [
        (c.label, c.accession, c.start, c.end) for c in covenant.four_quarters.columns]  # fmt: skip
    tie = quarterly.Check("covenant_pti_tie", "filing_tie_out", "all",
                          "pass" if same and abs(residual) <= TIE_TOLERANCE else "fail", float(residual / MILLION),
                          float(TIE_TOLERANCE / MILLION),
                          "" if same else "the covenant reads different filing columns")  # fmt: skip
    checks = (*fq.checks, *operating_identities(fq), tie)
    policy = metrics.read_policy() if policy is None else policy
    year = test_date.year
    if any(c.status == "fail" for c in checks):
        values = tuple(metrics.MetricValue(f"LTM to {test_date}", year, m.metric_id, None, WITHHELD) for m in policy)
    else:
        values = tuple(metrics.ratios(comp, policy, f"LTM to {test_date}", year))
    return Ltm(cik, test_date, cutoff, fq, v, balance, comp, checks, values, bridge, covenant)
