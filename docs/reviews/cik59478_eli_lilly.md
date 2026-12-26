# Review package: Eli Lilly (CIK 59478)

Prepared by Claude on 2026-12-21 (D-228), under Codex JJJ (D-142). **Status: waiting for Guohuan's approval.**

- **Conflict set SHA-256:** `b70a2fcc157fc526079379b33f4e7f27a8124a3c28ffa346956e4fb33b97453d` (19 conflicts).
  The hashed text is `docs/reviews/cik59478_conflicts.json` (without its final newline). Reproduce it with
  `aegis universe review --cik 59478 --design v2`.
- **Filings** (raw zips in `data/raw/sec/2026-12-21-2/cik59478`):

  | Fiscal year | 10-K accession | Filed |
  |---|---|---|
  | 2023 | 0000059478-24-000065 | 2024-02-21 |
  | 2024 | 0000059478-25-000067 | 2025-02-19 |
  | 2025 | 0000059478-26-000013 | 2026-02-12 |

- **The gate's finding:** each of the three 10-Ks passes the issuer gate on its own. The issuer was held only because
  19 comparative totals differ between filings (FFF4, D-130).

## What happened

**1. Whole millions (18 conflicts, each under 1 million).** The earlier 10-Ks print amounts to a tenth of a million. The
FY2025 10-K prints whole millions. So the same 2023 and 2024 totals now differ by 0.1 to 0.8 million.

**2. A tag with a wider meaning (1 conflict).** For 2024 shareholders' equity, the FY2024 10-K tags 14,192.1, the part
that belongs to Lilly's shareholders. The FY2025 10-K uses the same tag for total equity, 14,272. The difference is the
noncontrolling interests, 79.5: 14,192.1 + 79.5 = 14,271.6, the total equity the FY2024 10-K also reports.

## The 19 conflicts, each explained ($ millions)

| # | Conflict (total, period, unit) | Earlier 10-K | FY2025 10-K | Change | Explained by |
|---:|---|---:|---:|---:|---|
| 1 | `lly:CostOfSalesOperatingExpensesAndOtherNet 2023-01-01..2023-12-31 iso4217:USD` | 27,569.5 | 27,570.0 | +0.5 | whole millions instead of tenths |
| 2 | `us-gaap:CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalentsPeriodIncreaseDecreaseIncludingExchangeRateEffect 2023-01-01..2023-12-31 iso4217:USD` | 751.6 | 752.0 | +0.4 | whole millions instead of tenths |
| 3 | `us-gaap:IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest 2023-01-01..2023-12-31 iso4217:USD` | 6,554.6 | 6,554.0 | -0.6 | whole millions instead of tenths |
| 4 | `us-gaap:NetCashProvidedByUsedInFinancingActivities 2023-01-01..2023-12-31 iso4217:USD` | 3,495.6 | 3,496.0 | +0.4 | whole millions instead of tenths |
| 5 | `us-gaap:NetCashProvidedByUsedInInvestingActivities 2023-01-01..2023-12-31 iso4217:USD` | -7,152.7 | -7,153.0 | -0.3 | whole millions instead of tenths |
| 6 | `us-gaap:NetCashProvidedByUsedInOperatingActivities 2023-01-01..2023-12-31 iso4217:USD` | 4,240.1 | 4,240.0 | -0.1 | whole millions instead of tenths |
| 7 | `us-gaap:NetIncomeLoss 2023-01-01..2023-12-31 iso4217:USD` | 5,240.4 | 5,240.0 | -0.4 | whole millions instead of tenths |
| 8 | `lly:CostOfSalesOperatingExpensesAndOtherNet 2024-01-01..2024-12-31 iso4217:USD` | 32,362.3 | 32,363.0 | +0.7 | whole millions instead of tenths |
| 9 | `us-gaap:Assets 2024-12-31 iso4217:USD` | 78,714.9 | 78,715.0 | +0.1 | whole millions instead of tenths |
| 10 | `us-gaap:AssetsCurrent 2024-12-31 iso4217:USD` | 32,739.7 | 32,740.0 | +0.3 | whole millions instead of tenths |
| 11 | `us-gaap:CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalentsPeriodIncreaseDecreaseIncludingExchangeRateEffect 2024-01-01..2024-12-31 iso4217:USD` | 449.8 | 449.0 | -0.8 | whole millions instead of tenths |
| 12 | `us-gaap:IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest 2024-01-01..2024-12-31 iso4217:USD` | 12,680.4 | 12,680.0 | -0.4 | whole millions instead of tenths |
| 13 | `us-gaap:LiabilitiesAndStockholdersEquity 2024-12-31 iso4217:USD` | 78,714.9 | 78,715.0 | +0.1 | whole millions instead of tenths |
| 14 | `us-gaap:LiabilitiesCurrent 2024-12-31 iso4217:USD` | 28,376.6 | 28,376.0 | -0.6 | whole millions instead of tenths |
| 15 | `us-gaap:LiabilitiesNoncurrent 2024-12-31 iso4217:USD` | 36,066.7 | 36,067.0 | +0.3 | whole millions instead of tenths |
| 16 | `us-gaap:NetCashProvidedByUsedInFinancingActivities 2024-01-01..2024-12-31 iso4217:USD` | 1,230.1 | 1,230.0 | -0.1 | whole millions instead of tenths |
| 17 | `us-gaap:NetCashProvidedByUsedInInvestingActivities 2024-01-01..2024-12-31 iso4217:USD` | -9,301.5 | -9,302.0 | -0.5 | whole millions instead of tenths |
| 18 | `us-gaap:NetCashProvidedByUsedInOperatingActivities 2024-01-01..2024-12-31 iso4217:USD` | 8,817.9 | 8,818.0 | +0.1 | whole millions instead of tenths |
| 19 | `us-gaap:StockholdersEquity 2024-12-31 iso4217:USD` | 14,192.1 | 14,272.0 | +79.9 | the tag now holds total equity, which includes noncontrolling interests (see below) |

The earlier 10-K is the FY2024 10-K, and for 2023 also the FY2023 10-K, with the same amounts.

## One inference, stated plainly

Four of the 18 totals moved by more than half a million, which rounding the total alone cannot do. In the FY2025
10-K every one of the 19 totals equals the sum of its own parts exactly. So the totals were most likely added up from
parts already in whole millions. The filing says only that numbers "may not add due to rounding" and that some prior
amounts were reclassified. Some "other" lines inside the totals changed by more, as a regrouping would do, but the
totals did not. No difference is large enough to be a changed result.

## How this was checked

Claude ran a scratch script once, on 2026-12-21. It read the three zips with the project's own loader
(`aegis.xbrl.filing`) and asserted every amount on this page against the tagged facts. Every assertion held. The
script is not part of the test suite (L117).

## What approving means

- **It means:** the 19 differences are a change of rounding and of one tag's meaning, not a data error.
  Eli Lilly is then "cleared", which counts as admitted in the universe gate (Codex JJJ1). The monitor's own input
  checks still come after that.
- **It does not choose figures.** By the point-in-time rule, a value used at a date is the one filed by that date.
- **It binds to this evidence only (JJJ2).** A different conflict set changes the hash, and the approval stops counting.
