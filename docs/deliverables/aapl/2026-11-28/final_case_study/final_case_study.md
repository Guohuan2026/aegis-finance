*Stamp v1: built 2026-12-17 (UTC); filing basis committee record, no filing, own-year 10-K as filed, simulated, no filing; as of 2026-11-28; source cutoffs 2026-11-28.*

# Final case study, APPLE INC

**Fact.** The final case study: the draft Guohuan approved, every figure read from the run log entry it
pins, with the committee's decision (D-196). A case study at the depth M4 built: one issuer read from M4's treasury table, its monitor watchlist and its
simulated book, nothing more (D-177, D-194). The plan took the one issuer on the watchlist and the one off it; this
issuer's watch flag is off (D-194).

**Fact.** G4 failed: the gate reads release, and its message is: fewer than 20 count after the monitor's input QA (11 eligible admitted): release reserve 4; its download is Guohuan's call (D-164). Nothing here
is a gate result.

## The watchlist's signals

**Fact.** The signals below read the issuer's latest 10-K in the watchlist, accession 0000320193-26-000026, for the
fiscal year ending 2026-09-26; the watch flag's reason is: none recorded (D-164).

| Signal | Dimension | State | Why, when not assessed |
|---|---|---|---|
| S1 | leverage | cleared | none recorded |
| S2 | profitability | cleared | none recorded |
| S3 | debt_service | unavailable | rates cover_base (latest): interest_expense: absent (the statement presents no line of this kind); rates cover_+300bp (latest): interest_expense: absent (the statement presents no line of this kind) |
| S4 | funding | cleared | self-funded: no need after dividends |
| S5 | funding | cleared | none recorded |
| S6 | working_capital | cleared | none recorded |
| S7 | profitability | cleared | none recorded |

**Fact.** An unavailable signal is one the filing's lines cannot assess under the pinned map; it is neither a pass
nor a fault (L122).

## The treasury figures behind them

| Tool | Figure | Value | Available | Why, when not |
|---|---|---|---|---|
| leverage | `ratio` | 0.14x | yes | none recorded |
| leverage | `ebitda` | 171,486.0 | yes | none recorded |
| rates | `cover_base` | not available | no | interest_expense: absent (the statement presents no line of this kind) |
| rates | `cover_+300bp` | not available | no | interest_expense: absent (the statement presents no line of this kind) |
| funding | `usable_cash` | 56,722.0 | yes | none recorded |
| funding | `need_after_dividends` | -108,347.0 | yes | none recorded |
| fx | `revenue` | 478,834.0 | yes | none recorded |

**Fact.** Amounts are in $m and ratios in x, from the 10-K as filed; revenue in the prior fiscal year was
416,161.0 $m, as the watchlist reads it (D-164).

## The simulated exposure

**Assumption.** SIMULATED: the exposure below is the one the pinned generator draws for this issuer, not a real
position, a rating, a probability of default or a loss estimate; its basis is simulated, seed 20261216, sha256-uniform-v1, not a real position, from the configuration
with hash 45561f89a954b502ec3e5c68e7d7ab7519f263666be4d1d2548d55779cda8f28 (D-165).

| Facility | Commitment, $m | Funded, $m | Undrawn, $m | Maturity |
|---|---|---|---|---|
| Revolver | 216.3 | 85.2 | 131.1 | 5-10y |
| Total | 216.3 | 85.2 | 131.1 | |

**Fact.** The totals are the sums of this issuer's facilities, since the book logs totals only by watch state; the
book's own note reads: G4 failed (D-164): fewer than 20 eligible issuers; simulated book, not a gate result (D-195).

## What this case cannot say

**Fact.** It has no M1-M3 depth: no forecast, no covenant test, no liquidity schedule and no valuation, so it rates
nothing and recommends nothing (D-177).

## The committee's decision

**Fact.** The AI-assisted committee decided whether to hold the simulated exposure the pinned generator gives this
issuer in the M4 book (D-165, D-194). Its outcome is `approve_with_conditions`, and Guohuan signed off pack
93e617eefa28ae2675a86d1399adb65573f35cdfb8c1bfd0c1ce5dad581bef1f on 2026-12-17 (D-182). The sign-off covers that decision on a simulated exposure only:
it rates nothing, recommends nothing and endorses no position.

**Fact.** Each member's stance, as logged with the decision (D-182):

| Member | Stance |
|---|---|
| Credit officer | `support_with_conditions` |
| Equity analyst | `support` |
| Treasury | `support` |
| Validator | `support_with_conditions` |

**Judgment.** Hold the simulated revolver the pinned generator gives Apple in the M4 book, on the two conditions below. Simulated, not a real position, a rating or advice.

- **Judgment.** A condition: The approval covers only the simulated revolver the pinned case study shows: no larger commitment and no maturity extension without a new committee decision. Its test: `aegis deliver case-study --cik 320193 --as-of 2026-11-28`. It passes when the revolver shows a commitment of 216.3 $m in the 5-10y bucket, and no other facility is held. It answers commitment-limit (the validator: Limit the hold to the existing simulated revolver with funded and undrawn amounts together capped at USD 216.3 million and no maturity extension).
- **Judgment.** A condition: Once the issuer's next 10-K is in the store, re-run the case study and bring the hold back to the committee for fresh approval, with documented interest expense and a dated liquidity schedule under a full draw of the revolver. Its test: `aegis deliver case-study --cik 320193 --as-of 2027-11-30`, on a store that holds that 10-K. It passes when the watch flag is off, leverage is measured, interest cover is available, and a dated schedule shows no uncovered payment with the revolver fully drawn. It answers co-retest (the credit officer: Re-run the case study once the issuer's next 10-K is in the store, and send the hold back to the committee if the watch flag is on or leverage can no longer be measured) and annual-review (the validator: At the next 10-K, require fresh committee approval for continued support based on documented interest expense and a dated liquidity schedule showing no uncovered payments under full draw).

**Fact.** No member dissents, as logged with the decision (D-182).

**Fact.** Not investment advice and not a credit rating (D-116).

## Sources

Every figure above is read from these run log entries (`outputs/run_log.jsonl`); `aegis deliver check` repeats the lookup.

| Command | Cutoff | Run log entry | Code | Result SHA-256 |
|---|---|---|---|---|
| committee decision | 2026-11-28 | d3cfa5899b25 | 1a906fb | 202d2e4e4514 |
| monitor watchlist | 2026-11-28 | 3f534829f9ef | dde9bfc | 2a651da9f22d |
| portfolio exposures | 2026-11-28 | af6e1196fb30 | aab4153 | 08804a389e33 |
| treasury table | 2026-11-28 | 367792fa4043 | 4e82e94 | 2e9645ae2535 |
