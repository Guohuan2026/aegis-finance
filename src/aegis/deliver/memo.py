"""The draft credit committee memo (M3 increment 10, slice 10b; D-116, D-119).

The prose is Claude's, for Guohuan's review; every figure is a typed reference to a logged result (`core.Fig`), so
the memo states nothing the run log does not hold. It is a draft: not a credit rating, not investment advice, and
not approved by any regulator or committee.
"""

from __future__ import annotations

from aegis.deliver.core import Fig

LTM, LAD, QTR, COV, REF, HDR, RSK = ("credit ltm", "credit ladder", "liquidity quarterly", "liquidity covenant",
                                     "liquidity refinancing", "liquidity headroom", "credit risk")  # fmt: skip
TEST = "four quarters to the test date"
FCST = "the verified base forecast, quarterly allocation"


def _ratio(key: str, metric: str, unit: str = "x", digits: int = 2) -> Fig:
    return Fig(key, LTM, ("ltm", "ratios", {"metric_id": metric}, "value"), unit, TEST, digits=digits)


def _bucket(i: int) -> tuple[Fig, Fig]:
    return (Fig(f"bucket{i}_label", LAD, ("ladder", "buckets", i, "label"), "text", "maturity bucket"),
            Fig(f"bucket{i}", LAD, ("ladder", "buckets", i, "principal"), "$m from $",
                "principal due in the bucket"))  # fmt: skip


SHORT = {"first_gap": "gap", "peak_draw": "peak", "tightest_covenant": "cov", "highest_leverage": "lev"}


def _measure(prefix: str, scenario: str, key: str, unit: str, digits: int = 1) -> tuple[Fig, Fig]:
    path = ("columns", {"scenario": scenario}, "measures", {"key": key})
    return (Fig(f"{prefix}_{SHORT[key]}", HDR, (*path, "value"), unit, FCST, scenario, digits),
            Fig(f"{prefix}_{SHORT[key]}_at", HDR, (*path, "at"), "text", FCST, scenario))  # fmt: skip


def _refi(year: int) -> tuple[Fig, ...]:
    row = ("years", {"fiscal_year": year})
    return (Fig(f"refi{year}_year", REF, (*row, "fiscal_year"), "year", "forecast fiscal year"),
            Fig(f"refi{year}", REF, (*row, "exposure"), "$m", "refinanced principal outstanding in the year"),
            Fig(f"refi{year}_breakeven", REF, (*row, "breakeven_bp"), "bp",
                "added coupon that would breach"))  # fmt: skip


