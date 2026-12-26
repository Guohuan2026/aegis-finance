# Review package: Occidental Petroleum (CIK 797468)

Prepared by Claude on 2026-12-15 (D-145), under Codex JJJ (D-142). **Status: waiting for Guohuan's approval.**

- **Conflict set SHA-256:** `bb160bf33ae83f7e9c93388882b398325aa73c3b551184e9b78ff6b75a3310b7` (18 conflicts).
  The hashed text is `docs/reviews/cik797468_conflicts.json` (without its final newline). Reproduce it with
  `aegis universe review --cik 797468`.
- **Filings** (raw zips in `data/raw/sec/2026-12-15-5/cik797468`):

  | Fiscal year | 10-K accession | Filed |
  |---|---|---|
  | 2023 | 0000797468-24-000034 | 2024-02-14 |
  | 2024 | 0000797468-25-000029 | 2025-02-18 |
  | 2025 | 0001628280-26-009059 | 2026-02-18 |

- **The gate's finding:** each of the three 10-Ks passes the issuer gate on its own. Occidental was held only
  because 18 comparative totals differ between filings (FFF4, D-130).

## What happened

The FY2025 10-K reports OxyChem, Occidental's chemical business, as discontinued operations held for sale. Its
figures are tagged with the member `oxy:OxyChemMember` on the held-for-sale axis. That filing recasts 2023 and 2024:
OxyChem's revenue, costs, income, cash flows and 2024 year-end balances leave the continuing-operations lines.
Group totals that include both kinds of operations do not change.

## OxyChem as the FY2025 10-K reports it ($ millions)

| Item | 2023 | 2024 |
|---|---:|---:|
| Revenues, operating and non-operating | 5,087 | 4,924 |
| of which gains on sales of assets and others | 0 | 239 |
| Costs and other deductions | 3,428 | 4,742 |
| Income from equity investments and other | 108 | 103 |
| Income before income taxes | 1,767 | 285 |
| Income tax | 403 | 73 |
| Income from discontinued operations, net of tax | 1,364 | 212 |
| Operating cash flow, discontinued | 2,073 | 920 |
| Investing cash flow, discontinued | -517 | |
| Financing cash flow, discontinued | -4 | |

At 2024-12-31, OxyChem held property, plant and equipment of 3,515. Its noncurrent liabilities were 333:
asset retirement obligations 119, other deferred credits 215, and long-term debt -1.

The FY2024 10-K had already reported 2024 discontinued operations of 182 (net of tax). That filing also reported
2024 discontinued operating cash flow of -300.

## The 18 conflicts, each explained ($ millions; change = FY2025 10-K minus the earlier 10-K)

