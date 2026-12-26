*Stamp v1: built 2026-12-17 (UTC); filing basis own-year 10-K as filed, simulated, no filing; as of 2026-11-28; source cutoffs 2026-11-28.*

# Case study, FLUOR CORP

**Fact.** A case study at the depth M4 built: one issuer read from M4's treasury table, its monitor watchlist and its
simulated book, nothing more (D-177, D-194). The plan took the one issuer on the watchlist and the one off it; this
issuer's watch flag is on (D-194).

**Fact.** G4 failed: the gate reads release, and its message is: fewer than 20 count after the monitor's input QA (11 eligible admitted): release reserve 4; its download is Guohuan's call (D-164). Nothing here
is a gate result.

## The watchlist's signals

**Fact.** The signals below read the issuer's latest 10-K in the watchlist, accession 0001124198-26-000007, for the
fiscal year ending 2025-12-31; the watch flag's reason is: S2, S3 fired (D-164).

| Signal | Dimension | State | Why, when not assessed |
|---|---|---|---|
| S1 | leverage | unavailable | leverage ratio (latest): current_debt: short_term_borrowings: absent (the statement presents no line of this kind); current_long_term_debt: absent (the statement presents no line of this kind) (current maturities excluding finance leases); leverage ratio (prior): current_debt: short_term_borrowings: absent (the statement presents no line of this kind); current_long_term_debt: absent (the statement presents no line of this kind) (current maturities excluding finance leases) |
| S2 | profitability | fired | none recorded |
| S3 | debt_service | fired | none recorded |
| S4 | funding | unavailable | funding need_after_dividends (latest): dividends: dividends: unmapped (the statement presents us-gaap:PaymentsOfDividendsMinorityInterest, us-gaap:PaymentsOfDividendsPreferredStockAndPreferenceStock, us-gaap:ProceedsFromEquityMethodInvestmentDividendsOrDistributionsReturnOfCapital, which the map does not cover); dividends_common: unmapped (the statement presents us-gaap:PaymentsOfDividendsMinorityInterest, us-gaap:PaymentsOfDividendsPreferredStockAndPreferenceStock, us-gaap:ProceedsFromEquityMethodInvestmentDividendsOrDistributionsReturnOfCapital, which the map does not cover) |
| S5 | funding | unavailable | leverage fcf_less_dividends (latest): dividends: dividends: unmapped (the statement presents us-gaap:PaymentsOfDividendsMinorityInterest, us-gaap:PaymentsOfDividendsPreferredStockAndPreferenceStock, us-gaap:ProceedsFromEquityMethodInvestmentDividendsOrDistributionsReturnOfCapital, which the map does not cover); dividends_common: unmapped (the statement presents us-gaap:PaymentsOfDividendsMinorityInterest, us-gaap:PaymentsOfDividendsPreferredStockAndPreferenceStock, us-gaap:ProceedsFromEquityMethodInvestmentDividendsOrDistributionsReturnOfCapital, which the map does not cover) |
| S6 | working_capital | unavailable | funding ccc (latest): DSO unavailable: receivables: other_measure (the statement presents receivables_broad instead); DIO unavailable: inventory: absent (the statement presents no line of this kind); funding ccc (prior): DSO unavailable: receivables: other_measure (the statement presents receivables_broad instead); DIO unavailable: inventory: absent (the statement presents no line of this kind) |
| S7 | profitability | cleared | none recorded |

**Fact.** An unavailable signal is one the filing's lines cannot assess under the pinned map; it is neither a pass
nor a fault (L122).

## The treasury figures behind them

| Tool | Figure | Value | Available | Why, when not |
|---|---|---|---|---|
| leverage | `ratio` | not available | no | current_debt: short_term_borrowings: absent (the statement presents no line of this kind); current_long_term_debt: absent (the statement presents no line of this kind) (current maturities excluding finance leases) |
| leverage | `ebitda` | -310.0 | yes | none recorded |
| rates | `cover_base` | -9.00x | yes | none recorded |
| rates | `cover_+300bp` | -9.00x | yes | none recorded |
| funding | `usable_cash` | 2,194.0 | yes | none recorded |
| funding | `need_after_dividends` | not available | no | dividends: dividends: unmapped (the statement presents us-gaap:PaymentsOfDividendsMinorityInterest, us-gaap:PaymentsOfDividendsPreferredStockAndPreferenceStock, us-gaap:ProceedsFromEquityMethodInvestmentDividendsOrDistributionsReturnOfCapital, which the map does not cover); dividends_common: unmapped (the statement presents us-gaap:PaymentsOfDividendsMinorityInterest, us-gaap:PaymentsOfDividendsPreferredStockAndPreferenceStock, us-gaap:ProceedsFromEquityMethodInvestmentDividendsOrDistributionsReturnOfCapital, which the map does not cover) |
| fx | `revenue` | 15,503.0 | yes | none recorded |

**Fact.** Amounts are in $m and ratios in x, from the 10-K as filed; revenue in the prior fiscal year was
16,315.0 $m, as the watchlist reads it (D-164).

## The simulated exposure

**Assumption.** SIMULATED: the exposure below is the one the pinned generator draws for this issuer, not a real
position, a rating, a probability of default or a loss estimate; its basis is simulated, seed 20261216, sha256-uniform-v1, not a real position, from the configuration
with hash 45561f89a954b502ec3e5c68e7d7ab7519f263666be4d1d2548d55779cda8f28 (D-165).

| Facility | Commitment, $m | Funded, $m | Undrawn, $m | Maturity |
|---|---|---|---|---|
| Term loan | 178.6 | 178.6 | 0.0 | 5-10y |
| Revolver | 321.5 | 179.5 | 142.0 | 1-3y |
| Bond holding | 132.3 | 132.3 | 0.0 | 3-5y |
| Total | 632.4 | 490.4 | 142.0 | |

**Fact.** The totals are the sums of this issuer's facilities, since the book logs totals only by watch state; the
book's own note reads: G4 failed (D-164): fewer than 20 eligible issuers; simulated book, not a gate result (D-195).

## What this case cannot say

**Fact.** It has no M1-M3 depth: no forecast, no covenant test, no liquidity schedule and no valuation, so it rates
nothing and recommends nothing (D-177).

**Judgment.** Whether to hold this simulated exposure is the committee's decision, which may withhold a view the data
cannot support (D-194).

## Sources

Every figure above is read from these run log entries (`outputs/run_log.jsonl`); `aegis deliver check` repeats the lookup.

| Command | Cutoff | Run log entry | Code | Result SHA-256 |
|---|---|---|---|---|
| monitor watchlist | 2026-11-28 | 3f534829f9ef | dde9bfc | 2a651da9f22d |
| portfolio exposures | 2026-11-28 | af6e1196fb30 | aab4153 | 08804a389e33 |
| treasury table | 2026-11-28 | 367792fa4043 | 4e82e94 | 2e9645ae2535 |
