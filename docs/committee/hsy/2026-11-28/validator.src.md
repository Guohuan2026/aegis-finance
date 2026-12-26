# Independent validator | The Hershey Company

**Judgment.** I support holding the simulated bond with conditions. The base case covers the modelled payments through the bond’s maturity bucket. The downside exposes a funding risk within that bucket even while covenant coverage remains above the minimum.

**Assumption.** The standalone simulation assigns USD {{exposure.bd_funded}} million of funded bond face, USD {{exposure.bd_undrawn}} million undrawn and a {{exposure.bd_bucket}} maturity bucket (D-187, L136).

**Fact.** The generator supplies a bucket without a specific redemption date. The position size is independent of Hershey’s debt capacity and the lender’s risk appetite (D-183, L136).

## What the evidence supports

**Fact.** At {{memo.test_date}}, I reproduced the reviewed Section 5.03 ratio of {{memo.cov_ratio}} and pre-tax income headroom of USD {{memo.cov_headroom}} million from the unrounded covenant inputs (D-067). The test belongs to the revolving facility (D-077).

**Fact.** The USD {{memo.lad_headroom}} million of remaining capacity deducts commercial paper from the commitment. The debt reconciliation supports the inference of no revolver draws. The filing does not directly disclose the drawn balance (D-072, L78).

**Assumption.** Under frozen set 45040ec5934d, the notes refinance as scheduled and the facility expires without renewal. The first cash deficit is USD {{memo.q_gap}} million on {{memo.q_gap_when}}. Restoring the cash floor at that checkpoint raises the total funding requirement to USD {{memo.q_need}} million (D-077, L81).

**Judgment.** That expiry falls beyond the simulated holding period. I would neither count the backstop twice nor add the cash deficit to the refinancing requirement. The latter already includes the deficit.

**Fact.** The downside schedule passes its internal checks but fails the D-006 benchmark on amounts (D-081, D-083, L84). The memo and stress demo agree on the first downside gap and the minimum covenant ratio (D-122, L138).

**Assumption.** With buybacks continuing under the unvalidated downside, the first gap is USD {{memo.down_gap}} million at {{memo.down_gap_at}}. The lowest gross debt service coverage is {{stress.d_dscr}} and the tightest covenant ratio is {{memo.down_cov}} (D-081, D-083, L84).

**Judgment.** The bond could still be outstanding at that checkpoint. I use the stress to set a review deadline because the timing of cash receipts and access to refinancing matter more here than the precise size of the modelled deficit. The facility covenant cannot establish that cash will be available on a payment date.

**Assumption.** Discounted terminal value accounts for {{valuation.tv_share}} of modelled enterprise value (D-095).

**Judgment.** I give that terminal value no credit as a source of cash for near-term maturities. This opinion covers the simulated hold only.

## Conditions for continued support

- **Judgment.** Limit the simulated position to the existing bond with funded face capped at USD {{exposure.bd_funded}} million, no undrawn commitment and no maturity extension.
- **Judgment.** If the bond remains outstanding, require committee review before the first downside gap in the memo and permit continuation only if a refreshed schedule shows no uncovered payment through the end of the maturity bucket using documented funding sources.