| # | Conflict (total, period, unit) | Earlier 10-K | FY2025 10-K | Change | Explained by |
|---:|---|---:|---:|---:|---|
| 1 | `oxy:CostsAndOtherDeductions 2023-01-01..2023-12-31 iso4217:USD` | 23,023 | 19,595 | -3,428 | OxyChem costs moved out |
| 2 | `oxy:IncomeLossFromContinuingOperationsBeforeNonoperatingIncomeExpenseEquityMethodInvestmentsIncomeTaxesNoncontrollingInterest 2023-01-01..2023-12-31 iso4217:USD` | 5,895 | 4,236 | -1,659 | OxyChem revenue 5,087 less costs 3,428 |
| 3 | `oxy:RevenuesOperatingAndNonoperating 2023-01-01..2023-12-31 iso4217:USD` | 28,918 | 23,831 | -5,087 | OxyChem revenue moved out |
| 4 | `us-gaap:IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest 2023-01-01..2023-12-31 iso4217:USD` | 6,429 | 4,662 | -1,767 | OxyChem income before tax |
| 5 | `us-gaap:IncomeLossFromContinuingOperationsIncludingPortionAttributableToNoncontrollingInterest 2023-01-01..2023-12-31 iso4217:USD` | 4,696 | 3,332 | -1,364 | OxyChem net income (1,767 less tax 403); total profit 4,696 unchanged |
| 6 | `us-gaap:NetCashProvidedByUsedInFinancingActivitiesContinuingOperations 2023-01-01..2023-12-31 iso4217:USD` | -4,890 | -4,886 | +4 | OxyChem financing -4; total financing -4,890 unchanged |
| 7 | `us-gaap:NetCashProvidedByUsedInInvestingActivitiesContinuingOperations 2023-01-01..2023-12-31 iso4217:USD` | -6,980 | -6,463 | +517 | OxyChem investing -517; total investing -6,980 unchanged |
| 8 | `us-gaap:NetCashProvidedByUsedInOperatingActivitiesContinuingOperations 2023-01-01..2023-12-31 iso4217:USD` | 12,308 | 10,235 | -2,073 | OxyChem operating cash 2,073; total 12,308 unchanged |
| 9 | `us-gaap:NonoperatingIncomeExpense 2023-01-01..2023-12-31 iso4217:USD` | 534 | 426 | -108 | OxyChem equity income moved out |
| 10 | `oxy:CostsAndOtherDeductions 2024-01-01..2024-12-31 iso4217:USD` | 23,672 | 18,930 | -4,742 | OxyChem costs moved out |
| 11 | `oxy:IncomeLossFromContinuingOperationsBeforeNonoperatingIncomeExpenseEquityMethodInvestmentsIncomeTaxesNoncontrollingInterest 2024-01-01..2024-12-31 iso4217:USD` | 3,208 | 3,265 | +57 | revenue out 4,685 (see 12), costs out 4,742 |
| 12 | `oxy:RevenuesOperatingAndNonoperating 2024-01-01..2024-12-31 iso4217:USD` | 26,880 | 22,195 | -4,685 | OxyChem revenue 4,924 less the 239 gain, which was already outside continuing operations (see below) |
| 13 | `us-gaap:DeferredCreditsAndOtherLiabilitiesNoncurrent 2024-12-31 iso4217:USD` | 16,466 | 16,465 | -1 | OxyChem's retirement obligations 119 and other deferred credits 215 out; its noncurrent held-for-sale liabilities 333 shown in this total |
| 14 | `us-gaap:IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest 2024-01-01..2024-12-31 iso4217:USD` | 4,070 | 4,024 | -46 | OxyChem income before tax 285 less the 239 gain |
| 15 | `us-gaap:IncomeLossFromContinuingOperationsIncludingPortionAttributableToNoncontrollingInterest 2024-01-01..2024-12-31 iso4217:USD` | 2,896 | 2,866 | -30 | discontinued net income now 212, was 182; total profit 3,078 unchanged |
| 16 | `us-gaap:NetCashProvidedByUsedInOperatingActivitiesContinuingOperations 2024-01-01..2024-12-31 iso4217:USD` | 11,739 | 10,519 | -1,220 | discontinued operating cash now 920, was -300; total 11,439 unchanged |
| 17 | `us-gaap:NonoperatingIncomeExpense 2024-01-01..2024-12-31 iso4217:USD` | 862 | 759 | -103 | OxyChem equity income moved out |
| 18 | `us-gaap:PropertyPlantAndEquipmentAndFinanceLeaseRightOfUseAssetAfterAccumulatedDepreciationAndAmortization 2024-12-31 iso4217:USD` | 69,378 | 65,863 | -3,515 | OxyChem property, plant and equipment moved to held for sale |

The earlier 10-K is the FY2023 10-K, the FY2024 10-K, or both, as the conflict set names. For 2023 investing and
financing cash, it is the FY2023 10-K only.

## Totals that do not change

The totals that include both continuing and discontinued operations are the same in every filing that reports
them:

- operating cash flow: 12,308 (2023) and 11,439 (2024);
- investing cash flow: -6,980 (2023);
- financing cash flow: -4,890 (2023);
- profit including noncontrolling interest: 4,696 (2023) and 3,078 (2024).

Tax moves in step. For 2023, continuing tax fell from 1,733 to 1,330, the 403 of OxyChem tax. For 2024 it fell from
1,174 to 1,158: OxyChem's 73 less the 57 of tax on the 239 gain.

## One inference, stated plainly

The 2024 figures close only on one reading. The FY2024 10-K's 2024 discontinued income of 182 is a gain of 239
before tax, with 57 of tax. The FY2025 10-K files it inside OxyChem's 2024 revenue. The 239 is tagged in the FY2025
10-K, and the 182 in the FY2024 10-K. The 57 tax is the difference, not a tagged figure. Every identity holds with
it: conflicts 11, 12, 14 and 15, and the 2024 tax change. No other reading closes all of them.

## How this was checked

Claude ran a scratch script once, on 2026-12-15. It read the three zips with the project's own loader
(`aegis.xbrl.filing`) and asserted every change in the table above against the tagged OxyChem facts. It also
asserted the unchanged totals and the tax identities. Every assertion held. All the OxyChem facts used carry
`oxy:OxyChemMember`. The script is not part of the test suite (L117).

## What approving means

- **It means:** the 18 differences are a disclosed recast, not a data error. Occidental is then "cleared", which
  counts as admitted in the universe gate (Codex JJJ1).
- **It does not choose figures.** It does not say which of the differing figures later increments use. By the
  point-in-time rule, a value used at a date is the one filed by that date. So the recast 2023 and 2024 figures exist
  only from 2026-02-18.
- **It binds to this evidence only (JJJ2).** If any of the three filings, or the code that finds conflicts, gives a
  different conflict set, the hash changes. The approval then stops counting, and the gate says so.
