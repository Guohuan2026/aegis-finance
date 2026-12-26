# Pilot company selection

Status: **Hershey (HSY) confirmed as the pilot** by Guohuan on 2026-11-25, with Codex concurring
(D-012). It meets acceptance criteria 1 and 3–7. Criterion 2 is not met on companyfacts alone but is
met once a cited held-for-sale cash line is included (§5). Probe and filing checks run 2026-11-25
with SEC data retrieved that day.

## 1. Criteria

Revised after Codex review (D-002): the calendar test is "a stable fiscal calendar whose actual
period dates can be mapped reliably", not "December year-end".

| # | Criterion | Why |
|---|---|---|
| C1 | US domestic 10-K filer, US GAAP, USD | Best XBRL coverage; avoids FX translation of history in the pilot |
| C2 | Stable, mappable fiscal calendar | Period alignment across statements, filings and macro data |
| C3 | Nonfinancial, no captive finance arm | Captive finance distorts leverage and cash-flow analysis |
| C4 | Positive book equity | Negative equity makes several leverage and return ratios meaningless |
| C5 | Material debt with a laddered maturity profile and a revolver | Credit analysis must have substance |
| C6 | No transformational M&A or pending merger in about 4 years | Forecasts and history need a stable perimeter |
| C7 | Simple segments, moderate pension complexity | Keeps the first validation tractable |
| C8 | Meaningful working capital and an identifiable business-risk driver | Treasury analysis and stress tests need a real lever |
| C9 | Data quality measured by the probe (below) | Decisive; C1–C8 are only priors |

## 2. Shortlist (priors, from general knowledge; every company fact here must be verified against filings before use)

| Ticker | Why it is interesting | Known complications to check |
|---|---|---|
| **HSY** (prior) | Cocoa-cost shock gives forecast, credit stress and valuation a single common driver; commodity-derivative MTM tests the adjusted-EBITDA bridge | Dual share classes with a controlling trust (per-share value, governance); bolt-on acquisitions; derivative accounting; recent management or transaction news to check as of the as-of date |
| RSG (fallback 1) | US-only (no FX); steady cash flows; heavy, laddered debt | Many tuck-in acquisitions (organic growth separation); landfill closure and post-closure obligations (debt-like items) |
| PKG (fallback 2) | Cyclical and capital-intensive; clean stress test | 2025 containerboard acquisition changes the perimeter (C6) |
| VMC | US-only, cyclical construction materials | Acquisitions; asset retirement obligations |
| CHD | Low capex, consumer staples | Acquisitive; lower leverage limits the credit story |

Excluded on priors: Union Pacific (pending Norfolk Southern merger), Waste Management (Stericycle,
2024), Home Depot and McDonald's (negative equity), Deere and Caterpillar (captive finance).

## 3. Data probe (evidence for C9)

`scripts/probe_pilot_feasibility.py` (standard library only):

```bash
export SEC_USER_AGENT="<name or project> <contact email>"   # set by Guohuan; never committed
python3 -I scripts/probe_pilot_feasibility.py fetch <empty raw dir> HSY RSG PKG VMC CHD
python3 -I scripts/probe_pilot_feasibility.py score <same raw dir> HSY RSG PKG VMC CHD
```

It downloads six files (the ticker map and five companyfacts JSONs, paced at 2 requests/s) and
records SHA-256 hashes. It then reports, for FY2019–FY2025, with every figure taken from the
original 10-K for that year so vintages never mix:

- coverage of the 30 inputs a three-statement and credit model needs;
- the cash roll-forward residual per year;
- the balance-sheet residual, only where total liabilities are tagged (never derived);
- how often a value for the same concept and period changed in a later 10-K;
- conflicting duplicate facts within one filing.

Its scoring logic is covered by known-answer tests on synthetic documents
(`tests/test_probe_pilot_feasibility.py`).

**History.** The first attempt (2026-11-25, no contact in the User-Agent) got HTTP 403. With the
contact Guohuan supplied, all six files were retrieved on 2026-11-25 (hashes in
`data/raw/sec/2026-11-25/companyfacts/MANIFEST.json`, git-ignored).

**Probe correction after the first real run (D-010).** The first scoring run fixed one XBRL tag per
input for all years. It reported cash roll-forward residuals of −3.3m for HSY 2019, four for CHD
(2019–2022) and −1.0m for RSG 2025. A diagnostic showed each one exactly equalled an FX-effect line
filed under an alternative tag that year. The probe now resolves tags per filing, counts coverage
across acceptable alternative tags, splits recasts into presentation-precision changes and recasts
beyond rounding, and splits any cash residual into a statement-internal part and a balance-sheet
part. Each change has a test. The HSY 2020/2021 residuals did not disappear with the code change;
they were explained from the filing text (§5).

