# Concept-map revision: audit package (slice 5d-i; D-159, D-160)

Prepared by Claude on 2026-12-15 (17:03-17:15 EST) at Guohuan's approval of the D-159 plan. No code or map
has been changed. This package is what Guohuan approves in slice 5d-ii, row by row. The approval is bound to the
SHA-256 of this file, of the evidence file, and of the exact map rows that 5d-ii writes (Codex WWW3).

## What was read

- The 44 filings the logged watchlist baseline read (run log entry `a74ee6b83235`): the latest and previous 10-K
  of each of the 21 admitted issuers, and Hershey's FY2025 and FY2024 10-Ks.
- The approved concept map `data/curated/treasury_concepts.csv` (SHA-256 `437eb722188a`), all 38 measures. That
  covers every input S1-S7 depend on, including interest expense, CFO, cash and short-term investments (WWW4).
- Extractor: `docs/reviews/map_revision_2026-12_extract.py`. It is read-only and calls the same
  `treasury.inputs.extract` that slices 4a-4f use.
- Evidence: `docs/reviews/map_revision_2026-12_evidence.csv` (1,867 rows: every input whose status is not
  `reported`, for the latest and prior year of each filing). Each row gives the concept the statement presents,
  its value, the first words of every caption printed for it (sorted) and its calculation parents. The extractor is
  deterministic (two runs compared byte for byte). To reproduce:
  `PYTHONPATH=src python docs/reviews/map_revision_2026-12_extract.py <scratch>.jsonl docs/reviews/map_revision_2026-12_evidence.csv`.

Status counts across the 44 filings: other_measure 903, absent 384, unmapped 304, off_statement 182, not_tagged 94.

## Admission criteria (frozen before any count; Codex WWW1, WWW2)

1. **Direct.** The statement line is the same economic measure under another tag. It is used like any mapped row.
2. **Proxy (descriptive).** The line is a stated broader or narrower measure. It is shown and labelled, but no
   signal reads it, unless an existing D-157 rule already allows it and its direction can only prove a breach.
3. **Sum.** Two or more lines are added only when all of the following hold: they cover the measure completely
   without overlapping; their periods, units, scope and signs match; the filing presents no total for the measure;
   and no line is a calculation ancestor of another. A shared calculation parent alone is not enough. A sum is
   labelled as summed.
4. **Rejected.** The line is a different economic measure, whatever its tag family suggests.
5. **Outside a map's reach, and kept as is.**
   - An `absent` line is never derived. For example, operating income is not built from pre-tax income plus
     interest for the five issuers with single-step income statements.
   - Absent short-term borrowings are never read as zero (L122).
   - A funding need that is only a bound stays a bound (D-157).

None of the following changes: the monitor rules, the policy, the thresholds, the eligibility rule, D-157, L122,
or the gate. No eligible count was computed for this package, and none will be computed before 5d-ii is approved.
Whatever the 5d-iv rerun gives stands.

**Caption-direct cases.** In some lines the filer's own caption names the measure ("Capital expenditures",
"Depreciation and amortization", "Revenues"), but the standard concept's definition is broader. Criteria 1 and 2
do not settle these alone. Each one is listed as **D or P: Guohuan's choice**, with Claude's recommendation.

## Candidate rows

Captions are quoted from the filings, abbreviated. Issuers are listed by name, with the latest-year value where
it helps.

