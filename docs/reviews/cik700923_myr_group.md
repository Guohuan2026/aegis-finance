# Review package: MYR Group (CIK 700923)

Prepared by Claude on 2026-12-21 (D-228), under Codex JJJ (D-142). **Status: waiting for Guohuan's approval.**

- **Conflict set SHA-256:** `cf5ad563bcdc197e8abb30ad89d43e7cd566dd584dc8690f94db39cbc6cb68fc` (5 conflicts).
  The hashed text is `docs/reviews/cik700923_conflicts.json` (without its final newline). Reproduce it with
  `aegis universe review --cik 700923 --design v2`.
- **Filings** (raw zips in `data/raw/sec/2026-12-21-2/cik700923`):

  | Fiscal year | 10-K accession | Filed |
  |---|---|---|
  | 2023 | 0000700923-24-000008 | 2024-02-28 |
  | 2024 | 0000700923-25-000006 | 2025-02-26 |
  | 2025 | 0000700923-26-000007 | 2026-02-25 |

- **The gate's finding:** each of the three 10-Ks passes the issuer gate on its own. The issuer was held only because
  5 comparative totals differ between filings (FFF4, D-130).

## What happened

The FY2025 10-K changed where it shows retainage (money customers hold back until work is done) on contracts billed
ahead of the work. It used to be a contract asset. It is now taken off contract liabilities. Note 1 of the FY2025 10-K
calls it "an immaterial revision" and says it was applied to the earliest period presented. Its contract liabilities
table shows the amount for 2024 on its own line: "Less: retainage receivables", 85,255.

## The 5 conflicts, each explained ($ thousands, at 2024-12-31)

| # | Conflict (total, period, unit) | Earlier 10-K | FY2025 10-K | Change | Explained by |
|---:|---|---:|---:|---:|---|
| 1 | `us-gaap:Assets 2024-12-31 iso4217:USD` | 1,574,059 | 1,488,804 | -85,255 | retainage of 85,255 now netted in contract liabilities |
| 2 | `us-gaap:AssetsCurrent 2024-12-31 iso4217:USD` | 1,014,662 | 929,407 | -85,255 | retainage of 85,255 now netted in contract liabilities |
| 3 | `us-gaap:Liabilities 2024-12-31 iso4217:USD` | 973,699 | 888,444 | -85,255 | retainage of 85,255 now netted in contract liabilities |
| 4 | `us-gaap:LiabilitiesAndStockholdersEquity 2024-12-31 iso4217:USD` | 1,574,059 | 1,488,804 | -85,255 | retainage of 85,255 now netted in contract liabilities |
| 5 | `us-gaap:LiabilitiesCurrent 2024-12-31 iso4217:USD` | 748,900 | 663,645 | -85,255 | retainage of 85,255 now netted in contract liabilities |

## The two lines behind them ($ thousands, at 2024-12-31)

| Line | FY2024 10-K | FY2025 10-K | Change |
|---|---:|---:|---:|
| Contract assets, net | 301,942 | 216,687 | -85,255 |
| Contract liabilities | 321,958 | 236,703 | -85,255 |

## Totals that do not change

Both filings give the same 2024 shareholders' equity (600,360), net income (30,263) and operating cash flow
(87,115).

## How this was checked

Claude ran a scratch script once, on 2026-12-21. It read the three zips with the project's own loader
(`aegis.xbrl.filing`) and asserted every amount on this page against the tagged facts. Every assertion held. The
script is not part of the test suite (L117).

## What approving means

- **It means:** the 5 differences are a disclosed change of presentation, not a data error.
  MYR Group is then "cleared", which counts as admitted in the universe gate (Codex JJJ1). The monitor's own input
  checks still come after that.
- **It does not choose figures.** By the point-in-time rule, a value used at a date is the one filed by that date.
- **It binds to this evidence only (JJJ2).** A different conflict set changes the hash, and the approval stops counting.