FIGS: tuple[Fig, ...] = (
    Fig("cutoff", LTM, ("ltm", "cutoff"), "date", "the data cutoff"),
    Fig("test_date", LTM, ("ltm", "test_date"), "date", "the latest approved quarter end"),
    Fig("ebitda", LTM, ("ltm", "components", "ebitda"), "$m", TEST),
    Fig("total_debt", LTM, ("ltm", "components", "total_debt"), "$m", "at the test date"),
    Fig("cash", LTM, ("ltm", "components", "cash"), "$m", "at the test date"),
    Fig("net_debt", LTM, ("ltm", "components", "net_debt"), "$m", "at the test date"),
    Fig("fcf", LTM, ("ltm", "components", "fcf"), "$m", TEST),
    _ratio("debt_ebitda", "debt_to_ebitda"), _ratio("net_debt_ebitda", "net_debt_to_ebitda"),
    _ratio("ebitda_interest", "ebitda_to_net_interest", digits=1), _ratio("ebit_interest", "ebit_to_net_interest",
                                                                           digits=1),
    _ratio("cfo_debt", "cfo_to_debt", "%", 0), _ratio("fcf_debt", "fcf_to_debt", "%", 0),
    Fig("cov_pti", LTM, ("ltm", "covenant", "pti_usd"), "$m from $", TEST),
    Fig("cov_cie", LTM, ("ltm", "covenant", "cie_usd"), "$m from $", TEST),
    Fig("cov_ratio", LTM, ("ltm", "covenant", "ratio"), "x", TEST, digits=2),
    Fig("cov_headroom", LTM, ("ltm", "covenant", "headroom_usd"), "$m from $", TEST),
    Fig("cov_decline", LTM, ("ltm", "covenant", "decline_to_threshold"), "%", TEST, digits=0),
    Fig("cov_compliance", LTM, ("ltm", "covenant", "compliance"), "text", TEST),
    Fig("cov_label", LTM, ("ltm", "covenant", "label"), "text", TEST),
    Fig("lad_as_of", LAD, ("ladder", "as_of"), "date", "the latest balance sheet at the cutoff"),
    Fig("lad_form", LAD, ("ladder", "form"), "text", "the filing"),
    Fig("lad_accession", LAD, ("ladder", "accession"), "text", "the filing"),
    Fig("lad_cash", LAD, ("ladder", "cash"), "$m from $", "at the balance-sheet date"),
    Fig("lad_commitment", LAD, ("ladder", "commitment"), "$m from $", "at the balance-sheet date"),
    Fig("lad_expiry", LAD, ("ladder", "expiry"), "date", "the revolver's expiry"),
    Fig("lad_cp", LAD, ("ladder", "cp"), "$m from $", "at the balance-sheet date"),
    Fig("lad_draws", LAD, ("ladder", "draws"), "$m from $", "at the balance-sheet date"),
    Fig("lad_headroom", LAD, ("ladder", "headroom"), "$m from $", "at the balance-sheet date"),
    *(f for i in range(6) for f in _bucket(i)),
    Fig("q_label", QTR, ("schedule", "label"), "text", FCST),
    Fig("q_min_cash", QTR, ("schedule", "min_cash"), "$m", FCST),
    Fig("q_gap", QTR, ("schedule", "first_gap", "gap"), "$m", FCST),
    Fig("q_gap_when", QTR, ("schedule", "first_gap", "when"), "date", FCST),
    Fig("q_gap_event", QTR, ("schedule", "first_gap", "event"), "text", FCST),
    Fig("q_need", QTR, ("schedule", "first_gap", "shortfall"), "$m", FCST),
    Fig("q_peak", QTR, ("schedule", "peak_draw", "draws"), "$m", FCST),
    Fig("q_peak_when", QTR, ("schedule", "peak_draw", "when"), "date", FCST),
    Fig("c_end", COV, ("coverage", "tightest", "end"), "date", "the tightest forecast four quarters"),
    Fig("c_ratio", COV, ("coverage", "tightest", "ratio"), "x", "the tightest forecast four quarters", digits=2),
    Fig("c_headroom", COV, ("coverage", "tightest", "headroom"), "$m", "the tightest forecast four quarters"),
    Fig("c_decline", COV, ("coverage", "tightest", "decline"), "%", "the tightest forecast four quarters", digits=0),
    *(f for y in (2028, 2029, 2030) for f in _refi(y)),
    *(f for s, p in (("base", "base"), ("downside", "down")) for k, u, d in (
        ("first_gap", "$m", 1), ("peak_draw", "$m", 1), ("tightest_covenant", "x", 2), ("highest_leverage", "x", 2))
      for f in _measure(p, s, k, u, d)),
    Fig("down_validation", HDR, ("columns", {"scenario": "downside"}, "validation"), "text", FCST, "downside"),
    Fig("risk_as_of", RSK, ("assessment", "as_of"), "date", "the latest assessment at the cutoff"),
    Fig("risk_business", RSK, ("family_means", "business"), "score", "the latest assessment at the cutoff"),
    Fig("risk_financial", RSK, ("family_means", "financial"), "score", "the latest assessment at the cutoff"),
)  # fmt: skip