| ID | Measure | Presented concept | Issuers | Caption (filing) | Proposed class | Recommendation |
|----|---------|-------------------|---------|------------------|----------------|----------------|
| C1 | depreciation_and_amortization | us-gaap:Depreciation + us-gaap:AmortizationOfIntangibleAssets | Quanta (FY2025 411.5 + 498.8 $m) | "Depreciation"; "Amortization of intangible assets" | Sum | Approve: the only two D&A lines in operating cash flow, no total, same period, unit and sign |
| C2 | depreciation_and_amortization | us-gaap:Depreciation + us-gaap:AmortizationOfIntangibleAssets | EMCOR (FY2025 67.4 + 119.1 $m) | "Total depreciation and amortization of property ..."; intangible amortization | Sum, **Guohuan's judgment** | Approve only if debt-cost amortization (0.8 $m, `AmortizationOfFinancingCosts`) is accepted as outside D&A; otherwise reject |
| C3 | depreciation_and_amortization | us-gaap:DepreciationAmortizationAndAccretionNet | Walmart | "Depreciation and amortization" | D or P: Guohuan's choice | D: the caption is D&A; the accretion the concept also allows for is not shown separately |
| C4 | depreciation_and_amortization | us-gaap:Depreciation | Alphabet | "Depreciation of property and equipment" | Proxy (narrower: no amortization line) | P: descriptive only |
| C5 | capex | us-gaap:PaymentsToAcquireProductiveAssets | Chevron ("Capital expenditures"), EMCOR ("Purchases of property, plant, and equipment"), MasTec ("Capital expenditures") | as quoted | D or P: Guohuan's choice | D for EMCOR, whose caption is PP&E itself; P for Chevron and MasTec, whose captions do not exclude other productive assets |
| C6 | receivables | us-gaap:ReceivablesNetCurrent (map: receivables_broad) | McKesson, Costco, Walmart, Jacobs ("Receivables and contract assets") | "Receivables, net" | Proxy (broader: non-trade included) | P: descriptive only; S6 stays unavailable for them |
| C7 | revenue | us-gaap:RevenueFromContractWithCustomerIncludingAssessedTax | Jacobs | "Revenues" | D or P: Guohuan's choice | D: the caption is the revenue total |
| C8 | inventory | us-gaap:InventoryWorkInProcessAndRawMaterialsNetOfReserves | EMCOR | "Inventories" | Direct | Approve: the balance sheet's inventory line |
| C9 | inventory | us-gaap:InventoryRealEstate | D.R. Horton | the inventory total of an unclassified balance sheet | Direct | Approve: the homebuilder's inventory total (its components are children of it, not added) |
| C10 | dividends | us-gaap:PaymentsOfOrdinaryDividends | Occidental | "Cash dividends paid on common and preferred stock" | Direct (total dividends) | Approve for `dividends` only, never `dividends_common` |
| C11 | cash | cvx:CashAndCashEquivalentsExcludingTimeDeposits | Chevron | "Cash and cash equivalents" | Direct | Approve: the balance sheet's cash line (time deposits shown apart) |
| C12 | interest_expense_net | us-gaap:InterestExpenseOperating | MasTec | "Interest expense, net" | Direct | Approve |
| C13 | interest_expense_net | us-gaap:InterestAndDebtExpense | Marathon Petroleum ("Net interest and other financial costs"), Occidental ("Interest and debt expense, net") | as quoted | D or P: Guohuan's choice | D for Occidental; P for Marathon, whose line includes other financial costs |
| C14 | long_term_debt_noncurrent | us-gaap:NotesPayable; us-gaap:LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities | D.R. Horton ("Total notes payable", unclassified balance sheet), Chevron ("Long-term debt", including current maturities) | as quoted | Proxy (broader: includes current) | P: descriptive only |
| C15 | (family pattern) | debt families matching `AccountsNotesAndLoansReceivableNetCurrent` | Fluor | n/a | Correction | Approve: narrow the debt families so a receivable can never read as debt (open issue 3) |

## Rejected (a different economic measure)

- **Distributions to or from others, not dividends paid to shareholders:**
  - `PaymentsOfDividendsMinorityInterest` (noncontrolling interests, at Walmart, Fluor, EMCOR, Jacobs).
  - `EquityMethodInvestmentDividendsOrDistributions`, `IncomeLossFromEquityMethodInvestmentsNetOfDividendsOrDistributions`
    and `ProceedsFromEquityMethodInvestmentDividendsOrDistributions...` (distributions from investees).
  - `DividendsPayableCurrent` (a liability, not a payment).
- **Repurchases of noncontrolling interests or preferred stock**, which are not buybacks of common equity.
- **Lines that are not the measure in question:**
  - `CostOfGoodsAndServicesSoldDepreciation` / `...Amortization` (MasTec). These are D&A, not cost of sales.
  - `InterestAndOtherIncome` (Costco) and `oxy:InterestDividendsAndOtherIncome`. These are income lines.
  - `mpc:RevenuesAndOtherIncome` and `oxy:RevenuesOperatingAndNonoperating`. These include other income. Revenue
    there stays as mapped.
  - `CapitalExpendituresIncurredButNotYetPaid`. This is a non-cash disclosure, not a payment.
  - `PaymentsToAcquireOtherProductiveAssets` (Quanta, "Cash paid for asset acquisitions"). This is acquisitions.
- **Mission Produce's "Grower payables" and "Other" receivables.** These are components with no exhaustive set;
  sum criterion 3 is not met.
- **Mission Produce's `NotesPayable`.** It sits under current liabilities (0 and 0.5 $m), so it is not
  noncurrent debt.

## Kept as is (outside a map's reach)

- **Operating income absent:** D.R. Horton, Chevron, HCA, Occidental and MasTec. S2 stays unavailable for them.
- **Funding needs that are only bounds (D-157):** Costco and McKesson, for example, report common dividends
  only. Whether common dividends equal total dividends when no preferred stock is outstanding is a methodology
  question, not a mapping one. It is not decided here.
- **Short-term borrowings absent:** Alphabet, McKesson, Costco, Occidental, MasTec, Jacobs and others. They are
  never zero (L122).
- **Maturity tables not tagged:** they stay `not_tagged`.

## Scope of what 5d-ii would build

- Map schema columns:
  - `use` (`direct` or `descriptive`), so a proxy row is shown but never read by a signal.
  - `combine` (a named sum group), with the criterion-3 checks enforced per filing at extraction.
- The approved rows, and the corrected debt family pattern.
- A new pinned `APPROVED_MAP_SHA256`, with a decision row.
- Regression tests over all 21 issuers and Hershey (WWW4). Hershey's 53 of 53 inputs and 16 of 16 equations must
  still hold.

## How Guohuan approves

For each of C1-C15 answer approve, reject, or (for the D-or-P rows) D or P. 5d-ii then writes the exact rows,
shows the diff, and records the approval in a decision row, bound to the three hashes.
