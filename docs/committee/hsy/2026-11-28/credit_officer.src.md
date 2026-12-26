# Credit officer: the simulated bond holding in The Hershey Company

**Fact.** The exposure is a simulated bond holding of {{exposure.bd_funded}} $m, fully funded, with {{exposure.bd_undrawn}} $m
undrawn, in the {{exposure.bd_bucket}} maturity bucket: a standalone hold case outside the M4 book (D-181, D-183).

**Fact.** At the latest approved test date, {{memo.test_date}}, the Section 5.03 ratio is {{memo.cov_ratio}} against a minimum
of not less than 2.0 to 1.0, and pre-tax income could fall by {{memo.cov_decline}} before the ratio reached it; Guohuan
hand-checked the bridge (D-067).

**Fact.** Over the four quarters to {{memo.test_date}}, debt is {{memo.debt_ebitda}} EBITDA and net debt {{memo.net_debt_ebitda}};
EBITDA covers net interest {{memo.ebitda_interest}}, and free cash flow is {{memo.fcf_debt}} of debt. These are reported-debt
measures only (D-073).

**Fact.** At {{memo.lad_as_of}} the undrawn revolver is {{memo.lad_headroom}} $m, against principal due of {{memo.bucket1}} $m
in {{memo.bucket1_label}} and {{memo.bucket2}} $m in {{memo.bucket2_label}} (D-122).

**Judgment.** The undrawn revolver alone covers the principal due in both years, before any cash or free cash flow.

**Fact.** In the base case, whose D-006 validation {{stress.b_validation}}, the first funding gap comes only at
{{memo.base_gap_at}}, and the tightest forecast covenant window is {{memo.c_ratio}} (D-006, D-122).

**Judgment.** A holding in the {{exposure.bd_bucket}} bucket falls due before the revolver expires on {{memo.lad_expiry}}. The
refinancing that the memo leaves open, its main credit question, lies beyond this exposure.

**Fact.** The downside case is unvalidated (D-006 validation: {{memo.down_validation}}): review evidence, never a validated
forecast. In it the first funding gap, {{memo.down_gap}} $m, comes at {{memo.down_gap_at}}; the tightest covenant
window is {{memo.down_cov}}, still a pass; and debt peaks at {{memo.down_lev}} EBITDA in {{memo.down_lev_at}} (D-006, D-081).

**Judgment.** That first downside gap, small as it is, falls inside the holding's maturity window, at a note's maturity.
The downside cannot be relied on either way, but it shows where to look first: the covenant, and the revolver's cover
for the principal due in {{memo.bucket2_label}}.

**Fact.** Claude's scored risk template gives business risk {{memo.risk_business}} and financial risk {{memo.risk_financial}}
on its rubric's scale, a qualitative judgment, not a rating (D-088).

**Fact.** Not covered: the lease-adjusted and Aegis-adjusted quarterly ratios, whose inputs the store does not hold
(D-073).

**Judgment.** Support, with one condition: re-run the covenant test and the liquidity ladder once the first annual report
after the cutoff is in the store and its quarter end approved, and send the hold back to the committee if the
covenant ratio is below the base case's tightest window, {{memo.c_ratio}}, or the undrawn revolver is below the
principal due in {{memo.bucket2_label}}, {{memo.bucket2}} $m.