TEMPLATE = """\
# DRAFT: credit committee memo, The Hershey Company

**Draft for Guohuan's review, written by Claude from logged model results (D-116).** Not a credit rating, not
investment advice, and not approved by any committee or regulator. Data cutoff {{cutoff}}; every figure is read from
the run log and listed under Sources.

## The facility and the covenant

Hershey's revolving credit facility commits {{lad_commitment}} $m and expires on {{lad_expiry}}. It carries one
maintenance covenant, Section 5.03: pre-tax income from continuing operations over consolidated interest expense,
each for the four quarters then ended, not less than 2.0 to 1.0 at each fiscal quarter end.

At the latest approved test date, {{test_date}}, pre-tax income of {{cov_pti}} $m over interest expense of
{{cov_cie}} $m gives **{{cov_ratio}}** (status: {{cov_label}}; compliance: {{cov_compliance}}). Pre-tax income
could fall by {{cov_headroom}} $m, or {{cov_decline}}, before the ratio reached its minimum. The bridge and the one
approved adjustment were hand-checked by Guohuan (D-067).

## Credit ratios, last twelve months to {{test_date}}

| Measure | Value |
|---|---|
| EBITDA (GAAP operating income + D&A), $m | {{ebitda}} |
| Total debt, $m | {{total_debt}} |
| Cash, $m | {{cash}} |
| Net debt, $m | {{net_debt}} |
| Free cash flow, $m | {{fcf}} |
| Debt / EBITDA | {{debt_ebitda}} |
| Net debt / EBITDA | {{net_debt_ebitda}} |
| EBITDA / net interest | {{ebitda_interest}} |
| EBIT / net interest | {{ebit_interest}} |
| CFO / debt | {{cfo_debt}} |
| FCF / debt | {{fcf_debt}} |

Reported-debt measures only: the lease-adjusted and Aegis-adjusted ratios need quarterly inputs the store does not
hold yet (D-073).

## Liquidity and maturities at {{lad_as_of}}

From the {{lad_form}} {{lad_accession}}, $m: cash {{lad_cash}}; revolver commitment {{lad_commitment}}, less
commercial paper {{lad_cp}} (backed by the revolver) and revolver draws {{lad_draws}}, leaves **{{lad_headroom}}**
undrawn.

| Maturity | Principal, $m |
|---|---|
| {{bucket0_label}} | {{bucket0}} |
| {{bucket1_label}} | {{bucket1}} |
| {{bucket2_label}} | {{bucket2}} |
| {{bucket3_label}} | {{bucket3}} |
| {{bucket4_label}} | {{bucket4}} |
| {{bucket5_label}} | {{bucket5}} |

## Forecast liquidity and the covenant, base case

Base case ({{q_label}}): the lowest quarter-end cash is {{q_min_cash}} $m; revolver and commercial paper use peaks at
{{q_peak}} $m on {{q_peak_when}}. The first funding gap is {{q_gap}} $m on {{q_gap_when}} ({{q_gap_event}}), where
{{q_need}} $m would need refinancing: the model assumes no renewal of the facility, so this is a refinancing date to
plan for, not a forecast of default. The tightest forecast covenant test, the four quarters to {{c_end}}, is
{{c_ratio}}, with {{c_headroom}} $m of headroom ({{c_decline}} of pre-tax income).

Refinanced notes at stressed coupons (D-087); the added coupon that would breach is far above any rate
seen, so refinancing cost does not threaten the covenant in the base case:

| Year | Refinanced principal outstanding, $m | Added coupon that would breach Section 5.03 |
|---|---|---|
| {{refi2028_year}} | {{refi2028}} | {{refi2028_breakeven}} |
| {{refi2029_year}} | {{refi2029}} | {{refi2029_breakeven}} |
| {{refi2030_year}} | {{refi2030}} | {{refi2030_breakeven}} |

## Downside, for discussion

The downside case (D-006 validation: {{down_validation}}) fails the benchmark on amounts: it is review evidence,
unvalidated, and is never a validated forecast (Codex YY). The full stress library is in the stress demo (slice 10d).

| Measure | Base | Downside |
|---|---|---|
| First funding gap, $m | {{base_gap}}, {{base_gap_at}} | {{down_gap}}, {{down_gap_at}} |
| Peak draw, $m | {{base_peak}}, {{base_peak_at}} | {{down_peak}}, {{down_peak_at}} |
| Tightest covenant | {{base_cov}}, {{base_cov_at}} | {{down_cov}}, {{down_cov_at}} |
| Highest debt / EBITDA | {{base_lev}}, {{base_lev_at}} | {{down_lev}}, {{down_lev_at}} |

## Qualitative risk

Claude's scored template dated {{risk_as_of}} (D-088; qualitative judgment, not a rating): business risk averages
{{risk_business}} and financial risk {{risk_financial}} on the rubric's scale, unweighted.

## For the committee

- The covenant has wide headroom today and in the base forecast; the main credit question is the refinancing of
  the facility and the notes before the revolver's expiry, which the model leaves open on purpose.
- The downside and stress sets fail D-006 and stay unvalidated; the bear set fails it too (K1, D-061).
- Not covered: lease-adjusted and Aegis-adjusted quarterly ratios (D-073); a second source for any price (L101).

*Draft. Not investment advice. Not a credit rating.*
"""
