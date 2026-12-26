# Review package: PayPal Holdings (CIK 1633917)

Prepared by Claude on 2026-12-21 (D-228), under Codex JJJ (D-142). **Status: waiting for Guohuan's approval.**

- **Conflict set SHA-256:** `2b7be953ee4aa6762a23f91266ae7228673c623b400af8675065aeb78fbb4328` (7 conflicts).
  The hashed text is `docs/reviews/cik1633917_conflicts.json` (without its final newline). Reproduce it with
  `aegis universe review --cik 1633917 --design v2`.
- **Filings** (raw zips in `data/raw/sec/2026-12-21-2/cik1633917`):

  | Fiscal year | 10-K accession | Filed |
  |---|---|---|
  | 2023 | 0001633917-24-000024 | 2024-02-08 |
  | 2024 | 0001633917-25-000019 | 2025-02-04 |
  | 2025 | 0001633917-26-000024 | 2026-02-03 |

- **The gate's finding:** each of the three 10-Ks passes the issuer gate on its own. The issuer was held only because
  7 comparative totals differ between filings (FFF4, D-130).

## What happened

**1. A withdrawn SEC rule (five conflicts, 2,886 each).** Under SAB 121, PayPal recorded the crypto assets it holds for
customers as both an asset and a liability: 2,886 at 2024-12-31. The SEC withdrew that rule in January 2025 with SAB
122, to be applied "on a fully retrospective basis". The FY2025 10-K removes both sides from the 2024 balance sheet and
shows the change in a table: total assets 81,611 to 78,725, total liabilities 61,194 to 58,308.

**2. More counted as cash (two conflicts, 100 each).** The 2024 figures for investing cash flow and for the change in
cash are each 100 higher in the FY2025 10-K. Its balance sheet also shows 101 more cash for 2024.

## The 7 conflicts, each explained ($ millions)

| # | Conflict (total, period, unit) | Earlier 10-K | FY2025 10-K | Change | Explained by |
|---:|---|---:|---:|---:|---|
| 1 | `us-gaap:Assets 2024-12-31 iso4217:USD` | 81,611 | 78,725 | -2,886 | crypto safeguarding asset of 2,886 no longer recorded (SAB 122) |
| 2 | `us-gaap:AssetsCurrent 2024-12-31 iso4217:USD` | 61,092 | 58,206 | -2,886 | crypto safeguarding asset of 2,886 no longer recorded (SAB 122) |
| 3 | `us-gaap:CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalentsPeriodIncreaseDecreaseIncludingExchangeRateEffect 2024-01-01..2024-12-31 iso4217:USD` | 556 | 656 | +100 | 101 moved from other current assets into cash, less 1 in customer-account cash |
| 4 | `us-gaap:Liabilities 2024-12-31 iso4217:USD` | 61,194 | 58,308 | -2,886 | crypto safeguarding liability of 2,886 no longer recorded (SAB 122) |
| 5 | `us-gaap:LiabilitiesAndStockholdersEquity 2024-12-31 iso4217:USD` | 81,611 | 78,725 | -2,886 | crypto safeguarding liability of 2,886 no longer recorded (SAB 122) |
| 6 | `us-gaap:LiabilitiesCurrent 2024-12-31 iso4217:USD` | 48,376 | 45,490 | -2,886 | crypto safeguarding liability of 2,886 no longer recorded (SAB 122) |
| 7 | `us-gaap:NetCashProvidedByUsedInInvestingActivities 2024-01-01..2024-12-31 iso4217:USD` | 1,589 | 1,689 | +100 | 101 moved from other current assets into cash, less 1 in customer-account cash |

## The lines behind them ($ millions, 2024)

| Line | FY2024 10-K | FY2025 10-K | Change |
|---|---:|---:|---:|
| Prepaid expenses and other current assets | 4,651 | 1,664 | -2,987 = -2,886 - 101 |
| Accrued expenses and other current liabilities | 8,478 | 5,592 | -2,886 |
| Cash and cash equivalents | 6,561 | 6,662 | +101 |
| Cash, cash equivalents and restricted cash | 22,390 | 22,490 | +100 |
| Cash held in customer accounts | 15,828 | 15,827 | -1 |
| Investing cash flow, other (cash in) | 159 | 259 | +100 |

## Totals that do not change

Both filings give the same 2024 equity (20,417), net income (4,147), operating cash flow (7,450) and
financing cash flow (-8,276).

## One inference, stated plainly

The filing does not say what the 101 of cash is. It says only that certain prior-year amounts "have been reclassified to
conform". The likely cause is PayPal's own holding of PYUSD, a dollar stablecoin: the FY2025 cash policy lists PYUSD as
a cash equivalent, and the FY2024 policy does not. The figures fit a move from other current assets into cash, but no
tagged figure names PYUSD. The size and place of the move are facts; the reason is an inference.

## How this was checked

Claude ran a scratch script once, on 2026-12-21. It read the three zips with the project's own loader
(`aegis.xbrl.filing`) and asserted every amount on this page against the tagged facts. Every assertion held. The
script is not part of the test suite (L117).

## What approving means

- **It means:** the 7 differences are a disclosed accounting change and a reclassification, not a data error.
  PayPal is then "cleared", which counts as admitted in the universe gate (Codex JJJ1). The monitor's own input
  checks still come after that.
- **It does not choose figures.** By the point-in-time rule, a value used at a date is the one filed by that date.
- **It binds to this evidence only (JJJ2).** A different conflict set changes the hash, and the approval stops counting.