### Results (corrected probe; FY2019–FY2025; original-10-K basis)

| | HSY | RSG | VMC | CHD | PKG |
|---|---|---|---|---|---|
| Required inputs complete (of 30) | **27** | **28** | 26 | 26 | 23 |
| Missing entirely | BS cash tag¹, diluted shares², pension obligation² | total liabilities | payables, maturities after year 5, pension | maturity ladder (3 tags), pension | total liabilities, maturities after year 5, pension |
| Cash roll-forward | ties 2019, 2022–2025; 2020 +11.4m, 2021 −11.4m, both statement-internal (§5) | ties all years | ties all years | ties all years | ties all years |
| Balance-sheet identity | ties all years (liabilities tagged) | not checkable (liabilities untagged) | ties all years | ties all years | not checkable |
| Recasts beyond rounding / precision-only (of compared) | **0 / 0** (239) | 4 / 26 (267), each 0.1–0.7m | 1 / 39 (252) | 2 / 0 (252): 2021 LT debt 1,610.7m vs 2,202.2m; 2022 SG&A 706m vs 1,117m | 0 / 0 (249) |
| Conflicting duplicates | 0 | 0 | 0 | 0 | 0 |

¹ HSY tags balance-sheet cash with the restricted-cash-inclusive total concept, which the roll-forward
uses; this is a mapping item, not missing data.
² For FY2025, HSY's diluted shares, EPS, cover-page shares outstanding, pension obligation and
revolver capacity have no entity-level facts in companyfacts. That is consistent with per-class (HSY
has Common Stock and Class B Common Stock) and per-plan dimensional tagging, which companyfacts
omits. To confirm from the XBRL instance in M1.

**Caution about the coverage metric.** "Complete" means an acceptable tag has a value; it does not
mean the tags are definitionally equivalent. HSY switches `debt_current` between
`LongTermDebtCurrent` and `ShortTermBorrowings`, and long-term debt between `LongTermDebtNoncurrent`
and `LongTermDebtAndCapitalLeaseObligations` (which includes finance leases). The M1 concept map
must sum components, not take the first tag found (RESEARCH A23).

## 4. Acceptance criteria to confirm the pilot

Criteria 1–4 come from the probe. Criteria 5–7 need **separate filing and exhibit checks**: a
companyfacts probe cannot establish debt-note coverage, agreement terms or transaction eligibility
(Codex review). Locked parameters: FY2019–FY2025, original-10-K basis, the 30 required inputs listed
in the probe.

1. Coverage: at least 27 of 30 required inputs complete for FY2019–FY2025 from companyfacts. Each
   gap has a known route (instance document or cited manual extraction).
2. Cash roll-forward residual within ±1.0 million in every year.
3. Balance-sheet identity holds (directly or with derived total liabilities).
4. Recasts explained: each changed value matches a disclosed restatement, recast or reclassification.
5. Debt instruments (principal, coupon, maturity) obtainable from the latest 10-K instance document or
   debt note.
6. The revolving credit agreement and any financial covenant are locatable as EDGAR exhibits. If no
   maintenance covenant exists, the covenant module uses a labelled illustrative structure that
   Guohuan approves.
7. No pending transformational transaction as of the as-of date (checked against recent 8-Ks).

If HSY fails any of 1–5, the next candidate in order is RSG, then PKG.

(Criterion 3's "derived total liabilities" route must, per D-008, tie the derived total to component
sums. HSY meets criterion 3 directly with tagged total liabilities.)

## 5. HSY evaluation against the acceptance criteria (2026-11-25)

All filings retrieved from EDGAR on 2026-11-25 (16 requests; hashes in
`data/raw/sec/2026-11-25/hsy_filings/MANIFEST.json`). Amounts in thousands of USD as presented.

