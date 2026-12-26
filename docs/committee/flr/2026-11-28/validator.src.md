# Independent validator | Fluor

**Judgment.** I oppose holding the simulated facilities as presented. The strongest evidence against the hold is the operating loss before any rate shock. The cash balance is the strongest counterargument, but the case does not show how much cash remains available for debt service after other demands.

## What I verified

**Fact.** I checked the approved case against its pinned entries and reconciled each facility and the issuer totals using the unrounded amounts. The issuer rows select Fluor even though the universe entries carry the pilot issuer’s identifier (D-195, D-197, L141).

**Assumption.** The simulated book funds USD {{case.tl_funded}} million on the term loan, USD {{case.rv_funded}} million on the revolver and USD {{case.bd_funded}} million in bonds. This gives USD {{case.total_funded}} million funded. The remaining USD {{case.rv_undrawn}} million is entirely on the revolver, bringing total commitments to USD {{case.total_commitment}} million (D-165, D-197).

**Fact.** The generator sets exposure sizes independently of issuer finances. The case supplies maturity buckets rather than contractual payment dates (D-165, L128, D-197).

**Judgment.** A full draw would convert the undrawn amount into funded exposure within the existing commitment. I would neither add the full commitment to the funded balance nor treat the simulated revolver as a verified source of liquidity for Fluor.

## Debt service and liquidity

**Fact.** For the fiscal year ended {{case.fye}}, EBITDA was USD {{case.ebitda_value}} million and operating income covered interest at {{case.cover_value}}. The profitability and debt service signals both fired (D-151, D-194, D-197).

**Fact.** Stressed cover is also {{case.cover_hi_value}}. The rate test captures refinancing within a year and omits longer-dated floating exposure that the tags cannot identify (D-151, L120).

**Judgment.** The matching ratios do not establish protection against higher rates. Both warnings reflect weak operating results, so I give more weight to the underlying loss than to the number of alerts.

**Fact.** Usable cash was USD {{case.cash_value}} million at year end. Unmapped dividend payments prevent assessment of funding need after dividends. Missing current debt inputs also leave leverage unavailable (D-150, D-195, D-197, L122).

**Judgment.** Cash exceeds the simulated commitment, but the comparison covers only this simulated lender’s share of exposure. It cannot establish the cash available when creditors seek payment. The missing measures establish neither a surplus nor a shortfall.

**Fact.** The case contains no forecast, dated liquidity schedule or covenant test. G4 failed on the eligible issuer count (D-164, D-177, D-194).

**Judgment.** My objection concerns this hold. I draw no conclusion about default from the watchlist or the failed universe gate. I would reconsider on updated evidence of operating recovery and a dated cash schedule covering debt service under full utilization.

## Reservations

- **Judgment.** I oppose retaining the funded exposure because operating earnings did not cover interest and the case provides no evidence of a recovery in debt service capacity.
- **Judgment.** I oppose retaining the undrawn revolver commitment because the case does not establish that Fluor could service a full draw alongside its other obligations.
