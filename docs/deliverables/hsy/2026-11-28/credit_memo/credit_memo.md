# DRAFT: credit committee memo, The Hershey Company

**Draft for Guohuan's review, written by Claude from logged model results (D-116).** Not a credit rating, not
investment advice, and not approved by any committee or regulator. Data cutoff 2026-11-28; every figure is read from
the run log and listed under Sources.

## The facility and the covenant

Hershey's revolving credit facility commits 1,875.0 $m and expires on 2030-10-21. It carries one
maintenance covenant, Section 5.03: pre-tax income from continuing operations over consolidated interest expense,
each for the four quarters then ended, not less than 2.0 to 1.0 at each fiscal quarter end.

At the latest approved test date, 2026-09-27, pre-tax income of 2,521.4 $m over interest expense of
205.8 $m gives **12.25x** (status: covenant measure, reviewed; compliance: pass). Pre-tax income
could fall by 2,109.8 $m, or 84%, before the ratio reached its minimum. The bridge and the one
approved adjustment were hand-checked by Guohuan (D-067).

## Credit ratios, last twelve months to 2026-09-27

| Measure | Value |
|---|---|
| EBITDA (GAAP operating income + D&A), $m | 3,083.8 |
| Total debt, $m | 5,126.5 |
| Cash, $m | 676.7 |
| Net debt, $m | 4,449.8 |
| Free cash flow, $m | 2,122.3 |
| Debt / EBITDA | 1.66x |
| Net debt / EBITDA | 1.44x |
| EBITDA / net interest | 15.7x |
| EBIT / net interest | 13.0x |
| CFO / debt | 50% |
| FCF / debt | 41% |

Reported-debt measures only: the lease-adjusted and Aegis-adjusted ratios need quarterly inputs the store does not
hold yet (D-073).

## Liquidity and maturities at 2026-09-27

From the 10-Q 0001628280-26-068136, $m: cash 676.7; revolver commitment 1,875.0, less
commercial paper 269.1 (backed by the revolver) and revolver draws 0.0, leaves **1,605.9**
undrawn.

| Maturity | Principal, $m |
|---|---|
| rest of FY2026 | 0.0 |
| FY2027 | 193.6 |
| FY2028 | 850.0 |
| FY2029 | 300.0 |
| FY2030 | 850.0 |
| FY2031 and later | 2,450.0 |

## Forecast liquidity and the covenant, base case

Base case (modelled, quarterly allocation of run 20261202T210421.356488Z-623c2fe45b7c): the lowest quarter-end cash is 686.2 $m; revolver and commercial paper use peaks at
1,055.7 $m on 2030-09-30. The first funding gap is 586.2 $m on 2030-10-21 (revolver expires; CP repaid), where
1,272.4 $m would need refinancing: the model assumes no renewal of the facility, so this is a refinancing date to
plan for, not a forecast of default. The tightest forecast covenant test, the four quarters to 2027-09-30, is
8.72x, with 1,527.4 $m of headroom (77% of pre-tax income).

Refinanced notes at stressed coupons (D-087); the added coupon that would breach is far above any rate
seen, so refinancing cost does not threaten the covenant in the base case:

| Year | Refinanced principal outstanding, $m | Added coupon that would breach Section 5.03 |
|---|---|---|
| FY2028 | 850.8 | 12,001 bp |
| FY2029 | 1,081.4 | 9,892 bp |
| FY2030 | 1,972.5 | 5,656 bp |

## Downside, for discussion

The downside case (D-006 validation: failed) fails the benchmark on amounts: it is review evidence,
unvalidated, and is never a validated forecast (Codex YY). The full stress library is in the stress demo (slice 10d).

| Measure | Base | Downside |
|---|---|---|
| First funding gap, $m | 586.2, 2030-10-21 (revolver expires; CP repaid) | 6.1, 2028-02-24 (hsy-note-2028-4550 matures) |
| Peak draw, $m | 1,055.7, 2030-09-30 (Q3 FY2030 end) | 1,605.9, 2027-09-30 (Q3 FY2027 end) |
| Tightest covenant | 8.72x, four quarters to 2027-09-30, pass | 2.27x, four quarters to 2028-12-31, pass |
| Highest debt / EBITDA | 1.84x, FY2026 | 4.97x, FY2028 |

## Qualitative risk

Claude's scored template dated 2026-11-28 (D-088; qualitative judgment, not a rating): business risk averages
2.7 and financial risk 2.0 on the rubric's scale, unweighted.

## For the committee

- The covenant has wide headroom today and in the base forecast; the main credit question is the refinancing of
  the facility and the notes before the revolver's expiry, which the model leaves open on purpose.
- The downside and stress sets fail D-006 and stay unvalidated; the bear set fails it too (K1, D-061).
- Not covered: lease-adjusted and Aegis-adjusted quarterly ratios (D-073); a second source for any price (L101).

*Draft. Not investment advice. Not a credit rating.*

## Sources

Every figure above is read from these run log entries (`outputs/run_log.jsonl`); `aegis deliver check` repeats the lookup.

| Command | Run log entry | Code | Result SHA-256 |
|---|---|---|---|
| credit ladder | 069384d7db1f | b428ca3 | aa646ff81639 |
| credit ltm | ad081214d9f3 | b428ca3 | f9b80f16550f |
| credit risk | 7794d4bdfe4f | b428ca3 | 49e61ae950f6 |
| liquidity covenant | c524e74638bf | b428ca3 | 6fd6af95cff2 |
| liquidity headroom | f9a40e24073f | b428ca3 | bedbd3d7c6c3 |
| liquidity quarterly | 234bec88163a | b428ca3 | 74d6c88fbd0a |
| liquidity refinancing | 868c1b3bd8c8 | b428ca3 | 12bec48fb86e |
