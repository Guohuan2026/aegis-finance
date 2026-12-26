# Independent validator | Apple

**Judgment.** I support holding the simulated revolver with conditions. Low net leverage and the funding surplus support the existing commitment even if Apple draws the unused balance. The annual evidence is too limited to extend that judgment through the entire maturity bucket.

## Exposure at full draw

**Assumption.** The simulated revolver has USD {{case.rv_funded}} million funded and USD {{case.rv_undrawn}} million undrawn in the {{case.rv_bucket}} maturity bucket. The generator sets its size independently of Apple’s financial statements (D-165, L128).

**Fact.** I verified the approved case against its pinned entries and reconciled the funded and undrawn amounts to the full USD {{case.total_commitment}} million commitment using Apple’s facility row (D-195, D-200).

**Judgment.** The undrawn balance exceeds the funded balance. I therefore assess the full commitment as the amount the simulated lender could have outstanding. I give Apple no credit for this hypothetical line as a source of reported liquidity.

## Evidence for the hold

**Fact.** At {{case.fye}}, the treasury table shows USD {{case.cash_value}} million of usable cash and net debt of {{case.ratio_value}} EBITDA. Usable cash includes short-term investments whose restrictions were not independently checked (D-150, D-153, L119, D-200).

**Assumption.** The funding test repeats the fiscal year’s operating cash flow, capital expenditure and dividends, assumes no rollover of debt due within a year and excludes buybacks (D-150).

**Fact.** Under that test, funding need after dividends is USD {{case.need_value}} million before applying usable cash. The negative amount explains why the funding signal {{case.s4_code}} cleared (D-150, D-157, D-200).

**Judgment.** The strongest support for the hold is that the annual test covers the uses it includes without drawing down cash. The comparison of cash with the commitment is secondary because other creditors also have claims on Apple’s resources.

## What the watchlist misses

**Fact.** Apple’s watch flag is {{case.watch}}. The interest expense line is absent under the pinned map, leaving both base and stressed interest coverage unavailable. The debt service signal {{case.s3_code}} is the only unresolved signal (D-194, D-200).

**Fact.** Under the watchlist rule, even a breach of {{case.s3_code}} alone would leave Apple off the list while the other signals remain clear. G4 failed on universe coverage (D-157, D-164).

**Judgment.** The watch flag cannot reassure me about interest payments. The annual surplus also leaves open whether cash would be available on each payment date. I would revisit both questions before carrying this decision into another annual review.

## Conditions for continued support

- **Judgment.** Limit the hold to the existing simulated revolver with funded and undrawn amounts together capped at USD {{case.rv_commitment}} million and no maturity extension.
- **Judgment.** At the next 10-K, require fresh committee approval for continued support based on documented interest expense and a dated liquidity schedule showing no uncovered payments under full draw.