| # | Result | Evidence |
|---|---|---|
| 1 | **Met:** 27 of 30 | Probe; the three gaps have routes (mapping for cash; instance document for shares and pension) |
| 2 | **Not met on companyfacts alone; met with a cited statement line.** 2020 +11.4m and 2021 −11.4m are statement-internal: the reported net change equals the balance-sheet change | FY2020 10-K (0000047111-21-000007), cash-flow statement (R6): CFO 1,699,657 − CFI 531,280 − CFF 499,228 − FX 6,990 = 662,159 "including cash classified as held for sale"; "Less: Increase in cash and cash equivalents classified as held for sale (see Note 8)" (11,434); net increase 650,725 = 1,143,987 − 493,262. FY2021 10-K (0000047111-22-000017), R7: the same line reverses, +11,434. The line uses a company extension tag that companyfacts omits (RESEARCH A21). VALIDATION §3, written before the data, accepts residuals explained with a citation. All arithmetic re-checked in code. |
| 3 | **Met** directly, all years | Probe |
| 4 | **Met:** no recasts | Probe: 0 beyond rounding, 0 precision-only of 239 |
| 5 | **Met** | FY2025 10-K (0001628280-26-008586), debt note: 13 notes/debentures with coupon, maturity and principal (2.300% due 2026-08-15 through 2.650% due 2050-06-01). Principal sum 5,143,639 equals the maturity ladder (2026: 500,000; 2027: 193,639; 2028: 850,000; 2029: 300,000; 2030: 850,000; thereafter: 2,450,000). Plus finance leases 73,510 and swaps/issuance costs/discounts (32,628) equals reported total long-term debt 5,184,521. Re-checked in code. |
| 6 | **Met:** maintenance covenant located, no amendments found | Five Year Credit Agreement dated 2025-10-21, Ex. 10.1 to 8-K 0001628280-25-045714: $1.875bn unsecured revolver (accordion up to $1.0bn with consent), termination 2030-10-21 with two one-year extension options. **Section 5.03:** while any advance is unpaid or any commitment exists, at each fiscal quarter-end, the ratio of "Pre-Tax Income from Continuing Operations" for four quarters to "Consolidated Interest Expense" ≥ 2.0. **Definitions:** the numerator is net income excluding extraordinary or non-recurring gains and losses, *plus* consolidated net interest expense, income tax expense and non-recurring non-cash charges (EBIT-like, despite its name). The denominator is net interest expense plus capitalised interest. Replaced the 2023 facility ($1.35bn). No amendment appears in the FY2025 10-K exhibit index (item 10.5), in later 8-Ks, or in the 2026 10-Q exhibit lists (the Q3 2026 Exhibit 10.1 is an executive service agreement, not a credit document). |
| 7 | **Met, within the limits of filing-based screening** | Filing index since 2025-01-01: no Form 425, S-4 or merger proxy and no 8-K Item 2.01. The Item 1.01 8-Ks are the October 2025 credit agreement and two February 2025 8-Ks matching the $2.0bn notes issuance described in the FY2025 10-K (those two 8-Ks were not opened). The August 2025 Item 8.01 8-K is a board-chair appointment. Filing-based screening cannot detect undisclosed approaches. |

**Criterion C6 (no transformational M&A in about four years), checked separately at Codex's
request.** Net cash paid for acquisitions (`PaymentsToAcquireBusinessesNetOfCashAcquired`, each
year's original 10-K), as a share of year-end total assets: FY2019 402.2m (4.9%), FY2020 0, FY2021
1,601.1m (15.4%), FY2022 0, FY2023 165.8m (1.4%), FY2024 75.5m (0.6%), FY2025 756.1m (5.5%).
**Assessment (judgment): met.** Spending since FY2022 is bolt-on scale; the largest is FY2025 at
5.5% of assets. The FY2021 acquisitions fall just outside the four-year window but inside the
FY2019–FY2025 data window, so M1 flags FY2021→FY2022 and FY2025→FY2026 as perimeter changes and
separates acquired from organic growth before any growth assumption is set. Deal names and closing
dates are not asserted here; they will be cited from the acquisitions note in M1.

**Findings that shape later milestones.**

- The covenant headroom must use the agreement's definitions. A naive "pre-tax income / interest"
  reading of the 8-K summary understates the numerator, because the definition adds back interest,
  tax and non-recurring non-cash charges. Reconstruction at a named test date belongs to M3 (G3).
  No headroom figure is claimed here.
- The FY2025 10-K narrative says "$1.875 million of available capacity" for a $1.875 billion
  facility. This looks like a typographical error in the filing; it is logged as E-001 in
  `docs/ERRORS.md` and the figure is not used.
- The 2.300% Notes due 2026-08-15 (500,000) matured after the FY2025 10-K. The M1 data window should
  include the 2026 10-Qs so the pilot's debt and liquidity reflect the as-of date.
- Dual share classes need per-class share counts from the XBRL instance or the filing (M1).
