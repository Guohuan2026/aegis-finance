# Methodology: M1 data and accounting foundation, M2 three-statement model

How Aegis turns SEC filings into standardized annual statements and checks them (§1–§15), and how
the three-statement model projects them (§16). The code paths are `src/aegis/store`,
`src/aegis/standardize`, `src/aegis/qa` and `src/aegis/model`. Limitations are listed in
[LIMITATIONS.md](LIMITATIONS.md) and the gate status in [GATES.md](GATES.md).

## 1. Sources and storage

- **Source:** the SEC companyfacts JSON for one company (`data.sec.gov/api/xbrl/companyfacts`). It
  holds entity-level facts in standard taxonomies. Dimensional facts and company extension elements
  are not included (L1).
- **Raw snapshots** are saved unchanged under `data/raw/<source>/<date>/`, next to a `MANIFEST.json`
  that records each file's sha256, URL and retrieval time. `aegis build` re-checks the hash before
  loading and stops if the file changed.
- **The DuckDB database is derived.** It can always be rebuilt from the raw snapshots plus the
  curated overrides (`data/curated/overrides.csv`).

## 2. Loading facts

- The natural key of a fact is (CIK, taxonomy, concept, unit, period start, period end, accession);
  `fact_id` is its hash.
- **Every vintage is kept.** A period reported in three 10-Ks gives three rows.
- **Duplicates:** the same key repeated with the same value collapses to one row. The same key with
  different values loads *none* of them and records a `conflicting_duplicate` exception, so nothing
  downstream silently picks one.
- **Exact values:** the JSON is parsed with decimal arithmetic, so no binary floating point is
  involved. Values are stored as `DECIMAL(38, 6)`, and a value with more than six decimals is
  refused, never rounded.
- **Idempotent:** loading the same bytes again does nothing. If a later snapshot changes a value
  already stored, the stored value is kept and a `snapshot_value_change` exception is recorded.
- Each load runs in one transaction.

## 3. Annual periods and fiscal years

- The annual periods of a 10-K or 10-K/A are its distinct us-gaap duration periods of 350–380 days
  (52/53-week years included) that carry at least five facts. For each period end, the start is the
  most common start date among those facts.
- **Fiscal-year label:** the calendar year in which the period ends; a period ending on 1–7 January
  belongs to the previous year (L14).
- The latest annual period in a filing is that filing's *current* year; the others are comparative
  columns.

## 4. Coherent filing basis

Each statement-period (income statement, balance sheet or cash flow statement for one fiscal year)
comes from **exactly one filing**. Figures from different vintages are never mixed within a
statement.

| Basis | Source filing for a statement-period |
|---|---|
| `as_first_reported` | The original 10-K in which that year is the current year |
| `latest` | The most recently filed annual filing that reports the statement's anchor line for that period |
| `as_of:YYYY-MM-DD` | As `latest`, among filings available at the market close of that date (§4.1) |

The anchor lines are revenue for the income statement, total assets for the balance sheet and
operating cash flow for the cash flow statement. The opening cash balance in a cash flow statement
comes from the same filing as the rest of that statement.

### 4.1 Availability: the market-close cutoff (D-022)

- A value stamped `as_of:D` may use a filing only if EDGAR accepted it by the close of the last
  NYSE session on or before D: 16:00 ET, or 13:00 ET on early-close days.
- **Acceptance times** come from the SEC submissions feed (`filing_acceptance`, stored in UTC).
- **Missing acceptance time:** the filing becomes usable at the first close strictly after its
  filing date, and `explain()` marks it as a filing-date fallback. For HSY this applies to the
  FY2019 and FY2020 10-Ks, which appear only in the feed's older pages (L5).
- **Calendar:** the NYSE calendar is rule-based (`aegis/market_calendar.py`). It covers regular
  holidays, early closes and listed unscheduled closures, for 2000–2028 (L18).
- **Example:** the FY2025 10-K was accepted on 2026-02-17 at 16:20:15 ET, after the close. So
  `as_of:2026-02-17` ends at FY2024, and `as_of:2026-02-18` includes FY2025.
- **Cross-check:** the filing dates in the two SEC feeds are compared, and any disagreement is
  recorded as a `filing_date_mismatch` exception. HSY has none.

## 5. Line items and the concept map

- `standardize/line_items.csv` defines 58 line items: statement, period type (duration, instant at
  period end, or opening instant), whether required, a formula for derived lines, and a label.
- `standardize/concept_map.csv` lists the candidate XBRL concepts for each line item in priority
  order, each with a sign. **Concepts are resolved per filing:** for each statement-period, the
  first candidate the source filing reports is used, because filers switch tags between years
  (HSY changed its debt and PP&E tags in FY2021).
- **Sign convention:** income-statement lines carry their effect on income (expenses negative);
  cash-flow lines carry their effect on cash (outflows negative); balance-sheet lines are positive
  balances. With this convention every check is a plain sum.
- **Fallbacks with different semantics are only allowed when a check confirms them:**
  - HSY tags its balance-sheet cash line with the restricted-cash-inclusive concept; the
    current-assets footing confirms it.
  - Where total equity including non-controlling interests is not tagged, parent equity is used;
    the balance-sheet identity confirms that no non-controlling interest is missing.
- **Derived lines:**
  - `total_debt` = short-term debt + current portion of long-term debt + long-term debt, built
    from components (RESEARCH A23).
  - `other_operating` = operating income − gross profit − SG&A. This is a **diagnostic only**: it is
    used in no check and is not a validated line.
- **Supplement-only lines:** `restructuring_costs`, `impairment_charges` and
  `held_for_sale_cash_change`. HSY prints these lines but tags them with company extension
  elements, which companyfacts omits. The generic concepts `RestructuringCharges` and
  `AssetImpairmentCharges` are deliberately not mapped, because their scope can include amounts
  presented within other lines. For HSY, `RestructuringCharges` is total realignment cost, not the
  face line (E-002).

## 6. Overrides

- **Kinds:** a *correction* replaces a reported value; a *supplement* adds a printed line that the
  feed lacks. Each override names the filing (`accession`), fiscal year and line item it belongs
  to, and applies only when that filing is the source of the statement-period. Loading fails
  without a citation and a reason.
- **Evidence rule:**
  - Supplements are typed from the filing's financial statements.
  - The printed statement (the 10-K document) governs.
  - SEC's R-page renderings are used only where their figures foot to the filing's own subtotals.
    E-002 shows why: one rendering did not foot.
- Supplements enter in the standardized sign convention. Lines printed as zero or a dash are not
  entered, because an absent optional term counts as zero in the checks.
- Every override is traceable in the output (`source = 'override'`, `override_id`). HSY has 30
  supplements, all cited; Guohuan approved them on 2026-11-28 (H9; L36 on the evidence).

## 7. Accounting QA

Each check sums signed line items from one statement-period and compares the sum with a reported
total from the same filing (`residual = computed − expected`).

| Check | Terms → total |
|---|---|
| `bs_identity` | total liabilities + total equity → total liabilities and equity |
| `bs_assets_equal_claims` | total assets → total liabilities and equity |
| `bs_current_assets_footing` | cash + receivables + inventory + prepaid and other → total current assets |
| `bs_total_assets_footing` | current assets + PP&E + goodwill + intangibles + deferred tax assets + other → total assets |
| `bs_current_liabilities_footing` | payables + accrued + accrued taxes + short-term debt + current LTD → total current liabilities |
| `bs_total_liabilities_footing` | current liabilities + LTD + other long-term + deferred tax liabilities → total liabilities |
| `is_gross_profit` | revenue + cost of goods sold → gross profit |
| `is_operating_income` | gross profit + SG&A + restructuring + impairment → operating income |
| `is_pretax_income` | operating income + interest, net + other non-operating → pre-tax income |
| `is_net_income` | pre-tax income + income tax + NCI share → net income attributable |
| `cf_statement_internal` | CFO + CFI + CFF + FX effect + held-for-sale change → net change in cash |
| `cf_balance_link` | opening cash + net change in cash → closing cash |

- **Optional terms** (for example FX effect, NCI share, the supplement-only lines) count as zero when
  not reported, and the result says which ones were absent. If a missing optional term was in fact
  nonzero, the check fails and shows the gap.
- **Missing required inputs** give `missing_input`, never an assumed value.
- **Tolerance from display rounding:** each printed value may be off by half a display unit, so a
  check over *n* values tolerates *n* × 0.5 × unit. The unit is the largest power of ten (up to a
  million) that divides **every value of that statement**. Inferring it from a single check's few
  values was a bug (D-020).
- **Nothing is plugged.** A residual is reported, never absorbed.

## 8. Golden files (D-021)

The printed 10-Ks are evidence independent of the XBRL feed (E1).

- **Locked scope:** FY2021–FY2025, both bases, all three statements, which makes 30
  statement-periods. `tests/golden/locked_scope.csv` fixes the filing each must come from.
- **Files:** one per 10-K, FY2021–FY2025 (`tests/golden/hsy_fy20XX_10k.csv`, 691 values in all).
  Each holds every standardized line of the filing's three statements, for every printed column.
  - The FY2025 file was typed by hand.
  - The FY2021–FY2024 files were extracted by `scripts/make_golden.py`, which reproduces the
    hand-typed FY2025 file exactly (133/133).
- **Extraction:**
  - `scripts/extract_statements.py` reads the statement tables from the HTML.
  - `tests/golden/label_map.csv` maps each printed caption, never an XBRL concept, to a line item
    and a sign: 63 captions are mapped, and 40 are excluded on purpose (marked `-`).
  - The script stops on an unmapped caption, on a statement not stated in thousands, or on column
    headers that are not consecutive years.
- **Tests:**
  - Every file foots internally under the twelve checks.
  - On each basis, every standardized value in scope equals the printed value to within $500, and
    comes from the locked filing.
  - No standardized value in scope is absent from the printed statement.
  - A printed dash counts as zero, so an absent optional line agrees with it.
- **Outside the scope:** FY2019–FY2020 rely on the footing checks and the cited supplements (L12).

## 9. Logical reproducibility

`table_checksums` hashes the sorted, canonical rows of `filing`, `filing_acceptance`, `fact`,
`data_exception`, `override`, `std_financials`, `qa_result` and `output_dependency`. Two clean builds from the same inputs must give
identical checksums (tested). `source_snapshot` is excluded because it holds file paths and
retrieval metadata. DuckDB file bytes are never compared.

## 10. Lineage and `explain()` (D-023)

- **Dependency records:** `aegis build` stores, for every standardized value, what it was computed
  from (`output_dependency`). That is one of: a reported fact (with its concept-map sign), a cited
  override, or the standardized terms of its formula. Each record carries the rule (`calc_id`) and
  a hash of `line_items.csv` and `concept_map.csv` (`definition_version`).
- **`aegis explain`** follows these records down to the fact, then the filing (with its acceptance
  time and first usable close), then the raw snapshot (hash, URL, retrieval time).
  - An override shows its citation, author and approval status.
  - A correction also shows the reported fact it replaces.
- **`aegis sample`** writes a seeded sample, stratified by source kind (fact, override, derived), for
  reviewer sign-off (`docs/G1_EXPLAIN_SAMPLE.md`).
- **Tests:** every value has its records; every reported value equals sign × fact; every derived
  value equals the signed sum of its terms.

## 11. Debt instruments and facilities (D-024)

- **The table:** `data/curated/debt_instruments.csv` lists each instrument at a balance-sheet date,
  with the filing it comes from and a citation (page, caption, amount). It covers:
  - notes and debentures (coupon, maturity, principal);
  - finance leases;
  - the carrying adjustment (swaps, issuance costs, discounts);
  - short-term borrowings;
  - facilities (size, maturity, terms).

  Loading fails without a citation, or without the terms that a row's kind needs.
- **Tie-outs:** `aegis.debt.tieouts` checks the table against independent figures in the same
  filing:
  - principal due in each year, against the XBRL maturity ladder;
  - finance leases, against `FinanceLeaseLiability`;
  - long-term, short-term and total debt, against the standardized balance sheet.

  The tolerance is half a printed unit per value. Nothing is plugged.
- **HSY at 2025-12-31:** 13 notes and debentures (principal 5,143,639 thousand). All 11 tie-outs
  pass with zero residual. The revolver ($1.875 billion, to 2030-10-21) has no stated drawn amount,
  so none is entered.
- **Quarter ends (D-027):** each 10-Q's debt note gives a snapshot at its quarter end, typed at the
  granularity printed. 10-Qs carry no principal maturity ladder, so `aegis.debt.quarter_tieouts`
  checks the snapshot against the same 10-Q's XBRL:
  - finance leases, against `FinanceLeaseLiability`;
  - notes + finance leases + carrying adjustment, against the total `LongTermDebt`;
  - the same sum, against current plus non-current debt resolved with the concept map;
  - short-term borrowings, against `ShortTermBorrowings`, and the total of all three lines.
- **Roll-forward:** `aegis.debt.rollforward` compares each note's principal between consecutive
  snapshots. A fall to nil with the maturity date inside the interval is `matured`. Any other change
  is `unexplained` and needs a cited reason (issuance, repurchase or a typing error). An instrument
  absent from a later snapshot is `missing`, never assumed repaid.
- **HSY 2026:** all 15 quarterly tie-outs pass with zero residual. The only movement in 39 is the
  2.300% Notes, 500,000 thousand to nil between 2026-06-28 and 2026-09-27 (maturity 2026-08-15;
  the Q3 10-Q footnote confirms repayment at maturity). Commercial paper reappears in Q2 (264,271)
  and Q3 (269,116), as printed in the short-term debt table.

## 12. Share counts by class (D-026)

- **Source:** the equity captions on the printed balance sheet, which state exact counts, for
  example "Common stock, shares issued: 163,439,248 in 2022 and 160,939,248 in 2021".
  `scripts/make_share_counts.py` reads them from each 10-K (FY2020–FY2025, and 2019 from the FY2020
  comparative column) into `data/curated/share_counts.csv`. Each comparative must equal the count
  the prior 10-K printed for that year, or the script stops.
- **Classes:** Common and Class B issued, and treasury shares. The caption reads "Treasury—common
  stock", so treasury shares are allocated to Common only. Cover-page (dei) counts are at a later
  date and are not mixed in.
- **Tie-outs:** companyfacts has entity-level totals only, so `aegis.shares.tieouts` compares, in
  the same filing and at the same date, exactly:
  - Common + Class B issued, against `CommonStockSharesIssued`;
  - treasury, against `TreasuryStockCommonShares` (or `TreasuryStockShares` where that is the tag
    used);
  - issued − treasury, against `CommonStockSharesOutstanding`.
- **HSY:** 20 of 21 checks pass. The 2019 issued total fails by the 138,348,719 shares retired in
  2019, because the filer's XBRL keeps the pre-retirement count (E-003). The failure is kept.
- **Per-share inputs:** `aegis.shares.outstanding_by_class` gives issued, treasury and outstanding
  shares per class and date (for example 148,226,142 Common and 54,613,514 Class B outstanding at
  2025-12-31).

## 13. Perimeter changes (D-028)

- **Events:** `data/curated/perimeter_events.csv` lists business acquisitions and divestitures, one
  row per event and citing filing: Note 2 of each 10-K, and a 10-Q only where it changes what the
  latest 10-K says. Each row carries the closing date (with its printed precision), the segment as
  that filing presents it, the consideration as printed, the allocation status, and verbatim quotes.
  Asset sales such as facilities are not perimeter events. An event's nature is one of:
  - `revenue`: a business with sales of its own;
  - `capacity`: manufacturing assets with no acquired sales (Weaver, 2023);
  - `non_operating`: out of operation before the comparison years (LSFC, sold January 2021).
- **Basis:** like the statements (§4), `as_first_reported` reads each event from its first citing
  filing, and `latest` or `as_of:D` from the latest one usable at the cutoff (§4.1). So Dot's is
  894,166 thousand as first reported and 891,169 after measurement-period adjustments, and no
  event appears before a filing that discloses it was usable.
- **Flags:** an event closing in fiscal year t touches two comparisons: t−1→t (part year) and
  t→t+1 (annualisation). Both are flagged, including the comparison into the year after the last
  reported one. The tier is a screen, not a sales measure: consideration of at least 5% of total
  assets at the fiscal year-end before closing is `material`, less is `minor`, and an event without
  a printed amount, or without that year-end, is `unsized`.
- **Growth bridge:** `data/curated/acquisition_contributions.csv` holds each MD&A net-sales bridge,
  with the printed total growth and the "benefit from net acquisitions and divestitures" in
  percentage points, marked where the filing says "approximately". For each comparison:
  - reported growth is computed from the standardized `revenue` and must match the printed
    growth within 0.05 percentage points (`growth_check`);
  - growth excluding the disclosed net M&A effect = reported growth − the contribution. It is not
    organic growth: currency and other bridge items remain in it;
  - where a revenue event touches the comparison but the bridge names no acquisition effect, the
    figure is left blank (`not_disclosed`). An omitted contribution is not zero;
  - a contribution with no cited revenue event is queried (`review`). A comparison touched only by
    capacity or non-operating events keeps reported growth (`no_revenue_perimeter_change`).
  - for a year not yet reported, the 10-Q contributions are shown as interim evidence.
- **Cash tie-out:** Note 2 consideration for each year's acquisitions is compared with the
  cash-flow line "Business acquisitions, net of cash acquired". The difference is reported, not
  attributed (for example to cash acquired, which Note 2 does not state) and not judged. A year
  whose Note 2 prints no amount for an acquisition is `missing_input`.
- **HSY (latest basis):** nine events, 2019–2025. Every comparison from FY2019→FY2020 to
  FY2025→FY2026 is touched. Growth excluding the disclosed net M&A effect: FY2020 1.55%, FY2021
  9.08%, FY2022 11.84%, FY2023 7.16% (capacity only), FY2024 not disclosed (Sour Strips), FY2025
  3.38% (approximate). Cash tie-out differences: 16,640 thousand in 2021 and 12,955 thousand in 2025;
  2024 is `missing_input`.

## 14. Downloads and Bank of Canada series (D-029)

- **Download plan:** `configs/ingest.toml` lists, per company, companyfacts, submissions and the
  filing documents read by the curated tables, and the Bank of Canada series, each with a role. The
  plan is validated in full before any request: unknown keys, the CIK, document paths under that
  CIK, series names, duplicates. `aegis ingest --dry-run` prints every URL and target path without
  a request and without `SEC_USER_AGENT`.
- **Snapshots:** files go to `data/raw/<source>/<UTC date>/<group>/` with a `MANIFEST.json` (URL,
  SHA-256, bytes, retrieval time in UTC, source, licence class; never a request header). Files are
  created exclusively and never overwritten:
  - an existing file is skipped only after its hash matches the manifest;
  - a file the manifest does not list, or a listed file that is gone, stops the run;
  - `--refresh` puts a same-day capture in `<date>-2`, `<date>-3`, and so on.

  Each manifest is copied to `data/manifests/` (committed); raw files are not committed.
- **Request hygiene:** HTTPS to allowlisted hosts only; a redirect is followed only to the same
  host; responses over 200 MB are refused. SEC: the User-Agent comes from `SEC_USER_AGENT` only, 2
  requests per second. Bank of Canada: a generic User-Agent (`aegis-finance/0.1 (educational
  research)`), one request per series, one per second.
- **Series**, all business daily from 2019-01-01:
  - `V39079`, the target for the overnight rate;
  - `BD.CDN.2YR.DQ.YLD`, `BD.CDN.5YR.DQ.YLD` and `BD.CDN.10YR.DQ.YLD`, the yields of the 2-, 5- and
    10-year Government of Canada benchmark bonds. Each is one bond's yield, so a change of
    benchmark bond can move the series; it is not a fitted curve;
  - `FXUSDCAD`, the daily average USD/CAD rate: indicative, not for trading.

  Values are stored as published (`DECIMAL(38, 6)`), with no transformation, and shown with the
  attribution "Source: Bank of Canada".
- **Loading:** `aegis build --boc <file>` checks the file against its manifest, refuses series not
  in the plan's `[boc]` list and files without a retrieval time, and stores one row per snapshot
  and date.
- **Point in time:** an observation dated d is usable from the close of the first NYSE session after
  d (`available_at`, the clock used for filings, §4.1), and only from the capture that holds it
  (`retrieved_at`). As of D, each series and date takes the value from the latest capture at or
  before the close of D (`point_in_time`). If every capture is later, it takes the earliest
  capture's value and labels it `reconstructed`: history as later published, not what was known
  then. A value that differs between captures is kept beside the old one and logged
  (`macro_value_change`).
- **Observed timing:** at 06:13 ET on 2026-11-26, USD/CAD had a value for 2026-11-25, while the
  policy-rate and yield series ended at 2026-11-24. These series appear the next business day, which
  the rule allows for. The exact publication time is not recorded (L27).
- **Snapshot of 2026-11-26:** 2,047 policy-rate observations, 1,969 for each yield and 1,970 for
  USD/CAD, 2019-01-01 to 2026-11-25. At the close of 2025-12-31, the usable values are those dated
  2025-12-30, all `reconstructed`: policy rate 2.25%, 2-year 2.58%, 5-year 2.95%, 10-year 3.41%,
  USD/CAD 1.3693.

## 15. US rates from their own publishers (D-236)

Until 2026-12-23 these rates came from FRED (D-030). FRED's terms bar storing its data (D-234), so the stored copies were
deleted (D-235) and the loader was removed (D-236). The ids are still the ones FRED uses, kept as this project's names
because the approved assumption sets and the run log refer to them.

| Id | Rate | File | Name in the file |
|---|---|---|---|
| `DGS2`, `DGS5`, `DGS10` | Market yields on Treasury securities at 2, 5 and 10 years constant maturity, investment basis; every business day | Federal Reserve Board, H.15: `FRB_h15_xml.zip` | `RIFLGFCY02_N.B`, `RIFLGFCY05_N.B`, `RIFLGFCY10_N.B` |
| `DFF` | The effective federal funds rate; every calendar day; not the target range | The same file | `RIFSPFF_N.D` |
| `HQMCB10YR` | The 10-year spot rate of Treasury's High Quality Market (HQM) corporate bond yield curve; monthly average; a benchmark for high-grade corporate yields, not Hershey's borrowing cost | US Treasury: `hqm_24_28.xls` | The row for maturity 10.0 |

- **Download:** `aegis ingest --source frb` and `--source ust`. One request per file, no key, a generic User-Agent,
  HTTPS to `www.federalreserve.gov` and `home.treasury.gov` only. Snapshots and manifests are as in §14. The terms are
  in `docs/RELEASE_SOURCES.md`.
- **Reading H.15.** The package is a zip with one XML file of every H.15 series. Each planned series must be there
  once, under the Board's name, with the title given in `configs/ingest.toml` and a description, in percent a year, at
  the frequency its name gives (`.B` every weekday, `.D` every day). Its dates must follow each other without a gap, and
  each holds a rate or one of the Board's codes for no value (`NA`, `ND`, `NC`). The file must say once that it is not a
  test, declare no document type and unpack to at most 500 MB. Dates from `frb.start_date` (2019-01-01) are stored.
- **Reading HQM.** The file is an old `.xls`, read with the package `xlrd`. The whole layout is checked: one sheet,
  both title lines, a column for each month of the five years in the file's name, a row per half year of maturity from
  0.5 to 100. Blanks are allowed only after the last published month. A month is stored under its first day.
- Anything unexpected refuses the whole file, and so does a rate outside -10% to 100%: a missing-value code or a slip of
  scale. Values are stored as published, with no transformation. Loading the same file again adds only what the plan
  asks for since: another series, or earlier dates.
- **When a rate counts as published.** Neither file says when a value was posted, so each source has a rule:
  - **H.15:** the Board posts the release at 16:15 Eastern on each of its business days, with rates up to the business
    day before. The rate of day d counts as posted on the first Board business day after d. It is usable from the close
    of the first NYSE session after that day. The Board's closing days follow its K.8 calendar, which is not the
    exchange's: NYSE trades on Columbus Day and Veterans Day, when the Board is closed, and closes on Good Friday, when
    the Board is open.
  - **HQM:** Treasury states no timetable. A month counts as posted on the 15th of the next month. This is an
    assumption; the November 2026 value was in the file by 4 December.
- **At the 2026-11-28 cutoff** the last close is Friday 27 November, 13:00. Tuesday's rate (24 November) was posted on
  Wednesday at 16:15, after that day's close, and the next session is Friday, after Thanksgiving: usable. Wednesday's
  rate was posted on Friday at 16:15, after the early close: not usable. So the 10-year yield is 4.91% (24 November),
  not 4.85% (25 November). Both numbers had been seen before the rule was settled. The rule rests on the Board's
  timetable, not on the match with the approved reports.
- **Status**, as in §14: `point_in_time` if our capture was made by the cutoff's close, otherwise `reconstructed`, the
  value as later published. Every rate before 2026-12-23 is `reconstructed` (L157). Older decisions name a third label,
  `alfred_vintage`: the value that FRED's own record showed for the day before the session, captured later. No rate has
  it now, and no saved run or report does.
- **Checked against the approved figures** (2026-12-23; nothing was tuned). DGS10 4.91% and DFF 3.88%, both of 24
  November, and HQMCB10YR 6.02%, of October, have the values and dates of the approved runs. In a copy of the project
  the WACC, the DCF, the bridge, both grids and both reverse DCFs give the approved results: the WACC, DCF and bridge
  results have the same SHA-256, and all 311 numbers logged by the six gated commands are equal. The macro scenario
  gives the figures of §19.6. A second reader agrees with the loader on all 8,895 H.15 values (`lxml`) and on all
  12,772 cells of the HQM file (LibreOffice).
- **Stored on 2026-12-23:** DGS2, DGS5 and DGS10 with 1,994 values each and DFF with 2,913, from 2019-01-01 to
  2026-12-22; HQMCB10YR with 35 months, January 2024 to November 2026.

## 16. Three-statement model, increment 1 (M2, D-032)

The engine core: history, assumption sets, debt schedule and an annual projection. The plan for the
rest of M2 is in [ROADMAP.md](ROADMAP.md). Claude made the design choices J1–J14 provisionally (D-032 to
D-038). Later increments add cited amortization (§16.8), growth without disclosed acquisitions (§16.9),
the interest-convention benchmark (§16.10) and a one-driver sensitivity table (§16.11). Codex reviewed
every choice on 2026-11-28 (D-039, D-040): it confirmed five and amended nine. Increment 2c built the
amendments that leave the debt mechanics alone (§16.12). This section describes the engine as amended.

### 16.1 Point in time

- A model is stamped with a date D. It starts from the standardized statements on the `as_of:D` basis
  (§4.1), so it uses only filings accepted by the NYSE close of D.
- It reads only the fiscal years in the issuer's **approved history window**, a cited record
  (`data/curated/history_windows.csv`; HSY FY2019–FY2025, approved at G1, D-031). Earlier years are
  dropped, since they can be wrong (HSY's FY2011 revenue comes out as $1,400.0m, L49). A year after the
  window is refused until a gate approves it. M1's accounting checks then run again on the model's own
  `as_of:D` basis for every year kept, and any failure refuses the run (J14, K3; D-040). The earliest
  stored fact sets storage coverage; the window sets model eligibility.
- The **opening balance sheet** is the last fiscal year with all three statements. It must foot
  exactly (components equal the reported totals), or the model refuses to run. HSY's balance sheets
  foot exactly in all seven years.
- The **debt schedule** is the cited snapshot at that balance-sheet date, and its balances must cite
  the same filing as the opening balance sheet. With no such snapshot, the model refuses: a later
  snapshot would leak information. So a model as of 2026-02-17 (FY2024 opening, no cited 2024
  snapshot) is refused, and one as of 2026-02-18 runs from FY2025.
- **Historical bases** in an assumption set are recomputed from that same history and must match.
- **Tie-out:** all 208 printed lines of FY2022–FY2025 (income statement, balance sheet, cash flow)
  match the golden file of the 10-K the history took each statement from, to the thousand. FY2022
  supplies the prior-year balances and growth base of the averaged years (`tests/test_model_hsy.py`).
- **Test:** every value of the FY2025 10-K is doubled: its facts and the cited supplements to it, so the
  altered filing still foots. The history, driver table and mechanical set as of 2026-02-17 do not
  change, and those as of 2026-02-18 do (`tests/test_model_hsy.py`). Further tests refuse a company with
  no window, a year after the window, a window reaching FY2018 (its restructuring and impairment lines
  have no cited supplement, so its operating income does not foot), and an FY2025 balance sheet altered
  so it no longer balances.
- **End-to-end test:** a made-up filing accepted 2026-03-02 restates every FY2025 10-K value (facts and
  supplements) at double. The projection dated 2026-02-18 (statements, debt, short-term debt table, checks, input hash), its
  benchmark and its sensitivity table stay identical; a history dated 2026-03-03 reads the new filing.

### 16.2 Units and signs

$ millions as floats (ARCHITECTURE §5), converted once from the stored USD decimals. Signs follow
§5: expenses and cash outflows are negative; balance-sheet lines are positive balances. Ratios are
decimals (0.25, not 25%).

### 16.3 Drivers

Every assumption set covers all 31 drivers, with one value per forecast year and a basis
(`hist_avg_<N>y`, `hist_last`, `guidance:<accession>`, `macro_link:<series>`, `judgment:<approver>`;
`judgment:pending` marks an unapproved placeholder). The set id is a SHA-256 of the values and bases;
approval does not change it. A set holding a pending judgment can only be a draft.

| Driver | Projection | Historical definition (`driver_history`) |
|---|---|---|
| `revenue_growth` | revenue = prior × (1 + g) | revenue / prior revenue − 1; `revenue_growth_ex_ma` also subtracts the disclosed net M&A effect, and the mechanical set uses the labelled mixed-basis series `revenue_growth_mixed` (§16.9) |
| `gross_margin` | gross profit = revenue × m; COGS = gross profit − revenue | gross profit / revenue |
| `sga_pct_revenue` | SG&A = −ratio × revenue | −SG&A / revenue |
| `restructuring` | added to operating income ($m, signed: a cost is negative), paid in cash the same year (K2) | the printed restructuring line (0 if not reported) |
| `impairment_goodwill`, `impairment_intangibles`, `impairment_ppe` | a non-cash charge ($m, ≥ 0) against operating income; it reduces the named asset and is added back in CFO; a charge above that balance is refused (K2) | none: the history does not say which asset, so the mechanical set has none (`judgment:pending`, 0) |
| `other_operating` | added to operating income ($m), cash in the same year | operating income − gross profit − SG&A − restructuring − impairment |
| `other_nonoperating` | added to pre-tax income ($m) | other non-operating (0 if not reported) |
| `tax_rate` | income tax = −rate × pre-tax income, in a year with pre-tax income | −income tax / pre-tax income (pre-tax > 0) |
| `loss_tax_benefit_rate` | in a loss year, income tax = −rate × pre-tax income (a benefit, in cash the same year); 0 by default (J7) | none (`judgment:pending`, 0) |
| `dso_days`, `dio_days`, `dpo_days` | year-end balance = days / 365 × revenue or COGS | balance / flow × 365 |
| `prepaid_pct_revenue`, `accrued_pct_revenue` | balance = ratio × revenue | balance / revenue |
| `capex_pct_revenue` | capex = ratio × revenue | −capex / revenue |
| `depreciation_rate` | depreciation = rate × opening net PP&E | (D&A − filed amortization) / opening net PP&E (§16.8); total D&A / opening net PP&E only if the 10-K files no amortization estimate |
| `amortization` | intangibles fall by it; a set that takes them below zero is refused, not capped (J4) | the filed expense, `AmortizationOfIntangibleAssets` (§16.8) |
| `stock_comp_pct_revenue` | non-cash: added back in CFO, credited to equity | stock comp / revenue |
| `dividend_growth` | dividends = prior dividends × (1 + g) | dividends / prior dividends − 1 |
| `buybacks_program` | repurchases under Board authorizations ($m), capped by the authorization bridge (§16.14) | the 10-K's program-purchase column, cited (`data/curated/buyback_authorizations.csv`); without it, all repurchases |
| `buybacks_offset` | repurchases offsetting incentive-plan issuance ($m), outside any authorization (§16.14) | the 10-K's offset-purchase column, cited; with the program column it must add up to −buybacks within the printed rounding (N6); without the bridge, 0 |
| `buyback_new_authorization` | a new authorization assumed each year ($m), added to the budget at the start of the year (L5) | none (`judgment:pending`, 0) |
| `min_cash` | minimum year-end cash ($m) | year-end cash |
| `valve_rate`, `cp_rate`, `bank_rate`, `cash_rate` | interest on opening revolver draws, commercial paper and bank borrowings, each at its own tier rate (L1, D-042), and on opening cash | `implied_interest_rate` = −interest, net / opening total debt, for all three tier rates: for `cp_rate` and `bank_rate` a labelled proxy, the revolver's rate, not a rate for that tier (L54) |
| `refinance_share`, `refinance_coupon`, `refinance_tenor_years` | share of each maturity re-issued at its maturity date, its coupon and whole-year tenor | `implied_interest_rate` (coupon only) |
| `revolver_refinance_share`, `cp_rollover_after_expiry` | at the revolver's maturity: the share of its draws refinanced as a new note, and the share of commercial paper rolled over beyond the backstop; the rest is repaid that day (J9, L2; D-042) | none (`judgment:pending`, 0) |
| `bank_rollover_share` | the share of each year's opening bank borrowings rolled over at the year end; the rest is repaid then. Not tied to the revolver (L2, D-042) | none (`judgment:pending`, 0: the lines have no disclosed term, so renewal has no basis) |

### 16.4 Statement mechanics

- **Income statement:** revenue, COGS, gross profit, SG&A, restructuring, impairment, other operating,
  operating income; interest on notes, on short-term debt and on cash; other non-operating; pre-tax income;
  tax (none in a loss year unless `loss_tax_benefit_rate` is assumed); net income. Margins
  are total margins, as Hershey reports them: depreciation, amortization and stock-based compensation
  sit inside COGS and SG&A (L39).
- **Balance sheet:** receivables, inventory, prepaid, payables and accrued from their drivers; PP&E =
  opening + capex − depreciation − PP&E impairment; intangibles = opening − amortization − intangibles
  impairment; goodwill = opening − goodwill impairment. A set that takes any of the three below zero is
  refused, not capped (J4, K2). Short-term debt (three tiers) and the notes come from the debt schedule; equity = opening +
  net income − dividends − buybacks + stock comp. Other non-current assets, deferred taxes, accrued
  income taxes and other long-term liabilities are held flat (J7).
- **Cash flow:** CFO = net income + depreciation + amortization + impairments + stock comp − the increase in
  receivables, inventory and prepaid + the increase in payables and accrued; CFI = −capex; CFF =
  re-issues − maturities − short-term debt due at the revolver's maturity − bank borrowings due at the
  year end ± the year-end revolver step − dividends − buybacks. Closing cash = opening cash + CFO + CFI + CFF.
- **No plug.** Cash comes only from the cash flow, and the balance sheet is checked, never forced.

### 16.5 Debt and short-term borrowing (D-006, J5, J9; D-042)

- **Notes and debentures** come by instrument from `data/curated/debt_instruments.csv`. Interest is
  coupon × principal, for the part of the year each note is outstanding (actual days / days in the
  year). A note is repaid on its maturity date. The share `refinance_share` is re-issued that day at
  `refinance_coupon` for `refinance_tenor_years`, with interest from that date.
- **Current portion:** principal maturing within the next fiscal year. Finance leases and the
  carrying adjustment (`other_debt`) are held flat in long-term debt, with no interest (L41).
- **Short-term debt has three tiers** (J5; L1 as amended by Codex, D-042). Each comes from its cited row's
  description at the opening balance sheet; a row that names no tier, or more than one, is refused:
  - **revolver draws**, the only discretionary source. Cash below `min_cash` at a year end draws them,
    up to the undrawn commitment: the revolver's commitment ($1,875m for HSY) less the commercial paper
    and draws outstanding;
  - **commercial paper**, which the revolver backstops, so it uses the same commitment. It is held
    while the revolver lasts and changes only at its maturity;
  - **bank borrowings**, on lines the filing gives no commitment or term for (HSY: $218.5m drawn on
    $517.1m of lines). They are never drawn further and never count as liquidity (L54).
- **Interest** is charged per tier at its own rate on the opening balance: `valve_rate` on draws,
  `cp_rate` on commercial paper, `bank_rate` on bank borrowings. In the mechanical set all three are
  the implied rate, a labelled proxy for the two tiers that have none of their own (L54). Liquidity =
  year-end cash + undrawn commitment.
- **At each year end**, cash above `min_cash` repays revolver draws only, and then stays as cash;
  nothing flows into buybacks. Commercial paper and bank borrowings are repaid when due, never early:
  no early-repayment option is assumed. A shortfall beyond the undrawn commitment stays in cash:
  `funding_gap` = max(0, −cash) and `min_cash_shortfall` = max(0, min_cash − cash) report it. No
  funding is invented.
- **Bank borrowings** (L2): at each year end the share `bank_rollover_share` of the opening balance
  rolls over and the rest is repaid, with a full year's interest. The mechanical set holds the share at
  0 (`judgment:pending`): with no disclosed term, neither the revolver's maturity nor indefinite renewal
  has a basis, so HSY's $218.5m falls due at the FY2026 year end and the revolver funds it.
- **At the revolver's cited maturity** (J9; D-033 for the commitment), the commitment ends. It is zero
  at that and every later year end, since renewal and the extension options are not assumed. That day:
  - revolver draws are repaid at their contractual expiry, except the share `revolver_refinance_share`,
    which becomes a new note (`revolver/refi`) at `refinance_coupon` for `refinance_tenor_years`;
  - commercial paper is repaid, except the share `cp_rollover_after_expiry`: rolling paper beyond its
    backstop needs this explicit assumption of replacement funding.

  Interest on a repaid balance runs to that day. Rolled paper is then held to the horizon. The mechanical
  set holds both shares at 0 (`judgment:pending`). With several facilities, all the commitment ends at
  the earliest maturity, which understates capacity and never overstates it. HSY's revolver ends
  2030-10-21.
- **Debt measures** (J9; L3 as amended by Codex, D-042), each shown separately:
  - `principal_due_gross`: every principal due in the year: note maturities, the draws and paper at the
    revolver's maturity, and the opening bank borrowings;
  - `refinanced_or_rolled`: the part re-issued, refinanced or rolled over;
  - `debt_due` = gross − refinanced or rolled;
  - `debt_service_shortfall`: the **modelled annual debt-service shortfall before distributions**, the
    part of `debt_due` that opening cash, operating and investing cash flow and the commitment still
    drawable at the year's maturities cannot cover (none in or after the revolver's maturity year);
  - `funding_gap`: negative cash after distributions, a **pro forma funding need**. Annual cash flows
    cannot show payment capacity on a given date, so neither row is a missed payment on any date.
- **An annual model** sees balances at year ends only, so it cannot establish funding sufficiency
  within a year (J9, L53). `aegis model` prints this.
- **Later debt disclosures**, the snapshots whose filings were accepted by the close of D, are printed
  beside the model as diagnostics and never used (L55). This keeps J2's annual-only forecast.
- Interest never depends on the same year's cash: balances move at the year end, the repayment at the
  revolver's maturity depends only on opening balances and the assumptions, and interest uses opening
  balances. There is no circularity. The average-balance benchmark of D-006 runs beside it (§16.10).

### 16.6 Checks and tolerance

Each forecast year runs 19 checks on the output statements: the balance-sheet identity; CF internal
sum; cash, PP&E, intangibles, goodwill, equity and debt roll-forwards (each net of its impairment); the
working-capital link (CF lines against balance-sheet changes); net income to CFO; the three short-term
tiers summing to the balance sheet's short-term debt; no tier below zero and no draw above the undrawn
commitment; liquidity; no shortfall left while commitment remains; no surplus kept while revolver
draws are outstanding; the funding gap, debt due and the debt-service shortfall, each recomputed from
the statements; and gross principal due less the refinanced or rolled part equal to debt due. The pass rule is VALIDATION §3: |residual| ≤ 1e-6 + 1e-12 × max(|a|, |b|), in $ millions.

**Measured residuals (2026-11-28, after increment 2d as amended by Codex):** the largest over 3,000
generated sets × 5 years is 1.8e-12 $m (balance-sheet identity), under both interest conventions; 1,304 of the sets have
the revolver ending inside the horizon. Every roll-forward except debt and the working-capital link is
exactly zero. The HSY mechanical run's largest is 3.6e-12 $m (the FY2030 balance-sheet identity). Both
are more than 250,000 times smaller than the 1e-6 tolerance. The tolerances stay as set in VALIDATION
§3 until the Excel reconciliation adds its own measurement (increment 6).

**Tests (E2, E3):** a one-year known answer worked out by hand; edge cases; 1,000 seeded generated
sets for each of three templates (bear-, base- and bull-like ranges), with the invariants recomputed
from the published statements. A further 1,000 sets, with amortization and intangibles impairments
large enough to exhaust the balance, are refused exactly when, and in the year that, the balance would
fall below zero (half the sets draw amortization up to 10 a year and half up to 30, so both outcomes
are common). Since increment 2d the generated sets also draw the three short-term tiers with their own
rates, the refinancing and rollover shares and revolver maturities inside the horizon: of the 3,000,
925 have short-term debt due at the revolver's maturity, 572 refinance draws, 542 roll commercial paper
over, 1,353 have bank borrowings fall due (1,198 with part rolled over), 2,014 reach a funding gap and
1,487 a debt-service shortfall in some year. These are standard-library
property tests, written before Hypothesis was installed (H10, 2026-12-01). Since increment 3 they use the
Hypothesis suite's recomputation (`tests/model_invariants.py`); their random stream is unchanged, so the
3,000 benchmark stress sets are too (D-044, O5). G2 counts only the Hypothesis suite (J8).

**The Hypothesis suite (increment 3, D-044; `tests/test_model_hypothesis.py`).** The invariants of
VALIDATION §2 are recomputed from the five published tables by test code that shares nothing with the
engine's own checks, line lists, tolerance or dates: every subtotal of the three statements; the tax (J7);
the working-capital link; net income to CFO; the cash, debt, equity, PP&E, intangibles and goodwill
roll-forwards; each note by instrument (fixed terms, interest to its maturity and from a re-issue, repaid
in full, issued only to refinance); the three short-term tiers with their rows, rates and interest; the
revolver within its commitment and none after its maturity; the valve's rules (no draw above the need, no
cash below the minimum while commitment remains, no surplus kept while draws are outstanding); the
funding gap, debt due and the debt-service shortfall; cash interest; and the repurchase plan (as assumed,
at least what is disclosed, never above what is authorized, the budget rolled forward). Sums use
VALIDATION §3's rule; copied values and minimums must match exactly. Seven searches of 1,250 runs, each
with a fixed seed and no example database:
- each scenario template (bear-, base- and bull-like ranges, the seeded tests' ranges) on a synthetic
  company of three sizes (revenue $1bn, $12bn and $500bn), with opening cash, the three short-term tiers,
  up to four notes, other debt, the commitment and its maturity (year ends and 29 February common) and,
  for half the cases, a repurchase bridge drawn too; the model's convention throughout and the
  average-balance benchmark at every size (up to $12bn before engine m2.6, L57; D-056);
- each template on Hershey's own FY2025 balance sheet, cited debt and repurchase bridge (the committed
  fixture);
- anything `assumptions.KEYS` admits, for one to ten years: each set projects with every invariant, or is
  refused in the year and for the balance the test recomputes from its drivers.

A run counts only distinct projections, by their published results, so inputs the model ignores count
once (O4 as amended by Codex): at least 1,000 for each template and company, and every named situation
must be reached. **Measured (2026-12-01):** 1,109 to 1,116 distinct projections for the synthetic
templates and 1,121 to 1,165 for Hershey's, no invariant broken; the admissible search gave 807 distinct
projections and 316 refusals, each as predicted. Largest accounting residuals: 9.3e-10 $m synthetic,
2.9e-11 $m Hershey, 9.5e-07 $m admissible (revenue up to about $1 quadrillion; inside the relative
part). The repurchase plan's residual reaches 1e-06 $m, because an assumed new authorization of $1 or
less is shown but not budgeted (L60). Every named situation is reached: draws, repayments, the revolver
used up, its maturity with debt due, draws refinanced, paper rolled over, bank borrowings due, a funding
gap, a debt-service shortfall, EBITDA zero or negative, losses with and without a tax benefit, notes
re-issued twice, repurchases cut and lifted. The checker's own sums add in plain order, so its residuals
can be slightly larger than a correctly rounded sum would give.

**Re-measured under engine m2.6 (2026-12-02, D-056):** opening revolver draws now stay within their
commitment (O8), the benchmark runs at every size (O9) and one $1 cutoff applies (O10). 1,111 to 1,136 distinct
projections for the synthetic templates and 1,121 to 1,165 for Hershey's, no invariant broken, the new
revolver-within-commitment check included; the admissible search gave 790 distinct projections and 323 refusals,
each as predicted. Largest accounting residuals: 1.4e-09 $m synthetic, 2.9e-11 $m Hershey, 8.6e-06 $m admissible
(inside the relative part; the examples differ from the first run, since the generator changed). The repurchase
plan's largest residual is 1.4e-07 $m: the $1 gap is gone. Every named situation is still reached; "commitment
exceeded at the start" is now "unbacked paper at the start".

**The H5 sets (Codex O1 and AA1–AA2, D-060; 2026-12-02).** Each of Guohuan's three sets (D-059) runs as a deterministic
case on Hershey's position, with its repurchase bridge, through the same independent checker, under the model's
convention and the benchmark's: every invariant holds, and no program purchase is cut (an explicit set is refused,
never cut). A permanent test holds each set inside the ranges its template searches from Hershey's position, driver by
driver and year by year, dollar ranges scaled by FY2025 revenue (11,692.6 $m). Only amortization fell outside: the
10-K's estimate, 93.8 to 99.9 $m, against COMMON's 0 to 6 per $1bn (70.2 $m). The Hershey-position templates draw it
from 0 to 9 per $1bn (105.2 $m) instead; the synthetic company keeps 0 to 6, which its intangibles of 50 bound, while
Hershey's 2,475.7 $m absorb five years of the wider range plus the impairment range (760 $m in all). Rerun with the same
seeds: 1,126 (base), 1,165 (bear) and 1,121 (bull) distinct projections, none refused, no invariant broken (largest
residual 2.9e-11 $m), every named situation still reached; 571, 498 and 594 of the 1,250 runs drew amortization above
the old range, and the test requires at least 250. The D-006 differences are recorded apart (VALIDATION §3).

**Tolerance (O12 as amended by Codex; L58).** A 20,000-example search found an admissible set where
§3's rule fails although the arithmetic is right: revenue triples for ten years to $29.5 quadrillion at
a gross margin of 5e-7, and gross profit ($15.6bn) differs from revenue plus COGS by $1.06, while one
floating-point step of revenue is $3.81. §3's rule stays the default; each reconciliation adds a rounding
allowance from its own operands: the checker tracks the largest magnitude in the arithmetic that formed
each side (`Amount`), and the relative part is taken on it too. Below $1 trillion this changes nothing
material (Hershey: at most about $0.01). The set is pinned as a test.

**Can it fail?** Moving any number in the five published tables by $1,000, under either convention, is
noticed (this found that the opening year's printed totals were not held; fixed in the tests). Ten bugs
planted in the engine are found. A one-off mutation run (reported here, not kept as a test; O6) made
every single small change to the engine, the debt schedule and the repurchase plan (an operator, a
comparison, `min` for `max`, a sign, a constant), each run on 900 cases drawn once from the suite's
strategies (129 refused as predicted). 276 of the 319 are caught, as many as before Codex's amendments: 209 by an
invariant, 27 by a refusal that should not happen, 33 crash, 2 not refused when they must be, 1 by the
explicit-set check and 4 only by the engine's own checks. Two of those four (receivable and inventory
days multiplied by 365 instead of divided) make those balances about 133,000 times too large but keep the
books consistent; before the operand allowance an invariant flagged them only through rounding noise at
that size. The existing known-answer tests catch 14 more (the
operating-driver formulas, the schedule's negative-balance check, two plan lines). Targeted tests added
for Codex's amendment catch 12 more, each checked against its mutant: a refinanced draw of $1m or less, a
revolver maturing on the base date, a program approved on the cut-off date, and the bridge's refusal
thresholds exactly at $1 and its rounding allowance. The 17 left cannot change a result (a leap-year test
mirrored around a leap year, equality boundaries where both branches agree, defaults for lines every
history has, an index swap between two totals that must be equal) or move a tolerance boundary of the
engine's own checks or the fixed point's stop rule.

**Beyond the gate.** `AEGIS_HYPOTHESIS_EXAMPLES=20000` runs the seven searches with new random examples
(opt-in, O2); a failure found there is pinned as an explicit test. On the final suite (2026-12-01, 18
minutes): 17,867 to 18,041 distinct projections per synthetic template and 17,859 to 18,470 for
Hershey's, and 12,405 projections and 5,793 predicted refusals over anything a set admits; no invariant
broken. Largest residuals: 1.4e-09 $m synthetic, 4.4e-11 $m Hershey, and 3.1e-05 $m ($31) admissible,
in a set whose amounts reach at least $30 trillion, inside its operands' allowance. The same search on
the version before Codex's amendments found the set behind O12. The whole test suite takes
about 2 minutes on this Mac instead of 20 seconds, within CI's 15-minute limit, and runs on every commit
(O11).

### 16.7 The mechanical set

`drivers.mechanical_set` is built from filings alone: the FY2023–FY2025 average of each driver, the
10-K's estimated amortization for each forecast year (§16.8), and eleven placeholders marked
`judgment:pending`: cash interest 0, refinance share 1.0, tenor 10 years, no loss-year tax benefit, no
goodwill, intangibles or PP&E impairment, no rollover of bank borrowings at any year end, at the
revolver's maturity no refinancing of its draws and no rollover of commercial paper, and no new
repurchase authorization (D-042). The
commercial paper and bank rates are the implied rate, labelled as a proxy (§16.3). It is labelled "mechanical (3-year historical averages and
the 10-K's amortization estimate), annual-only forecast, not a base case, not approved (H5)", and
`aegis model` prints it as a draft, with a line saying every year is projected from the last annual
statements and later 10-Q results are not used (J2). It is a test and inspection tool, not a
forecast: the average gross margin (41.9%) mixes FY2024's 47.3% with FY2025's 33.5% (cocoa costs),
and the growth average removes only the acquisition effects the filings quantify (§16.9, L46).

**Drafts for H5 (D-058).** `configs/assumptions/hsy_base.toml`, `hsy_bear.toml` and `hsy_bull.toml` are the
mechanical set as of 2026-11-28 written out as TOML, one per scenario: the same values, bases and sources (a test
checks that each loads to the mechanical set's content under its scenario's name), status draft, the eleven
placeholders marked. They are starting points for Guohuan's judgments, not scenarios: no value in them is Claude's.
As written, a named scenario is refused where the mechanical set is capped (L5, §16.14): FY2026's offset purchases
(mechanical average 39.7) are below the 239.4 $m already disclosed through 2026-09-27, and at 213.3 a year the
program purchases outrun the authorizations in FY2030 (116.8 $m left). Each file's header says so; the test shows
that raising the first and assuming an authorization for the second lets the set project with every check passing.

**The H5 sets (D-059).** Guohuan filled them in through a guided walk-through: for each open driver Claude showed
what the filings say, with sources, and a short menu (mostly the draft value, historical alternatives and their
sources); Guohuan picked with buttons, and every pick is recorded with basis `judgment:Guohuan` and the option's
reason as its rationale. Base case: FY2026 offset purchases 239.4 $m (reported through 2026-09-27), then the
FY2023–FY2025 mean of 39.7; a new 500 $m authorization in FY2030; every maturing note reissued, for 5 years; bank
borrowings repaid at each year end, and commercial paper and revolver draws repaid at the revolver's 2030-10-21
expiry (no renewal); no cash rate, no impairment, no loss-year tax benefit. Guohuan reviewed the six key averages
(growth, gross margin, SG&A, dividend growth, capex, tax rate), kept all six, and approved the base case (set
45040ec5934d). Bear and bull are the base case with growth and gross margin at the lowest (FY2024's 0.3%; FY2025's
33.5%, `hist_last`) and highest (FY2023's 7.2%; FY2024's 47.3%) of FY2023–FY2025. As of 2026-11-28: base and bull
pass every check and the D-006 gate (base: cash 151.3 $m in FY2030, 534.9 below the minimum, after the revolver is
repaid at expiry; no funding gap). Bear passes every check but fails the gate on amounts only (27.2 $m against a
5.85 $m tolerance; every timing conclusion agrees), so `aegis model` exits 2 on it. Guohuan kept K1 for it
(2026-12-03, D-061, L68): the set stays failed and is never reported as validated.

```bash
aegis model --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28
```

On 2026-11-28 this prints set `8dd637ace9b1` (`f06c4f502d38` before increment 2e split the buybacks,
`91d0dc97884d` before increment 2d added five drivers, `d000fee671fe` before increment 2c added five):
FY2026–FY2030 from the FY2025 10-K, with 95/95 checks passing, then the short-term debt table, the later
debt disclosures (§16.5), the repurchase authorization bridge (§16.14) and the benchmark comparison
(§16.10).
Increment 2c changed no number: the −$16.69m a year formerly in other operating is now the
restructuring line (the FY2023–FY2025 mean of −$0.441m, −$29.035m and −$20.594m). The $218.5m of bank
borrowings falls due at the FY2026 year end and the revolver funds it. Repurchases follow the bridge
(§16.14): $452.7m in FY2026 (the $439.4m already bought in nine months is its floor), $253.0m in FY2027–
FY2029 and $156.5m in FY2030, when the authorizations run out. The revolver ends 2030-10-21: the $306.3m
drawn at FY2029's end is repaid that day, nothing can be drawn at the FY2030 year end, and cash ends $438.4m
below the minimum ($312.7m before increment 2e, $224.1m before increment 2d). Every debt due is paid
and cash stays above zero (§16.13). `--sensitivity` adds the table of §16.11.

### 16.8 Cited amortization (increment 2, D-034)

Standardized D&A is one total. `aegis.model.amortization` splits it with two sets of filed XBRL
facts. Each comes from a filing the history already uses, so nothing later than the model's date
enters:

- **History:** each year's amortization expense (`AmortizationOfIntangibleAssets`) comes from the
  filing behind that year's cash-flow statement. Depreciation = D&A − amortization. For HSY the
  FY2023–FY2025 depreciation rates are 11.95%, 11.20% and 12.09%, a mean of 11.75%. On total D&A
  the mean was 14.49%.
- **Forecast:** the 10-K's estimated amortization for each of the next five years
  (`FiniteLivedIntangibleAssetsAmortizationExpenseNextTwelveMonths`, then `...YearTwo` to
  `...YearFive`). It comes from the opening balance sheet's 10-K, dated at its year end, with basis
  `guidance:<accession>` and a source_ref naming each year's concept (J10, D-039). For HSY, the FY2025 10-K gives
  $99.9m, $98.8m, $98.8m, $97.6m and $93.8m for 2026–2030.
- **Point in time:** a model dated 2026-02-17 gets the FY2024 10-K's estimate ($82.2m for 2025).
  Doubling every FY2025 10-K fact changes neither that estimate nor the depreciation rate
  (`tests/test_model_hsy.py`).
- **Refusals:** an estimate missing any of its five years; two values for one fact in one filing; a
  mechanical horizon longer than the estimate. That horizon is refused rather than extended; it
  needs an assumption file. A set whose amortization would take intangibles below zero is refused
  (J4); increment 1 capped it instead.
- **Not built (J10):** reconciling the five buckets and the historical split to the printed note
  (units, periods, scope) before use (L51).
- **Never mixed:** a year with no filed expense leaves its rate undefined; it is not filled from total
  D&A. If the opening 10-K files no estimate, increment 1's interim applies to both parts: the rate
  on total D&A, and amortization as a zero `judgment:pending` placeholder.
- **Effect on HSY's FY2026:** depreciation $414.7m plus amortization $99.9m gives total D&A of $514.6m,
  against $511.5m before. The split leaves the income statement's operating lines unchanged, because
  margins are total margins (L39); it changes PP&E, intangibles, CFO and cash, and through cash the
  later years' interest.

### 16.9 Growth without disclosed acquisitions (increment 2, D-035)

The mechanical growth driver should measure the business the model starts from, not revenue that an
acquisition added (R22). `aegis.model.organic` reads the perimeter bridge (`aegis.perimeter`, D-028)
on the filings accepted by the model's date, and treats each year-on-year comparison by its status:

| Bridge status | `revenue_growth_ex_ma` |
|---|---|
| `disclosed` | reported growth − the filing's net M&A effect |
| `no_event`, `no_revenue_perimeter_change` | reported growth |
| `not_disclosed` | undefined: adjusted growth is unavailable (J11) |
| anything else (for example, under review) | undefined, so a mean over that year is refused |

The mechanical set takes the FY2023–FY2025 mean of `revenue_growth_mixed`, a labelled **mixed-basis
growth average** (J11, D-039): `revenue_growth_ex_ma` where it is defined, and reported growth in a
`not_disclosed` year. Its basis is `hist_avg_3y:revenue_growth_mixed`; it is re-checked against the
history like any historical basis, and its rationale, which `aegis model` prints, names the basis of
each year.
For HSY on 2026-11-28:

| Year | Reported growth | Bridge status | In the mixed-basis mean |
|---|---|---|---|
| FY2023 | 7.16% | no revenue perimeter change | 7.16% |
| FY2024 | 0.33% | not disclosed | 0.33% (reported; adjusted growth unavailable) |
| FY2025 | 4.38% | disclosed: "approximately" 1 point (0001628280-26-008586) | 3.38% |
| Mean | 3.96% | | **3.62%** |

Effect on the mechanical run: FY2026 revenue $12,116.1m instead of $12,155.1m, FY2026 net income
$1,723.3m instead of $1,730.0m, and an FY2030 shortfall against minimum cash of $224.1m instead of
$196.2m (before increment 2d, §16.13). A model dated before the FY2025 10-K's acceptance does not see that filing's contribution,
and still sees FY2022's 4.3 points (`tests/test_model_hsy.py`).

### 16.10 Interest-convention benchmark (increment 6, D-036)

D-006 sets the model's convention: interest on opening balances, scheduled note movements
time-weighted, and short-term debt moving at the year end. It also requires a benchmark: interest on
average balances, which is circular and is solved by iteration.
`engine.project(..., interest_basis="average")` charges short-term interest on the average of opening
and closing balances (the repayment at the revolver's maturity stays time-weighted) and cash interest on
(opening + closing cash) / 2. It repeats the year's settlement (interest, tax, net income, CFO, the
year-end short-term step, cash) until the interest implied by the closing balances equals the
interest charged, within 1e-12 $m, and raises an error after 100 passes. For a very large company one
floating-point step of the interest can exceed 1e-12 $m, so the solve can flip between two neighbouring
values until it is refused; none of 120,000 single-year solves did at HSY's size (L57, D-044). Since engine
m2.6 (Guohuan's O9 B, D-056), a solve that has used its 100 passes is settled if its last move is within 4 units in
the last place of the largest of its own amounts, and refused otherwise (§16.24). Notes, operating lines and the short-term rules are unchanged, and the default
(`opening`) outputs are bit-identical to those before the change.

`aegis.model.benchmark` compares conclusions, not interest. Every row is a hard check (J12, K1;
D-039, D-040; the debt-service shortfall row since increment 2d, D-042):

| Row | Rule |
|---|---|
| Benchmark valid | it converges and passes its own accounting checks; if not, the row fails and the model's conclusions are shown uncompared ("n/a") |
| First funding-gap year (cash below zero) | identical |
| First cash-floor breach year (cash below the minimum) | identical |
| First debt-service shortfall year (the modelled annual shortfall before distributions, §16.5) | identical |
| Minimum liquidity: year-end cash + undrawn committed capacity | moves by at most the tolerance |
| Minimum headroom: liquidity − minimum cash | moves by at most the tolerance |

The tolerance is one $ amount, fixed before the run: 0.05% of the opening (base-year) revenue. For HSY
that is $5.846m (FY2025 revenue $11,692.6m). `aegis model` prints the comparison and exits 2 if a row
fails, as for a failed check. Covenant conclusions join in M3, when covenants are modelled.

**Bridge** (D-041, Codex's answer B): `aegis model` prints, for each minimum, the year it falls in
under each convention and the difference split into cumulative operating cash flow (the interest and
its tax), investing cash flow, revolver draws, revolver repayments, debt due at the maturity and at the
bank, notes and distributions, undrawn capacity in the model's year, and `year_shift` (the benchmark's
move from the model's year to its own). The parts sum to the difference exactly, so a failure reads as
an amount change, a change of year, or both.

**Measured (2026-11-28, after increment 2e):** HSY passes 6/6 at both dates.
- As of 2026-11-28, minimum liquidity is $247.814m against $242.963m, and minimum headroom −$438.355m
  against −$443.206m: a move of $4.851m, against $5.846m, both in FY2030. The bridge: −$4.851m of
  interest after tax, +$5.805m of draws, −$1.064m of revolver repayments and −$4.742m more repaid at the
  revolver's maturity. The FY2026 floor of known purchases (§16.14) keeps the revolver drawn from FY2026
  to FY2029, so the average-balance run pays more interest on it. Cash first falls below the minimum in
  FY2030 under both conventions; neither has a funding gap or a debt-service shortfall.
- As of 2026-02-18 (the tests' date: only the 10-K), the cap leaves no draw at FY2029's end and the move
  is $0.046m; cash never falls below the minimum.
- Before increment 2e the move was $1.366m (uncapped buybacks), and $0.057m in increment 2c.

Over the 3,000 generated sets (they have no repurchase bridge, so increment 2e leaves them unchanged), the benchmark converges and passes its own 19 checks a year every time (largest residual 1.8e-12 $m),
but 2,776 sets fail the gate (2,702 before increment 2d):
- amount breaches with every timing row the same: 2,701 sets (minimum liquidity fails in 2,750,
  minimum headroom in 2,760); the minimums move by a median of $5.96m, p90 $26.2m, up to $76.8m,
  against $0.5m (synthetic revenue 1,000);
- changed timing conclusions: 75 sets (funding gap 37, cash floor 20, debt-service shortfall 21);
- the minimum falls in a different year under the two conventions in 19 sets; the bridge's
  `year_shift` carries that part.

Under the earlier rule (the larger of $1m and 1% of the value) 2,134 failed, measured before increment
2d. The generated sets are stress ranges with large short-term and cash balances against revenue.
There the opening-balance convention changes the liquidity conclusions, and the gate says so (L47,
D-041). K1 stays as set (Codex).

**Tests:** a known answer for average cash interest, derived by hand: with no short-term debt, cash interest is
r(2C₀ + X) / (2 − r(1 − t)), where C₀ is opening cash and X every other flow; the short-term fixed point;
the repayment at the revolver's maturity kept time-weighted;
3 × 1,000 generated sets with every invariant; the tolerance; a passing and a failing synthetic case
derived by hand (the known-answer year fails: its year-end draw of $56.5m at a 5% short-term rate moves
liquidity by $1.23m, and the bridge splits it by hand); the bridge adding up over 300 generated sets
and carrying a moved year; the breach-year row; non-convergence and a benchmark failing its own checks;
HSY.

### 16.11 One-driver sensitivity (increment 4, D-037)

`aegis model --sensitivity` adds a table. Each row moves one driver by a fixed step in every forecast
year, holds everything else, and projects again. The steps are revenue growth and gross margin ±1 and
±2 points, SG&A ±1 point of revenue, capex ±0.5 point of revenue, and the revolver rate (`valve_rate`,
draws only since increment 2d) ±1 point. Each row
shows cumulative net income over the horizon, final cash, minimum liquidity, minimum headroom, the first
funding-gap, cash-floor breach and debt-service shortfall years, and a note (failed checks, or why a step was refused).

A moved set is a draft labelled "sustained in every forecast year; not a scenario" (J13, D-039). The moved driver's basis becomes `judgment:pending`
and its source_ref keeps the original basis and the step, so every row has its own set id. A step that
takes a driver outside its allowed range is refused and reported, never clipped. Year-1 interest sits
on opening balances, so one point of gross margin adds exactly 0.01 × revenue × (1 − tax rate) to
year-1 net income. Tests check this and four more year-1 moves derived by hand (VALIDATION §2): one
point of growth, 36.5 more receivable days, one point of capex, one point of tax.

HSY on 2026-11-28, mechanical set (not a forecast), $ millions:

| Driver and step | Cumulative net income | Final cash | Minimum headroom |
|---|---|---|---|
| none | 9,413.6 | 247.8 | −438.4 |
| revenue growth −2 / +2 points | 8,762.8 / 10,099.1 | −170.5 / 685.6 | −856.6 / −0.6 |
| gross margin −2 / +2 points | 8,278.8 / 10,516.6 | −894.4 / 1,358.2 | −1,580.6 / 672.1 |
| SG&A +1 / −1 point | 8,846.6 / 9,974.3 | −319.2 / 808.5 | −1,005.4 / 122.4 |
| capex +0.5 / −0.5 point | 9,398.4 / 9,428.8 | −27.3 / 522.9 | −713.4 / −163.3 |
| revolver rate +1 / −1 point | 9,405.2 / 9,421.9 | 239.4 / 256.1 | −446.8 / −430.1 |

Every row is capped and floored by the repurchase bridge (§16.14), as a mechanical draft. Since
increment 2e, five rows reach a funding gap in FY2030: growth −2 points, gross margin −1 and −2 points,
SG&A +1 point, and capex +0.5 point (four before). In each, the FY2029 draws are repaid at the
revolver's maturity, and the year's dividends and buybacks then take cash below zero (a pro forma
funding need); the debt due is paid in every row, so no row has a debt-service shortfall. Twelve of the
15 rows take cash below the minimum in FY2030 (eleven before; growth +2 points now falls $0.6m short);
gross margin +1 and +2 points and SG&A −1 point do not. All 15 rows pass every check. The rows show the
engine's response to each driver, not a range of outcomes (L48).

### 16.12 Codex review amendments (increment 2c, D-039, D-040)

Codex confirmed J1, J3, J6, J8 and J13 and amended J2, J4, J5, J7, J9, J10, J11, J12 and J14; a
follow-up settled K1–K4 (REVIEW §5 has both answers verbatim). Built in increment 2c:

| Item | What changed |
|---|---|
| J2 | The forecast is labelled annual-only, in the set label and in `aegis model`'s output (§16.7). |
| J4 | A set that takes net PP&E, intangibles or goodwill below zero is refused, not capped (§16.4). |
| J7, K2 | No tax benefit in a loss year unless one is assumed; restructuring is its own same-year cash line; each impairment names its asset, reduces it and is added back in CFO; no goodwill-first rule (§16.3, §16.4). |
| J10 | The amortization basis is the 10-K's accession, and the source_ref names each bucket's concept (§16.8). |
| J11 | The mechanical growth is a labelled mixed-basis average; adjusted growth is unavailable in a `not_disclosed` year (§16.9). |
| J12, K1 | The benchmark is a five-row hard gate with one tolerance of 0.05% of opening revenue (§16.10). |
| J13 | Sensitivity labels say the shock is sustained in every forecast year (§16.11). |
| J14, K3 | The model reads only the approved history window and reruns M1's checks on its basis (§16.1). |

Built in increment 2d (§16.13, D-042): J5 and J9.

Not built yet:
- J6 with K4: buybacks capped by the cited authorization, bridged for later usage.
- J10: the reconciliation to the printed note.
- J1: a run record pinning the effective inputs (built later, in increment 7a: D-053, §16.22).
- J2: the implied-Q4 comparison, once quarterly lines exist (M3).

Guohuan approved the J5, J9 and J6 redesign on 2026-11-28. J5 and J9 are increment 2d; J6 with K4
follows as increment 2e (L52). No HSY number moved in increment 2c: every pre-existing output line is bit-identical, checked
line by line against the run before the change.

### 16.13 Debt tiers and the revolver's maturity (increment 2d, D-042)

Increment 2d builds Codex's J5 and J9 amendments (D-039) as Codex answered decision L, parts 1–4
(D-042), and its answer B on the benchmark tolerance (D-041). Claude first built L1–L4 on its own leans
while Codex was at its usage limit; Codex amended L1–L3, and the increment was reworked before any
commit (REVIEW §6).

| Part | What changed |
|---|---|
| J5, L1 | Three short-term tiers instead of one valve: revolver draws (the only discretionary source), commercial paper (sharing the revolver's commitment) and bank borrowings (uncommitted lines, never liquidity). Surplus repays revolver draws only. Each tier has its own rate; `cp_rate` and `bank_rate` are new drivers (§16.3, §16.5). |
| J9, L2 | At the revolver's maturity the commitment ends; its draws are repaid that day unless refinanced, and commercial paper unless rolled over. Bank borrowings roll per `bank_rollover_share` at each year end, apart from the revolver. Three new drivers, placeholders at 0 (§16.3, §16.5). |
| J9, L3 | `principal_due_gross`, `refinanced_or_rolled`, `debt_due` and `debt_service_shortfall` (the modelled annual shortfall before distributions), reported apart from the cash floor; `funding_gap` labelled a pro forma funding need; `first_debt_service_shortfall_year` in the benchmark gate (now six rows) and in the sensitivity table; the annual-model line (§16.5, §16.10). |
| J5, L4 | Later debt snapshots available at D are printed as diagnostics, never used (§16.5, L55). |
| D-041, M | The benchmark bridge for each minimum (§16.10). |

Renamed lines: `interest_expense_valve` is now `interest_expense_short_term`, and `valve_net` is
`short_term_net`. The short-term debt table has 22 rows, and each year runs 19 checks (§16.6). The
assumption set has 33 drivers.

**Effect on HSY** (mechanical set `f06c4f502d38`, 2026-11-28; not a forecast):
- FY2026–FY2029 equal increment 2c's statements within 1e-12 $m, line by line (rounding only). The
  $218.5m of bank borrowings is now repaid at the FY2026 year end, from the same $97.9m revolver draw the
  single valve made; their rate is the same proxy, so interest is unchanged.
- FY2030 changes in 5 income-statement, 8 balance-sheet and 6 cash-flow lines. The $89.1m drawn at
  FY2029's end is repaid on 2030-10-21, with interest to that day ($2.47m instead of $3.07m), so net
  income rises by $0.49m. Cash ends at $373.5m instead of $462.1m: $312.7m below the $686.2m minimum
  ($224.1m before). Short-term debt ends at zero.
- Every debt due is paid and cash stays above zero: no funding gap and no debt-service shortfall.
- The later 10-Q snapshots show commercial paper of $264.3m at 2026-06-28 and $269.1m at 2026-09-27,
  and the 2026 note repaid. The projection does not use them (L55).

**Tests:** the known answer gains the new rows; new cases derived by hand cover the commitment shared
with commercial paper, the revolver-only sweep, bank borrowings partly rolled at a year end at their own
rate, the maturity with refinancing and rollover (interest to the day, tier by tier), gross and net
principal due, the debt-service shortfall apart from the cash floor, refinanced debt that is never short,
and the tier refusals. The generated sets cover every new path (§16.6). The HSY tests check the tiers,
the FY2026 bank repayment, the FY2030 repayment and its interest, and the later snapshots, each available
only from its filing's acceptance.

### 16.14 Repurchase authorization bridge (increment 2e, D-042 L5, D-043)

Codex's L5 answer (amend C, D-042): split program and offset purchases, apply authorizations in their
effective sequence, use the purchases disclosed through the cutoff as a floor for each category's
FY2026 outflow, let only incremental program purchases use the remaining budget, cap the mechanical
forecast visibly, and refuse explicit sets above the authorization or below known purchases. Seven
details Claude had to choose went to Codex as decision N (D-043): it confirmed N1 (the anchor), N4 and
N5, and amended N2 (sequence by approval), N3 (floors in every year with disclosures; the implied rest
of the year shown), N6 (the offset from its cited column) and N7 (end-to-end tests). All are built.

**The cited table** (`data/curated/buyback_authorizations.csv`, read by `aegis.buybacks`): one row per
disclosed figure, with its page and quoted text. Kinds: `program_purchases` and `offset_purchases` for a
period (a 10-Q's is year to date), `remaining` under one program at a date, and `authorized` for a new
program, dated by its approval (to the month: the month's last day, the latest it can be). HSY: 17 rows from the FY2025 10-K
(p. 36) and the three 2026 10-Qs. Every quote was checked against the filing's text. The rows are
Claude's; Guohuan approved them on 2026-11-30 (H9; L36 on the evidence).

**The bridge** (`aegis.model.authorization`), from rows whose filing was accepted by the close of D:

| Part | Rule | HSY as of 2026-11-28 ($m) |
|---|---|---|
| Anchor (N1) | the remaining amounts disclosed at the opening balance-sheet date | 470.0 (program of December 2023; printed to $1m) |
| Programs in sequence (N2) | each authorization approved after the anchor counts from the forecast year it was approved in, but is used only once the programs before it are used up, and never for purchases dated before its approval | 500.0 (approved June 2026), from FY2026 |
| Known purchases (N3) | for each forecast year with disclosures, the latest year-to-date program and offset purchases: floors for that year | FY2026: program 200.0, offset 239.4, through 2026-09-27 |
| Reconciliation | each later remaining amount must equal the anchor less the known program purchases, oldest program first, within the printed rounding; otherwise the run is refused | 470.073, 270.073 and 270.0 disclosed against 470.0, 270.0 and 270.0 |

Each year the budget opens with the programs counted from that year and any `buyback_new_authorization`,
an assumed program used after the cited ones and never for disclosed purchases. Known program purchases
use the programs approved by their cutoff, oldest first; purchases above the known ones are the year's
implied rest (`program_implied`, `offset_implied`) and use what is left. Offset purchases use no
authorization. For the mechanical set and its sensitivity drafts, program purchases are cut to the budget
and shown in `program_cut`, and purchases below the known ones are lifted to them. Any other set is
refused instead. Known purchases that exceed the programs approved by their date refuse the bridge
whatever the set. `aegis model` prints the programs, the known purchases split into known and implied,
the reconciliation and the plan, with each program's balance at each year end, apart from the debt
diagnostics, so a reviewer can see where post-opening disclosures constrain the annual run (Codex, L4).

**Mechanical drivers (N6):** the FY2023–FY2025 means of the 10-K's two columns: program purchases 239.9,
400.0 and 0 ($213.3m), offset purchases 25.0, 94.2 and 0 ($39.733m). Each year's two add up to the
standardized repurchases within the columns' printing ($0.2m a year); the means differ from the
standardized mean ($253.035m) by $0.0013m, a residual left out of the forecast (the total is $253.033m).

**HSY plan** (mechanical set, not a forecast; $m):

| | FY2026 | FY2027 | FY2028 | FY2029 | FY2030 |
|---|---|---|---|---|---|
| As of 2026-11-28: program | 213.3 (200.0 known + 13.3 implied) | 213.3 | 213.3 | 213.3 | 116.8 (96.5 cut) |
| offset | 239.4 (all known; none implied) | 39.7 | 39.7 | 39.7 | 39.7 |
| remaining, December 2023 program | 256.7 | 43.4 | 0 | 0 | 0 |
| remaining, June 2026 program | 500.0 | 500.0 | 330.1 | 116.8 | 0 |
| As of 2026-02-18: program | 213.3 | 213.3 | 43.4 (169.9 cut) | 0 (213.3 cut) | 0 (213.3 cut) |
| offset | 39.7 | 39.7 | 39.7 | 39.7 | 39.7 |

As of 2026-11-28 the FY2026 outflow is $452.7m: the $439.4m already disclosed for nine months and an
implied fourth quarter of $13.3m of program purchases, with no further offset purchases. A budget
adjustment alone would have understated it (Codex's reason for amendment C). The floor adds $199.7m in
FY2026 and the cap removes $96.5m in FY2030, so liquidity is lower than without the bridge: the revolver
funds the FY2026 purchases, the $306.3m drawn at FY2029's end is repaid at its maturity, and FY2030 cash
ends $438.4m below the minimum ($312.7m before). As of 2026-02-18, with only the 10-K's $470m, the cap
removes $596.5m over FY2028–FY2030 and cash stays above the minimum in every year.

**Tests:** the table's validation (ten malformed-row cases); a bridge worked out by hand (the programs
in sequence, known purchases, a new authorization, the reconciliation); floors, implied purchases and the
visible cap; explicit sets refused above the budget or below known purchases; an assumed authorization
used last; floors in a later forecast year; rows from filings after D ignored; the oldest program used
first; a bridge that does not reconcile or has no anchor refused. End to end (N7), each derived by hand:
a program approved after purchases cannot cover them (refused), and approved before them the revolver
draws exactly the excess over the assumption; a floor of 40 drawn at the year end, exactly 40 more under
the model's opening balances and 40 / (1 − (1 − tax) × r / 2) more in the average-balance benchmark, whose
gate compares the two bridged runs; a binding cap that leaves the revolver exactly 20 lower, and cash less
draws higher by the cuts plus the interest saved. 500 generated bridges and sets (464 cut, 244 lifted by a
floor, 480 refused as explicit sets) check the plan's invariants, the programs' balances and, for every
fifth, the engine's checks; HSY at both dates, each dated by its filings' acceptance. The 3,000 generated
stress sets keep no bridge, for comparability, so their measurements (§16.6, §16.10) are unchanged.

### 16.15 The model workbook, slice 5a (increment 5, D-045)

`aegis.export.excel.build_workbook(history, set, schedule, path, authorization)` writes the model as an
Excel workbook of live formulas: the one deliberate re-implementation of the projection (ARCHITECTURE,
principle 5; D-004). Increment 5 comes in slices, each its own commit (Codex P1): 5a the operating block;
5b the notes, short-term tiers, valve, interest, tax, cash, equity, totals and their checks; 5c the
repurchase bridge; 5d the `aegis workbook` command (L61).

- **Sheets (P2).** Inputs (the run's identity, then each driver by forecast year with its description,
  unit and basis); IS, BS and CF (the engine's line names in column A as the reconciliation keys, a
  readable label in B, the base year in C and the forecast years after it, in the same columns on every
  sheet); Checks; Manifest (every formula cell: sheet, cell, line, year). Plain A1 references, no defined
  names.
- **Inputs are the only data:** the assumption set, the opening balance sheet (an optional line that is
  absent is zero, as in the engine) and the base year's revenue and dividends. Formulas hold only the
  model's own constants: 365 days, the drivers' bounds and the engine's check tolerance.
- **Slice 5a's formulas** (35 lines; 175 cells over five years): the income statement to operating
  income; receivables, inventory, prepaid, payables and accrued; PP&E, intangibles, goodwill and the five
  held-flat lines; depreciation, amortization, the three impairments, stock comp, the five working-capital
  changes, capex, CFI and dividends. Each is written from §16.3–§16.4 in a spreadsheet's natural order, not
  from the engine's code (P5): operating income is the SUM of the lines above it and the impairment line
  minus the SUM of the three charges. Order is kept where it is the model's meaning: depreciation on the
  opening balance, each charge on the balance it names.
- **Function subset (R7):** + − × ÷, comparisons, SUM, MIN, MAX, IF, AND, OR, ABS. Nothing volatile, no
  arrays, no iterative calculation (D-006's convention has no circularity). 5b adds DATE, YEAR, MONTH and
  DAY, with tests for 29 February and for maturities exactly on a period boundary (P3).
- **Refusals (P7).** The builder runs the engine first, so a set the engine refuses gets no workbook. In
  the workbook, the Checks sheet holds one flag per check and year: 1 where the engine would refuse the
  edited inputs, 0 otherwise. The checks are each driver's bounds (`assumptions.KEYS`; 32 of the 35 drivers
  have one) and PP&E, intangibles and goodwill not below zero beyond the engine's tolerance (J4, K2). The
  Inputs sheet shows the number of flags raised, red above zero. An edited workbook is a different,
  unregistered set: the id, status and hash it shows describe the set it was built from. The operating
  block has no caps or floors; 5b and 5c reproduce theirs (minimum cash, the commitment, the authorization
  budget).
- **No cached values (P8).** openpyxl writes formulas only, and the workbook asks for a full recalculation
  when it is opened (L61).
- **Tests before LibreOffice (P4).** `tests/excel_eval.py` recomputes every manifest cell from the
  workbook's own formulas. It is stricter than Excel (an empty or text cell read by a formula is an error),
  and it is not E4, which is increment 6's LibreOffice recalculation. Measured against the engine, within
  VALIDATION §3's $1 plus 1e-12: 0 on a synthetic five-year set with every operating driver moving (the
  evaluator adds left to right, as the engine does; LibreOffice's SUM compensates for rounding, so E4 may
  differ in the last bits), and at most 1.4e-12 $m on Hershey's mechanical run as of 2026-11-28 (FY2026
  operating income), because openpyxl keeps 16 significant digits of each driver (P6, L61). The other tests:
  every manifest cell holds a formula in the subset and no other cell does; every line and driver has a
  label; one more point of FY2025 growth moves FY2025 revenue by exactly 1% of the base year's, and every
  later revenue and FY2025 receivables by 1.06/1.05, without a rebuild; a goodwill charge above the balance
  raises the goodwill flag in that year and every later one, and the engine refuses the same values; DSO of
  366 days raises its flag and 365, the bound, does not, as in the set; a refused set writes no file.

### 16.16 The model workbook, slice 5b-i: the notes (increment 5, D-046)

Slice 5b-i adds a Debt sheet that writes the notes of §16.5 as live formulas (Codex decision Q, D-046).

- **Dates (Q2).** Excel serial dates (1900 system). Each year end is the base date plus t years, computed
  from the base date, never chained. Adding n years is MIN(DATE(YEAR(d)+n, MONTH(d), DAY(d)),
  DATE(YEAR(d)+n, MONTH(d)+1, 0)): 29 February becomes 28 February in a common year, as the engine's
  add_years does (DATE alone gives 1 March), and stays 29 February in a leap year. The days in a year are
  a date difference. The function subset gains DATE, YEAR, MONTH, DAY and INT (Q3).
- **Chains (Q4).** Each note has a fixed block of horizon + 1 links: the note and at most one re-issue per
  forecast year (the shortest tenor is one year). A re-issue's principal (the share times its
  predecessor's principal), coupon and tenor are those of the year its predecessor matures, written as the
  sum over years of a 1/0 "matures in that year" flag times that year's input; its maturity is the
  predecessor's plus the tenor. A link is active only when its principal is above zero, so a year that
  re-issues nothing ends the chains maturing in it, and an edit switches links on or off without a rebuild.
- **Each year, for each link:** outstanding at the start of the year (1/0); matures (outstanding at the
  start and due on or before the year end, so a note due on the base date matures in the first year, and
  a re-issue that comes due on the year end it was issued on matures the next year, both with no interest,
  as in the engine); interest (coupon × principal for a full year, or to the maturity date, or from the
  issue date, by days / days in the year); issued; repaid; outstanding at the year end; and of that, the
  part due by the next year end (the current portion). Their totals give interest_expense_notes,
  ltd_issued, ltd_repaid, current_ltd and long_term_debt (with other_debt, held flat).
- **Not yet (Q1).** The revolver's refinancing note belongs to 5b-ii: its principal is the draws at the
  revolver's maturity, which come from the valve. Until then the builder refuses a set whose
  revolver_refinance_share is above zero in the year the revolver matures, and the Checks sheet flags an
  edit that would make one. A fractional tenor is flagged too (Q3); one below a year already is, by its
  bound.
- **Tests (Q5, Q6).** Each link and year against the engine's debt table: which links exist, their maturity
  dates and whether each is current, exactly; their amounts within VALIDATION §3. A synthetic schedule
  covers notes due mid-year, on the first year end (its re-issue accrues nothing that year), on the next
  year end (current at the first), on the base date (it matures in the first year with no interest, and
  its re-issue accrues the full year), on 29 February (re-issued for one year to 28 February 2029, for
  four to 29 February 2032) and beyond the horizon, with chains of up to four re-issues and a year that
  re-issues nothing: 43 link-years, largest difference 1.8e-15 $m. Hershey's 13 notes (78 links, 3,030
  formula cells) reconcile over 72 link-years with its repurchase bridge, largest difference 2.8e-14 $m
  on the notes lines. One tenor edit (2026: two years to one) makes four links mature in 2027, a year that
  re-issues nothing, so three chains lose six re-issues (21 links to 15); the edited workbook equals the
  engine's run of the edited set, without a rebuild (P10). A fractional tenor and a revolver refinancing
  raise their flags.

### 16.17 The model workbook, slice 5b-ii: valve, interest, tax, cash and equity (increment 5, D-047)

Slice 5b-ii writes the rest of the projection as live formulas, except the repurchase bridge (Codex decision
R, D-047). The engine is unchanged.

- **Valve sheet (R1).** One row per engine valve line, in its order (the reconciliation keys), then the
  workings: the expiring flag (the revolver's maturity falls after the previous year end and on or before
  this one), the share of the year to the maturity, the draws and paper due at the maturity (paper after the
  share rolled over), the tiers after the maturity, the time-weighted tiers, each tier's interest (bank
  borrowings: a full year on the opening balance), the revolver's repayments, the draws refinanced and J9's
  resources. The base column holds the debt schedule: the tiers at the base date and the commitment. A
  schedule without a maturity date writes 0 for the flag and the full commitment each year (D-033).
- **Year-end step.** Cash before the step = opening cash + CFO + CFI + notes issued − notes repaid −
  short-term debt due at the maturity − bank borrowings due − dividends − buybacks (the cash-flow lines carry
  their signs). Below the minimum, the draw is MIN(minimum − cash before, available); above it, the
  repayment is MIN(cash before − minimum, draws). Available = MAX(0, capacity − draws − paper after the
  maturity); the capacity is zero at a year end on or after the maturity.
- **The revolver's refinancing note (R1).** A chain of horizon links on the Debt sheet: issued on the
  maturity date at that year's revolver_refinance_share of the draws then due, at that year's coupon and
  tenor; each later link issued when the one before it matures, at that year's refinance_share. Its first
  amount is the revolver's balance, which depends on cash, so a note chain's single principal (a total over
  the years, §16.16) would make earlier years read later cash: a circular reference. This chain's timing
  therefore comes from dates alone (scheduled: outstanding once issued; matures) and its amounts carry from
  year to year (opening = last year's closing; repaid = opening in the year it matures; issued = the share ×
  what the link before it repays). A test walks every formula's references in every IF branch and finds no
  cycle (D-006). The 5b-i refusal and its flag are removed.
- **Statements.** Short-term interest = the tiers' interest; cash interest = cash_rate × opening cash;
  interest_net = the sum of the three interest lines; pre-tax income = operating income + interest_net +
  other non-operating; tax = −rate × pre-tax income, at tax_rate when pre-tax income ≥ 0 and
  loss_tax_benefit_rate otherwise (J7); net income; CFO = the sum of net income, the non-cash items and the
  working-capital changes; short_term_net = draw − repayment − due at the maturity − bank borrowings due; CFF =
  the sum of issuance, repayment, short_term_net, dividends and buybacks; cash = opening cash + CFO + CFI +
  CFF; equity = opening + net income + dividends + buybacks + stock compensation (signed lines); short-term
  debt = the three closing tiers; the five totals as sums, in the base year too.
- **Buybacks under a bridge (R2).** With an authorization, the bridge's program and offset purchases per
  year are a labelled block on the Inputs sheet ("repurchase plan (frozen)"), beside frozen copies of the
  three repurchase assumptions they were built from, and the buybacks line reads them. An edit to
  buybacks_program, buybacks_offset or buyback_new_authorization raises a flag (frozen:…) until 5c writes the
  bridge as formulas: a temporary exception to "the only data are inputs" (L61). Without an authorization,
  buybacks = −(program + offset), live.
- **Checks (R3).** Three groups, with separate counts on the Inputs sheet beside their total: invalid inputs
  by year (bounds, floors, a fractional tenor, the frozen repurchase assumptions); the opening balance sheet
  and debt schedule in the base year, as the engine refuses them (the components foot to the reported
  totals, which are inputs below the balance sheet; assets equal claims; the notes and other debt equal
  current and long-term debt, and the tiers equal short-term debt, to $1; no tier or commitment below zero;
  no draws or paper once the revolver has ended); and integrity: the engine's 19 checks (engine.run_checks)
  recomputed each year from the workbook's own values, each 1 when its residual exceeds the engine's
  tolerance.
- **Interest basis (R4).** Opening balances with time-weighted scheduled movements only. The D-006
  average-balance benchmark is a fixed point, which would need iterative calculation (excluded by R7), so
  it stays in Python (`aegis.model.benchmark`).
- **Tests (R5, R6).** Every statement line and year (for five years: IS 80, BS 120 with the base-year
  totals, CF 120), every valve line (110), every note and refinancing link-year (which exist, maturity dates
  and current classification exactly; amounts within §3) and every tier row (amounts within §3; the rate and
  the revolver's maturity exactly). Two synthetic cases reach every branch between them, which the test
  asserts. Case A: three tiers; the revolver maturing on 30 June 2027 with paper half rolled over; bank
  borrowings 60% rolled over each year; a draw capped by the commitment; no capacity left; cash between zero
  and the minimum; funding gaps with a debt-service shortfall; a loss year without and one with a tax
  benefit; half of the 120 drawn at the maturity refinanced into a note that is re-issued twice (at 80%,
  then 50%). Case C: a draw, partial and full repayments, then surplus cash kept. Largest differences: A
  1.1e-13 $m, C 2.3e-13 $m. A maturity on a year end is tested too. Hershey 2026-11-28 with its bridge: 4,048
  formula cells; the 430 statement and valve cells within 5.5e-12 $m; 72 note link-years and 15 tier rows;
  the revolver matures on 21 October 2030 with 306.3 drawn, none refinanced in the mechanical set; no flag
  raised. Eight edits on case A's workbook (min_cash, tax_rate, valve_rate, revenue_growth, refinance_share,
  revolver_refinance_share, loss_tax_benefit_rate, cp_rollover_after_expiry), each of which changes the
  projection, equal the engine's run of the edited set on every line, link and tier, without a rebuild. An
  out-of-bounds tax rate raises one visible flag; opening cash typed 10 higher and paper typed 5 higher,
  which the engine refuses, raise their opening flags; a formula typed over with a number raises integrity
  flags and no input flag.

### 16.18 The model workbook, slice 5c: the repurchase authorization bridge (increment 5, D-048)

Slice 5c writes the bridge of §16.11 (`authorization.plan`) as live formulas on a Bridge sheet, between the
Valve and Checks sheets (Codex decision S, D-048). The engine is unchanged. Without an authorization there is
no Bridge sheet and buybacks = −(program + offset) from the Inputs sheet, as before.

- **Inputs (S1, S3, S5).** The Bridge sheet's only inputs are source facts and the engine's mode, and the
  sheet is protected without a password (a guard against accidental edits, not a control; L62). At the top:
  the bridge's fingerprint (`Authorization.fingerprint`), its base and history sources, and `mechanical`: 1
  when the engine caps the set (the mechanical set and its sensitivity drafts), 0 when it refuses repurchases
  outside the limits. Then each cited program in the effective sequence: amount, printed rounding and approval
  date (a program remaining at the base date shows the base date, which is on or before every disclosure, so it
  is always eligible, as an undated program is in the engine); its label gives the accession. Then, per forecast
  year, the program and offset purchases disclosed year to date, the date they run to and the program row's
  rounding, with the accession; zeros and "none" in a year without disclosures (a formula reads that date only
  when the purchases are above $1). The cited table's validation (later remaining amounts reconciled, the
  history's calibration, the year-1 N2 check on each disclosure) stays in Python, in `authorization.load`.
  Repurchase assumptions are edited on the Inputs sheet.
- **Programs (S2).** One row per program and kind, in blocks by kind, so that the programs before one are a
  range: cited programs in the effective sequence, then one assumed program per forecast year ("assumed
  FY`<year>`"). A cited program opens in year 1 if approved by its year end, later in the year whose year end
  is the first on or after its approval date (the Debt sheet's year-end rows); an assumed one opens in its
  year if that year's buyback_new_authorization is above $1, with that amount. Balance at the start = last
  year's balance at the year end + the amount in the year it opens.
- **Two waterfalls (S2).** First the disclosed program purchases, if above $1, from the cited programs that
  count and were approved by the disclosure's date, earliest first; then the rest from every program that
  counts, cited ones first in their sequence, then the assumed ones by year. In each, a program takes
  MIN(its balance, MAX(0, amount − the balances of the programs before it)), which equals taking from each in
  turn. The second pass sees only what the first left.
- **Plan lines.** The twelve lines of `authorization.PLAN_LINES`, in its order, with the engine's names in
  column A: program and offset assumed (the Inputs sheet) and disclosed (the facts); authorization_added = the
  cited programs approved after the base date that open this year + the year's assumed amount, as assumed;
  budget_open = the balances at the start; incremental = MAX(program assumed, disclosed) − disclosed;
  program_implied = MIN(incremental, what is left after the disclosed purchases); program = disclosed +
  implied; offset = MAX(offset assumed, disclosed); offset_implied = offset − disclosed; program_cut =
  incremental − implied; budget_close = the balances at the year end. Each program's balance at the year end
  is the row "remaining `<program>`", as in the engine's plan. The cash flow's buybacks = −(program + offset).
- **The $1 threshold (S4).** One cutoff since engine m2.6 (Guohuan's O10, D-056; L60 before it): an assumed
  authorization counts only above $1, in authorization_added (`IF(new>$1,new,0)`) and in the budget alike, so
  budget_open equals last year's budget_close plus authorization_added exactly. Disclosed program purchases of $1
  or less are not taken from any program.
- **Refusals (S3).** The formulas always compute the capped and floored amounts. On the Checks sheet, three
  flags per year in the invalid-inputs group: bridge:floor (repurchases assumed more than $1 below those
  disclosed, when mechanical is 0), bridge:cap (incremental purchases more than $1 above what is left, when
  mechanical is 0) and bridge:approval (N2, in every set: disclosed program purchases above what the programs
  approved by their date have left, plus both printed roundings and $1). A "refused" row on the Bridge sheet
  is 1 in any year with one of them, in red. A mode other than 0 or 1 is an opening flag. The frozen plan of
  5b-ii and its flags are gone.
- **Tests (S6).** Every plan line and program balance, each year, within §3 (a program not yet counted is NaN
  in the engine and zero in the workbook, with its counted flag 0); which programs open, count and are
  eligible, exactly, recomputed from the bridge; every statement, valve and debt line again. Hershey
  2026-11-28: 4,389 formula cells, 340 of them on the Bridge sheet; its two cited programs (2023-12 and
  2026-06), one disclosure (2026, through 27 September) and five assumed programs (none above $1); the 70
  plan cells within 1.7e-13 $m, the 430 statement and valve cells within 4.6e-12 $m; no flag; the plan cuts
  96.5 $m of 2030's purchases; 1,000 $m more program purchases typed into 2027 are cut by the cap
  exactly as a fresh engine run cuts them. A synthetic bridge (two programs remaining at the base date, one approved in
  February 2026 after that year's disclosure date, one in September 2028; disclosures in 2025 and 2026; an
  assumed $1 in 2026, 80 in 2027 and 500 in 2029) in a mechanical set reaches every path: floors binding,
  a program that counts but is not eligible, the $1 addition, the cap cutting twice, and the 2028 program
  used before the assumed one of 2027; an explicit set on it is accepted too. Five repurchase edits and two
  edits of cited facts made in the test only (a disclosed purchase; an approval moved into 2025) match
  fresh engine runs without a rebuild. In an explicit set, an edit below the disclosed purchases, or above
  the authorizations, raises one flag in its year, which the engine refuses and the mechanical set caps; a
  disclosure raised above what its eligible programs have left raises bridge:approval, which the engine
  refuses in both sets. No formula depends on itself, with either bridge. Three bugs planted in a copy (the
  approval date ignored, assumed programs used first, the assumed amount left out of the added row) each
  fail a test.

### 16.19 The `aegis workbook` command (increment 5, slice 5d, D-049)

`aegis workbook` writes the model of `aegis model` as the live-formula workbook of §16.15–§16.18, with its
formula manifest and a run record (Codex decision T, D-049). The engine is unchanged.

- **Inputs (T1).** The same options as `aegis model` (without `--sensitivity`), read by one loader the two
  commands share: the history as of the date, the cited amortization, growth, repurchase and debt tables, the
  set (a TOML file or the mechanical set), the check of the set's historical bases, the projection and the
  D-006 benchmark. A refusal anywhere in it (no cited authorization at the base, a set the engine refuses, a
  basis that does not match the history) exits 1, or 2 for a basis, and writes nothing. `aegis model` prints
  byte-identical output to before the refactor (Hershey, 2026-02-18 and 2026-11-28, with `--sensitivity`, and
  the refused 2026-02-17).
- **Where (T2).** `--out` names the output folder; by default `outputs/<ticker>` for the CIK's ticker in
  `configs/ingest.toml` (Hershey: `outputs/hsy`, git-ignored). Without a ticker there, `--out` is required.
- **One run, published whole (T3).** Each run gets an id: the UTC time to the microsecond and the first 12
  characters of the engine's input hash (`20261202T120319.326071Z-2e7b83c76f78`). The workbook, `model.xlsx`;
  the manifest, `model.manifest.csv` (run_id, sheet, cell, line, fiscal_year: the Manifest sheet's rows); and
  the run record, `model.run.json`, are written into a new staging folder under `runs/`, which is then renamed
  to `runs/<run id>` in one step; only then is `current.json` (the run id and the three paths, the workbook's
  SHA-256 and the validation status) replaced in one step through a temporary file. A failure while writing
  removes the staging folder; a failure moving the pointer leaves the new run folder complete but not current.
  Either way the previous run stays current and whole. Earlier runs are kept.
- **The run record.** The run id and time, the command line, the CIK, date, scenario, set id, status, label,
  draft flag and pending judgments, the opening balance sheet's accession, the engine version, the input hash
  and the workbook slice; the workbook's SHA-256, canonical content hash and formula count; the manifest's
  SHA-256 and rows; the database path and each cited table read with its SHA-256; and the validation.
- **Validation (T4).** The engine's checks and the D-006 benchmark (K1), which runs only in Python. Passed or
  failed, with each failing check (year, residual, tolerance) and benchmark conclusion, in the run record and
  the pointer; on the workbook's Inputs sheet as a row, red when it starts "FAILED", naming up to four failures.
  The command prints the draft label and pending judgments as `aegis model` does, the validation and the paths.
  It exits 2 when validation fails, as `aegis model` does, and still publishes the run, which says so. Since Codex
  AA4 (D-060), reversing T4's pointer rule, such a run is kept at `runs/<run id>` but `current.json` is left exactly
  as it was (or not written, in a folder no run has passed in), as for a failed reconciliation (Y4), so the pointer
  always names a run that passed validation.
- **Content hash (T5).** openpyxl stamps the time in the file and in each zip entry, so two exports of the same
  model differ in bytes. The run record keeps the file's SHA-256 (integrity) and `excel.content_hash`: a SHA-256
  over each sheet's name and, in order, each non-empty cell's coordinate, kind (formula, text, integer, number,
  boolean, date) and value, leaving out the one cell that holds the run id. Two exports of the same model have
  the same content hash.
- **Inputs sheet.** Two rows join the run's identity: "run id" and "validation" ("none: not exported" and "not
  run" when the builder is called directly, as the tests do).
- **Tests (T6).** On the committed Hershey fixture: the default folder from the ticker; the three files share
  one run id, the pointer's hash is the file's; the manifest equals the Manifest sheet and exactly the
  workbook's formula cells; the run record's input hash is a fresh engine run's; the published workbook
  reconciles with the engine on every statement, valve, debt and bridge line, with no flag; a second run gets a
  new folder, moves the pointer, leaves the first run unchanged and has the same content hash. The content hash
  ignores the run id and sees a changed formula. A refused date and a missing ticker change nothing; a failure
  while writing leaves no new run, and a failure moving the pointer leaves the old run current, both with the
  previous files unchanged. A benchmark failure (planted in the test) exits 2 and publishes a run whose Inputs
  sheet and run record say it failed, leaving the pointer byte for byte as it was (AA4, D-060). Four bugs planted in a copy (the staging folder left behind, the
  validation not written, the run id left out of the manifest, the run id inside the content hash) each fail
  a test. On the full database as of 2026-11-28: 4,389 formula cells, validation passed (95/95 checks, 6/6
  benchmark rows).

### 16.20 Historical columns and input perturbation (increment 6a, D-050)

Increment 6 is split (Codex decision U1): 6a builds what runs without LibreOffice; 6b, after H7, recalculates
the workbook with pinned LibreOffice (E4, workbook health after recalculation, the CI step, the final
tolerances). The engine is unchanged.

- **The History sheet (U2).** The workbook's second sheet. Every standardized line the history holds, in the
  catalog's order, with its label and statement, and one column per fiscal year from column D, for every year
  the history holds (Hershey as of 2026-11-28: FY2019–FY2025, 57 lines, 387 values), in $ millions as
  standardized and to 16 significant digits (L61). Above the lines: each year's balance-sheet date and the
  filing behind each statement-year ("none" where a statement is missing). Inputs only, with no formula;
  protected without a password, as the Bridge sheet is (L62). A line outside the catalog refuses the workbook.
- **One copy (U3).** The base column's inputs are formulas `=History!<cell>`, listed in the manifest with the
  base year: the 18 opening balance-sheet lines, the two reported totals the opening check compares them with,
  base revenue and base dividends. An optional line the history lacks (the engine's optional balance-sheet
  lines, dividends) is the number 0, as the engine reads it; a required line it lacks refuses (the engine has
  refused already). A historical value is edited on the History sheet and reaches the base column and the
  forecast without a rebuild. Hershey: 22 links, 4,411 formula cells (4,389 before).
- **The tie-out (U6).** `tests/reconciliation/test_historical_columns.py`: every value, date and filing of
  the history is on the History sheet, and nothing else; for FY2022–FY2025, the filing the sheet names for
  each statement-year picks its golden file, and all 208 printed lines equal their History cells within half
  a thousand; each base-column input links to its History cell (or is an explicit zero), is in the manifest
  and has the history's value, which is the engine's opening balance sheet. The forecast reconciliation of
  §16.15–§16.18 is unchanged and now also compares the base column's balance-sheet links with the engine.
- **Input perturbation (U4).** `tests/reconciliation/test_input_perturbation.py` changes one input in a saved
  copy of the synthetic workbook, recalculates both files with each recalculator in `RECALCULATORS` (the
  test-only evaluator now; LibreOffice joins in 6b with the same cases) and requires the movement derived by
  hand. One more point of FY2025 growth moves FY2025 revenue by 1% of the base year's (10.0) and FY2026's by
  0.98 times that. Five more points of FY2025 tax rate move tax and net income by −0.05 times pre-tax income
  and leave pre-tax income where it was (interest is on opening balances). One more point of FY2028 dividend
  growth moves dividends, cash and equity by 1% of FY2027's dividends and leaves net income unchanged, in a
  year where the valve neither draws nor repays, before or after the edit (Codex U4). Ten more base-year
  revenue on the History sheet moves the base column by 10 and FY2025 revenue by 10.5.
- **Interim residuals (U5).** Measured with the evaluator on 2026-12-02 (table in VALIDATION §3). They are
  diagnostics: VALIDATION §3's tolerances are unchanged until LibreOffice's measurements validate or tighten
  them in 6b. Dates and flags are compared exactly.
- **Checks.** Six bugs planted in a copy (a base link written as a number, a history line dropped, a history
  value off by one part in a million, a filing from the wrong year, an absent optional line left blank, the
  sheet unprotected) each fail a test; the unchanged copy passes.

### 16.21 Recalculation by LibreOffice (increment 6b, D-052)

The pinned LibreOffice 26.8.3.1 (D-051) recalculates the workbook in the tests, and its saved values are compared
with the engine (E4; Codex decision W). The engine and the workbook are unchanged.

- **The harness (W1).** `tests/lo_harness.py` (since 7b, `aegis.export.recalc`, D-054) finds `soffice` (`AEGIS_SOFFICE`, else the macOS
  application, else `soffice` on the path) and requires the pinned version and build exactly; a different one
  fails. Each test session gets a disposable profile that always recalculates on load; `soffice --headless
  --convert-to xlsx` opens a saved workbook, recalculates every formula and saves a copy (Hershey: about 2
  seconds), whose cached values are read back with openpyxl as the evaluator gives them (numbers as floats, dates
  as serials; text, an error or no value is refused). The tests that need it carry the `libreoffice` marker.
  Without LibreOffice they are skipped, unless `AEGIS_LIBREOFFICE=required`, which fails them instead and writes a
  record of the version, build and counts (`outputs/reconciliation/libreoffice_run.json`, git-ignored); a skipped
  run is no evidence.
- **E4 (W3).** `tests/reconciliation/test_libreoffice.py` reconciles the saved values on every statement, valve,
  debt-table and bridge line within VALIDATION §3, dates and flags exactly, with no Checks flag raised, on four
  cases: the synthetic set, valve case A (every branch of the year-end step), the synthetic bridge (every path of
  the plan) and Hershey's mechanical set as of 2026-11-28; and on a workbook published by `aegis workbook`. The
  saved copy's History sheet still holds every value of the history, and Hershey's 208 printed lines. The edit
  tests stay on the evaluator; liveness under LibreOffice is the perturbation cases' job. Bear, base and bull wait
  on H5.
- **Workbook health (W2, W4).** After recalculation: no spreadsheet error on any sheet; the formula cells are
  exactly the manifest; each keeps its formula, compared token by token with only two spellings made equal
  (numbers as numbers: 1E-06 and 0.000001; a single-cell range as its cell: SUM(D72:D72) and SUM(D72); LibreOffice
  rewrites 320 of Hershey's 4,411 formulas this way); and each has a cached result of its type (a date where the
  builder formats one, else a number).
- **Perturbation (W7).** The four hand-derived cases of §16.20 run under LibreOffice too, from its saved values.
- **Tolerances (W5).** VALIDATION §3's Excel-vs-Python tolerances stay final: the largest LibreOffice residual is
  4.5e-11 $m (Hershey's balance sheet), against an allowance of at least 1e-6 $m, about 20,000 times larger
  (VALIDATION §3). They are re-measured when H5's sets exist.
- **CI (W6).** Deferred. CI runs on GitHub since 2026-12-25 (D-246), without LibreOffice. The local run with the
  required mode is the evidence; the Linux CI step (a pinned tarball checked by its SHA-256) is not built (L64).
- **Checks.** Seven bugs planted in a copy of the harness (a $ sign ignored in the comparison, error values
  ignored, text read as zero, the original file read instead of the recalculated copy, changed formulas not
  compared, a wrong result type accepted, a wrong pin) each fail a test; the type check needed a new test, which
  plants a text result in a recalculated file. Absent, required-and-absent and wrong-version runs behave as W1 says.

### 16.22 Run records (increment 7a, D-053)

Each `aegis workbook` run is reproducible from its folder (J1; Codex decision X). The engine and the printed
model are unchanged (X8).

- **The folder is the record (X2).** Besides the workbook, its manifest and `model.run.json`, the run folder holds
  the engine's values, `model.forecast.csv` (group, line, fiscal year, value: the three statements and the valve
  by line and year, and the debt table by instrument and field), and the assumption set, `model.assumptions.csv`
  (key, period index, value, unit, basis, source). Values are written as Python's `repr` of the double, which reads
  back to the same number, so the files hold the engine's values exactly, not rounded. The run record names both
  files with their SHA-256 and row counts (record format 2).
- **The pinned inputs (X3).** `inputs` in the run record lists: the code revision (commit, and whether the
  checkout is clean, dirty or unknown, with the changed paths); the Python, duckdb, numpy, openpyxl and pandas
  versions; every history value the model read (Hershey as of 2026-11-28: 387) with its statement, year, value,
  source (fact, override or derived), filing, fact id and the raw snapshot behind the fact; those snapshots (id =
  SHA-256 of the raw bytes, source, path, size); the cited overrides used, as the store holds them; the SHA-256 of
  the concept map and the line-item list; each curated table's path and SHA-256; the assumption-set id, the
  fingerprints of the history, debt schedule and repurchase authorization, and the engine's input hash. The trace
  re-standardizes on the model's basis (`as_of:D`) and must account for every history value, or the run is refused.
- **Verified or unverified (X3).** A run is verified only from a clean checkout of this project. From uncommitted
  or unknown code, `aegis workbook` refuses unless `--allow-dirty`; the run is then an unverified draft, said in
  the run record, `current.json` and the workbook's Inputs sheet (in red). A list of changed paths cannot rebuild
  their contents, so an unverified run's inputs hash does not identify its code.
- **The input hash (X4).** `input_manifest_sha256` is the SHA-256 of the canonical JSON of `inputs` (sorted keys)
  without the machine-local fields: the store's path, the curated tables' paths, the snapshots' paths and the
  changed paths. Timestamps are not in it. The same inputs give the same hash on another machine or folder; a
  different date, code revision, package version, table, fact or override gives another. The run id keeps decision
  T's form (time and the engine's input hash); the hash can be recomputed from the record.
- **The run index (X2).** `aegis runs` rebuilds `model_run`, `assumption_set`, `assumption` and `forecast_line` in
  `data/local/aegis_runs.duckdb` from every run folder under `outputs/`, whole, through a temporary file. It checks
  each folder's files against the SHA-256 in its record first: a missing or changed file refuses the rebuild and
  leaves the index as it was. A target holding other tables (the M1 store) is refused. Runs recorded before
  format 2 (increment 5d) are listed as skipped.
- **Checks.** `tests/test_runrecord.py` on the Hershey fixture: the code state read from git (clean, dirty,
  untracked, outside a checkout, a subfolder, git failing); refusal and the unverified label for dirty and unknown
  code; every history value traced, the fixture's snapshot id equal to the raw file's SHA-256; the same input hash
  from another folder and a copy of the store, another for a different date or commit; the sidecars equal to the
  engine's values exactly; the index rebuilt with the right counts and values, refused for a changed file or the
  M1 store; `aegis model` writes nothing. The test suite runs `aegis workbook` as from a clean checkout of a fixed
  commit, whatever the tree's state.

### 16.23 The reconciliation report (increment 7b, D-054)

`aegis workbook --reconcile` recalculates the run's workbook with the pinned LibreOffice before publishing and
writes a reconciliation report beside it (Codex decision Y, building X5). The engine and the workbook are unchanged.

- **One harness (Y3).** `aegis.export.recalc` holds the pin (26.8.3.1 and its build, D-051), the binary lookup, the
  disposable profile that recalculates on load, the conversion, the cached-value reader, the token-aware formula
  comparison and the health check. The tests use the same module; `tests/lo_harness.py` keeps only their skip and
  required modes (D-052).
- **Two workbooks (Y1).** `model.xlsx` stays the file as built (its manifest and content hash as before);
  `model.recalculated.xlsx` is LibreOffice's saved copy, with cached values, from which the report was read. The run
  record names each with its own SHA-256.
- **Keys and scope (Y2).** Each formula cell gets an output group from its sheet and line. The statements (IS, BS,
  CF) and the valve are compared: a cell's sheet, line and year must name exactly one engine value in
  `model.forecast.csv`, or, for a base-year cell, one history value the run record pins (a "reported:" total names
  the history line it reports). Out of scope, and said so: the short-term tiers, the valve's intermediate rows (a
  Valve row the engine's valve table does not name; Hershey: `expiring`, `to_expiry`, `refinanced`, `resources`),
  the notes, the repurchase bridge, the Checks sheet and the Inputs counts. The test suite's E4 checks still cover
  them (§16.21); typed keys for them are a later slice. No label logic is shared with the tests.
- **Statuses (Y6).** pass or fail against VALIDATION §3's currency tolerance (`1e-6 $m + 1e-12 × max(|a|, |b|)`);
  duplicate (two cells name one key); unmatched (a statement cell keys nothing); missing (an in-scope engine value
  no cell holds); fail for a cell without a cached number or an engine value that is not a number; out of scope,
  with the residual left blank. The numbers pass ("passed for reported scope") only with no problem and at least
  one comparison; workbook health is reported apart and must be clean too.
- **Publishing (Y4, Y5).** The flag is opt-in. Without the pinned LibreOffice the command refuses before anything
  is written (exit 1). A failed reconciliation is published to its own run folder with its report, exits 2, and
  leaves `current.json` on the previous run; since D-060 (Codex AA4) a failed validation does the same (§16.19).
  A run without the flag records "reconciliation: not run" (record format 3).
- **Hershey as of 2026-11-28:** 452 of 4,411 formula cells compared (IS 81, BS 140, CF 121, valve 110), all within
  §3, the largest residual 4.5e-11 $m (the balance sheet), no duplicate, unmatched or missing key; out of scope:
  notes 3,245, bridge 340, Checks 301, tiers 50, valve steps 20, counts 3; workbook health clean; about 6 seconds.
- **The index (Y7).** `model_run` adds the status, the compared and eligible formula-cell counts and the largest
  residual (null when nothing was compared); runs of format 2 index as "not run".
- **Checks.** `tests/reconciliation/test_reconciliation_report.py`: the keys, groups and statuses on a small case;
  the §3 values and the boundary; duplicates, missing values, unkeyed cells, no cached number and a non-numeric
  engine value each fail; nothing compared is no pass; "not run" without the flag; refusal without the pinned
  LibreOffice (absent, or another build); with LibreOffice, the published run's two workbooks, the report's rows (one
  per formula cell, in the manifest's order), the counts, the pointer and the index; a failed run (by a residual or
  by workbook health) kept but not made current. A one-off mutation run (six planted faults: duplicates accepted,
  missing values not reported, a looser tolerance, a pass with nothing compared, health ignored, a failed run made
  current) caught each one.

### 16.24 Decision O's engine changes (engine m2.6, D-056)

Decision O (D-044) left three engine changes for Guohuan, with Codex's recommendations (REVIEW §8). Guohuan chose
all three on 2026-12-02; Codex was at its usage limit, so how each is built is Claude's, logged in D-056.

- **O8 B: an opening position above the commitment.** `DebtSchedule` refuses opening revolver draws above their
  own commitment (a lender does not lend past it, so the inputs are wrong); exactly at it is accepted, and draws
  with no facility are refused. Commercial paper above the backstop the commitment leaves after the draws is
  accepted as cited and flagged: `unbacked_cp` = max(0, paper − (commitment − draws)), printed by `aegis model`
  only when above zero. It leaves no capacity to draw: the year's available commitment is
  max(0, commitment − draws − paper), as before, so cash below the minimum is a shortfall, never a draw. The
  workbook has no row for the flag (a conditional row would move the Inputs sheet's fixed rows); its Valve sheet
  shows the paper, the commitment and zero available. Both property generators now keep opening draws within the
  commitment, and a new invariant holds the revolver's closing balance within [0, commitment] in every year
  (VALIDATION §2).
- **O9 B: a rounding-aware stop for the benchmark.** The average-balance fixed point (§16.10) keeps its loop: a
  pass that moves both interest amounts by at most 1e-12 $m settles the solve, as before, so every solve that
  settled before returns at the same pass and is bit-identical. After the 100 passes, the solve is settled if its
  last move is within 4 units in the last place of the largest of its own amounts (the scheduled short-term
  interest, the year-end step, opening and closing cash, and the two interest amounts), and refused otherwise. At
  $500bn of revenue that allowance is about 1.2e-10 $m (about $0.0001); the measured flips were about 2e-12 $m.
  The case that used to be refused now settles, and without the allowance it is refused as before (both tested);
  the Hypothesis suite runs the benchmark at $1bn, $12bn and $500bn.
- **O10: one $1 cutoff.** An assumed new authorization of $1 or less adds neither a program nor
  `authorization_added`, in the engine and in the Bridge formula, so the plan rolls forward exactly (§16.18). A
  test checks the Bridge cell exactly, since a $1 difference sits inside VALIDATION §3's tolerance.

Hershey is not affected by any of the three: no opening draws or paper, every benchmark solve settles within the
passes, and the mechanical set assumes no new authorization. `aegis model`'s output is byte-identical; the
workbook's Inputs sheet names engine m2.6, so its input hash differs.

### 16.25 G2 path step 2: the H5 sets through criteria 1, 2 and 6 (D-060)

Codex reviewed the plan as decision AA (REVIEW §20) and Claude built it. **Criterion 1:** each set as a deterministic
case under both conventions, inside its template's Hershey ranges, and the widened templates rerun (§16.6). **Criterion
2:** the three sets join the LibreOffice E4 cases (`tests/reconciliation/test_libreoffice.py`) and the evaluator's
(`tests/test_export_excel.py`), with each set's id and status on its Inputs sheet; reconciled runs are published from
a clean checkout: the approved base case into `outputs/hsy`, where it becomes Hershey's current run, and bull and bear
into `outputs/hsy_bull` and `outputs/hsy_bear` (AA4). **Publishing:** a run that fails validation, as the bear set's
does on the D-006 benchmark, is kept at `runs/<run id>` but never made current (AA4's follow-up, reversing T4's
pointer rule; §16.19). **Criterion 6:** VALIDATION §3 re-measured on the three sets; the tolerances are unchanged.
The bear run (2026-12-03, from 07022b7) exits 2 on the D-006 benchmark with its reconciliation passed for reported
scope; it is kept in `outputs/hsy_bear/runs/`, and that folder has no `current.json`. Guohuan kept K1 for the bear
set (D-061), so its runs stay failed and out of every `current.json`.

## 17. Credit (M3)

### 17.1 Four-quarter covenant inputs (increment 1, slice 1a; D-064)

Hershey's one maintenance covenant (Section 5.03 of the credit agreement of 2025-10-21; ROADMAP's M3 plan) is a
ratio of four-quarter amounts tested at each fiscal quarter end. `aegis.credit.quarterly` reads those amounts from
the 10-K and 10-Q facts, point in time (a filing counts from the NYSE close after its EDGAR acceptance, D-022).

- **Inputs.** A cited map of their own, `data/curated/covenant_inputs.csv` (Codex DD4): income before income taxes,
  the provision for income taxes, net income, any noncontrolling interest, and the interest note's lines: gross
  interest expense (`InterestExpenseDebt`), capitalized interest, interest income and interest expense, net (tagged
  negative, used as a positive amount). Business realignment charges are carried for slice 1b's add-back table and
  enter no sum. Each row names the printed caption and the statement or note. The annual line list, the model's
  history fingerprint and the G1 and G2 evidence are unchanged.
- **Four quarters to a test date T in fiscal year Y** (DD2): FY(Y-1) from the latest eligible 10-K, plus Y's
  year-to-date to T, less Y-1's year-to-date, both year-to-date columns from the same 10-Q, the latest eligible one.
  At a fiscal year end the 10-K's year stands alone.
- **Checks.** Alignment: the comparative column starts where FY(Y-1) starts, ends 357 to 371 days before T and runs
  within a week of the current column's length. Basis: every comparative input equals the figure in the first 10-Q
  that reported that period (the prior-year 10-Q), within half a display unit, where that filing is eligible
  ("unchecked", not passed, where it is not); a restated comparative fails. A column outside the alignment bounds
  is not selected, and the figure is refused. Filing tie-outs on every column used: income before taxes less tax and any
  noncontrolling interest equals net income; gross interest less capitalized interest and interest income equals
  interest expense, net; each within M1's display-rounding tolerance. The four-quarter sums add up by construction,
  so they are not counted as evidence (DD6). `require_clean` refuses a figure with any failed check.
- **Approval** (DD5). Quarters need their own approval, `data/curated/quarterly_windows.csv`, one row per period end
  with the approval and its QA evidence; a fiscal-year end inside the approved annual window (J14, K3) needs none.
  `require_approved` refuses anything else. No quarter is approved yet (L70), so no credit output may read the 2026
  quarters until Guohuan approves them.

Hershey, to 2026-09-27 as of 2026-11-28 (the FY2025 10-K and the Q3 2026 10-Q): income before income taxes
2,318.510 $m (1,214.208 + 1,948.978 − 844.676), interest expense, net 196.531 $m and capitalized interest 9.301 $m,
every check passing, the comparative column equal to the Q3 2025 10-Q's own. Before any add-back, Pre-Tax Income
from Continuing Operations would be 2,515.041 $m and Consolidated Interest Expense 205.832 $m, about 12.2 times; the
covenant itself, its add-backs and Guohuan's hand check are slice 1b. The 2026 first and second quarters and FY2025
are clean too. The tests (`tests/test_credit_quarterly.py`) use a synthetic company with hand-derived answers and
Hershey's facts for these filings (`tests/fixtures/hsy_covenant_facts.json`, written from the local store by
`scripts/make_covenant_fixture.py`); five planted bugs (the sum's sign, the basis, alignment and tie-out checks, the
cutoff) are each caught.

### 17.2 The Section 5.03 covenant (increment 1, slice 1b-i; D-065)

`aegis.credit.covenants` reconstructs the covenant from §17.1's four-quarter amounts. `DEFINITION` holds each defined
term in the contract's words (Section 5.03 and Section 1.01 of the credit agreement) and the formula it becomes:

- Consolidated Net Interest Expense = gross interest expense − capitalized interest − interest income (Hershey's
  "Interest expense, net", which the filing tie-out of §17.1 checks).
- Consolidated Interest Expense (CIE) = Consolidated Net Interest Expense + capitalized interest, that is gross
  interest expense less interest income. "Net interest expense" in this term is read as the defined net figure
  (L72).
- Pre-Tax Income from Continuing Operations (PTI) = net income, including any noncontrolling interest
  (consolidated), + Consolidated Net Interest Expense + income tax expense + approved adjustments. Without
  adjustments this equals income before income taxes plus net interest.
- The test: PTI ≥ 2.0 × CIE, in exact USD (the filings' own amounts as `Decimal`), so a ratio of exactly 2.0 passes
  and a dollar less fails. CIE of zero or less is indeterminate, neither pass nor fail. Headroom is PTI − 2.0 × CIE;
  the share of PTI that could fall before a breach is shown only when PTI is positive and the test passes (EE5).

Adjustments are the items the PTI definition removes (non-recurring gains) or adds back (non-recurring losses and
non-recurring non-cash charges). They come only from `data/curated/covenant_adjustments.csv`: one row per item and
period, with a stable id, the filing and a locator in it, the caption and amount, the direction, the clause, cash
or non-cash, the contractual basis, the reason and the approval. The table refuses repeated ids or items, a clause
(c) row that is cash or removes, and half-recorded approvals. A row counts only when Guohuan approved it, its filing
is available at the cutoff and its period lies inside the four quarters; pending rows are listed with their signed
effect and never counted (EE2, EE4, EE7). The table has no rows yet: researching them is slice 1b-ii.

Until the adjustments for a test date are reviewed, a result is labelled "unadjusted reconstruction — adjustments
pending" and its compliance conclusion is withheld; the arithmetic outcome is shown but is not compliance (EE3),
because removing a non-recurring gain could lower PTI. `covenant_test` refuses any quarter that is not approved
(DD5); `analysis` runs the same calculator without that check, labelled analysis only, for Guohuan's hand check
(EE6).

Hershey, unadjusted (inputs only the compliance certificate shows, such as the LIFO estimate, are not available):

| Four quarters to | PTI ($m) | CIE ($m) | Ratio | Headroom ($m) |
|---|---|---|---|---|
| 2025-12-31 (FY2025 10-K; through `covenant_test`, the annual window approves it) | 1,404.414 | 202.184 | 6.95 | 1,000.046 |
| 2026-09-27 (Q3 2026 10-Q; `analysis` only, quarters not approved) | 2,515.041 | 205.832 | 12.22 | 2,103.377 |

`covenant_test` refuses 2026-09-27 today (period ends 2025-09-28 and 2026-09-27 not approved, L70). The tests
(`tests/test_credit_covenants.py`) cover the bridge by hand, exactly 2.0, a dollar below, zero and negative CIE, a
loss, headroom, the adjustment rules and table checks, the cutoff, and Hershey's two dates; five planted bugs (a
strict comparison at 2.0, pending rows counted, the cutoff ignored, zero CIE treated as positive, capitalized
interest left out of CIE) are each caught.

### 17.3 Candidate adjustments and the review record (increment 1, slice 1b-ii; D-066)

Claude searched the FY2025 10-K, the 2026 10-Qs and the store's facts for items the PTI definition could remove or
add back (impairments, restructuring, gains and losses on sales, other unusual items). What was found and what was
done with it:

| Item | Amount | Disposition |
|---|---|---|
| Goodwill impairment, a reporting unit in the International segment (10-K Note 3; "immaterial", non-cash; none in 2024 or 2023) | $6.403m, FY2025 | One pending clause (c) row, `hsy-2025-goodwill-impairment`, for FY2025 only: counted at 2025-12-31 once Guohuan approves it; its quarter is not stated, so it is unresolved at the 2026 test dates (Codex FF1) |
| Contingent consideration adjustments, the LesserEvil and Sour Strips earn-outs (Q3 2026 10-Q cash-flow statement) | $43.797m, nine months 2026 | No row yet: its signed effect on earnings and why it would be non-recurring are not yet documented (FF2, L73) |
| Business realignment, the Advancing Agility & Automation initiative (Q3 2026 10-Q note) | $34.987m, nine months 2026 (severance $6.618m, other program costs $28.369m) | No row: no non-cash part is disclosed per period; whether clause (c)'s "restructuring charges" reaches cash costs is for Guohuan's hand check (FF3, L72) |
| Write-downs of equity investments in tax-credit partnerships | $24.483m 2025 ($243.311m 2024, $210.484m 2023) | Left out: they recur every year as the credits are realized (FF4) |
| Unrealized gains and losses on derivative contracts (the cash-flow line, all derivatives; the audited segment note's commodity mark-to-market is a $423.161m loss FY2025 and a $186.075m gain nine months 2026) | $530.445m loss FY2025; $20.867m gain nine months 2026 | Left out: hedging is ongoing, so the marks are not non-recurring (FF4) |

A row whose period overlaps the four quarters without lying inside them is **unresolved** there: listed, not
counted, and it blocks a conclusion. A compliance conclusion needs a review: a row of
`data/curated/covenant_reviews.csv` for the test date and cutoff carrying `bridge_sha256`, the SHA-256 of the filing
columns, the bridge lines, PTI, CIE and every adjustment's id, disposition, effect and approval. `covenant_test` gives
`compliance` (pass or fail) and the label "covenant measure, reviewed" only when the hash matches, no row is pending
or unresolved and the ratio is determinate; a moved input, a removed or newly approved row, or a different cutoff
leaves the review stale (FF5). `analysis` never gives a conclusion. With approved rows counted and no review, the
label is "reconstruction with approved adjustments — review pending". The review table was empty at this
slice. Guohuan has since approved the quarters (L70) and the row and filled it for one test date (§17.4).

Hershey at this slice, before those approvals: FY2025 showed the goodwill row pending (+$6.403m if approved: PTI
1,410.817, ratio 6.98), and the four quarters to 2026-09-27 showed it unresolved. No conclusion was given at any date.
Three more planted bugs (the hash ignored, unresolved rows ignored, straddling rows treated as outside) are each caught.

### 17.4 Guohuan's approvals and the reviewed covenant (increment 1, slice 1c; D-067)

On 2026-12-03 Guohuan approved the six quarter ends the 2026 test dates read (2025-03-30, 2025-06-29, 2025-09-28,
2026-03-29, 2026-06-28, 2026-09-27; each row of `data/curated/quarterly_windows.csv` names the checks as its QA
evidence) and the goodwill add-back. The 10-K's MD&A (page 42) says that charge was recorded in the fourth quarter
of 2025, so the row is dated 2025-09-29 to 2025-12-31 and counts at all four test dates; FF1's condition for doing so
is met by the filing. Guohuan kept both readings as built (§17.2: Consolidated Interest Expense from the defined net
figure; restructuring only where a filing shows a non-cash part) and left out the 2026 earn-out remeasurement
($43.797m, charged to SM&A per the Q3 2026 10-Q's Note 6, remeasured every period while the earn-outs run).
Noncontrolling interest is nil in every column used, so its reading does not arise.

Guohuan's hand check of the 2026-09-27 bridge, $ thousands, all 22 printed figures matching:

| Line | FY2025 10-K | + nine months 2026 | − nine months 2025 | = four quarters | Where printed |
|---|---|---|---|---|---|
| Income before income taxes | 1,214,208 | 1,948,978 | 844,676 | 2,318,510 | 10-K page 53; 10-Q page 2 |
| Provision for income taxes | 330,949 | 475,394 | 281,434 | 524,909 | 10-K page 53; 10-Q page 2 |
| Net income | 883,259 | 1,473,584 | 563,242 | 1,793,601 | 10-K page 53; 10-Q page 2 |
| Interest expense (gross) | 236,784 | 170,749 | 176,817 | 230,716 | 10-K page 69; 10-Q page 12 |
| Capitalized interest | 11,978 | 7,055 | 9,732 | 9,301 | 10-K page 69; 10-Q page 12 |
| Interest income | 34,600 | 15,238 | 24,954 | 24,884 | 10-K page 69; 10-Q page 12 |
| Interest expense, net | 190,206 | 148,456 | 142,131 | 196,531 | 10-K page 69; 10-Q page 12 |
| Goodwill impairment (Q4 2025) | 6,403 | | | 6,403 | 10-K page 42 |

PTI = 1,793,601 + 524,909 + 196,531 + 6,403 = 2,521,444; CIE = 196,531 + 9,301 = 205,832; ratio 12.25; headroom
2,109,780 (PTI could fall 83.7% before a breach). The review row (`data/curated/covenant_reviews.csv`) carries the
bridge's SHA-256 at cutoff 2026-11-28, so `covenant_test` at 2026-09-27 reports **pass, "covenant measure,
reviewed"**. This is a reconstruction from public filings, not the compliance certificate (which uses a LIFO estimate
that is not public), and no claim of the lenders' view. The other dates run with the approved add-back but are not
reviewed, so they carry no conclusion:

| Four quarters to | PTI ($m) | CIE ($m) | Ratio | Conclusion |
|---|---|---|---|---|
| 2025-12-31 | 1,410.817 | 202.184 | 6.98 | none (not reviewed) |
| 2026-03-29 | 1,685.054 | 205.197 | 8.21 | none (not reviewed) |
| 2026-06-28 | 2,128.150 | 208.018 | 10.23 | none (not reviewed) |
| 2026-09-27 | 2,521.444 | 205.832 | 12.25 | pass (reviewed) |

A planted change to what the hash covers makes the committed review stale and is caught by the tests.

### 17.5 Credit metrics on reported debt (increment 2, slice 2a; D-068)

`aegis.credit.metrics` computes six ratios named in `data/curated/metric_policy.csv` (each with its definition and
source) from these components, in $ millions:

- GAAP-derived operating EBITDA = operating income + depreciation and amortization (Codex GG2). Other non-operating
  items stay outside (Hershey's tax-credit partnership write-downs) and impairments are not added back; the
  management-adjusted measure is slice 2c.
- Reported debt = short-term debt + current portion of long-term debt + long-term debt; net debt = reported debt −
  cash. Leases are not added (slice 2b).
- Net interest = interest expense, net, as reported (an expense is positive). Coverage on net interest is not the
  Section 5.03 covenant ratio (§17.2), which uses its own defined terms.
- CFO, and CFO less capital expenditure.

The ratios: total debt / EBITDA, net debt / EBITDA, EBITDA / net interest, EBIT / net interest, CFO / total debt,
(CFO − capex) / total debt. A zero or negative denominator gives "not meaningful"; negative net debt keeps its
ratio, labelled net cash (GG6). History comes from the approved annual window, point in time. Forecast years come
only from the verified published run that `current.json` names, and only when its record matches the request: the
same company and cutoff, the approved base set, verified with validation passed, a run id ending in its input hash,
and the forecast file's SHA-256 equal to the record's (GG5). They are labelled "modelled, run `<id>`". `aegis credit
metrics --cik --as-of` prints the table with each year's basis; nothing is published yet (GG7).

Hershey as of 2026-11-28 (history FY2019–FY2025; FY2026–FY2030 from run `20261202T210421.356488Z-623c2fe45b7c`, the
approved base set):

| Ratio | FY2021 | FY2022 | FY2023 | FY2024 | FY2025 | FY2026 | FY2028 | FY2030 |
|---|---|---|---|---|---|---|---|---|
| Total debt / EBITDA | 2.13 | 1.82 | 1.62 | 1.52 | 2.78 | 1.84 | 1.67 | 1.49 |
| Net debt / EBITDA | 1.99 | 1.64 | 1.48 | 1.30 | 2.30 | 1.61 | 1.46 | 1.45 |
| EBITDA / net interest | 18.51 | 19.19 | 19.64 | 20.24 | 10.23 | 14.22 | 16.14 | 17.35 |
| EBIT / net interest | 16.04 | 16.44 | 16.87 | 17.50 | 7.58 | 11.76 | 13.29 | 14.26 |
| CFO / total debt | 0.41 | 0.49 | 0.48 | 0.50 | 0.42 | 0.37 | 0.46 | 0.52 |
| (CFO − capex) / total debt | 0.32 | 0.38 | 0.32 | 0.38 | 0.34 | 0.25 | 0.33 | 0.38 |

FY2025's EBITDA (1,945.2) is depressed by $423.2m of unallocated mark-to-market losses on commodity derivatives
(the audited segment note; the cash-flow line for all derivatives shows $530.4m), which is why its leverage rises
to 2.78; slice 2c's adjusted measure shows them apart. The tests (`tests/test_credit_metrics.py`)
cover the components and ratios by hand, the edge rules, Hershey's FY2025 ratios against the printed 10-K, the
cutoff, every refusal of a run that does not match (including an edited forecast file) and the CLI; five planted bugs
(a negative denominator treated as positive, D&A left out of EBITDA, the forecast hash or the cutoff not checked,
the interest sign) are each caught.

### 17.6 Lease-adjusted credit metrics (increment 2, slice 2b; D-069)

Hershey's finance leases are already inside the reported debt of §17.5: the FY2025 10-K's lease note classifies their
liabilities in the current portion of long-term debt and in long-term debt (page 74), the debt note lists "Finance
lease obligations" as a line of total long-term debt (page 68; the line's inline tag is the plain
`FinanceLeaseLiability` fact), their right-of-use amortization is in D&A and their interest in interest expense, net
(page 73). So only operating leases are added (Codex HH1), from the amounts the lease note reports (HH2):

- EBITDAR = GAAP-derived operating EBITDA + operating lease cost (in cost of sales or SM&A; short-term, variable and
  sublease amounts are excluded and stated to be immaterial).
- Lease-adjusted debt = reported debt + operating lease liabilities (current, in accrued liabilities, plus
  non-current, in other long-term liabilities), at their carrying amounts: no multiple of rent, no recomputed present
  value. Lease-adjusted net debt subtracts cash.
- Coverage is fixed-charge style from reported figures, EBITDAR / (net interest + operating lease cost), with no
  imputed split of lease cost into interest and depreciation (HH3); it is not the Section 5.03 covenant ratio.
- CFO and CFO less capex over lease-adjusted debt, with CFO as reported, so already after operating lease payments
  (HH4).

`aegis.credit.leases` reads the inputs named in `data/curated/lease_inputs.csv` (each concept with its caption and
page) from the filing the model's history uses for that year (HH5): balances from the balance sheet's filing,
operating lease cost from the income statement's filing or, where that filing does not report it, from the latest
annual filing available at the cutoff that does (Hershey's 10-Ks before FY2023 tag two years of lease cost, so
FY2019–FY2022 cost comes from the next year's 10-K; values agree wherever two filings report a year). Four checks run
within the balance sheet's filing, with the filing tie-outs' rounding tolerance: operating current + non-current =
the tagged total (where tagged); finance current + non-current = the debt note's finance lease line; the debt note's
total long-term debt = the statements' current portion + long-term debt; and the finance lease total ≤ current
portion + long-term debt. That last bound is on the total, not line by line (Codex HH8): the current portion is a net
carrying amount, and Hershey's FY2021 current portion (2.844 $m, with no notes due within a year) is below its finance
lease current part (3.564 $m), consistent with an allocation of the debt carrying adjustments whose split the filing
does not show. Lease-adjusted debt exists only when the operating parts are reported and reconcile and the finance
checks pass; a ratio that needs a missing or unverified input is "not available", never computed with a zero lease.
Forecast years are not available: the model has no lease schedule (HH6). `aegis credit metrics` prints the
lease-adjusted section under the reported one (HH7), with each year whose cost came from another filing named.

Hershey as of 2026-11-28 ($ millions; every check passes in every year; the operating total is tagged, and ties, only
in FY2025's balance sheet filing):

| | FY2019 | FY2020 | FY2021 | FY2022 | FY2023 | FY2024 | FY2025 |
|---|---|---|---|---|---|---|---|
| Operating lease liabilities | 213.372 | 218.449 | 347.191 | 326.636 | 311.583 | 345.403 | 335.508 |
| Operating lease cost | 42.580 | 44.547 | 44.444 | 48.988 | 48.577 | 53.141 | 62.033 |
| Total debt / EBITDA (§17.5) | 2.26 | 2.22 | 2.13 | 1.82 | 1.62 | 1.52 | 2.78 |
| Lease-adj. debt / EBITDAR | 2.32 | 2.27 | 2.24 | 1.90 | 1.69 | 1.60 | 2.86 |
| Lease-adj. net debt / EBITDAR | 2.07 | 1.73 | 2.10 | 1.73 | 1.56 | 1.38 | 2.40 |
| EBITDAR / (net interest + lease cost) | 10.34 | 10.94 | 13.98 | 14.41 | 15.12 | 15.57 | 7.96 |
| CFO / lease-adj. debt | 0.39 | 0.35 | 0.39 | 0.45 | 0.45 | 0.46 | 0.40 |
| (CFO − capex) / lease-adj. debt | 0.32 | 0.26 | 0.30 | 0.35 | 0.30 | 0.35 | 0.32 |

Operating leases add 0.06–0.11 to leverage, unrounded (most in FY2021, when the liability rose to 347 $m). Coverage falls more, from 10.23 to 7.96 in FY2025, because the whole
lease cost joins the denominator. The tests (`tests/test_credit_leases.py`) cover the map's refusals, the inputs and
ratios by hand, each check's failure and what it makes unavailable, the netted current portion, the cost's filing
order and its cutoff, conflicting facts, Hershey's FY2019–FY2025 inputs and FY2025 ratios against the printed 10-K,
and the cutoff. Seven planted bugs are each caught: the finance bound always passing, the cost fallback ignoring the
cutoff, a missing liability counted as zero, finance leases added again, lease cost left out of the coverage
denominator, unreconciled operating parts used, and the cost read from the balance sheet's filing.

### 17.7 Aegis-adjusted operating EBITDA and the covenant bridge (increment 2, slice 2c; D-070)

No Hershey 10-K in the raw snapshot carries an adjusted EBITDA table: the company's adjusted measures are in its
earnings releases (8-K exhibit 99.1), which the snapshot does not hold. Every 10-K's audited segment note does
reconcile total segment income, the measure the chief operating decision maker uses, to operating profit. So the
measure here is built from that note and named for what it is (Codex II1): **Aegis-adjusted operating EBITDA, based
on Hershey's segment reconciliation**. It is the model's adjustment policy, not a figure Hershey publishes.

Aegis-adjusted operating EBITDA = GAAP-derived operating EBITDA (§17.5) + each approved add-back, where the
candidate items are the note's lines between segment income and operating profit (II2):

- unallocated mark-to-market losses (gains) on commodity derivatives, signed, so a gain lowers the measure;
- long-lived and intangible asset impairment charges (FY2019 and FY2020 only);
- costs associated with business realignment activities.

Unallocated corporate expense stays in the measure: it is a recurring cost of running the company. The FY2025 goodwill
impairment that sits inside corporate expense is not added back here; it appears only in the covenant bridge, as the
approved Section 5.03 adjustment of §17.4. None of the three items overlaps D&A: the realignment program tables show
accelerated depreciation only in FY2018, before the window, and the impairments are a separate line of the income
statement, outside D&A.

`data/curated/segment_reconciliation.csv` holds the note's lines once, in $ thousands, each with its accession, page
and caption (37 rows, FY2019–FY2025). `data/curated/ebitda_adjustment_approvals.csv` holds one decision per item
(add back or exclude) and a SHA-256 of that item's exact rows, so any changed or added row makes the decision stale
(II3). For each year `aegis.credit.adjusted` uses only rows from the filing the model's history uses for the income
statement at the cutoff (II5), and runs two tie-outs with the filing tie-outs' rounding tolerance: segment income −
corporate expense − the items = the note's operating profit, and the note's operating profit = standardized operating
income. A year with a pending or stale item, a missing required line or a failing tie-out is withheld, with the reason
printed; an excluded item is shown as an exclusion, never dropped silently (II4). Two ratios use the measure, total
debt / Aegis-adjusted EBITDA and Aegis-adjusted EBITDA / net interest (II6); the second is not the Section 5.03 ratio.
The model forecasts no adjustments, so forecast years are not available. `aegis credit metrics` prints the section
under the lease-adjusted one; `aegis credit bridge` prints the line-by-line bridge with citations (II8).

Hershey as of 2026-11-28 ($ millions; every item approved by Guohuan as an add-back on 2026-12-04; every tie-out passes
with a residual of 0.000):

| | FY2019 | FY2020 | FY2021 | FY2022 | FY2023 | FY2024 | FY2025 |
|---|---|---|---|---|---|---|---|
| GAAP-derived operating EBITDA | 1,887.496 | 2,077.605 | 2,358.724 | 2,639.746 | 2,980.682 | 3,353.487 | 1,945.229 |
| + mark-to-market (gains) losses | −28.651 | 6.429 | −24.376 | 78.182 | 58.939 | −460.437 | 423.161 |
| + asset impairment | 112.485 | 9.143 | — | — | — | — | — |
| + business realignment | 9.238 | 31.513 | 16.599 | 4.417 | 3.440 | 117.536 | 59.401 |
| = Aegis-adjusted operating EBITDA | 1,980.568 | 2,124.690 | 2,350.947 | 2,722.345 | 3,043.061 | 3,010.586 | 2,427.791 |
| Total debt / Aegis-adj. EBITDA | 2.15 | 2.17 | 2.14 | 1.76 | 1.58 | 1.69 | 2.23 |
| Aegis-adj. EBITDA / net interest | 13.74 | 14.22 | 18.45 | 19.79 | 20.05 | 18.17 | 12.76 |

The mark-to-market line swings the measure most: Hershey's FY2024 gain of 460.4 $m and FY2025 loss of 423.2 $m are
reversed, so FY2025 leverage is 2.23 on this measure against 2.78 reported (§17.5). The FY2019, FY2020, FY2021 and
FY2022 rows come from the 10-K for the next fiscal year, and FY2023–FY2025 from the FY2025 10-K, because those are the
income statement's filings in the model's history. The FY2025 MD&A segment table shows operating profit of 1,448.4 $m
and corporate expense of 807.9 $m, while the audited note shows 1,441.528 $m and 814.313 $m; the audited note is the
source, and it ties to the income statement. The standardized restructuring line holds only part of the realignment
total, so the realignment add-back is the note's figure, not that line.

The covenant bridge (II7) runs from GAAP-derived operating EBITDA to the Section 5.03 numerator at a fiscal year end on
or after the credit agreement's date (2025-10-21), so only FY2025 for now: less D&A, = operating income, less other
(income) expense, net, plus income attributable to noncontrolling interests, plus each approved covenant adjustment,
= PTI. Its end is checked against `covenants.covenant_test`'s own PTI (a residual above 0.0005 $m exits as a QA
failure), and it keeps that calculator's status. FY2025: 1,945.229 − 503.701 = 1,441.528; − 37.114 other expense;
+ 0.000 NCI; + 6.403 for the approved goodwill impairment adjustment; = 1,410.817, equal to the calculator's PTI
(residual 0.000); status "reconstruction with approved adjustments — review pending". The four-quarter comparison at
the latest quarter is built in slice 2e (§17.10, D-073).

Guohuan's hand check of the FY2025 audited figures (10-K page 92): Guohuan compared the five FY2025 figures on page 92 of the FY2025 10-K (total segment income 2,738,403, unallocated corporate expense 814,313, mark-to-market 423,161, business realignment 59,401, operating profit 1,441,528, $ thousands) with the stored rows on 2026-12-04: all match.

The tests (`tests/test_credit_adjusted.py`) cover the measure by hand on a synthetic year, a gain lowering it, an
exclusion, pending and stale decisions (shown as undecided, never as add-backs), an added row making an approval
stale, each tie-out's failure, an omitted line, rows from another filing, a missing required line, the readers'
refusals, the committed rows binding to the committed approvals, Hershey's FY2019, FY2024 and FY2025 against the
printed 10-Ks with the FY2025 ratios, the cutoff (as of 2026-02-17 FY2023 and FY2024 are withheld, their filing's
rows not being in the table, and FY2022 is available), the covenant bridge and the bridge command. Nine planted bugs
are each caught: an item added whatever its decision, the approval hash unchecked, rows accepted from any filing,
tie-out failures ignored, the mark-to-market sign dropped, the bridge omitting other expense, a bridge before the
agreement date, a missing decision treated as an add-back, and the note tie skipping two items.

### 17.8 Corporate CFADS and DSCR (increment 2, slice 2d-i; D-071)

Corporate CFADS is the cash a whole company generates for debt service before any distribution (Codex GG4 amend A,
JJ2): CFO + the cash interest already deducted in CFO − capex. It is not a project-finance measure. Debt service is
that cash interest plus the gross principal scheduled for the year, before any refinancing or rollover, and the DSCR
is CFADS / debt service, the only ratio (JJ5): refinancing is shown in dollars beside it, never inside it, so the ratio
does not lean on assumed refinancing. A non-positive debt service is "not meaningful"; a year with nothing scheduled
still has a DSCR, on interest alone.

History (JJ2, JJ3). Cash interest is the supplemental "interest paid" line (net of capitalized interest). The
principal is the company's own tagged long-term debt maturity schedule at the prior year end, the amount due "in the
next twelve months", read from the latest 10-K available at the cutoff that reports it for that date (within a week of
it, for 52/53-week years). Every Hershey 10-K tags the schedule, so the balance-sheet current portion, a net carrying
amount that also holds finance leases (FY2021: 2.844 $m), is not used as a proxy. FY2019's schedule is the FY2018
10-K's, cited only as the opening schedule; FY2018 is not an approved history year. Short-term borrowings roll and
sit outside the schedule, as do finance leases (their own maturity table, not mapped); the opening short-term debt and
the actual long-term issuance and repayment are memo lines.

Forecast (JJ4). From the verified base run of §17.5, cash interest is the modelled interest expense on notes and
short-term debt (an accrual, labelled as a proxy for cash), and the principal is the engine's gross principal due,
which also counts bank borrowings, commercial paper and revolver amounts when due: a broader scope than history,
labelled as such. The part the engine refinances or rolls and the part it does not are memo lines.

Hershey as of 2026-11-28 ($ millions; history from the filings, FY2026–FY2030 modelled in run
`20261202T210421.356488Z-623c2fe45b7c`):

| | FY2019 | FY2020 | FY2021 | FY2022 | FY2023 | FY2024 | FY2025 | FY2026 | FY2027 | FY2028 | FY2029 | FY2030 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| CFO | 1,763.9 | 1,699.7 | 2,082.9 | 2,327.8 | 2,323.2 | 2,531.6 | 2,277.4 | 2,006.7 | 2,380.3 | 2,498.3 | 2,607.4 | 2,713.8 |
| + cash interest | 139.5 | 150.9 | 127.7 | 131.8 | 160.7 | 179.8 | 195.9 | 210.0 | 213.5 | 199.6 | 198.0 | 199.9 |
| + capex | −318.2 | −441.6 | −495.9 | −519.5 | −771.1 | −605.9 | −454.6 | −654.4 | −678.1 | −702.7 | −728.1 | −754.5 |
| = corporate CFADS | 1,585.2 | 1,409.0 | 1,714.7 | 1,940.1 | 1,712.8 | 2,105.4 | 2,018.7 | 1,562.2 | 1,915.7 | 1,995.2 | 2,077.3 | 2,159.2 |
| gross scheduled principal | 0.0 | 700.0 | 434.7 | 0.0 | 750.0 | 300.0 | 600.0 | 718.5 | 193.6 | 850.0 | 300.0 | 1,156.3 |
| = debt service | 139.5 | 850.9 | 562.4 | 131.8 | 910.7 | 479.8 | 795.9 | 928.5 | 407.1 | 1,049.6 | 498.0 | 1,356.2 |
| DSCR | 11.36 | 1.66 | 3.05 | 14.72 | 1.88 | 4.39 | 2.54 | 1.68 | 4.71 | 1.90 | 4.17 | 1.59 |
| memo: long-term debt issued | 989.6 | 989.9 | 0.0 | 0.0 | 744.1 | 0.0 | 1,984.5 | 500.0 | 193.6 | 850.0 | 300.0 | 850.0 |
| memo: principal not refinanced | | | | | | | | 218.5 | 0.0 | 0.0 | 0.0 | 306.3 |

The DSCR swings with the maturity calendar, not with operations: it is above 10 in the years with nothing scheduled
(FY2019, FY2022) and about 1.6–1.9 in the years 700 $m or more falls due. In every history year the actual
long-term repayment is within 6.5 $m of the scheduled amount (FY2025: 606.4 repaid against 600.0 scheduled); the
difference is outside the schedule (finance lease and other repayments, not traced line by line). Hershey refinanced in the market in the
years it issued (FY2019, FY2020, FY2023, FY2025); the modelled years assume every note is refinanced at maturity, and
FY2026 and FY2030 add the bank borrowings and the revolver at its expiry to the gross principal. `aegis credit cfads`
prints the table with each history year's schedule filing and these labels; `aegis credit metrics` leaves the `cfads`
policy family to it.

The tests (`tests/test_credit_cfads.py`) cover the measure by hand, interest-only and zero debt service, a missing
schedule or interest line, the cutoff (a schedule filed after it does not count), the latest available filing winning
with a disagreement named, schedules at another date or in a 10-Q refused, the policy row, Hershey's FY2019–FY2025
against the printed 10-Ks (FY2025: (2,277,367 + 195,927 − 454,622) / (195,927 + 600,000) = 2.54), the cutoff on
Hershey, a synthetic verified run and both CLI tables. Ten planted bugs are each caught: the schedule ignoring the
cutoff, a 10-Q's schedule accepted, the earliest filing used, the capex sign flipped, interest not added back, the
forecast principal taken net of refinancing, a missing schedule counted as zero, a schedule at another date accepted,
short-term interest left out of the forecast, and the DSCR row left in the metrics table. (The planted-bug scripts
now run with bytecode caching off: two mutations of equal size in the same second could otherwise reuse a stale
compiled file. Rerun that way, slices 2b, 2c and 2d-i still catch 7 of 7, 9 of 9 and 10 of 10, each by the test meant
for it.)

### 17.9 The debt maturity ladder (increment 2, slice 2d-ii; D-072)

`aegis credit ladder` shows the debt that falls due, and the liquidity beside it, at one dated balance sheet: the
latest debt snapshot in `data/curated/debt_instruments.csv` (D-027) whose filing is available at the cutoff (JJ6). A
snapshot's notes and debentures must come from one filing.

- **Ladder.** Note and debenture principal by the fiscal year of maturity: the rest of the snapshot's fiscal year,
  the next four fiscal years, then the fifth and later. A repaid note (principal 0) is skipped; a note past its
  maturity with principal outstanding is refused. Commercial paper and bank borrowings have no dated maturity and sit
  in a short-term bucket of their own; finance leases and the carrying adjustments are memo lines.
- **Checks.** The snapshot's own tie-outs to its balance sheet (`debt.quarter_tieouts`: finance leases, the long-term
  total and carrying amount, short-term debt, total debt) and, at the latest fiscal year end available, the
  instruments bucketed by year against the 10-K's tagged maturity schedule (`debt.tieouts`' seven ladder checks). A
  failing check exits as a QA failure.
- **Liquidity (JJ7 B amended, JJ9 A amended).** Cash and cash equivalents on the snapshot's balance sheet; the
  revolver's gross commitment and expiry; commercial paper outstanding, treated as using the revolver's backstop (the
  FY2025 10-K lists "commercial paper backstop" among its uses); and the revolver's draws. The 10-Qs state the
  commitment and expiry but not a drawn amount, so draws are inferred as zero only while every tie-out of the snapshot
  passes: balance-sheet debt then reconciles to the instruments with no revolver row, within rounding. The commitment
  less CP and draws is labelled an estimated headroom before other facility restrictions. With a failing tie-out,
  draws and headroom are not available. No cumulative funding coverage (cash + headroom + free cash flow − maturities)
  is computed here: the quarterly schedule (§18.2) places the rest of the fiscal year and the facility's expiry on dates.

Hershey as of 2026-11-28, at 2026-09-27 (Q3 10-Q `0001628280-26-068136`; $ millions):

| Ladder | Principal | | Liquidity | |
|---|---|---|---|---|
| rest of FY2026 | 0.0 | | cash and cash equivalents | 676.7 |
| FY2027 | 193.6 | | revolver gross commitment (expires 2030-10-21) | 1,875.0 |
| FY2028 | 850.0 | | less commercial paper | 269.1 |
| FY2029 | 300.0 | | less draws (not disclosed; zero inferred) | 0.0 |
| FY2030 | 850.0 | | = estimated headroom | 1,605.9 |
| FY2031 and later | 2,450.0 | | | |
| notes and debentures | 4,643.6 | | | |
| short-term: CP 269.1, foreign bank borrowings 166.9 | 436.0 | | | |

All five tie-outs at 2026-09-27 pass, and the 2025-12-31 instruments equal the FY2025 10-K's tagged schedule in all
seven ladder checks. The August 2026 note (500.0) was repaid in the third quarter, so nothing falls due in the rest of
FY2026; the next maturities are the 2027 debentures (193.6) and two 2028 notes (850.0 together). The revolver expires
in October 2030, in the same fiscal year as 850.0 of notes (due February and June 2030), so later headroom depends on
its renewal; that is one reason cumulative coverage waits for the quarterly schedule. At the 2025-12-31 snapshot (as of 2026-02-18) the revolver row cites the
credit agreement's 8-K, not the 10-K, so that snapshot shows no commitment or headroom (L78).

The tests (`tests/test_credit_maturities.py`) cover Hershey's ladder and liquidity against the printed 10-Q, a failing
tie-out leaving draws and headroom unavailable, stated draws, the cutoff (the June 2026 snapshot before the Q3 10-Q,
none before the FY2025 10-K), the year-end snapshot, a note past maturity refused, a snapshot from two filings refused,
fiscal years for December and June year ends, and the CLI's exit codes. Eleven planted bugs are each caught: the
snapshot ignoring the cutoff, the earliest snapshot used, draws inferred despite a failing tie-out, CP not deducted,
principal past maturity not refused, the fiscal year off by one at the year end, the year-end schedule check skipped,
later maturities dropped from the buckets, a zero exit on a failed tie-out, repaid notes not skipped, and bank
borrowings counted as CP. (A twelfth mutation, raising the bucket cap by one, changes no output: the later bucket's
label is chosen after the cap. It was replaced by the label mutation.)

### 17.10 Credit metrics over the last twelve months, and the four-quarter covenant comparison (increment 2, slice 2e; D-073)

`aegis credit ltm` gives the six reported ratios of §17.5 over the last twelve months (LTM) at an approved quarter
end: by default the latest one in `data/curated/quarterly_windows.csv` whose 10-Q is available at the cutoff, or
`--test-date`. The four quarters come from `quarterly.four_quarters` (§17.1): the fiscal year from the latest eligible
10-K, plus the 10-Q's year to date, less its comparative year to date. They read a cited map of their own,
`data/curated/ltm_inputs.csv` (KK1). It repeats the covenant map's anchor and tie-out rows word for word and adds
operating profit, D&A, CFO, capex, other non-operating income and interest paid. The covenant map and its reviewed
bridge hash are untouched. Debt and cash are the same 10-Q's balance sheet at the test date, read through the concept
map (KK2). Only the reported ratios are computed. The lease-adjusted, Aegis-adjusted and CFADS families have no
approved quarterly inputs, so they show "n.a.".

- **Checks (KK3).** Every four-quarter check (the alignment checks, the basis check against the comparative's first
  report, and the per-column net income and interest tie-outs). Each filing column also gets an operating identity:
  operating profit − net interest + other non-operating income = pretax income, within display rounding. A failed
  check withholds every ratio, and the command exits as a QA failure. An unapproved period end is refused (DD5). A
  basis check that could not be made prints "unchecked", never "pass".
- **Covenant comparison (KK4; II7's deferred step).** At the same test date, in exact source amounts: LTM EBITDA − D&A
  = operating profit; − net interest + other non-operating income + the operating identity's residual = pretax income;
  + the net income identity's residual (net income + NCI + tax − pretax: the NCI treatment) + the covenant's
  consolidated net interest expense (gross − capitalized − interest income) + the counted covenant adjustments = the
  bridged PTI. The total is the sum of the printed steps. Every line comes from the LTM map's columns, except the
  adjustments, which are the calculator's counted ones. The bridged PTI must equal `covenants.covenant_test`'s PTI
  within 0.0005 $m (half of the thousand dollars to which the filings round), and both must read the same filing
  columns. Otherwise the tie fails and the ratios are withheld. The comparison prints the calculator's status, ratio and compliance; it adds no
  conclusion of its own.

Hershey as of 2026-11-28, LTM to 2026-09-27 (FY2025 10-K `0001628280-26-008586` + nine months 2026 − nine months
2025, both from the Q3 2026 10-Q `0001628280-26-068136`; $ millions):

| Component | LTM | | Ratio | LTM | FY2025 (§17.5) |
|---|---|---|---|---|---|
| operating profit (EBIT) | 2,545.900 | | Total debt / EBITDA | 1.66 | 2.78 |
| D&A | 537.892 | | Net debt / EBITDA | 1.44 | |
| EBITDA | 3,083.792 | | EBITDA / net interest | 15.69 | |
| net interest expense | 196.531 | | EBIT / net interest | 12.95 | |
| CFO | 2,565.356 | | CFO / total debt | 0.50 | |
| capex | −443.071 | | (CFO − capex) / total debt | 0.41 | |
| total debt at 2026-09-27 | 5,126.489 | | | | |
| cash at 2026-09-27 | 676.688 | | | | |

The bridge: 3,083.792 − 537.892 = 2,545.900; − 196.531 net interest; − 30.859 other non-operating (an expense);
+ 0.000 operating residual = 2,318.510 pretax income; + 0.000 net income residual (no NCI is reported); + 196.531 the
covenant's net interest; + 6.403 the counted goodwill impairment adjustment; = 2,521.444. That equals the reviewed
calculator's PTI (residual 0.000): the covenant measure, reviewed, 12.25x, compliance pass (D-067). All thirteen checks
pass, including the basis check against the Q3 2025 10-Q. Interest paid over the same months (219.532, cash) is a memo
line. LTM leverage is lower than FY2025's 2.78x. FY2025's operating profit carried commodity derivative losses that
turned to gains in 2026 (§17.3, §17.5), but this slice does not split the change by cause.

The tests (`tests/test_credit_ltm.py`) cover:
- the map's reuse of the covenant rows;
- Hershey's amounts, balance sheet and ratios against the printed filings;
- the bridge reaching the reviewed PTI, and its arithmetic on made-up numbers;
- a failed operating identity, a missed PTI and covenant columns from another filing, each withholding the ratios;
- an unapproved quarter refused;
- the cutoff (June 2026 before the Q3 10-Q; no approved quarter before the 2026 10-Qs);
- an unperformed basis check printed as "unchecked";
- the CLI's exit codes.

Twelve planted bugs are each caught: the operating identity's sign, the D&A line's sign, the counted adjustments
dropped, the tie tolerance ten times wider, the same-columns condition removed, no withholding, withholding that
ignores the tie, the earliest quarter chosen, the net interest sign in the components, cash allowed to be missing, the
identity tolerance made vast, and the identity residual left out of the bridge.

## 18. Treasury (M3)

### 18.1 Quarterly seasonality for the liquidity schedule (increment 3, slice 3a; D-074)

The quarterly liquidity schedule (slice 3b) splits the annual plan's cash flows into quarters with historical shares.
`aegis liquidity seasonality` computes them, and `data/curated/quarterly_seasonality.csv` holds them as a proposal
for Guohuan's approval (H9, LL7). Slice 3b refuses the table until every row is approved.

- **Lines (LL2, amended).** Four lines get shares: CFO before cash interest (CFO + interest paid), capex, dividends
  and repurchases. Interest is not allocated: 3b recomputes it quarter by quarter and deducts it once. Each line reads
  the concept map's concepts in priority order, filing by filing (for example, FY2021's first two 10-Qs tag interest
  paid as `InterestPaid`, the third as `InterestPaidNet`). Amounts keep the concept map's signs.
- **Quarters.** For each of the latest five complete fiscal years available at the cutoff (LL3): Q1 = the three-month
  column, Q2 = six months − three, Q3 = nine months − six, Q4 = the 10-K's year − nine months. Each column is the
  value first reported: the earliest filing available at the cutoff that reports the period.
- **Basis check (LL3, amended).** The quarters sum to the year by construction, so that sum validates nothing. Each
  column's first report is compared instead with the latest report of the same period available at the cutoff (a later
  10-Q's comparative column, a later 10-K's prior years). A difference beyond display rounding means the period was
  restated: that line-year is excluded and named. A column no later filing reports is "unchecked", printed as such,
  and kept. A year with a full-year amount of zero has no shares for that line and is excluded and named.
- **Proposal.** The mean of each quarter's share over the years kept, rounded to six decimals, with Q4 the remainder
  so each row sums to exactly 1. Each year's shares and the low and high values are printed beside it. The command
  exits as a QA failure if the curated table differs from what the filings give. `--detail FY` prints one year's
  columns, filings and quarter amounts for the hand check.

Hershey as of 2026-11-28 (FY2021–FY2025; 95 basis checks pass, 5 unchecked, 0 restated):

| Line | Q1 | Q2 | Q3 | Q4 | Years kept |
|---|---|---|---|---|---|
| CFO before interest | 0.256 (0.176–0.317) | 0.149 (0.067–0.203) | 0.248 (0.186–0.366) | 0.347 (0.323–0.391) | FY2021–FY2025 |
| capex | 0.281 (0.228–0.352) | 0.205 (0.187–0.228) | 0.231 (0.189–0.283) | 0.284 (0.222–0.307) | FY2021–FY2025 |
| dividends | 0.241 (0.233–0.252) | 0.240 (0.232–0.250) | 0.259 (0.249–0.267) | 0.260 (0.249–0.267) | FY2021–FY2025 |
| repurchases | 0.738 (0.523–1.000) | 0.204 (0.000–0.424) | 0.013 (0.000–0.052) | 0.045 (0.000–0.094) | FY2021–FY2024 |

The five unchecked columns are FY2025's full-year amounts: the FY2026 10-K that would restate them is not filed at the
cutoff. FY2025 has no repurchases, so that line uses four years. Repurchases are lumpy (FY2024's were all in the first
quarter), so their mean is a weak guide to timing; whether to keep it is part of Guohuan's approval.

For the hand check, FY2025's CFO before interest by quarter ($ thousands, from the three 2025 10-Qs and the FY2025
10-K): 396,682 + 38,366 = 435,048; (508,898 + 92,348) − 435,048 = 166,198; (1,350,814 + 156,433) − 601,246 = 906,001;
(2,277,367 + 195,927) − 1,507,247 = 966,047. Those are shares of 0.176, 0.067, 0.366 and 0.391 of 2,473,294.

The tests (`tests/test_treasury_seasonality.py`) cover:
- FY2025's quarters against the printed filings;
- the basis checks: pass or unchecked, never silent;
- a restated column excluding its year, and a zero year excluded;
- the cutoff (before the FY2025 10-K: FY2020–FY2024, no later filing read, FY2024's year unchecked);
- the curated table equal to the proposal and refused until approved;
- bad rows refused;
- the CLI's output and exit codes.

Twelve planted bugs are each caught: the latest report used as the first, a vast restatement tolerance, unchecked
shown as pass, a restated year kept, a zero year kept, interest not added back, Q4 from the six-month column, all
years instead of five, the cutoff ignored, unapproved rows accepted, the sum check removed, and the maximum used as the
mean.

**Approval (slice 3a-ii, D-075).** Guohuan hand-checked FY2025 on 2026-12-04: CFO, interest paid, capex and dividends
at three, six and nine months and the year (16 figures), against the 2025 columns of the Q1–Q3 2026 10-Qs and the FY2025
10-K, all matching. The 2025 10-Qs are not in the raw snapshot; their 2026 comparatives were used because the basis
check found them identical to the first reports. Guohuan approved the CFO-before-interest, capex and dividend rows and
did not approve the repurchases row. The table therefore stays refused for slice 3b (`require_approved` names the
repurchases row) until a repurchase timing rule is chosen and approved.

**Repurchase timing (slice 3a-iii, D-076).** In place of the historical repurchases mean, two judgment rows (Codex MM,
approved by Guohuan under H9): program repurchases fall in Q1 (1/0/0/0), only to the extent their authorization is in
effect then, and offset repurchases, which replace shares issued under incentive plans, are spread evenly (0.25 a
quarter). They apply from FY2027 and keep the run's annual totals; the FY2026 stub comes from the annual amount less
the nine-month actuals (LL4). Putting discretionary purchases early tests liquidity pressure early in each year.
`read_table` accepts a judgment row only with exactly its rule's shares. `require_approved` asks for the five allocated
lines (CFO before interest, capex, dividends, program and offset repurchases), all approved, and does not use the
historical repurchases row. Slice 3b applies the authorization condition.

### 18.2 The quarterly liquidity schedule (increment 3, slice 3b-i; D-077)

`aegis liquidity quarterly` splits the verified base run's annual cash flows into quarters and recomputes funding
through dated checkpoints. It reads the run through `resolve_run` and its assumptions file only when that file
matches the run record's hash. It uses only the approved seasonality table and opens from the latest debt snapshot
available at the cutoff whose tie-outs all pass (2026-09-27 for the 2026-11-28 cutoff).

- **Quarters.** Calendar quarter ends stand in for Hershey's fiscal quarters (the fiscal year ends Dec 31, and the
  quarters end on nearby Sundays). The stub runs from the day after the snapshot to the year end.
- **Flows.** CFO before interest, capex, dividends, program and offset repurchases. The stub is each line's FY2026
  amount in the run less its year-to-date actual from the snapshot's own 10-Q, so the year reconciles exactly. A
  stub of the wrong sign, or a Q4 stub outside the historical Q4 range of §18.1, is flagged, not changed. Later years
  are the annual amount times the approved shares, and each year's quarters are checked to sum to it. The stub's
  repurchases are the year's remainder, not split.
- **Interest.** By day, on each quarter's opening balances with dated movements weighted by time: notes at their
  coupons to maturity, a refinanced note at the run's refinance coupon from its maturity date, CP and bank
  borrowings at their rates, revolver draws at the valve rate on the quarter's opening draws, cash at the cash rate.
  Interest is a flow of its quarter.
- **Timing within a quarter.** Every flow accrues evenly by day. At a checkpoint only the flows to its date count,
  so a later inflow never covers an earlier payment.
- **Checkpoints.** Each note maturity (the run's refinance share is refinanced that day; the rest is paid from
  cash), the bank borrowings' repayment at the first year end, the revolver's expiry (CP and draws repaid, no
  renewal, as the run assumes), and each quarter end. Below the minimum cash, the revolver draws up to the
  commitment less CP (nothing from the expiry). At quarter ends, cash above the minimum repays draws.
- **Outputs.** The first funding gap (cash below zero after all available capacity), the peak draw, each dated
  principal payment with its refinanced part and the residual need (the unrefinanced part less cash above the
  minimum and undrawn capacity, floored at zero), and the minimum-cash shortfall apart. Everything is labelled
  "modelled, quarterly allocation of run `<id>`". A gap is a finding (exit 0); a failed check or an unapproved table
  exits 2.

For the base run at 2026-11-28, the first gap is 586.2 at 2030-10-21, when the revolver expires and CP is repaid.
The peak draw is 1,055.7 at 2030-09-30, and 1,272.4 has to be refinanced at the expiry. The expiry falls before
Q4's seasonal inflow, which the annual model, testing only year ends, cannot show (L53). All three stub lines fall
outside their historical Q4 ranges and are flagged. The year-end comparison with the annual run, line by line, is
slice 3b-ii.

### 18.3 The year-end comparison with the annual run (increment 3, slice 3b-ii; D-078)

At each fiscal year end, `aegis liquidity quarterly` sets the schedule's balances beside the run's: cash and
principal by class (notes and their refinancings, CP, bank borrowings, revolver draws), with interest by class. The
allocated flows match the run by construction. The run's only other cash flows are debt issues and repayments, which
change cash and debt equally. So the difference in net position (cash less all principal) has two sources:

1. **Opening position:** the snapshot's net position against the run's FY2025 net position plus the year-to-date
   allocated flows (CFO before interest, capex, dividends, repurchases) less the year-to-date interest paid. It
   gathers the actual flows outside the allocated lines up to the snapshot (for example exchange rates or other
   investing and financing), and any difference in how the base year's debt is classified.
2. **Interest:** the run's interest less the schedule's, summed from FY2026. FY2026's quarterly part is the
   year-to-date interest paid plus the stub's.

The residual must be within $1,000 at every year end; otherwise the check fails and the command exits 2. The debt mix
and the valve are shown beside the bridge, not forced to match.

For the base run at 2026-11-28, the net-position difference grows from -25.0 at FY2026 to -60.2 at FY2030. The
opening position contributes -1.9 and interest -23.1 to -58.3. The mix differs because the run refinanced the 2026
note (500) while the snapshot shows it repaid, with 269.1 of CP outstanding that the run does not have. So the
schedule has 500 less in notes, 269.1 more CP and 256 to 279 more revolver draws. Its notes interest is about 17 a
year lower and its short-term interest 23 to 29 a year higher. In FY2030 the schedule ends with cash of -408.9
against the run's 151.3, because the revolver expires before Q4's inflow (§18.2).

### 18.4 Rolling four-quarter covenant coverage (increment 3, slice 3c; D-079)

`aegis liquidity covenant` applies Section 5.03 (§17.2: PTI at least 2.0 times CIE over the four quarters then
ended) at each quarter end of the quarterly schedule. Every window is labelled "modelled estimate, not a compliance
conclusion". The reviewed four quarters to the snapshot (§17.4) are printed beside it.

- **Blocks.** FY2026's three actual quarters come from the 10-Qs: each year-to-date column less the one before, with
  Guohuan's approved adjustments inside the column. Every period they read must be an approved quarter (DD5). Then
  the stub, then the modelled quarters. The stub must be one quarter (a third-quarter snapshot), so no window splits
  it; an earlier snapshot is refused.
- **PTI.** The run's pre-tax income plus its net interest. PTI adds net interest back, so it does not depend on the
  schedule's interest. The stub is the run's FY2026 PTI less the actual nine months, so the window to the FY2026 year
  end equals the run's year. Later years are split evenly by quarter, because no income seasonality is approved.
- **CIE.** The schedule's quarterly interest (notes and short-term, less cash income) plus capitalized interest held
  at its last four quarters, a quarter each.
- **Each window.** PTI, CIE, ratio, headroom (PTI less 2.0 times CIE), the share PTI could fall before a breach, and
  the outcome. A modelled breach is a finding (exit 0).

For the base run at 2026-11-28, every window passes in the model. The tightest is the four quarters to 2027-09-30, at
8.72x. It holds the stub, whose PTI is only 195.1 (8.5% of the run's FY2026 PTI of 2,292.5): the run, built from
FY2025, expects less for 2026 than the actual nine months already show (2,097.4). The ratio is 10.87x at 2026-12-31
and rises to 12.10x by 2030-12-31. The reviewed four quarters to 2026-09-27 stand at 12.25x.

## 19. Downside and stress (M3)

### 19.1 The downside case (increment 4, slice 4a; D-081)

One linked downside (CC10): a worse cocoa squeeze, volume loss from price rises and dearer funding, from FY2027.
FY2026 keeps the base, because nine months of it are reported (sales +6.6%, gross margin 43.6%).
`configs/assumptions/hsy_downside.toml` (set 7c1f5d970097) changes nine drivers from the approved base set; every
other driver keeps the base's value and basis.

| Driver | Base | Downside, FY2027-FY2030 | Picked by |
|---|---|---|---|
| Sales growth | 3.6% | -2%, -2%, +1%, +1% | Guohuan |
| Gross margin | 41.9% | 30%, 30%, 33%, 36% | Guohuan |
| SG&A / sales | 21.35% | 22.5% | Guohuan |
| Inventory days | 74.7 | 84.7 | Guohuan |
| Refinancing coupon | 3.45% | 6.0% (HQMCB10YR 6.02%, §15) | Guohuan |
| Revolver, CP and bank rates | 3.45% | 4.9% (Fed funds 3.88% + 1 point) | Claude, at Guohuan's instruction |
| Dividend growth | 12.3% | 5% | Claude, at Guohuan's instruction |

Buybacks, the FY2030 authorization and the refinancing share stay as in the base: no further management action is
assumed. Guohuan approved the set.

Result (annual model, `aegis model`): operating income falls from 2,470.2 $m in FY2026 to 873.8 in FY2027 and
recovers to 1,585.8 by FY2030. The revolver is fully drawn by FY2028 (the first funding gap year), cash reaches
-4,128.1 $m by FY2030, and FY2030 has a debt-service shortfall, the year the revolver expires without renewal. Every
accounting check passes (95/95). The D-006 benchmark passes every timing row and fails the two amounts: minimum
liquidity and minimum headroom move 37.7 $m against a 5.85 $m tolerance, all of it in operating cash flow (the
interest on the larger draws). So `aegis model` exits 2, and the case is kept as review evidence, never presented as
validated (D-061). As a rough annual guide only (no capitalized interest), PTI over net interest is about 2.3x in
FY2028, close to the covenant's 2.0; slice 4b computes the quarterly covenant on this case.

### 19.2 The credit tools on a named kept run (increment 4, slice 4b-i; D-082)

A run whose validation fails is kept but never made current (D-060), so the tools read it by its folder:
`--run outputs/<name>/runs/<run id>` on `aegis liquidity quarterly`, `aegis liquidity covenant`,
`aegis credit metrics` and `aegis credit cfads`. The run must match the company and cutoff, name its input hash,
carry the forecast file its record signed, come from an approved, non-draft assumption set and a verified
publication, and not have failed its workbook reconciliation. Its validation may have failed; then the basis of
every modelled number reads "(downside set, validation failed; review evidence, not validated)". The methods are the
base run's (§18.2 to §18.4, §16); only the run changes.

The downside run (20261205T000451.857035Z-2d27eb8adf0c, from commit c0faaf9, set 7c1f5d970097) through the tools, at 2026-11-28, $ millions:

| Measure | Base (§18) | Downside |
|---|---|---|
| First funding gap | 586.2 at 2030-10-21 | 6.1 at 2028-02-24 (a 2028 note matures) |
| Peak revolver draw | 1,055.7 at 2030-09-30 | 1,605.9 at 2027-09-30 |
| Refinancing need | 1,272.4 at 2030-10-21 | 1,875.0 at 2030-10-21 |
| Minimum-cash shortfall, first | 1,272.4 at 2030-10-21 | 150.6 at 2027-09-30 |
| Tightest covenant window (Section 5.03, modelled) | 8.72x to 2027-09-30 | 2.27x to 2028-12-31 (passes; headroom 81.1, PTI could fall 12.0%) |
| Total debt / EBITDA, highest forecast year | 1.84 in FY2026 | 4.97 in FY2028 |
| DSCR (gross, before refinancing), FY2027 to FY2030 | 4.71, 1.90, 4.17, 1.59 | 0.80, 0.55, 1.54, 0.41 |

Every schedule check passes (each year's quarters sum to the run, the year-end bridges have residual 0). The
covenant stays above 2.0 in every modelled window, but by FY2028 PTI could fall only 12% before a breach. FY2030's
total debt falls because the revolver expires without renewal and the model repays it into negative cash (the
funding gap), so FY2030 leverage flatters the case; the gap and the DSCR show the stress. These are modelled
estimates on a run that failed validation: review evidence, never a forecast or a compliance conclusion.

### 19.3 The headroom table (increment 4, slice 4b-ii; D-083)

`aegis liquidity headroom --run <folder>` sets the verified base run beside each named kept run (§19.2). Each
column is one run through the quarterly schedule (§18.2), the rolling covenant (§18.4), corporate CFADS (§16) and
the credit metrics (§15), unchanged; each row is one measure, with where or when it falls. Liquidity is cash plus
undrawn committed revolver capacity, the D-006 measure, read at the run's year ends and at the schedule's dated
checkpoints. The first funding gap's amount has no change column, because an earlier, smaller first gap is worse;
its date is compared. A missing gap or need counts as zero in the change.

Base run against the downside run (20261205T000451.857035Z-2d27eb8adf0c) at 2026-11-28, $ millions or times:

| Measure | Base | Downside | Change |
|---|---|---|---|
| Minimum liquidity, year ends | 151.3 (FY2030) | -4,128.1 (FY2030) | -4,279.4 |
| Minimum liquidity, quarterly checkpoints | -586.2 (2030-10-21) | -4,664.6 (2030-10-21) | -4,078.4 |
| First funding gap | 586.2 at 2030-10-21 | 6.1 at 2028-02-24 | 32 months earlier |
| Largest funding gap | 586.2 | 4,664.6 | +4,078.4 |
| Peak revolver draw | 1,055.7 (2030-09-30) | 1,605.9 (2027-09-30) | +550.2 |
| Refinancing need, total | 1,272.4 | 1,875.0 | +602.6 |
| Tightest covenant window | 8.72 (to 2027-09-30) | 2.27 (to 2028-12-31) | -6.45 |
| Lowest DSCR, gross | 1.59 (FY2030) | 0.41 (FY2030) | -1.18 |
| Highest total debt / EBITDA | 1.84 (FY2026) | 4.97 (FY2028) | +3.13 |

The downside keeps the covenant (2.27 against 2.0) but not the cash: it needs funding from early 2028, and its gap reaches
about 4.7 billion dollars at the revolver's expiry in October 2030, under the case's assumption of no management
response beyond slower dividend growth (L84). Review evidence on a run that failed validation, never a forecast.

### 19.4 The one-factor stress library (increment 4, slice 4c-i; D-084)

Four sets, `configs/assumptions/hsy_stress_<name>.toml`, each moving one driver of the approved base set by a fixed
step from FY2027 to FY2030 and holding everything else (the sensitivity mechanics, D-037). FY2026 keeps the base,
as in the downside (§19.1). The sizes are Claude's, under Guohuan's standing instruction to choose the numbers.

| Stress | Driver(s) | Base | Stressed, FY2027-FY2030 | Set | Annual minimum liquidity ($m) | First funding gap year |
|---|---|---|---|---|---|---|
| (base) | | | | 45040ec5934d | 151.3 | none |
| revenue | sales growth | 3.6% | 1.6% (-2 points) | 25f8cecd3a75 | -115.5 | 2030 |
| margin | gross margin | 41.9% | 37.9% (-4 points) | 8cb7415402f9 | -1,686.3 | 2030 |
| rates | refinancing coupon; revolver, CP and bank rates | 3.45% | 5.45% (+2 points) | 95b9b096ab90 | 66.4 | none |
| inventory | inventory days | 74.7 | 84.7 (+10 days) | 8ce9b9dff71e | -88.1 | 2030 |

The margin stress is the one that matters: four points of gross margin cost about 1.8 billion dollars of liquidity
by FY2030. Rates alone cost about 85 $m, because most debt is fixed-rate notes. Every accounting check passes
(95/95). Each set fails the D-006 benchmark on the two amounts only (minimum liquidity moves 7.0, 25.3, 6.3 and
8.4 $m against 5.85, all of it in operating cash flow, the interest on larger revolver draws); every timing row
passes. Under K1 (D-061) each is review evidence, never validated. Slice 4c-ii publishes their runs and puts them
into the headroom table (§19.3).

### 19.5 The stresses in the headroom table (increment 4, slice 4c-ii; D-085)

The four stress runs (published from commit 419ab41, each kept in `outputs/hsy_stress_<name>`) beside the base and
the downside, through `aegis liquidity headroom` at 2026-11-28; $ millions or times; change from the base in
brackets:

| Measure | Base | Sales -2 pts | Margin -4 pts | Rates +2 pts | Inventory +10 days | Downside |
|---|---|---|---|---|---|---|
| Minimum liquidity, year ends | 151.3 | -115.5 (-266.8) | -1,686.3 (-1,837.6) | 66.4 (-84.9) | -88.1 (-239.4) | -4,128.1 |
| Largest funding gap | 586.2 | 821.1 | 2,295.1 | 727.6 | 826.8 | 4,664.6 |
| First funding gap, date | 2030-10-21 | 2030-10-21 | 2030-06-01 | 2030-10-21 | 2030-10-21 | 2028-02-24 |
| Peak revolver draw | 1,055.7 | 1,279.9 | 1,605.9 (2029-03-31) | 1,193.4 | 1,295.3 | 1,605.9 |
| Refinancing need | 1,272.4 | 1,507.2 | 1,875.0 | 1,413.7 | 1,513.0 | 1,875.0 |
| Tightest covenant window | 8.72 | 8.55 | 6.99 | 8.18 | 8.67 | 2.27 |
| Lowest DSCR, gross | 1.59 | 1.36 | 0.62 | 1.50 | 1.35 | 0.41 |
| Highest total debt / EBITDA | 1.84 | 1.84 | 2.44 (FY2029) | 1.84 | 1.84 | 4.97 |

Reading: no single stress threatens the covenant (the lowest is 6.99 against 2.0); each one deepens the 2030
refinancing need that the base already has when the revolver expires. Gross margin dominates: four points cost
about 1.8 billion dollars of liquidity, fill the revolver by early 2029 and bring the first gap forward to the June
2030 note maturity. Two points of sales growth and ten days of inventory each cost about 240 $m; two points on new
borrowing cost about 85 $m, because the notes outstanding keep their coupons. The downside, all shocks at once and
larger, is the only case near the covenant. All are review evidence on runs that failed validation, never forecasts.

### 19.6 The macro scenario and checked macro links (increment 4, slice 4d-i; D-086)

**Checked links.** A basis `macro_link:<series>[+/-<n>bp][@FY<year>]` now means: from the named year (default the
first forecast year) every value equals the series' last value usable at the close of the cutoff, in percent, divided
by 100, plus the spread. `aegis model` reads the usable values with the same reader as `aegis macro` and refuses
(exit 2, before projecting) a set whose links do not hold; a set with no link never reads the macro tables.

**"Rates stay high"** (`configs/assumptions/hsy_macro.toml`, set 57855bfc31e8), from FY2027, FY2026 at the base:

| Driver | Base | Macro scenario | Basis |
|---|---|---|---|
| Refinancing coupon | 3.45% | 7.02% | `macro_link:HQMCB10YR+100bp@FY2027` (6.02% observed 2026-10-01) |
| Revolver, CP and bank rates | 3.45% | 5.88% | `macro_link:DFF+200bp@FY2027` (3.88% observed 2026-11-24) |
| Sales growth | 3.6% | 1%, 2%, then 3.6% | judgment (no growth series is stored) |

Result (annual model): net interest rises from 199.9 to 287.0 $m by FY2030 (base against scenario); minimum
liquidity falls from 151.3 to -220.0 $m, with the first funding gap in FY2030, the revolver's expiry. Every accounting
check passes; the D-006 gate fails on the two amounts (11.2 $m against 5.85), so the case is review evidence, never
validated (D-061). Slice 4d-ii refinances the maturity ladder at stressed rates.

### 19.7 Refinancing at stressed coupons (increment 4, slice 4d-ii; D-087)

`aegis liquidity refinancing` reprices the notes the quarterly schedule refinances (§18.2), holding everything else
in the run. Exposure in a year is the refinanced principal times the part of the year it is outstanding; a spread
over the run's coupon adds exposure x spread of interest. The covenant's PTI adds net interest back (§17.2), so only
CIE rises: ratio = PTI / (CIE + added), and the breakeven spread, at which refinancing alone brings the four-quarter
ratio at December 31 to 2.0, is (PTI / 2 - CIE) / exposure.

The base run refinances 2,193.6 $m of notes from August 2027 to June 2030 at 3.45%. Four quarters to December 31:

| Year | Exposure ($m-years) | Base ratio | +300bp ratio | Breakeven, base | Downside ratio | Downside +300bp | Breakeven, downside |
|---|---|---|---|---|---|---|---|
| FY2027 | 73.2 | 10.40 | 10.30 | +1,314 pts | 2.60 | 2.58 | +110 pts |
| FY2028 | 850.8 | 11.41 | 10.21 | +120.0 pts | 2.27 | 2.09 | +4.8 pts |
| FY2029 | 1,081.4 | 11.88 | 10.33 | +98.9 pts | 3.44 | 3.11 | +20.1 pts |
| FY2030 | 1,972.5 | 12.10 | 9.55 | +56.6 pts | 4.36 | 3.68 | +19.3 pts |

Reading: refinancing costs alone cannot breach the covenant in the base (the smallest breakeven is 57 points). In the
downside, whose run already refinances at 6.0%, FY2028 has 4.8 points of room: a coupon near 10.8% on the
refinanced notes would bring the ratio to 2.0. The refinancing need at the revolver's expiry (§18.2) is the larger
risk, and it is about access to funding, not its price.

### 19.8 The qualitative risk template (increment 4, slice 4e; D-088)

The numbers so far say what the model computes; the template records a judgment of what they mean. The rubric
(`data/curated/risk_rubric.csv`) has ten factors in two families, each with written anchors for a score of 1 (low
risk), 3 and 5 (high risk); a 2 or 4 sits between two anchors. An assessment (`data/curated/risk_scores.csv`) scores
every factor for one company and date, with the reason (figures Aegis computed), the evidence (the command,
METHODOLOGY section or filing they come from) and who scored it. `aegis credit risk --cik --as-of` reads the latest
assessment dated on or before the cutoff (point in time: a later one is never read) and refuses one that misses a
factor, scores one twice, names a factor the rubric lacks, has a score outside the whole numbers 1 to 5, or lacks a
reason, evidence or scorer. Family means are unweighted and only summarize; they are not a rating.

Hershey at 2026-11-28, scored by Claude under Guohuan's standing instruction:

| Factor | Score | Main evidence |
|---|---|---|
| B1 commodity input costs | 4 | FY2025 gross margin 33.5% against 47.3% in FY2024 (cocoa); coverage held above 10x; a 4-point margin loss is the largest single stress (§19.5) |
| B2 sales resilience | 2 | net sales grew every year FY2020-FY2025 (0.3% to 16.1%) |
| B3 scale and profitability | 2 | 11.7 billion dollars of sales; gross margin 43%-47% before the squeeze |
| F1 leverage | 2 | debt / EBITDA 1.52-2.26 FY2019-FY2024, 2.78 in FY2025; at most 1.84 in the base forecast |
| F2 interest coverage | 2 | EBITDA / net interest 10.23 in FY2025, 14.22-17.35 in the base forecast |
| F3 liquidity and refinancing | 3 | the revolver expires 2030-10-21 with no renewal modelled: a 1,272.4 $m refinancing need (§18.2) |
| F4 covenant headroom | 1 | Section 5.03 at 12.25x on actuals; no single stress below 6.99x (§19.5) |
| F5 interest-rate exposure | 1 | fixed-rate notes; 2 points dearer new borrowing costs about 85 $m by FY2030; refinancing alone needs 57 points to breach (§19.7) |
| F6 financial policy | 3 | dividends grow 12.3% a year with buybacks; base minimum year-end liquidity 151.3 $m |
| F7 cash-flow coverage | 2 | CFO / total debt 0.37-0.52 in the base; lowest gross DSCR 1.59 |

Business mean 2.7, financial mean 2.0. Reading: the financial profile is sound on every ratio; the risks are the
cocoa margin squeeze (B1) and a capital-return policy that leaves the 2030 revolver expiry to be refinanced (F3, F6).

## 20. Freezing and the run log (M3)

### 20.1 Freezing an approved assumption set (increment 5, slice 5a; D-089)

Valuation must not be tuned to its result (DATA_SCHEMA R8, Codex CC9). So a set is frozen, its hash recorded, before
any valuation output from it is viewed, and valuation reads only a frozen set. Freezing appends one row to the
committed ledger `configs/assumptions/frozen.csv` (set_id, cik, scenario, as_of, file, approved_by, frozen_by,
frozen_at in UTC, reason); the set's TOML file is not changed. A set is frozen exactly while its current content hash
(§16, `set_id`: company, scenario, date, horizon, each value and basis) has a row: changing any value or basis gives
a new hash, so the edited set is not frozen until it is frozen again, with its own reason, and the old row stays.
Words the model never reads (the label, comments) do not change the hash.

`aegis assumptions freeze --assumptions <toml> --frozen-by <name> --reason <text>` refuses a draft set (a named
approver alone is not approval), a set holding pending judgments, an empty name or reason, and a set already
frozen; a refusal writes nothing. `aegis assumptions status <toml>...` lists each set's hash, approval and freeze.
`require_frozen` is the gate increment 6's valuation will call. No set is frozen yet (PP3 A): the approved base set
45040ec5934d is frozen as a logged step when valuation first needs it.

### 20.2 The run log and the valuation gate (increment 5, slice 5b; D-090)

Every valuation result passes one gate first (`aegis.runlog.valuation_gate`). It checks, in order: the assumption set
is frozen (§20.1); the run is a verified publication with validation passed, from an approved non-draft set, for the
same company and cutoff; the run was made from the frozen set (its `assumption_set_id` equals the set's hash); its
forecast and assumptions files match the hashes its record signed; its recorded inputs still hash to its
`input_manifest_sha256` (§14, D-053); and every curated table and the concept map it pinned are unchanged on disk. A
changed input therefore needs a new run, with a new manifest hash, and so a new log entry. Any refusal writes nothing.

When the checks pass, the gate appends a "started" entry to `outputs/run_log.jsonl` (append-only JSON lines kept with
the run folders) and only then returns a ticket. The entry records a sequence number, the command, company and date,
the run id, the input manifest hash, the frozen set's hash and freeze time, the valuation settings and their hash, the
code commit and state, and whether it is a revision. A valuation of the same company, date and command whose inputs
(run, set or settings) were never logged for it before is a revision and needs a one-line reason, so a result cannot
be re-run quietly until it looks better; returning to inputs already on record is not a revision. The valuation
command (increment 6) must call `check_ticket` before showing a result and `finish` afterwards (shown, failed or
abandoned). `aegis runlog` prints the log.

Checked on the real runs with a scratch ledger and log: the base run 20261202T210421.356488Z-623c2fe45b7c passes
(its recorded inputs still hash to cdfd15690154...), and the downside run is refused because its validation failed.

### 20.3 Results in the run log (increment 10, slice 10a-i; D-117)

A deliverable quotes figures from the run log, never from the screen (D-116). Each valuation command (`value dcf`,
`value bridge`, `value grid`, `value reverse`) now records what it showed in its "finished" line: the result as
plain JSON (dataclasses as objects, dates as ISO text, Decimals as exact text; a non-finite number or an unknown type
is refused, never guessed) with the SHA-256 of its canonical form. A failed or abandoned run records none. A command
that is not gated writes one "evidence" line: each input file's path and SHA-256, its settings, the code commit, and
its result with its hash. `runlog.result_of` reads a result back by entry id (at least 12 characters) and refuses it
when it is missing, ambiguous or no longer matches its hash. `aegis runlog` shows each result's hash and lists the
evidence entries. The credit, liquidity and comps commands write evidence lines from slice 10a-ii; the valuation chain
is rerun into the real log in 10a-iii.

Since D-237 `result_of` also computes an evidence line's id again, so a changed input hash, date, setting or commit is
refused too (L92); `evidence_of` does the same and refuses a "finished" line, for an entry that must be evidence.
`runlog.verified` reads the whole log only if every line is as it was logged: its id, its place, its result's hash, and
a "started" line before every "finished" one. Design v2's recount and outputs are looked up that way, so an edited name
cannot hide one.

Since slice 10a-ii (D-118), twelve read-only commands take `--log`: `credit metrics`, `bridge`, `cfads`, `ladder`,
`ltm` and `risk`; `liquidity quarterly`, `covenant`, `headroom` and `refinancing`; `value wacc` and `value comps`.
With it, a command that got as far as its figures writes one evidence line: every argument naming a file (the store,
the curated tables, the policy, the price input) with its SHA-256; each run it read, as its record file's SHA-256,
run id, input hash and folder; its other settings; and its exit code with the figures it showed. A command that
exits with a failing check is still recorded, its exit code saying so, so a deliverable can tell an unvalidated
result from a clean one; one refused before any figure (a missing input) writes nothing. If the figures cannot be
recorded the command fails rather than pass unlogged. Without `--log` nothing changes.

## 21. Valuation (M3)

### 21.1 Free cash flow to the firm (increment 6, slice 6a; D-092)

FCFF is the cash the operations leave for all capital providers: EBIT x (1 - t) + depreciation + amortization +
impairments - capex + the change in operating working capital (receivables, inventory, prepaid, payables, accrued,
with the run's cash-flow sign, so a build is negative). EBIT is the run's operating income. t is the run's effective
rate, income tax / pre-tax income, equal to the tax-rate driver when pre-tax income is positive; a year at or below
zero is refused, because the loss rules (§16) then decide tax. Operating leases stay operating (QQ3 A), so lease
cost stays in EBIT and the bridge carries no lease debt. Stock-based compensation is a cost, not added back.
`other_nonoperating` and interest are outside FCFF; the bridge (6d) treats the balances behind them. A test checks
FCFF against an independent route: CFO + capex - stock compensation - (net interest + other non-operating) x (1 - t).

Base run 623c2fe45b7c (`aegis value fcff`), $m:

| Year | EBIT | Tax rate | NOPAT | D&A | Capex | Working capital | FCFF |
|---|---|---|---|---|---|---|---|
| FY2026 | 2,470.2 | 17.25% | 2,044.1 | 514.5 | -654.4 | -299.1 | 1,605.1 |
| FY2027 | 2,560.3 | 17.25% | 2,118.7 | 541.6 | -678.1 | -26.7 | 1,955.5 |
| FY2028 | 2,653.6 | 17.25% | 2,195.9 | 569.2 | -702.7 | -27.6 | 2,034.8 |
| FY2029 | 2,750.4 | 17.25% | 2,276.0 | 595.3 | -728.1 | -28.6 | 2,114.5 |
| FY2030 | 2,850.6 | 17.25% | 2,358.9 | 618.7 | -754.5 | -29.7 | 2,193.4 |

FY2026 is the whole fiscal year, nine months of it actual; the DCF (6c) uses only the fourth quarter of it, from the
quarterly allocation (QQ2 A).

### 21.2 The weighted average cost of capital (increment 6, slice 6b-i; D-093)

WACC = E/V x ke + D/V x kd x (1 - t). The cost of equity is CAPM, ke = rf + beta_L x ERP, with rf the latest DGS10
observation usable at the close of the cutoff (§15). The beta is the cited unlevered
industry beta relevered at the cited peer target D/E, beta_L = beta_U x (1 + (1 - t) x D/E) (Hamada, with a debt
beta of zero), and the weights come from the same target, D/V = (D/E) / (1 + D/E); Hershey's own market weights are
never used, so the observed price cannot feed its own discount rate (D-003). The cost of debt is HQMCB10YR usable at
the cutoff, labelled a proxy because no dated issuer yield is in the store; the amount-weighted coupon of the cited
notes in the latest debt snapshot accepted by the cutoff is printed beside it as a historical comparison, never used.
t is a cited marginal tax rate.

The ERP, unlevered beta, target D/E and marginal tax rate are rows of `data/curated/valuation_inputs.csv`, each with
its unit, source, publication date and approver; the latest row per input published on or before the cutoff is read
(a later row is invisible), and a missing, out-of-range, unsourced, unapproved or doubled row is refused. The table
is filled in 6b-ii, so `aegis value wacc` refuses until then.

At 2026-11-28 the market inputs are rf 4.91% (DGS10, observed 2026-11-24) and the kd proxy 6.02% (HQMCB10YR, observed
2026-10-01); the cited notes at 2026-09-27 (4,450.0 $m) carry a weighted coupon of 3.93%. With illustrative inputs
only (ERP 4.5%, beta_U 0.6, D/E 0.25, t 25%): beta_L 0.7125, ke 8.12%, kd after tax 4.51%, WACC 7.40%. These are a
worked example, not Hershey's WACC.

### 21.3 The cited inputs and Hershey's WACC (increment 6, slice 6b-ii; D-094)

Guohuan approved reading Damodaran's public data pages (NYU Stern) on 2026-12-08. The four rows of
`data/curated/valuation_inputs.csv`, each with its page, row and date:

| Input | Value | Source (Damodaran, pages.stern.nyu.edu/~adamodar/New_Home_Page/datafile/) | Published |
|---|---|---|---|
| Equity risk premium | 4.23% | `histimpl.html`, row 2025, implied premium (FCFE): the start of 2026 | January 2026 |
| Unlevered beta | 0.47 | `Betas.html`, US Food Processing (78 firms), corrected for cash | January 2026 |
| Target D/E | 0.4373 | `Betas.html`, the same industry's market D/E | January 2026 |
| Marginal tax rate | 27% | `countrytaxrate.html`, United States, 2020 (the latest shown) | January 2021 |

The pages give a month, not a day, so each row's publication date is that month's end; at an earlier cutoff the row
is invisible. The cash-corrected beta is used because the bridge (6d) adds cash separately.

Hershey at 2026-11-28 (`aegis value wacc`): rf 4.91% (DGS10), relevered beta 0.47 x (1 + 0.73 x 0.4373) = 0.62, cost
of equity 4.91% + 0.62 x 4.23% = 7.53%, cost of debt 6.02% (HQMCB10YR, proxy) or 4.39% after tax, weights E/V 69.6%
and D/V 30.4%: **WACC 6.58%**. For comparison, the cited notes carry a weighted coupon of 3.93%.

### 21.4 The DCF to enterprise value (increment 6, slice 6c; D-095)

`aegis value dcf --assumptions <toml>` values the firm at the latest verified balance sheet, 2026-09-27, and runs
only through the valuation gate (§20.2): the set must be frozen (§20.1) and the run verified and unchanged, and the
run log entry, with every setting below, is written before any value is shown. A changed setting for the same
company, cutoff and command is a revision and needs `--revision-reason`. The base set `45040ec5934d` is frozen in
`configs/assumptions/frozen.csv` (2026-12-08, by Claude; approved by Guohuan).

- **Stub, 2026-09-27 to 2026-12-31:** the quarterly schedule's Q4 cash from operations before interest (§19), less
  the interest tax saving at the FY2026 tax rate (§21.1), plus capex, discounted at half the stub.
- **FY2027-FY2030:** FCFF from §21.1, discounted mid-year at stub + k - 0.5 years; years are days / 365.
- **Terminal value**, at the end of FY2030: next year's FCFF / (WACC - g), with next year's FCFF = NOPAT x (1 + g)
  x (1 - g / RONIC), the reinvestment that growth at a return of RONIC needs. With RONIC = WACC growth adds no value.
  g is capped at DGS10 at the cutoff and must stay below WACC and RONIC.
- **Cross-checks:** the terminal value as a multiple of FY2030 EBITDA (EBIT + depreciation + amortization) and its
  share of the enterprise value.

Hershey (`aegis value dcf --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28 --assumptions
configs/assumptions/hsy_base.toml`), WACC 6.58%, g 2.5% (cap 4.91%), RONIC 12% (reinvestment 20.8% of NOPAT):

| Cash flow | $m | Years | Factor | PV $m |
|---|---:|---:|---:|---:|
| Stub 2026-09-27 to 2026-12-31 | 39.2 | 0.130 | 0.9917 | 38.9 |
| FY2027 | 1,955.5 | 0.760 | 0.9527 | 1,863.0 |
| FY2028 | 2,034.8 | 1.760 | 0.8939 | 1,819.0 |
| FY2029 | 2,114.5 | 2.760 | 0.8387 | 1,773.6 |
| FY2030 | 2,193.4 | 3.760 | 0.7870 | 1,726.1 |
| Terminal value, end FY2030 (next year's FCFF 1,914.2) | 46,938.8 | 4.260 | 0.7622 | 35,781.7 |
| **Enterprise value at 2026-09-27** | | | | **43,002.3** |

The terminal value is 13.5x FY2030 EBITDA and 83% of the value. The bridge to equity and value per share is 6d.

### 21.5 The bridge to value per share (increment 6, slice 6d; D-096)

`aegis value bridge --assumptions <toml>` reruns the DCF (§21.4) through the valuation gate, logged as its own
command with the balances and share counts in its settings, and bridges at the valuation date from the facts of the
10-Q the quarterly schedule opened from. Each line and why:

| Line | Hershey at 2026-09-27, $m | Rule |
|---|---:|---|
| Enterprise value (§21.4) | 43,002.3 | |
| + cash | 676.7 | the concept map's `cash` line (Hershey's includes restricted cash) |
| - short-term borrowings | -436.0 | carrying value |
| - current portion of long-term debt | -197.8 | carrying value |
| - long-term debt | -4,492.6 | carrying value, finance leases included; operating leases are not subtracted (rent is in EBIT) and supplier finance stays in payables |
| - pensions and OPEB | -45.1 | net unfunded 61.8 (38.8 + 93.4 - 70.4 overfunded plans) after tax at 27% (§21.3) |
| - noncontrolling interests | 0.0 | none reported |
| + other_nonoperating | -3,327.3 | after tax, FY2027-FY2030 at mid-year plus a terminal at g: FCFF leaves the line out but its tax rate keeps the credits whose cost the line carries; the stub's cash from operations already carries its quarter |
| **Equity value** | **35,180.0** | |

The tax-credit investments (169.4 $m) are not added: their value is the credits already inside the effective rate.
Diluted shares, from the cited table `data/curated/valuation_shares.csv` (four rows from the 10-Q): common
outstanding 146,359,065 (issued 166,939,511 less treasury 20,580,446) + Class B 54,613,514 + 537,000 dilutive
securities (the quarter's EPS note: options 68 and stock units 469, thousands) = 201,509,579. Class B converts into
common one for one at any time, so both classes get the same value: **$174.58 a share at 2026-09-27**, or $176.75
rolled to the cutoff 2026-11-28 at the cost of equity (7.53%), labelled, ignoring dividends in between. This is model
output under recorded judgments, not a price target.

### 21.6 The valuation grids (increment 6, slice 6e; D-097)

`aegis value grid --grid <name> --assumptions <toml>` prints value per share at the valuation date for a grid of
inputs, each cell through the full DCF (§21.4) and bridge (§21.5). Each grid is one gated run log entry,
`value grid <name>`, with its steps in the settings. A refused cell (growth at or above WACC, a driver outside its
allowed range, a non-positive equity) is a dash with its reason, never clipped.

- **WACC x g:** the run fixed, WACC at the computed 6.58% moved by -1 to +1 point, terminal growth 1.5% to 3.5%;
  RONIC stays 12%.
- **Gross margin x revenue growth:** each driver moved by -2 to +2 points in every forecast year (sustained, as in
  the sensitivity table, D-037 and D-039), the model re-projected for each cell, then the quarterly stub, FCFF, the
  DCF at the base WACC, g and RONIC, and the bridge. A shocked set is a draft (`judgment:pending`), never saved or
  frozen, and its cells are not scenarios. Before any cell, the unshocked re-projection must reproduce the verified
  run's forecast exactly, or the grid is refused.

Hershey, $ a share at 2026-09-27:

| WACC / g | 1.50% | 2.00% | 2.50% | 3.00% | 3.50% |
|---|---:|---:|---:|---:|---:|
| 5.58% | 199.60 | 215.88 | 237.32 | 266.93 | 310.60 |
| 6.08% | 175.38 | 186.92 | 201.57 | 220.85 | 247.47 |
| 6.58% | 155.95 | 164.29 | **174.58** | 187.65 | 204.84 |
| 7.08% | 140.01 | 146.12 | 153.49 | 162.59 | 174.11 |
| 7.58% | 126.69 | 131.22 | 136.56 | 142.99 | 150.92 |

| Gross margin / revenue growth | -2.0% | -1.0% | +0.0% | +1.0% | +2.0% |
|---|---:|---:|---:|---:|---:|
| -2.0% | 136.06 | 144.07 | 152.39 | 161.02 | 169.97 |
| -1.0% | 146.22 | 154.69 | 163.48 | 172.61 | 182.09 |
| +0.0% | 156.37 | 165.31 | **174.58** | 184.21 | 194.20 |
| +1.0% | 166.53 | 175.93 | 185.68 | 195.80 | 206.31 |
| +2.0% | 176.69 | 186.54 | 196.78 | 207.40 | 218.42 |

Half a point of WACC moves the value by about 12% to 16%; one point of gross margin by about 6%.

## 22. Reverse DCF (M3)

### 22.1 The price input (increment 7, slice 7a; D-099)

The platform never fetches a price (D-003). Guohuan types each dated close into `data/local/price_input.csv`, which
git ignores; `configs/price_input.example.csv` holds its header (cik, price_date, close, currency, shares_basis,
source_name, source_url_or_ref, recorded_by, recorded_at). A close on trading day D is known at the close of D, so the
price usable at a cutoff is the latest row dated on or before it; rows dated later are counted and ignored.

| Rule | Refused when |
|---|---|
| Complete | any field is empty |
| A real close | the close is not a positive finite number, or the date is not an NYSE trading day (D-022) |
| What it prices | the currency is not USD or the basis is not the listed common stock (Class B is not traded) |
| Recorded after the fact | recorded_at is before that day's close (13:00 on an early-close day; a time with no zone is New York time) |
| Once | two rows for the same company and date |

`aegis value price --cik 47111 --as-of 2026-11-28` shows the usable close with its source and who recorded it. It
shows no value, so it does not pass the valuation gate; the reverse DCF (7c) logs the price row it uses.

### 22.2 The solver (slice 7b; D-100)

The reverse DCF asks which sustained driver shift x makes the value per share equal the close, so it needs every
root of f(x) = value(x) - close over the bounds. `aegis.valuation.solver.solve` finds them without knowing what f is:

1. **Scan** x = -0.10, -0.095, ..., +0.10 (41 trials; -10 to +10 points every half point, TT3 A).
2. **Bracket**: a scan point where f is exactly 0 is a root; neighbours with strictly opposite signs hold one.
3. **Bisect** each bracket to a width of 0.000001 (0.0001 point, 13 halvings); the root is the middle of the last
   bracket, so it is within 0.00005 point of a true root, and its residual f(root) is reported.

| Outcome | Meaning |
|---|---|
| solved / no_solution / multiple_solutions | one, none or several roots, every root listed |
| gap | a trial the valuation refused (growth at or above WACC, a driver out of range); reported, never bridged |
| unresolved | a bracket whose bisection met a refusal, or whose sign changes by a jump (the residual stays above ten times the scan bracket's average slope times the tolerance) |
| complete = false | any gap or unresolved bracket: a root could hide there, and the output says so |

Known answers on synthetic functions (one root, none, two, seven, roots on a bound, on a grid point, next to one,
behind a gap, at a pole and a step) are in `tests/test_valuation_solver.py`. A root where f only touches zero between
scan points is missed (L100); 7c expects one root, since value rises with each driver,
but reports whatever the scan finds.

### 22.3 The reverse DCF (slice 7c; D-101)

`aegis value reverse --solve-for revenue-growth|gross-margin` asks what sustained change to one driver would make the
model's value per share equal the dated close, every other judgment at the frozen base:

1. The close usable at the cutoff (§22.1) must be dated between the valuation date and the cutoff.
2. The valuation gate writes one run log entry; its settings hold the whole price row and the solver's bounds.
3. The unshifted re-projection must reproduce the verified run line for line.
4. Each trial adds x to the driver in every forecast year (a draft set), re-projects, reruns the stub, FCFF, the DCF at
   the base WACC, g and RONIC, and the bridge, and rolls the value per share from the valuation date to the price
   date at the cost of equity (dividends in between ignored, as §21.5).
5. The solver (§22.2) finds every x in -10 to +10 points where that value equals the close.

Hershey was solved at the 2026-11-28 cutoff against the typed close of 2026-11-27 (D-003; read from one commercial site
and typed by a Claude session at Guohuan's direction). Each solve found one root and refused no trial. The result is
not shown here: the gap to the close and both shifts would let a reader work out the close, which is not published
(H3, D-245). Such a shift is what the model needs to match a price under its other judgments; it is not a forecast or
a view on the market.

### 22.4 Codex's revision of the solver and the roll (D-115)

Codex's answers to TT, found late, amended two choices. The solver now also checks each dip in the size of the
residual between scan points: a golden-section search finds the smallest residual between the dip's neighbours, and
the point counts as a root (kind "touch") when the residual there is within half a cent a share; if the search meets
the other sign, the two crossings are each bisected. The roll to the price date now subtracts each cited dividend per
Common share that went ex after the valuation date and on or before the price date, carried to the price date at the
cost of equity, so the value compared with the close is ex those dividends, as the close is. No dividend is cited
yet (`data/curated/dividends.csv` is header-only), so Hershey's result is unchanged (L101).

## 23. Comps (M3)

### 23.1 The peer list (increment 8, slice 8a; D-103)

Comps compare Hershey with listed companies like it. Claude proposed eight US 10-K filers in branded packaged food
and snacks; Guohuan approves or turns down each one before anything about them is downloaded.

| Peer | CIK | Fiscal year ends | Why |
|---|---|---|---|
| Mondelez International | 1103982 | December | global chocolate, biscuits and candy |
| General Mills | 40704 | May | branded US packaged food and snacks |
| Kraft Heinz | 1637459 | December | branded US packaged food (a planned split, checked in 8b) |
| J.M. Smucker | 91419 | April | packaged food, Hostess sweet baked goods |
| Campbell's | 16732 | July/August | soups and snacks |
| Conagra Brands | 23217 | May | packaged food and snacks |
| McCormick | 63754 | November | spices and flavours |
| Hormel Foods | 48465 | October | food and snacks |

Different fiscal years do not matter for the multiples: 8c uses the last four quarters each company had filed by
the price date. The rules: a peer is pending until decided, and a decision records who and when; six to ten peers
must remain; Hershey is never its own peer; the peer download plan (`configs/ingest_peers.toml`) holds exactly the
peers not rejected. `aegis ingest` refuses a live download of any company other than Hershey that is not an approved
peer, before any request. Guohuan approved all eight on 2026-12-14 (D-104).

### 23.2 The comps inputs and their QA (slice 8c-i; D-106, D-107)

For each peer at a cutoff, the filing used is its latest 10-K or 10-Q available at the NYSE close (a 10-K wins a
tie). From it:

| Number | How |
|---|---|
| Revenue, operating income, D&A, diluted EPS | last twelve months: a 10-K's fiscal year, or the latest 10-K's year + the 10-Q's year to date - its comparative year to date |
| Cash, debt, noncontrolling interests | the balance sheet at the filing's date |
| Shares outstanding | the cover page (every class added), or the balance sheet where the map says |

Companies tag the same number differently, so a cited map names each company's concepts, with fallbacks by priority
and parts that add (depreciation plus amortization, or several debt lines). A peer passes the QA only if every
number is reported, its three quarters add up to the nine months (revenue and operating income, within two display
units), and its balance sheet balances. A peer that fails is dropped and recorded (D-106). M1's full footing checks
stay as context only. EPS over the last twelve months is combined from year-to-date figures, so it is approximate.

### 23.3 The cited map and the eight peers (slice 8c-ii; D-108)

`data/curated/comps_inputs.csv` gives, for each approved peer, the tags that hold each input, as found in the
filing used at Hershey's price date (2026-11-27); a fallback applies only where the first choice is missing. Debt is
short-term borrowings plus current and noncurrent long-term debt, as each balance sheet shows it. At 2026-11-27 six
peers pass the QA. McCormick and Hormel are dropped: neither reports a share count the platform can read, so their
equity value cannot be built from reported figures. Three of the six (General Mills, Kraft Heinz, Conagra) have
negative operating income over the last twelve months.

### 23.4 Peer trading multiples (slice 8d; D-109)

For each peer that passes the comps QA and has a close typed for the price date:

| Number | How |
|---|---|
| Market value of equity | close x cover-page shares outstanding |
| Enterprise value (EV) | market value + debt + noncontrolling interests - cash |
| EV / revenue, EV / EBITDA, P / E | over the last twelve months; EBITDA = GAAP operating income + D&A, no adjustments |

A multiple is "n/m" (not meaningful) when its denominator is zero or negative or EV is not positive; it is left
out of any statistic. The close must be dated exactly the price date. Closes are typed into the local price input,
never fetched (D-003). Fewer than six peers with multiples means no comps are shown (CC7).

### 23.5 The comps cross-check (slice 8e-i; D-110)

For each multiple, the first quartile, median and third quartile (inclusive method) of the peers' meaningful values;
with fewer meaningful peers than the minimum (six by default, CC7), that multiple has no quartiles. Each quartile
implies a value per share for Hershey:

| Multiple | Implied value per share |
|---|---|
| EV / revenue, EV / EBITDA | (multiple x Hershey's LTM revenue or EBITDA - debt - noncontrolling interests + cash) / shares |
| P / E | multiple x Hershey's LTM diluted EPS |

A missing or non-positive Hershey basis implies nothing. The range sits beside the DCF as a cross-check and is never
blended into it. Hershey's inputs and the command follow in 8e-ii (question WW).

### 23.6 Hershey in the comps and the result at 2026-11-27 (slice 8e-ii; D-111)

Hershey goes through the same map and QA as the peers, with two exceptions: its diluted EPS is reported per share
class only, so its P / E is not shown, and its shares (basic: common outstanding plus Class B) come from the cited
balance sheet counts of the filing used (`data/curated/valuation_shares.csv`). A multiple needs at least six
meaningful peers for quartiles. At 2026-11-27 only EV / revenue qualifies. The multiples and what they imply
are not shown, because they rest on typed closes that are not published (H3, D-245). The peers are slower growing and
less profitable, and several are loss-making after impairments, so the comps say more about the peer set than about
Hershey's value. The DCF stays the valuation; the comps are a cross-check beside it.

### 23.7 Codex's revision of the comps (D-114)

Codex answered question WW (D-114). A multiple now gets quartiles from at least four meaningful peers; below six
(CC7's minimum) the range is labelled indicative and the sample size is shown. Hershey's P / E uses the diluted EPS
of its listed Common stock only, from three cited rows (`data/curated/subject_eps.csv`: the fiscal year plus the
year to date less the comparative year to date, each from a filing available at the cutoff); the two classes are
never combined. At 2026-11-27 Hershey's P / E rests on LTM EPS of $8.84 and has three meaningful peers, so no range;
EV / EBITDA has an indicative range from four peers, its upper end set by General Mills' impairment-depressed EBITDA;
EV / revenue keeps its range. The multiples and what they imply are not shown (H3, D-245).

## 24. Deliverables (M3 increment 10)

### 24.1 The generator core and the credit memo (slice 10b; D-119)

A deliverable is a fixed Markdown template whose figures are typed references, never numbers typed into prose
(Codex ZZ2). Each reference names the logged command, a path into its recorded result (a list item is picked by its
fields, e.g. the ratio whose `metric_id` is `debt_to_ebitda`), a unit, the period it measures and its scenario.
`aegis deliver memo --cik --as-of` reads, per command, the latest run log entry with a recorded result for that
company and cutoff, made from clean code and, for an evidence line, with exit code 0; walks each path; formats the
value by its unit; and refuses a missing, empty or non-numeric value rather than show it as zero. The draft and a
manifest go to `outputs/<ticker>/deliverables/<UTC time>/`, git-ignored (D-116): the manifest lists, per figure, the
entry, path, unit, period, scenario, raw value and the text shown, and the hashes of the template and the draft.
`aegis deliver check --folder` repeats every lookup from the log (each entry's result hash checked again) and fails
if the draft's text, the template, a figure's source or label, or a logged value has changed. Since M5 slice 1a
the check is exact: it renders the draft again from the log (§32.1), and every draft built since slice 1b-ii
opens with a stamp (§32.3).

The template's own prose may hold digits only in references (sections, form names, decision and limitation ids,
slices) and in the cited Section 5.03 threshold; a test checks there is no other digit. Every placeholder must name a
figure and every figure must be used. So that the memo can quote the first funding gap, the peak draw, the tightest
forecast covenant window and the qualitative family means, the run log records each result's computed properties
beside its fields (`runlog.plain`), and `credit risk` records the family means.

The credit memo quotes 82 figures from seven commands: `credit ltm` (the LTM ratios and the Section 5.03 test),
`credit ladder`, `liquidity quarterly`, `liquidity covenant`, `liquidity refinancing`, `liquidity headroom` (base
beside the downside, the downside marked unvalidated under D-006) and `credit risk`. It is labelled a draft for
Guohuan's review, not a credit rating, not investment advice, and not approved by any committee or regulator.

### 24.2 The valuation report (slice 10c; D-120)

`aegis deliver valuation --cik --as-of` builds `valuation_report.md` with the same core: 148 figures from the logged
WACC, DCF, bridge, both grids, both reverse DCFs and the comps cross-check. A figure may name its own cutoff: the
comps are read at their price date, 2026-11-27, where the peers' closes are dated (D-109), while every other figure is
read at the report's cutoff; the manifest and the Sources table record each figure's cutoff and `check` compares it
(a 10b manifest without it means the draft's own cutoff). A path step `*` reads the one value of a one-entry
dictionary, so the reverse DCF's implied path, keyed by its solved value, can be quoted without typing that value.
New units: signed percentage points, counts and yes/no flags.

The comps are labelled a cross-check and never blended into the value (D-110): the report shows Hershey's own
multiples, each multiple's usable peers, quartiles and implied values, and whether the EBITDA range is indicative
(fewer than six usable peers, D-114). The report shows locally typed closes, so it stays in `outputs/` until Guohuan's
review and H3 clearance (D-116).

### 24.3 The stress demo (slice 10d; D-121)

`aegis deliver stress --cik --as-of` builds `stress_demo.md` from the logged headroom table (§18.5): the verified base
beside the downside and the four one-factor stresses, with every measure, where it falls and each scenario's change
from the base. `liquidity headroom --log` records the change columns it prints, so the demo quotes the logged changes
and computes nothing. A null is shown only in the words its figure names: "none" for a measure that has no value (no
gap, no need), "by date" for the first gap's change (compared by date, D-083) and "n.a." otherwise; any other null is
refused.

The demo keeps two kinds of failure apart (Codex ZZ4): a set that fails the D-006 benchmark is unvalidated review
evidence, which says nothing about cash, while a funding gap, negative liquidity or a covenant window below its
minimum is a modelled shortfall inside a run. A status table shows each scenario's D-006 validation beside whether
its schedule's own checks pass.

## 25. Issuer-neutral data QA (M4 increment 1)

### 25.1 Footing by each filing's own calculations (slice 1a; D-124, D-125, D-127)

M1's checks foot Hershey's statements by Hershey's own lines, so every peer fails them (D-105, D-124). Increment 1
judges each issuer by its own filing instead. Arelle reads the filing's XBRL offline: the taxonomies it imports come
only from a frozen cache whose every file is hash-checked against a committed manifest, and a load that reports a
missing file or a broken schema, linkbase or instance is refused rather than read in part.

The three primary statements are found by title and confirmed by their anchor line: total assets (an instant) on
the balance sheet, net income or profit (a duration) on the income statement, operating cash flow (a duration) on
the cash flow statement. A separate comprehensive income statement is not the income statement; a combined one is.
Each statement presents the periods its anchor is reported for.

Every total in a statement's calculation relationships is footed for each presented period. Each fact stands for
the interval its decimals allow (XBRL Calculations 1.1); the total passes when the weighted sum of its lines'
intervals overlaps its own, so rounding is allowed exactly and nothing else is. Duplicate facts are intersected,
and duplicates that cannot both be true are a disagreement. The value shown is the most precise one; of several as
precise, the first in the document. Before D-238 it was the first in Arelle's unordered set, so the text of such a
number could change from run to run; no number was seen to change (L159). A line the filer did not tag is never read as zero: the
total is `missing_input`, naming the line. A line tagged only by member (common stock by class, say) is summed only
for a reviewed pair on `data/curated/member_sum_pairs.csv`, and only when a dated disclosure at the same date
reports exactly the same members and its amounts add exactly to its own total there. Since D-219 (Codex BAB3)
two different disclosed values for one member refuse the sum, and so does a value tagged for a member the statement
does not list; round 6 is unchanged by this (all 70 rows equal).

Results per total and period are `pass`, `fail`, `missing_input` or `not_presented`. Which of them an issuer needs
to pass G4's data QA is slice 1c's rule (§25.3).

### 25.2 Filing zips and the taxonomy they import (slice 1b-ii; D-128, D-129)

Filings are read straight from the raw snapshot's `-xbrl.zip` (`aegis qa filing --zip`), after the zip's bytes are
matched to the snapshot manifest; nothing extracted is kept. A filing that imports a taxonomy file the committed
snapshot lacks is refused, never read with gaps. The missing files are found by loading each filing offline and
listing what Arelle could not open; `aegis ingest --taxonomy-for` fetches only those, from four standard-setter
hosts, into a staging folder that Claude reviews before `aegis qa taxonomy --adopt` adds it to the snapshot and its
manifest. A few standard schemas ship inside the pinned Arelle wheel and are read from there (L112).

### 25.3 Presented periods, nil captions and the issuer gate (slice 1c; D-130)

A 10-K's statements present fixed periods (Reg S-X 3-01, 3-02): three fiscal years of income and cash flows, two
balance sheets. The fiscal years are the annual durations (340 to 380 days) for which net income or operating cash
flow is tagged; the latest three are expected, and the balance sheet is expected at the latest two of their ends.
An expected period with no anchor, or (inline XBRL) whose anchor is not in the same HTML table as the other years'
anchors, is `missing_input`; any other period, such as a quarter in a note, is `not_presented`.

A nil "Commitments and contingencies" caption, shown blank in the document, is left out of the balance sheet's sum
and noted (`data/curated/nil_captions.csv`); every other nil line stays `missing_input`.

`aegis qa gate --folder <raw snapshot folder>` foots each issuer's 10-Ks. An issuer-year passes when its own 10-K
has no `fail` and no `missing_input`. An issuer is admitted on three distinct passing fiscal years, unless a total
appears with different amounts in two of its 10-Ks (a conflicting comparative), which holds it for review. A
failing issuer is an exclusion with its reasons, never patched.

## 26. The universe (M4 increment 3)

### 26.1 Candidates and their revenue (slice 3a; D-131, D-132)

The candidates are the 10-K filers in SEC's Financial Statement Data Sets for 2025q1 to 2026q3
(`configs/ingest_fsds.toml`): the as-filed statement data of every 10-K, with the filer's SIC and business address as
EDGAR held them at filing. The files are tab-separated text in which a field holding a tab is quoted (D-133). A candidate's FY2025 revenue is a consolidated (no axis member, no co-registrant),
four-quarter USD value of us-gaap `Revenues`, else `RevenueFromContractWithCustomerExcludingAssessedTax`, else
`RevenueFromContractWithCustomerIncludingAssessedTax`, for a fiscal year ending in 2025 (period ends rounded to the
nearest month end), from the latest 10-K that reports it. Its name, SIC and address come from its latest 10-K in the
data sets.

A candidate is eligible when, in this order: it has an SIC code; the code is not financial (6000-6799); the code is
in an operating group; its business address is in one of the 50 states or DC; it has FY2025 revenue; and its own
submissions index shows 10-Ks for three fiscal years usable by the cutoff, the latest ending on or after 2025-08-28.
A filing is usable from the first market close at or after its acceptance (D-022); the cutoff is the 2026-11-27
close, an early close at 13:00 ET; a filing dated ten days or more before the cutoff is usable by it at any time of day
(D-134). An index whose first page shows fewer than three years is read with its older
pages before the candidate can be excluded. The first failed check is the exclusion's reason.

### 26.2 The ranking

The groups are SIC divisions A (100-999), B (1000-1499), C (1500-1799), D (2000-3999), E (4000-4999), wholesale
and retail trade together (5000-5999) and I (7000-8999, except 8880 and 8888). Each round places the largest remaining
candidate of each group, largest first (CIK breaks ties). A group is skipped while it holds a third of the list being
filled: the 30 primary places (cap 10), then reserve batches of ten that make lists of 40, 50, 60 and 70 (caps 13,
16, 20, 23). Every group still in the list has the same count at the start of a round, so the cap binds only when
fewer than three groups remain, and the list then stops short.

### 26.3 The verification pool

The preliminary order is the same rule applied to the as-filed candidates and continued past 70. `aegis universe
pool --fsds <folder>` adds its next 50 to `data/curated/universe_pool.csv` as pending and writes
`configs/ingest_universe_b<N>.toml`, a plan for those candidates' submissions indexes. `aegis ingest` refuses any
company that Guohuan has not approved there or in the peer list. Once a block is downloaded, the same command writes
a plan for any older index pages verification needs, or adds the next block, but only while an unverified candidate
holds one of the first 70 places of the ranking. That ranking is the rule over the candidates still eligible
(`aegis universe rank --fsds <folder>`, which exits 0 only when all 70 places are verified). Only data filed before
the cutoff decides how far the pool goes.

### 26.4 The approved list and its filings (slices 3c, 3d; D-136)

Guohuan approves the ranked list as written, with no hand swaps; the approval is recorded against the file's SHA-256
in `data/curated/universe_approved.csv`. `aegis universe xbrl-plan --tier primary` (or `reserve-1` to `reserve-4`)
then writes `configs/ingest_universe_xbrl_<tier>.toml`: for each issuer of that release, the 10-Ks of its latest three
fiscal years usable by the cutoff, read from its own submissions index and older pages, one `-xbrl.zip` per filing. A
fiscal year filed twice takes the later 10-K; amendments (10-K/A) are not used. The command refuses a list that
differs from the approved one by a single byte, an unverified or missing place, and an issuer with fewer than three
usable years. The gate (`aegis qa gate --folder`) reads the downloaded snapshot, one company folder per issuer.

### 26.5 The universe gate (slice 3e; D-139)

`aegis universe gate` judges the released issuers tier by tier: the primary 30, then each reserve batch of ten in
rank order, released only while fewer than 20 of the judged issuers count (§26.6). Each issuer is judged from the
latest three 10-Ks the plan names, by the frozen issuer gate of D-130 (three passing years admit it; conflicting
comparatives hold it for review, not admitted). A tier is judged only when all its zips are downloaded, and its
verdict stands only when every year was read: a year refused for any reason pauses the tier for investigation, and
only a filing defect confirmed in `data/curated/universe_defects.csv` turns it into a failed year. The command
prints one row per judged issuer and the next step (download a tier, fetch taxonomy files, investigate, 20 count, or
the reserve spent and G4 failed); `--write` saves the table and a manifest pinning everything the round used. The
rule is applied again when the monitor's input QA exists (increment 5), and G4 stays open until then.

### 26.6 The admitted issuers that count

The issuers admitted by the gate count toward G4's 20 under the same one-third cap: for n from min(30, admitted) down
to 20, the highest-ranked admitted issuers are kept with at most n // 3 per group; the first n that can be filled
counts. If none can, fewer than 20 count.

### 26.7 Review clearances (Codex JJJ; D-142, D-145)

An issuer held for review is not admitted until Guohuan approves a reconciliation of its conflicting comparatives.
Claude investigates and writes one package per issuer (`docs/reviews/`); Guohuan approves or rejects it (JJJ1). The
approval is bound to the conflict set, not to the issuer (JJJ2): `aegis universe review --cik <cik>` lists every
conflicting total with its period, unit, amounts and the accessions that report each amount, and prints the SHA-256
of that list in a fixed JSON form. A row of `data/curated/universe_reviews.csv` names the issuer, that SHA-256, the
count of conflicts and the package. The gate clears the issuer ("cleared", counted like an admitted issuer) only when
an `approved` row carries its current SHA-256 and count, and the package names that SHA-256 and every conflict by its
`total period unit` key (JJJ3: every conflict explained). Any other row does not count, and the gate says why: a
pending or rejected row, a package that cannot be read, misses the SHA-256 or leaves a conflict out, a count that
differs, a SHA-256 of an older conflict set (the evidence changed), or a row for an issuer not held. The gate does
not judge the explanation; Guohuan does. Clearing an issuer does not choose which of the differing figures later
work uses: by the point-in-time rule a value used at a date is the one filed by that date.

### 26.8 Design v2 (Guohuan's amendment; D-221)

After G4 failed under the design above, Guohuan chose one larger sample under the same rules. The ranking rule runs on
from place 70 to 170. The first 70 places are unchanged, and places 71-170 form one batch, `extension 1`, released
whole, so its cap is a third of 170 (56). Past 170 the preliminary order only lines up spare candidates. `aegis
universe pool --design v2` adds at once every pool block a listed place needs, and `aegis universe rank --design v2`
writes the 170-name list; both refuse a list that cannot fill its design. The default stays v1, whose pool is closed
at its two blocks, so its list is written byte for byte the same (D-223). `aegis universe xbrl-plan --tier extension-1
--ranked data/curated/universe_ranked_v2.csv --approvals data/curated/universe_approved_v2.csv` writes the plan for the
100 new issuers' 300 10-Ks from the approved list. The full terms are in
`docs/reviews/g4_design_v2_terms.md`.

**Judging (D-226).** `aegis universe gate --design v2` judges all 170 places whatever the count on the way; it names no
next tier and `--through` is refused. `aegis monitor watchlist --design v2` is the one recount. Both refuse to run
unless the list and the register of groups are each approved by SHA-256 and the checkout is a clean commit, and both
refuse a result that did not judge exactly the 170 listed CIKs. Without `--design v2` every command works on v1's files
as before.

**The one recount (Codex BAF3).** Nothing may spend it on a wrong or partial result. It needs: every held issuer
cleared, or rejected with a package that covers its conflicts; the cutoff date; the committed gate round named by
`--round`, which its own judging must repeat issuer by issuer (filings, year statuses, conflicts, verdicts; only a later
clearance may differ), with the same list, defects and taxonomy manifest and no pair removed; Hershey's checks passing
first; the same clean commit at the end as at the start; and the project's own run log, which must hold v1's last
recount (7fa309a3ca5d) unchanged, under a lock. Nothing is shown until the entry is in the log, and the count shown is
read back from it. A run that fails earlier shows no count and spends nothing. Once the entry is logged, the same
command shows it again and judges nothing.

**A paused round (D-228, Codex BAG2).** A round in which some filing cannot be read ends "paused" and names no counted
issuers. Its record is kept, the cause is recorded (a filing defect) or fixed (a processing fault), and all 170 are
judged again from one clean commit. Only a finished round can carry the recount. Round 7 paused on five filings whose
own schemas omit an import; they are failed years now, not repaired ones (L150).

**One business counts once (Amendment 1).** `data/curated/universe_groups.csv` has one row per consolidation, each citing
a 10-K usable at the cutoff. Rows join into groups through any shared company, listed or not. After the monitor's
input QA, only the highest-ranked eligible issuer of each group stays; then the one-third cap applies. The result
states the actual count under the cap, also below 20, and the count without the rule. The pairs were searched for in the latest 10-K of all 170 issuers: other
listed CIKs in the filing's own XBRL data, a shared accession, equal revenue, every other listed name near words of
ownership or merger, and registrants with a controlling holder. Two pairs qualify: Charter with CCO Holdings, and Plains GP with Plains All
American. Equity-method holdings (Green Thumb's third of RYTHM) are not consolidation. Two mergers that closed by the
cutoff are shown by no 10-K usable then, so they stay out, and the result also gives the count with them joined, as
information only (L149).

## 27. Treasury module (M4 increment 4; D-148)

Scope (Codex KKK): the 21 issuers the universe gate counts, each from its latest 10-K usable at the cutoff, with
Hershey run beside them only as a reference against M1 and M3. Every figure is a modelled estimate from filed
figures, never a rating, advice or a compliance conclusion.

### 27.1 Inputs (slice 4a; Codex LLL; D-149)

`aegis treasury inputs` judges the universe gate again, then for each counted issuer chooses, among the gate's own
three zips, the latest 10-K usable at the as-of date: its first close at or after the EDGAR acceptance time
(D-022) no later than the last close on or before that date. It refuses a date after the universe cutoff. For an
earlier date the issuers are still those the gate counts at the cutoff, and the command says so.

The concept map `data/curated/treasury_concepts.csv` lists, for each measure, the us-gaap concepts that mean
exactly it, in precedence order, with its statement, period type, expected sign, a family pattern and a definition.
A concept belongs to one measure only: a broader or narrower concept is its own labelled measure (LLL3). The map is
approved by its SHA-256 (LLL4): the code pins it, every extracted row records it, and a universe run refuses any
other map. Changing the map needs a new decision.

For each measure and each period the filing's statement presents (three fiscal years of flows, two balance sheet
dates; debt maturities at the latest year end only), the status is:

| Status | Meaning |
|---|---|
| reported | A map concept is presented on the statement and tagged without dimensions for the period, in USD, by the filer's own entity. If several are presented, the first in precedence is used and the others named. |
| off_statement | None is presented, but one is so tagged for exactly the statement's period (a note). |
| issuer_row | An approved issuer row filled an `unmapped` or `other_measure` gap from statement lines (slice 5d-ii; D-161). Usable. |
| descriptive | An approved issuer row gave a broader or narrower figure: shown, never usable (D-161). |
| other_measure | Neither; the statement presents a related concept the map gives another measure. |
| unmapped | Neither; the statement presents a concept matching the measure's family pattern that the map does not cover. Absence is not confirmed. |
| absent | Neither, and nothing of the family is presented: the statement confirms there is no such line. Never zero. |
| missing | The statement role is not identified; a presented concept is not tagged for the period, or only by member, by another entity or in another unit; or the fact is nil. |
| conflict | Duplicate facts disagree beyond their declared rounding. |
| unexpected_sign | A positive-amount measure tagged negative; the value is kept and flagged. |
| not_tagged | A note measure with no undimensioned USD fact. |

Only `reported`, `off_statement` and (from slice 5d-ii) `issuer_row` values are usable by later slices. Values are as tagged, in USD; the row also
gives the concept, period, decimals and, for inline filings, the caption printed in the fact's table row.
`--zip` reads one filing (any map, labelled when not approved); `--reconcile` compares its usable values with M1's
company facts of the same accession, concept, period and unit, and fails on any difference.

### 27.2 Cash conversion cycle and the funding stress (slice 4b; Codex MMM; D-150)

`aegis treasury funding` reads the slice-4a values of each counted issuer's latest fiscal year (or of one zip,
`--zip`, a reference outside the counted universe) and labels its table a fiscal-year-end no-rollover stress. Only
`reported` and `off_statement` values are used; every figure says where it came from, and an unavailable figure
says why (the CSV, `--write`).

**Cash conversion cycle (MMM1 B).** DSO = average receivables / revenue x days; DIO = average inventory / cost of
sales x days; DPO = average payables / cost of sales x days; CCC = DSO + DIO - DPO. Averages are of the two
balance sheet dates; days are the fiscal year's actual days (end - start + 1). Exact measures only: never the broad
receivables, payables-and-accrued or cost-excluding-D&A measures. If any part is unavailable the cycle is
unavailable; inventory `absent` is no exception, since no separate line does not prove no inventory. DSO - DPO is
shown on its own when both exist.

**Debt due within twelve months (MMM2 A, amended).** Either the statement's single `DebtCurrent` line, a labelled
proxy (carrying value; may include leases and commercial paper), or one non-overlapping decomposition:

1. short-term borrowings; commercial paper is added only when it is its own statement line beside them (a
   commercial paper fact in a note is taken as inside short-term borrowings and not added); with no short-term
   borrowings line, a commercial paper line stands in;
2. current maturities: scheduled principal (`maturity_year_1`, the debt note) first, then the carrying value of
   current long-term debt, then current long-term debt including finance leases, each labelled.

A component with no separate line counts as none, labelled "zero not proven". A component that is unmapped,
missing, in conflict or shown only as another measure leaves the decomposition unresolved: then a `DebtCurrent` fact
alone is the labelled proxy, or the figure is unavailable.

**Usable cash (MMM3 B, amended).** Unrestricted cash plus short-term investments, counted once (or the statement's
combined line). Cash that includes restricted cash is never usable cash: it gives only an upper-bound sensitivity,
which can never show that there is no gap.

**Funding need (MMM4 A, amended).** Need before dividends = debt due + capital expenditure - operating cash flow,
with the latest fiscal year as a run rate (negative operating cash flow adds); after dividends, + dividends (common
only when that is all there is, labelled partial; unavailable dividends leave the pre-dividend need intact).
Buybacks are excluded as discretionary. Shortfall = max(0, need - usable cash); coverage = usable cash / need, only
for a positive need; a need of zero or less is "run-rate self-funded" with no shortfall. A labelled proxy anywhere
in a figure marks it with `*`. Since D-218 the code does so throughout (Codex BAA1 B): debt due's flag carries into
both needs, the dividends' into the need after, and a need's or usable cash's into its shortfall and coverage.
Before D-218 the needs carried only the dividends' flag and the shortfalls only the cash's; the logged treasury
table (entry 367792fa4043) keeps those flags (L146).

### 27.3 Interest-rate shocks (slice 4c; Codex NNN; D-151)

`aegis treasury rates` shocks the debt each counted issuer must refinance within twelve months of its fiscal year
end, read from the slice-4a values with the same non-overlapping split as §27.2:

| Bucket | What it holds | Overlap treatment |
|---|---|---|
| refinancing | all debt due within twelve months: the rollover part (short-term borrowings, commercial paper as its own line) plus current maturities (scheduled principal first) | counted once |
| refinancing, unsplit | the statement's single `DebtCurrent` line, or a `DebtCurrent` fact when the decomposition is unresolved | a labelled proxy, never split |
| floating outside | floating-rate debt beyond twelve months (term loans, drawn revolvers, notes swapped to floating) | unavailable: it needs principal and variable terms matched on one instrument and date, which is not built |

Short-term borrowings and commercial paper are rollover exposure, not proven floating debt (NNN1). Because the
floating bucket is unavailable, every shock result is labelled partial. Tagged variable-rate shares of debt
(undimensioned, the filer's own, at the fiscal year end) are shown apart as information only.

For each shock of +100, +200, +300 and -100 bp: change in annual interest = refinancing x bp / 10,000; shocked
interest = the latest year's interest expense (else interest on debt only, labelled) + the change; operating income /
interest before and after, only for a positive interest figure. Interest income on usable cash (§27.2) at the same
shock is shown apart and never netted. Every result assumes constant year-end balances, full pass-through, 100%
rollover, no hedges, floors or timing within the year, pre-tax: a sensitivity, not a forecast.

### 27.4 Currency translation on revenue (slice 4d; Codex OOO; D-152)

`aegis treasury fx` finds each counted issuer's non-US revenue from its own geographic revenue facts on
`srt:StatementGeographicalAxis` (that axis alone), matched to the slice-4a revenue value by concept, entity, fiscal
year and USD:

1. revenue less the `country:US` member; or the `us-gaap:NonUsMember` member; when both exist they must agree
   within the facts' combined rounding, else the figure is a conflict and unavailable;
2. a result below zero or above revenue is flagged and unavailable;
3. regions that straddle the United States, a partial outside region, members tagged on a different concept than
   the revenue total, or no geographic members at all: unavailable, with the reason. Members are never summed;
4. a member tagged more than once gives its most precise value, or none when its facts disagree or one of them is nil
   (D-238). In the filings read so far such facts never differ and none is nil.

Each move is a change in the dollars received per unit of foreign currency (-10%, -20%, +10%), applied in full to
non-US revenue: change in revenue = non-US revenue x move, also shown as a share of revenue. Geography does not say
which revenue is earned in which currency, so this is an illustrative proxy, never a bound. Translation only: no
hedges, cost offset or pricing response, and nothing is set beside earnings.

### 27.5 Own-history target leverage and net-debt headroom (slice 4e; Codex PPP; D-153)

`aegis treasury leverage` measures each counted issuer over three fiscal years, each from its own 10-K as filed: the
latest 10-K usable at the as-of date and the two before it among the gate's own zips. A year uses that 10-K's latest
balance sheet and that year's flows, only `reported` or `off_statement` values.

1. EBITDA = operating income + depreciation and amortization (the cash flow measure); no adjustments.
2. Net debt = current debt + long-term debt - usable cash, at carrying amounts in one lease scope. Long-term debt is
   the noncurrent line excluding finance leases, else including them; current maturities must be in the same scope.
   Current debt = short-term borrowings (with commercial paper only when it is its own line beside them, or standing
   in for them) + current maturities; or the statement's single current-debt line, a labelled proxy. Usable cash is
   unrestricted cash and short-term investments (D-150); restricted cash never counts. A line the statement does not
   present is never counted as zero: that year is unavailable. Scheduled principal is not used.
3. Comparability: each newer 10-K's prior-year comparatives are compared with the older 10-K's own figures for the
   inputs above; a difference beyond the facts' combined rounding, or an input usable in only one, is a break.
4. The own median of net debt / EBITDA needs three available, comparable years, all with positive EBITDA. Net cash
   gives a negative ratio, which is kept.
5. Targets: the median -1.0, -0.5, 0, +0.5 and +1.0x (negative targets kept). Signed net-debt headroom = target x
   latest EBITDA - latest net debt: positive means net debt could rise by that much, negative that it would have to
   fall. It is not borrowing capacity: borrowing and keeping the cash leaves net debt unchanged.
6. Free cash flow less dividends (CFO - capex - dividends, latest year, D-150's dividend rule) is shown beside the
   headroom, never added to it.

A single `--zip` (the Hershey reference) verifies one year only: its median and grid are suppressed. An own-history
target is not a rating, a recommendation or a covenant.

### 27.6 The universe treasury table and the Hershey cross-check (slice 4f; Codex QQQ; D-154)

`aegis treasury table` runs the gate once and, for each counted issuer, slices 4b to 4e on the same extracts. It
adds no arithmetic: its CSV is the four slices' rows together (the union of their columns, with a `tool` column),
each with its unit (USD, days, x, fraction, percent as tagged, years) and its unrounded value beside the rounded one.
The screen shows ten headline figures per issuer.

With `--check` (or alone, `aegis treasury check`) Hershey's FY2025 10-K treasury inputs are compared with M3's own
figures: M1's approved history lines, which must come from the same accession for all three statements, and M3's
credit components (EBITDA, total debt, net debt, net interest, free cash flow) as `credit.metrics` derives them.
Each comparison is a written equation in code; signs are normalized (M3 shows outflows negative) and scopes matched
(net interest to net interest; M3's cash, which is the statement's total including restricted cash, to the same
total, so the net-debt equation here is restricted-inclusive and differs from treasury's usable-cash net debt). The
residual may not exceed each treasury fact's half unit plus 500 USD for every M1 line behind the M3 side. A missing
value, a value of another status or any larger residual fails the check.

With `--log` one evidence line records everything read: the curated inputs, the taxonomy manifest, the footing QA
files, every filing zip (SHA-256) with its acceptance metadata, Hershey's zip and M1's DuckDB with `--check`, and the
unrounded rows and check outcomes as the result, hashed (D-118).

## 28. Issuer monitor and watchlist (M4 increment 5; D-155)

A rule-based monitor over the counted issuers, built only from the treasury figures of slices 4b to 4e. It is not a
rating, a recommendation or a probability of default.

### 28.1 The frozen rules (slice 5a; Codex SSS; D-156)

Set before any monitor result, so results cannot tune them. The rules file `data/curated/monitor_rules.csv` and the
constants in `aegis.monitor.rules` are pinned together by one policy hash; `aegis monitor rules` prints them and
refuses a changed file or constant.

| Signal | Dimension | Fires when | Inputs |
|---|---|---|---|
| S1 | leverage | net debt / EBITDA rises by 0.5x or more | 4e ratio, latest and prior year |
| S2 (anchor) | profitability | EBITDA is zero or less | 4e EBITDA, latest year |
| S3 | debt service | interest cover is below 3.0x, or below 2.0x at +300bp | 4c covers, latest year |
| S4 (anchor) | funding | the funding need after dividends is larger than usable cash | 4b need and usable cash |
| S5 | funding | free cash flow less dividends is negative | 4e, latest year |
| S6 | working capital | the cash conversion cycle rises by 15 days or more | 4b CCC, latest and prior year |
| S7 | profitability | revenue falls by 10% or more | 4d revenue, latest and prior year |

Each signal is fired, cleared or unavailable; unavailable never counts as cleared. A signal clears only when every
leg is measured and clear (S3 needs both covers). Changes compare consecutive full fiscal years (year ends 357 to
371 days apart), each 10-K as filed; each change checks only its own inputs for a comparability break (the newer
10-K's prior-year figures against the older 10-K's own), and S7 needs a positive prior revenue. Boundaries are exact
decimals on unrounded figures: the "at most" and change tests fire at equality; "below" tests do not, and S4 does
not fire at zero shortfall.

An issuer is eligible when at least two dimensions have a fired or cleared signal and S2 or S4 is one of them; an
issuer that is not eligible leaves the G4 count (D-155). The watchlist rule is frozen with them: S2 or S4 fired alone,
otherwise fired signals in at least two distinct dimensions; indeterminate when unavailable signals could change a
negative result.

### 28.2 The signal engine and the count applied again (slice 5b; Codex TTT; D-157)

`aegis.monitor.engine` applies the frozen rules and nothing else. For each issuer it takes the latest 10-K usable at
the as-of close and the one before it, both chosen among the filings usable at that close, so a later filing can
never change them. Each rule's inputs come from slices 4b to 4e, unrounded: the latest year from the latest 10-K and
the prior year from the earlier 10-K's own figures.

An input that is only a bound can establish a breach but never clear a signal (part of the frozen policy since
D-157): the +300bp interest cover is always partial, because floating-rate debt outside twelve months is unavailable
(D-151), so S3 can fire but cannot clear on these figures; a funding need built on common-only dividends or a proxy
for debt due is a lower bound and cannot clear S4, even at zero or below; free cash flow less common-only dividends
is an upper bound and cannot clear S5.

Eligibility comes first; an ineligible issuer is "not assessed" and leaves the count. The count is then applied again
with the gate's own rule (`rank.counted`, the one-third cap) over every admitted or cleared issuer in every released
tier, less the ineligible. Below 20 the next reserve is named for release; `admit.judge(..., through=tier)` judges
that reserve even though the raw count was already met. Its download is Guohuan's call; with no reserve left G4 fails.
`aegis universe gate --through <tier>` does the same for the gate's round record (Codex AAZ1; D-215): the CSV then
lists that tier's issuers and the manifest names the tier under `through`; without the option the record keeps the
layout of rounds 1-5.

### 28.3 The universe run and the watchlist (slice 5c; Codex UUU; D-158)

`aegis monitor watchlist` refuses unless the rules file, the monitor policy and the treasury concept map are the
approved ones. It judges the universe gate again, through the tiers already released (a held download or taxonomy
step stops it), and assesses every admitted or cleared issuer in those tiers, counted or not. Each issuer's latest
and previous 10-K are chosen among the filings usable at the as-of close; for an as-of date before the cutoff the run
is labelled a fixed-universe historical diagnostic, because the universe itself was frozen at the cutoff.

The watchlist is shown first, then indeterminate, off and not assessed (mutually exclusive counts), each group by the
number of risk dimensions with a fired signal and then by rank position. The CSV names, per signal, every input that
is only a bound. After all released tiers are processed, the count is applied again over the admitted issuers less
the not assessed; meeting it satisfies only G4's universe criterion.

Hershey is assessed apart from its FY2025 and FY2024 10-Ks and never counted. The run repeats slice 4f's sixteen
FY2025 equations and checks one two-year signal independently: Hershey's revenue for both years against M1's approved
history, and S7 worked by hand from those two figures, which must equal the engine's state. Any failure, or a count
below 20, exits QA_FAILED; the CSV and the evidence line are still written.

### 28.4 The concept-map revision (slice 5d; Codex WWW and XXX; D-159 to D-161)

The issuer-neutral map holds one measure per us-gaap concept, so it cannot say that one issuer's line means a
measure while another's does not. The revision therefore changes the map only where a pattern was wrong (the three
current-debt families no longer match a concept containing `Receivable`, which had read Fluor's and Chevron's
receivables as debt), and puts every issuer-specific answer in `data/curated/treasury_issuer_rows.csv`, pinned
apart. Each row names the audit package's candidate, the issuer, the accessions the package reviewed, the measure,
its concepts (a sum joined by ` + `) and whether it is `direct` or `descriptive`.

A row is applied after the normal extraction and only when the neutral map leaves the measure `unmapped` or
`other_measure` in one of those accessions; an `absent` measure, a later filing or another issuer is never touched.
Every concept must be a plain line of the statement, tagged for the period without dimensions. A sum also needs the
statement's own lines of the measure's family to be exactly the summed set, no summed line a calculation total of
another, and one sign. If any check fails the measure keeps its prior status and says which check failed. A direct
row gives `issuer_row`, a statement line for every later slice; a descriptive row gives `descriptive`, shown and
never used. A figure's source names every concept of a summed row, and reconciling against M1 looks up each part
under its own taxonomy prefix: a sum matches only when each part has one M1 value and the parts add up (D-162).

Held: the interest rows C12 and C13, because `interest_expense_net` is income less expense while those concepts are
expense amounts, and the rows have no sign rule; EMCOR's D&A sum C2, left to Guohuan's judgment.

## 29. Simulated exposures (M4 increment 6; Codex YYY; D-165)

**Simulated: not real positions, not a rating, a probability of default or a loss estimate.** G4 has failed (D-164);
the book exists to exercise the portfolio views, not to support a gate result.

### 29.1 The generator (slice 6a; D-166)

A simulated lender's book over the admitted issuers, in USD. Each issuer may hold a term loan, a revolver and a bond
holding. Funded exposure is the term principal, the revolver's drawn amount and the bond face held; the revolver's
undrawn commitment is shown apart, with drawn never above the commitment, so nothing is counted twice.

Every amount is independent of the filings: a uniform number in [0, 1) is the first eight bytes of the SHA-256 of
"algorithm, seed, CIK, facility, field" divided by 2^64. Whether a facility is present, its amount, the revolver's
drawn share and the maturity bucket each use their own field, so an issuer's book depends on nothing but the
configuration and its own CIK, and the order of issuers changes nothing. Amounts are rounded down to USD 0.1m and
never below the facility's minimum. An issuer drawn with no facility gets a revolver, so every issuer has a book.

The configuration `configs/exposures.toml` is pinned by SHA-256 (45561f89a954); an edited file is refused until a new
decision approves it. Seed 20261216; term loan 60%, USD 25-250m; revolver 70%, USD 50-400m committed, 0-60% drawn;
bond 50%, USD 10-150m; maturity buckets 0-1y, 1-3y, 3-5y and 5-10y with equal chance.

### 29.2 The book against the watchlist (slice 6b; D-167)

`aegis portfolio exposures` reads one pinned watchlist entry from the run log (the D-163 run; for design v2 the one
recount, §37): its id, result hash, as-of date and command must all match, and the result must still match its hash.
Each admitted issuer's seven signal
rows are collapsed to one watch state; rows that disagree, or a missing or repeated signal, refuse the run. Hershey,
the reference, has no book. Each simulated facility then takes its issuer's state (many to one, so nothing is
counted seven times), and the totals by watch state are checked against the detail before anything is shown.

The totals describe the simulated book only: they are not a loss estimate, and a watch state is a rule-based
monitor result, not a rating or a probability of default. Issuers not assessed keep their exposure in their own
row: their signals are unavailable, never cleared.

## 30. Power BI star schema (M4 increment 7; Codex ZZZ; D-168)

### 30.1 The schema, builder and writer (slice 7a; D-169)

One definition in `aegis.export.powerbi` drives the files and the data dictionary: five dimensions (issuer, signal,
watch state, facility type, treasury figure) and four facts (treasury, signal, watch, simulated exposure). Every
relationship runs from one dimension row to many fact rows, filtering from the dimension to the fact; watch state
relates directly to both the watch and the exposure facts, and no fact joins another.

Facts are copied from three logged results, never recomputed. The treasury fact is keyed by issuer, figure (tool,
figure, stress, bucket, scope) and fiscal year end, since the same figure appears for more than one year. Each value
keeps its exact source text beside a typed number, and an unavailable value is null in both, never zero. Admission,
monitor eligibility and the final count are separate issuer columns. Hershey is in the issuer, signal and watch
tables as the reference, never in the book. Every watch and exposure row carries the monitor disclaimer and the G4
note of the logged book, and every exposure row its simulated flag and basis, so the labels survive any filter.

CIK is text. Empty text is stored as null, so the CSV and the Parquet file hold the same values. Both formats and a
manifest (file hashes, row counts, column types, sources, measure results) are written into a staging folder and
published together by one rename; an existing folder is never overwritten. The DAX measures cannot be checked here
(no Power BI on macOS); each is computed in DuckDB SQL instead.

### 30.2 The export command (slice 7b; D-170)

`aegis export powerbi` reads only the three approved log entries and checks that they belong together: one as-of
date, exposures built from the pinned watchlist entry, and metadata files byte-identical to the ones those entries
read. Any mismatch stops the export before a file is written. The manifest names every source entry, and the logged
evidence line holds the manifest hash, so the files can be traced back to the logged results. The data dictionary
`docs/POWERBI.md` is generated from the schema, never edited by hand.

## 31. The app page (M4 increment 8, M6 increment 4; Codex AAB, BAW; D-171, D-240, D-241)

`streamlit run src/aegis/app/page.py` opens on Hershey's approved case (§31.3); four more tabs show the monitor (§31.1).
The page reads only files in `data/public/`, which git holds, so it works in every copy of the project without a key, a
connection or a run.

### 31.1 The monitor's verified views (slice 8a; D-172)

The monitor's tabs read nothing but the logged Power BI export. Before any row is read, the export's run-log entry must
be the pinned one and still match its hash, the manifest must match the hash that entry logged, the folder must hold
exactly the nine tables in both formats, every file must match its manifest hash and every table its schema
columns. Any failure empties the four tabs and shows that message, so a view can never show figures that differ
from the logged ones. The views compute nothing new: they filter, order and total the exported tables, keep the
reference out of every count and the book, take the book's totals from the exposure table alone (so no join can
repeat a facility) and check them against the export's logged measures. The book is also split into the issuers that
count for G4 and those only admitted (§37.3). Every view repeats the simulated label, the export's own G4 note and the
monitor label. The page shows design v2's export (D-238). Design v1's stays pinned beside it, so its views can be built
again.

Since D-241 the tabs read a public copy: `data/public/powerbi_v2/` holds the 19 files of the logged export byte for
byte, and `powerbi_v2_log.jsonl` beside it holds the export's own line of the run log, unchanged. The pinned entry and
its hashes are the same, so the checks above are too. The export was not run or logged again.

### 31.2 The page (slice 8b; D-173, D-240)

The page has two parts that stand alone: Hershey's case, and the monitor with its four tabs (watchlist, issuer,
simulated book, data quality). Each part checks its files before it draws anything, and builds its views then too,
except the detail of one issuer: that is built when the issuer is picked, from the tables already checked. A part that
is refused shows only the error, and the other part still works. Each tab carries the labels that belong to it: the
monitor's three stand on each of its four tabs. Streamlit is an optional extra, so the analytics install and run
without it. The local configuration keeps the page on this Mac: it listens on localhost only, sends no usage statistics
and offers no Deploy button.

![The app page's watchlist view](images/app_page_watchlist.png)

### 31.3 Hershey's case and what a visitor can choose (M6 increment 4; D-240)

Before the tab shows a figure, it makes the checks that `aegis reproduce` starts with (§38.4, step 2): the index and the
manifest are the ones the code names, every public file has its hash, the log lines are as they were logged, and the
index names the whole case.

A visitor can choose only what was computed and approved before:

| Choice | What it shows | Where it comes from |
|---|---|---|
| One of six scenarios: the base case, the downside and four stresses | Eight lines of the forecast for FY2026 to FY2030, three charts beside the base case, and nine liquidity and credit measures with their change from the base | the six approved forecasts and the approved headroom table (`liquidity headroom`) |
| A discount rate and a long-term growth rate, five steps each | The value per share in that cell | the approved grid `value grid wacc-growth` |
| A gross margin and a sales growth, five steps each | The value per share in that cell | the approved grid `value grid margin-growth` |

The grids are sensitivities of the base case, not scenarios (D-097), so they stand apart from the scenario buttons. Only
the base case has a modelled value per share; the downside and the four stresses have none. The grids' values are at the
valuation date, 2026-09-27: each covers the rest of FY2026, the four years to FY2030 and a terminal value. The page
works out one thing itself: how far a grid's cell is from its base cell, in the cents shown. The middle cell must be the
approved value per share, or the tab is refused. Figures are written as in the approved reports, by the same function.
A measure that falls on the day a bond matures names the bond by its coupon.

Beside the scenario buttons the page says that only the base case passed the benchmark check (D-006). Under the measures
it says that every scenario assumes the bank credit line is not renewed when it expires in October 2030. No share price
is shown, and the modelled value is compared with none (H3).

The axis of every chart includes zero. The base case is drawn first, so it keeps its colour in every scenario. The two
colours were measured with a script for people who see colours differently: their distance is 26.6 on a light background
and 27.5 on a dark one, where 8 is needed. Orange on white has a contrast of 2.9, a little under the 3 asked for; the
same figures stand in the table below the charts.

![The app page's Hershey case](images/app_page_case.png)

## 32. Decision committee and reporting (M5; Codex AAE; D-177)

The committee's opinions are drafted in the session, never by code: Claude drafts the credit officer, equity analyst
and treasury opinions, and Codex, a different model, drafts the independent validator's before seeing them. Every
figure is a typed reference to a logged result, and Guohuan signs off each exact pack. The checker comes first.

### 32.1 The exact claim check (slice 1a; Codex AAF; D-178)

`aegis deliver check` now proves where each figure sits, not only that its text appears somewhere (L132, closed). It
renders the template again from the values it reads back from the log, Sources section included, through the same
function `build` uses, and requires the draft to equal that rendering character for character; the first difference
is reported by line and column. Every pinned entry must be one `build` could have quoted: the figure's command, the
deliverable's company and the figure's cutoff, made from clean code (unless the manifest records `allow_dirty`) and,
for an evidence line, exit code 0. One rule (`unusable`) serves both `sources` and the check, so the two cannot
drift; a shown valuation is read through its start line. The figures of one command at one cutoff must pin one
entry, as `build` pins them, and the manifest's list of entries must be the one its figures imply. So two figures
swapped, two values swapped, or an entry from another company, command or cutoff is caught even when the manifest
was edited to match. Before, a swap with the text hash updated passed (D-177).

A pinned entry need not be the latest (Codex AAF1 C): a later run of a cited command leaves an approved deliverable
checkable, and the command prints it as a note, not a problem. The approved credit memo shows one such note:
`liquidity headroom` was run again for the stress demo (slice 10d), and the memo's 17 figures from it read the same
from the newer entry, which only adds the changes the stress demo quotes. A draft built in slice 10b, before figures
had their own cutoffs, has no Cutoff column in its Sources section and no cutoffs in its manifest; the check renders
it in that layout, so the approved credit memo checks exactly as it was approved.

### 32.2 The committee record and its check (slice 1b-i; Codex AAG; D-179)

A committee pack is a folder: `record.json`, each role's opinion as written (`<role>.src.md`) and as rendered
(`<role>.md`), and, once Guohuan signs it off, `approval.json`. The record names the company, the cutoff, the
decision (approve, approve with conditions, or decline, with its text), the deliverables the opinions quote, each
pinned by the SHA-256 of its manifest, the four roles (credit officer, equity analyst, treasury, independent
validator), each with its author, stance (support, support with conditions, oppose, withhold), conditions and the
SHA-256 of its rendered opinion, the dissent, and the stamp's fields, reserved for slice 1b-ii. `aegis committee
check --folder` refuses a pack unless:

- every figure an opinion quotes, written `{{memo.key}}`, is a figure of a pinned deliverable whose manifest is the
  pinned one, whose company and cutoff are the record's, and which passes its own exact check (§32.1); the figure
  is read from that manifest, never from the latest run, and the rendered opinion equals its source rendered from
  them, so no number is added by the committee and none can move (Codex AAG4);
- the source types no other number: digits may appear only in quotes and references (decisions, limitations,
  sections, forms and frozen assumption sets);
- every paragraph and list item starts with exactly one label, **Fact.**, **Assumption.** or **Judgment.**; a
  statement mixing two is refused, so mixed claims are split. A Fact cites a decision or a limitation, and an
  Assumption a frozen assumption set or a decision; every cited id must be recorded. A quoted figure alone does not
  make a Fact (Codex AAG2);
- the four roles appear once each, conditions belong to support with conditions only, and the validator's author
  drafted no other opinion (D-177);
- the dissent names exactly the roles that oppose, withhold, have a condition not met, or support a decision to
  decline, each with a reason (Codex AAG3), and the pack holds no file the record does not name.

Guohuan's approval is kept apart from the record (Codex AAG3): `approval.json` gives who and when and the SHA-256 of
the pack, computed over every file's path and SHA-256 with the approval left out. Any edit voids it, including an edit
whose new hash is written into the record, and only Guohuan's approval counts. The labels are checked for form and
sources, not for truth (L133). A pack is final once it checks with no problems, its stamp included (§32.3), and
Guohuan's approval holds for it.

### 32.3 The stamp (slice 1b-ii; Codex AAH; D-180)

Every draft built from slice 1b-ii on, and every rendered opinion, opens with one line written by code, never by a
template (Codex AAH1), for example:

`*Stamp v1: built 2026-12-17 (UTC); filing basis as_of:2026-11-27, as_of:2026-11-28; as of 2026-11-28; source
cutoffs 2026-11-27, 2026-11-28.*`

It gives the stamp's version, the UTC date built, the filing basis of the figures, the cutoff and the distinct
cutoffs of the figures (the valuation report reads its comps at their 2026-11-27 price date). The run log records no
filing basis, so the basis comes from each command's source policy (Codex AAH2): Hershey's `credit`, `liquidity` and
`value` commands read the filings accepted by each figure's cutoff (`as_of:D`, §4.1), and `treasury leverage` reads
each issuer's own 10-K as filed (M4). A command without a policy is refused, never guessed. The manifest (for a
pack, the record) stores the stamp, and the check recomputes every field from the figures and requires the draft's
first line to be that stamp. The build date must fall on or after the latest run log entry the draft rests on and
on or before the day of the check, in UTC: the log bounds the build date, it does not prove it (L134).

For a pack, the stamp is recomputed from every pinned source's figures, its build date must fall on or after each
source's latest entry and each source's own build date, and every rendered opinion opens with it. Guohuan's approval
must be dated between the pack's build and the day of the check. A pack is final when it checks with no problems and
the approval holds for it (Codex AAH4).

Only the three approved M3 drafts (D-122) may lack a stamp. They are pinned by the SHA-256 of their manifests and
check in their own layout, with a note; any other draft without a stamp is refused, so stripping a newer draft's
stamp is caught (Codex AAH3). A verified M3 draft may still be a source of a stamped pack.

### 32.4 The outcome rule, the sign-off and the decision log (slice 2a-i; Codex AAI and AAJ; D-181, D-182)

The outcome follows the stances by a rule the check enforces (Codex AAI2, AAJ1). The credit officer's or the
validator's opposition forces a decline. Four unconditional supports give an approval, and only an approval. Any other
mix allows an approval with conditions or a decline. Each reservation has an id, and one role may raise several: each
condition of a support with conditions, and each reservation an opposition names. An approval with conditions lists
conditions that together answer every reservation. Each answers at least one, states the remedy and an explicit pass
criterion, and gives a test that quotes a figure of a pinned source or an `aegis` command line that the command
line's own parser accepts. The check does not run the test or prove the condition met (L135).

The record's own text (the decision, its conditions, the reservations and the dissent) types no figure, as the
opinions do not: a figure is a quote of a pinned source that checks. Inside a test's command line only the record's
CIK, after `--cik`, and ISO dates are exempt; a threshold stays a quoted figure (Codex AAJ2).

A role that withholds blocks sign-off until its stance is resolved, so silence cannot produce approval: while a role
withholds, the check says the pack is not final and voids any approval.

Guohuan signs off with `aegis committee approve --folder <pack> --pack <SHA-256>`, giving the full hash of the pack
reviewed. The command checks the pack afresh and writes `approval.json` (Guohuan, the UTC date, the hash) only when
the pack has no problem, no role withholds, the hash is the pack's current one in full and no approval exists;
otherwise it writes nothing and says why (Codex AAI4, AAJ3). Only Guohuan runs it.

`aegis committee log --folder <pack>` records a final pack's decision as one evidence line in the run log, "committee
decision": its inputs are the record and the approval by SHA-256, its result the outcome, text, conditions, stances,
reservations, dissent, pack hash, approver, approval date and build date. It refuses a pack that is not final, code
that is not clean and a second line for the same pack, so the final memo and valuation report (slice 2a-ii) quote one
decision of one exact pack (Codex AAI5, AAJ4).

### 32.5 The hold case and its note (slice 2a-ii; Codex AAK; D-183)

The committee decides whether to hold the simulated credit exposure that the pinned generator of §29.1 gives Hershey
(D-181). `aegis portfolio hold --cik 47111 --as-of 2026-11-28 --log outputs/run_log.jsonl` logs it as one evidence
line apart from the M4 book: every facility type in a fixed order with a held flag; for a held one, its commitment,
funded and undrawn amounts and its maturity bucket; the totals with funded and undrawn apart; the basis, the G4 note
and the configuration's hash. The command refuses any configuration but the approved one. The amounts depend on the
generator alone, so the cutoff only dates the case, and the M4 book, its watchlist and the G4 count are unchanged.
For CIK 47111 the generator draws one bond holding: USD 15.7m funded, nothing undrawn, maturing in one to three years.

The stamp's basis policy gives "portfolio hold" the basis "simulated, no filing", since its figures rest on no
filing; "portfolio exposures", the M4 book, has none, so no deliverable can quote the book (Codex AAK2, AAK5).
`aegis deliver exposure --cik 47111 --as-of 2026-11-28` builds the exposure note from that line, the source the
committee's opinions quote. It is stamped, built and exactly checked like the other kinds, and every statement of its
template carries a label with the source its label needs, checked by a test with the committee's rules; the exposure
itself is labelled an Assumption, a simulation (Codex AAK3). Its size is a draw, unrelated to Hershey's balance sheet
(L128, L136).

### 32.6 The final memo (slice 2a-iii-a; Codex AAL; D-184)

The final credit memo is built from a signed pack, never from the latest runs: `aegis deliver final-memo --pack
docs/committee/hsy/2026-11-28`, once Guohuan has signed the pack and its decision is logged (slice 2c). The build and
`aegis deliver check` both prove the chain from the pack to the final. The pack checks and is final, and its approval
is for it as it is now. Exactly one usable "committee decision" entry is logged for its hash, from its record and
approval as they are now, and that entry's result is the decision the record and approval give. The source the
record pins as "memo" is a credit memo. Every figure of the approved M3 memo is then read from the exact entry that
draft pins for its command and cutoff, never a newer one, so the final shows the numbers the committee reviewed.

The template is the M3 template plus a listed set of edits that a test reverses to the M3 template byte for byte. The
draft-only title, opening and closing are replaced. Every prose statement gets a label, and where the M3 text states a
fact without a source, the decision that grounds it is cited. The two modelled tables get a caption labelled
Assumption, and a section reports the decision. Its outcome, its sign-off and each member's stance are figures of the
decision entry, listed under Sources, with the basis "committee record, no filing" in the stamp. The decision's own
text, its conditions with the reservations they answer, the reservations and the dissent are written by code from the
same entry. Each figure they quote becomes a figure of the final, read from the entry its pinned source pins and
listed under Sources, so the stamp carries its basis and cutoff too, and it must show what that source showed the
committee. Every prose statement passes the committee's label rule (§32.2). The section says that Guohuan's sign-off
covers the decision on a simulated exposure only and endorses no valuation (L136, L137).

### 32.7 The final valuation report (slice 2a-iii-b; Codex AAM; D-185)

`aegis deliver final-valuation --pack docs/committee/hsy/2026-11-28` builds the final valuation report from the same
signed pack, on the machinery of §32.6. Its build and `aegis deliver check` prove the same chain, here to the source
the record pins as "valuation", which must be a valuation report. Every figure of the approved M3 report is read from
the exact entry that draft pins for its command and cutoff, so the comps keep their own price date, 2026-11-27, a day
before the cutoff (L108). A figure the decision quotes from the comps is read from the same entry, and the stamp lists
both cutoffs.

The template is the M3 valuation template plus listed edits that a test reverses byte for byte. The cost of capital
and bridge tables get a caption labelled Assumption, and the FCFF, grid and quartile captions are labelled Assumption
with the decisions behind them cited. The observed close is a Fact (D-099, L101), set apart from the base value rolled
to its date and the growth and margin shifts it implies, an Assumption (D-101). Where Hershey trades is a Fact
(D-109), the peer quartiles an Assumption, and the note that the comps are never blended a Judgment (L106). The
decision section is the memo's, except that the sign-off is said to endorse no valuation, this one included, and to
make nothing in the report a recommendation or a price target.

A final lists one entry per command and cutoff, its draft's entries pinned first. A decision that quotes a figure
whose source pins another entry for the same command and cutoff is refused, and the refusal names both entries
(L138).

### 32.8 The Hershey pack (slice 2b; Codex AAN; D-186, D-187)

Slice 2b builds the pack the committee decides on, in two parts (D-186). In 2b-i the evidence is fixed first:
Hershey's standalone hold case is logged in the run log from clean code, and its exposure note is built from that
entry, reviewed by Guohuan and copied unchanged to `docs/deliverables/hsy/2026-11-28/exposure_note/` (D-187; run log
entry 7e3e1f71d31b, 21 figures). In 2b-ii, Claude writes and fixes the credit officer's, the equity analyst's and
treasury's opinions, their SHA-256s logged in DECISIONS.md, before Codex writes the validator's opinion blind, and
neither sees the other's opinions or stances until all four are fixed. Before the record is checked, `aegis committee
check` gains the finals' pin checks: for each final separately, a quote in the decision text, a condition, a
reservation or a dissent whose entry clashes with one that final pins, or with another quote's, is a problem, so a
pack that checks can always be finalised (L138). Guohuan then reviews the pack and runs the approve line; slice 2c
logs the decision and builds both finals.

The guard is built (slice 2b-ii-a; Codex AAO; D-188). The finals' pinning is one function, used both by the build and
by `final.clashes`, which `committee.check` runs whenever every source holds and the decision is well formed. It runs
the pins of each final whose draft the record pins on the decision the record states, before any sign-off, and
reports each refusal as a problem, so `committee approve` and `committee log` refuse the pack too, from the command
line or from Python. The check's result names the finals the pack can produce, and `aegis committee check` prints
them; the Hershey pack must name both before Guohuan signs.

The pack is signed (slice 2b-ii-b; Codex AAP; D-189 to D-191). Claude fixed the credit officer's, the equity analyst's
and treasury's opinions by SHA-256 in D-189, logged before Codex was asked for the validator's and committed before
Codex wrote it, blind, into the pack folder, fixing it by its own SHA-256. The credit officer and the validator
support with conditions, the equity analyst and treasury without, so the rule allowed an approval with conditions or a
decline; Claude, as chair, wrote the approval with three conditions, one per reservation. The check names both finals,
and Guohuan signed the exact pack with `aegis committee approve`. A test pins the signed pack: the three opinions'
hashes against D-189, every rendering, the stances, the outcome, the guard and the approval's hash. The validator is
independent of the other opinions, not of the method (L139), and nothing schedules the conditions' tests (L140).

The decision is logged (slice 2c; D-192): `aegis committee log` wrote it from the committed pack as run log entry
05ef8dfc2440. Inside a final, a condition reads as one sentence: the record's full stops are dropped within it, and
its pass criterion starts lower-case unless an acronym or a code leads; the words are the record's.

Both finals are approved (slice 2c; D-193): built from clean code on the signed pack and its logged decision, each
checks with 0 problems, and Guohuan approved them for `docs/deliverables/hsy/2026-11-28/` (`final_credit_memo/`,
`final_valuation_report/`; the second is not in the public copy, D-245). A test pins each to its manifest, the pack, the
decision and its approved draft. M5 increment 2 is complete.

## 33. The case studies (M5 increment 3; Codex AAQ; D-194)

Fluor, the one issuer on the M4 watchlist, and Apple, the one off it, at the depth M4 built (D-177): a case study per
issuer, a committee pack on its simulated exposure, and a final case study with the logged decision, an unresolved
withhold blocking it (D-181).

### 33.1 The case-study kind (slice 3a-i; Codex AAR; D-195)

`aegis deliver case-study` quotes only the issuer's rows of the treasury table, the monitor watchlist and the
simulated book, at the cutoff. Those entries are universe-wide, logged once under Hershey's CIK (L141), so the core
lets them serve any issuer they hold rows for, and requires every figure from them to select its rows by that
issuer's CIK; only the gate's status and message and the book's G4 note and configuration hash are exempt. The
watchlist exited 2 because its gate released (D-164): that exit, and no other non-zero one, is quotable, and the
case study states it. The watchlist quoted must be the one the book pins. Figures: the seven signals with their
states and reasons, the watch flag, seven treasury figures for the fiscal year of the issuer's latest filing in the
watchlist, the prior year's revenue from the S7 row, and each simulated facility with the issuer's totals, summed
from its own facilities. A fixed section says what the case cannot say: no forecast, covenant test, liquidity
schedule or valuation, so it rates and recommends nothing. The manifest records the fiscal year end and the
facilities that fix the template; `check` rebuilds it from them and rechecks both against the entries.

### 33.2 The final case study (slice 3a-ii; D-196)

`aegis deliver final-case-study --pack <folder>` builds a signed pack's final on one issuer's approved case study,
by the chain the Hershey finals prove: the pack is final, its decision is logged once, every figure is read from the
entry the approved case study pins, and the decision is listed under Sources and stamped. Its template is the case
study's own, fixed by the CIK, fiscal year end and facilities the case study's manifest records, plus three edits
that reverse byte for byte: the title, the opening's first words, and the closing judgment, replaced by the decision's
section. That section says the exposure is the one the generator gives the issuer in the M4 book, and that the
sign-off rates, recommends and endorses nothing. The record names the case study's source `case`, so quotes read
`{{case.key}}`. A withhold blocks the sign-off, so it blocks the final too (D-181).

## 34. The executive presentation (M5 increment 4; Codex AAV; D-205)

Markdown slides that quote only approved deliverables, never the run log, so every figure has one source of truth
(AAV1). A deck is a spec: a template, its sources and its finality claims.

### 34.1 The presentation kind (slice 4a; D-206)

Each source is a folder bound to its issuer (CIK), its deliverable kind and its approved manifest's SHA-256, and it
must pass its own exact check; a swapped issuer, a swapped kind, an altered manifest or an altered text is refused,
and quotes read `{{name.key}}`. Each claim that a committee pack is or is not final is checked against `aegis
committee check`, so no unsigned pack can be called final and no signed one unsigned. The template follows the
committee's rules: every statement labelled (a Fact cites a decision or limitation), no typed number, every cited id
recorded. Slides are split by a rule line and checked one by one: a slide that quotes a simulated figure carries
`SIMULATED`, and one that quotes an M4 universe-wide entry carries `G4 failed` (L144). The stamp is derived from all
the sources' figures, their bases and cutoffs, so an earlier cutoff such as the comps' cannot be left out. `check`
rebuilds the deck and compares its sources, claims, stamp, figures and text exactly.

### 34.2 The M5 deck (slice 4b; D-207)

`presentation.M5` fixes the deck: the four approved deliverables it quotes (Hershey's final credit memo and final
valuation report, Apple's final case study and Fluor's case study, each bound by issuer, kind and manifest hash),
its finality claims (Hershey and Apple final, Fluor not), and eight slides. `aegis deliver presentation --as-of
2026-11-28` builds it into a timestamped draft folder; any other cutoff is refused. `aegis deliver check` re-checks
the deck: each source's own exact check against the run log, each pack's check, the stamp and the text.

### 34.3 The approved deck (D-208)

Guohuan approved the deck built from clean commit 344e77a; it sits unchanged in
`docs/deliverables/m5/2026-11-28/presentation/`, which is not in the public copy, because the deck shows a share price
(D-245). Like every approved deliverable, it is re-checked, not rebuilt: `aegis deliver check` re-runs each source's
exact check and each pack's check, and compares the stamp and text.

## 35. The G5 review (M5 item 5; Codex AAW; D-209)

As G4's: one clean commit, every check re-run and recorded in GATES, Claude's provisional review criterion by
criterion, Codex's review, then Guohuan's verdict. "Every report" includes Hershey's approved stress demo, which has
no stamp or labels and which three signed opinions quote, so G5 waits for a stamped, labelled stress report.

### 35.1 The stress report (slice 5a; Codex AAX; D-210)

`aegis.deliver.stress_report` issues the approved stress demo stamped and labelled: its template with listed edits,
undone exactly, built from exactly the entries the demo's manifest pins, that manifest bound by its SHA-256. It is not
a committee final: the demo pins a later liquidity headroom entry than the memo, and a final quotes one entry per
command and cutoff (L138), so a final would make the signed Hershey pack fail its check. The report says so, and that
the two entries agree on every figure the memo quotes. `aegis deliver stress-report` builds it into a draft folder;
`aegis deliver check` re-checks it against the demo's pins. Guohuan approved the report built from clean commit
f51f303; it sits unchanged in `docs/deliverables/hsy/2026-11-28/stress_report/` (D-211).

## 36. Release screening (M6 increment 1; Codex BAJ; D-233)

Nothing is published by default. `configs/release.toml` gives every file git tracks or would add one decision, with its
source and the reason: *ship*, *hold* (not published until the reason is settled) or *private* (never). An exact path
decides for its file; otherwise exactly one pattern must match. Code, tests and data are covered by folder; each
document has a rule of its own, so a new one stops the check until somebody decides.

`aegis release check` lists the held and private files and fails on: a file with no rule or with two; a ship rule that
matches no file; a link; a home folder, email address, agent id, key or the name of another private project in the text
or the name of a file that ships or is held (a hold ends one day); a locally typed closing price in one that ships (only
where the local price input exists); a file that is not text, unless its rule gives the SHA-256 of the bytes a person
reviewed. It prints the file, the line and the kind of finding, never the text. The tests run it on this repository.

`--final` is the check before an export. It also fails while any file is on hold, so nothing is exported by leaving held
files out: several of them were needed for the commands to run. It needs the local price input whose SHA-256 the rules
name, so that no typed price is missing from the search. Only a final check without a problem gives the list of files
to export, and the check runs again on the exported folder (Codex BAJ2, BAJ5, BAJ6).

The terms behind each source, with the pages read, are in `docs/RELEASE_SOURCES.md`.

### 36.1 The export and the public history (M6 increment 8; D-245, D-247, D-248)

`aegis release export --out <new folder>` makes the public copy, in this order:

1. It needs a clean checkout, so that one saved version names every file, and the local price input.
2. It runs the final check. With a problem it copies nothing and ends with exit code 2.
3. It copies the files that ship into a new folder outside the checkout: the same bytes, and the permission to run a
   file as a program where it has one.
4. It compares that folder with what git saved for the version: the same files, bytes and permissions. The rules alone
   could not tell, because a file too many or too few can still match a rule for a whole folder (Codex BBG1). It asks
   git and not the checkout, so a file that changed meanwhile is found.
5. It checks the folder by the same rules again, so that the search for private details and typed closes also runs on
   what was written. A folder that cannot be read stops the command.

It prints the version. The commit made from the folder names it, because the private history is not copied: its commits
carry a personal email. A later version is exported into another new folder. Its files then take the place of those in
the release's folder, and they become one more commit, which names its version too (D-246).

**An earlier version stays readable (D-248).** Git keeps every commit, so what a later one takes out can still be read
in the earlier one. When a private repository becomes public, its whole history does, and so do the logs of its test
runs. A forced rewrite is no safe repair: GitHub says that an old commit can still be opened by its number, and its
support removes only sensitive data such as passwords. So:

- The first upload, `fc70217`, was a trial in a private repository. It holds wording on a private part that Guohuan had
  taken out after it (D-246). No public version is built on it: the public repository is made anew from the release
  version and starts with that one clean commit. The trial has another name now and stays private (Guohuan, D-248,
  D-250).
- If something has to be taken out after an upload, one more commit does not repair it. The repository is made anew.
- Before a repository is made public, everything that can be reached in it is searched, not only the newest commit: every
  commit with its author, message and tags; the summary, log and files of every run; and any release, issue or pull
  request (Codex BBH2). The search is for private files, private details, typed closes and wording that was taken out.
  It is a condition of gate G6. `aegis release check` reads one version of the files, so it cannot see this (L167).
- The approval to publish (H8) names the exact commit and GitHub's own id for the repository, because the trial has had
  the same name.
- Since 2026-12-26 the repository is public, so every upload is public at once (D-251). A later commit is therefore made
  on the owner's computer first. The export with its final check, the tests, and a search of the commit with its author
  and message come before the upload. Guohuan then approves the exact commit, GitHub's id of the repository and the list
  of changed files. The run on GitHub and the search of the whole repository come right after it. A failed run can be
  repaired with one more commit; a detail that was shown cannot be taken back (Codex BBJ3).
- If such a commit only makes the evidence clearer, gate G6 stays closed after a review of the difference, once the checks
  above hold. A change of a criterion, the verdict, a calculation or what is published opens it again (Codex BBI6, D-252).

### 36.2 Share prices (H3; D-245)

Guohuan decided on 2026-12-25 to publish no share price. Four documents show Hershey's typed close and are private:
the valuation report, its final, the presentation, and the equity analyst's opinion in the committee pack. The draft
of that opinion holds no price but compares it with the value in words, so it is private too. DECISIONS, GATES,
LIMITATIONS, ROADMAP and this document held numbers from which a close could be worked out: the gap between the value
and the close, the shifts that the reverse DCF solved, every trading multiple, and what the multiples imply a share.
They are taken out, in DECISIONS and GATES with words in square brackets in their place.

The release check knows a close only as the number itself. A private test looks for the numbers that rest on one. It
takes them from the run log, from every result that read a typed close, and works out the gaps itself. It knows them in
points, percent, dollars, as a multiple and as a plain decimal, each rounded in the usual ways, and reads every text file
that ships except the SEC's own figures and the test fixtures. A number that is equal by chance must be read and noted
once. The test needs the run log and the price file, so it runs only on the owner's computer (L166).

## 37. M4 on design v2 (M6 increment 2; Codex BAN; D-237)

Design v1's treasury table, simulated book and Power BI export stay as they were logged. With `--design v2` the same
three commands build the same outputs on design v2's issuers. No rule, concept map or exposure setting changes: a
difference between the two designs comes from which issuers are in, and from the proxy marks fixed in D-218.

### 37.1 What is read

Nothing is judged again. `aegis.universe.rebuild` reads design v2's one recount from the run log, pinned by its entry id
and its result's hash, and the gate round that it repeated (round 8). It refuses to go on unless:

- every file the recount read still has the SHA-256 it logged: the ranked list and its approval, defects, reviews, the
  taxonomy manifest, the concept map, the issuer rows, the two QA tables, the register of groups, the monitor rules, the
  gate round and every filing. A file named on the command line is held to the same hash. Only M1's database may differ
  (its US rates were replaced in D-236): just the Hershey check reads it. That check runs again on the recount's history
  date and must give the recount's 16 results, figure by figure;
- the monitor policy is the same;
- the issuers of the recount are exactly the ones round 8 admitted or cleared, and those that count are among them;
- each issuer's three filings have the hashes round 8 recorded;
- the 10-Ks chosen now are the ones the recount read, newest first, with the same acceptance times and the same first
  usable close, and the third is the remaining one that round 8 judged.

### 37.2 Logged once

The table, the book and the export are logged once each, in the project's own run log and under the recount's lock.
Every line of the log is checked first (§20.3). All three come from one clean commit, one cutoff and the same recount;
the export takes exactly the logged table and the logged book. An output that is already logged is named, and nothing
runs. Two entries of one kind, an entry from another recount, date or commit, or one from a checkout with changes stop
every further run.

The table is written and logged only after the Hershey check has passed. A run that stops before its log line leaves no
entry, only files. The next run builds the output again, keeps files that are the same byte for byte, and refuses to
write over any that differ. The export is built in a temporary folder of its own and moved into place whole.

Without `--log` a command logs nothing. It is a trial, or it makes a lost file again: once an output is logged, the
command writes no file unless its result is the logged one, and the export's manifest has the logged SHA-256. The
table's unrounded figures are compared as numbers and everything else as it stands; the file is then written from the
logged rows, so it comes back byte for byte (D-238, Codex BAR2).

### 37.3 Counted, and only admitted

Three facts about an issuer stay apart: it was admitted (its filings passed the gate), the monitor could assess it
(eligible), and it counts for G4 (the recount's list). All 46 admitted issuers are in the outputs; 23 of them count. An
eligible issuer may still not count, when it belongs to the same business as a counted one (§26.8). Hershey is a
reference and never counts.

The logged table lists every issuer with its mark. The book has a second set of totals: counted, admitted but not
counted, and all. Issuers, facilities, commitment, funded and undrawn each add up to the same totals as the split by
watch state. A simulated facility depends only on the issuer's CIK and the pinned configuration, so an issuer in both
designs has the same facilities and amounts in both books.

### 37.4 The G4 note

The note says where G4 stood for the design of the universe. It is written into the logged book, and the export and the
app take it from there, so an export can never carry the note of another design. v1's stays "G4 failed (D-164) ...".
v2's is "G4 passed under amended design v2 (D-231) after failing twice under v1 (D-164, D-217) ...". Both end with
"simulated book, not a gate result".

### 37.5 What was logged (D-238)

The three outputs were logged on 2026-12-24 from clean commit fca9836, at the cutoff 2026-11-28:

| Output | Run log entry | Result | Content |
|---|---|---|---|
| Treasury table | d905f8c5d8b6 | 678a9b6a9d37 | 4,096 rows from 138 10-Ks |
| Simulated book | 52e16bb7fee5 | b19d6f9b2c9a | 76 facilities |
| Power BI export | bf47b543c90a | b3f52e678891 | nine tables, each in two formats |

1,654 of the 4,096 table values are unavailable, about the same share as in v1 (747 of 1,871). The simulated book holds
USD 7,440.2m funded and USD 5,762.3m undrawn; the 23 issuers that count hold USD 3,730.5m and USD 3,302.4m of it.

The 21 issuers of v1 are all in v2. Each of their 1,871 rows gives the same value, and 11 `proxy` marks differ, for
Walmart, Quanta and HCA (D-218). Their 36 simulated facilities are the same. A test compares both logged tables.

One figure of the logged table, Tenet's cash at the end of 2024, is written `3019000000.000` where a run today writes
`3019000000`. The number is the same. Its 10-K tags the amount twice, and the reader then took facts in no fixed order
(§25.1, L159).

## 38. The public case (M6 increment 3; Codex BAT, BAU; D-239, D-240)

`aegis reproduce` rebuilds Hershey's case from files that git holds, without a key or a connection, and compares every
result with the approved one by a canonical checksum (§38.3). It takes about ten seconds.

### 38.1 The public files

`data/public/hsy/` holds four input files. Two are whole: the SEC's company facts for Hershey (as downloaded on
2026-11-25, the file the approved runs read) and Treasury's HQM file. Two are cut:

- the SEC's list of Hershey's filings, to its 10-K and 10-Q rows with their amendments, and the five columns the loader
  reads;
- the Board's H.15 file, to DGS2, DGS5, DGS10 and DFF from 2026-10-01 on. Each line kept is unchanged. The whole file
  also holds rates of other publishers, so it is not passed on.

`MANIFEST.json` gives for each file its address, time, size, the SHA-256 of the file and of its original, and what was
cut. `scripts/make_public_case.py` makes all of them from the raw files; where those are present, a test makes them again
and compares every byte.

`data/public/forecasts/` holds the six approved forecasts, byte for byte as the approved runs wrote them (D-240). The
same script copies them, after every file of the run's folder matched the hash in its run record. `data/public/` also
holds the copy of the monitor's export that the app page reads (§31.1). `aegis reproduce` does not need that copy.

### 38.2 The approved log lines

`data/public/run_log_extract.jsonl` holds the 22 entries behind the reports and the case in 26 lines of the run log, a
started line with its finished one. 25 lines are unchanged. A started or evidence line must match its own id, and every
result its own hash; a finished line's id is that of its started line, so of a finished line only the result is covered
(L92). Three entries are left out because they hold Hershey's typed close (H3): the comparables and the two reverse
DCFs.

One line, the treasury table 367792fa4043, held the path of a temporary folder. The folder is cut from two places, which
`CHECKSUMS.json` names. The id of that line cannot be worked out again, so only its result is compared with its hash,
and the approved reports that cite it hold the same hash. Every other command still refuses the line.

The extract is a selection and does not show what else was logged. A hash that stands beside its own text shows only
that the two belong together. What ties a line to an approval is that the approved reports hold the same entry ids and
result hashes, and that the code names the SHA-256 of the index and of the manifest, so the list of what must come out
changes only together with the code. No command can write anywhere in `data/public`: the log's writer refuses it.

### 38.3 What must come out

`data/public/CHECKSUMS.json` lists 15 results and 6 forecasts with their checksums, and which entries each report needs,
directly or through its sources. That list is made by recording what each report's check reads, and the command
compares it again. The index must name the whole case: a missing forecast, result or report is a problem. The checksum
of a result is worked out again from the approved line, and that of a forecast from its published file, whose SHA-256
the index gives too. The approved lines name the six runs but do not hold their forecasts, so that a file is the
approved one rests on this project's word: it was copied after every file in its run folder matched the run record.

Two runs never agree in every byte, because a run id holds its time. A result is therefore compared by a **canonical
checksum**, the SHA-256 of its sorted JSON after these steps and no others:

| What | How it is compared |
|---|---|
| Run id | its content part only (the last 12 characters); in the one field that names a run's folder, the folder in front of it is dropped |
| Measured number | with ten significant digits, because another machine may differ in the last ones |
| Dollar amount in three places of the quarterly liquidity result (yearly comparison, checkpoints, quarterly forecast), and in the forecasts | also: below a tenth of a cent counts as zero |
| `refused` of a grid; `finance_in_debt` of a lease | left out, because the log records them only since D-119; an approved line must be without them, and a new result must have them: no refused cell, and the flag as the lease's own checks say |
| Text, date, whole number, flag, missing value, exact decimal | as it stands |

So "the same" means the same canonical checksum, not the same bytes: a difference after the tenth digit is not seen.
Any difference that is seen is a failure. For a result and for a forecast alike the command says how many fields differ
and names the first three with both values.

### 38.4 The command

1. It needs a clean checkout, so that the commit names the code, and a new folder.
2. It checks the public files, the log lines and the index against their hashes, and that the index names the whole
   case. A problem ends it there.
3. It runs the real commands, one after the other: `build`, the base workbook and the five stress sets, the credit and
   liquidity commands, WACC, DCF, bridge and both grids. They use a database, run folders and a run log in the new
   folder. The five stress sets must end with exit code 2, as when they were approved (D-006).
4. It compares the 6 forecasts and 15 results.
5. It checks the reports and committee packs, reading every figure again from the approved lines. Seven reports and two
   packs can be checked. Five documents need the typed close, directly or through a source, and are named: the
   valuation report and its final, the final credit memo, the presentation and Hershey's committee pack.
6. It writes `report.json` with the checksums, the commit, the package versions and the platform. The exit code is 0 only
   if everything is the same and nothing is missing.

## 39. The workbook in native Excel (M6 increment 6; Codex BBC; D-243, D-249)

LibreOffice recalculates the workbook in the tests (§16.21). Excel is another program and calculates in its own way.
`aegis excel` compares what Excel itself stores.

1. **Two copies.** `prepare` compares the current verified run's workbook with its run record and copies it twice, byte
   for byte. For Hershey this is the run that the approved reports cite.
2. **What must come out is written first.** The engine runs on the approved set, and on the same set with one input
   changed. Its statements and its valve are stored with the time, before Excel opens a file. The command refuses a run
   made from other inputs, a run whose results the engine does not give again, a change outside the input's bounds, a
   change that raises a flag, and a listed number so near a rounding step that the screen could show either value.
3. **The change.** Revenue growth in FY2026, from 3.62% to 5%. It moves all three statements, and the new revenue can be
   checked by hand: 11,692.6 × 1.05 = 12,277.2 $m.
4. **What a person is asked to do in Excel.** Open the first copy, compare the seven listed cells and save it. Type the
   one change in the second copy, compare the cells again and save it. Excel stores the value it calculated beside each
   formula. What was done on 2026-12-25, and by whom, is in D-243.
5. **`check` does not trust the list.** It works the list out again from the run's own files, and stops if the stored
   one names another run, company or date, other results, another cell to change or other cells to read. It cannot work
   out the engine's values with the change, because it does not run the engine. Each of them must be the value that
   Excel stored, and that must be LibreOffice's. What nothing is compared with, such as the engine's debt table, is
   left out.
6. **What a saved file must show:**

| Part | Rule |
|---|---|
| Saved by | Microsoft Excel, no earlier than the time on the list |
| Formulas | the 4,411 of the original, compared token by token as in §16.21 |
| Typed values | those of the original, where TRUE is not 1; in the second copy also the one change |
| Number formats | those of the original, in every cell that holds something |
| Statements and valve, 452 cells | the engine's 448 values and 4 reported ones of the opening year, within VALIDATION §3 |
| Every formula cell, 4,411 | LibreOffice's value for the same file: amounts and ratios within VALIDATION §3; dates, counts and flags exactly |
| The seven listed cells | show the text on the list |

Only these 452 cells can be compared with the engine. Without the pinned LibreOffice nothing holds the other 3,959, so
the check is then incomplete and cannot pass.

**Result, 2026-12-25.** Both files pass in Excel 16.115.2 for Mac. The largest difference is 6.4e-12 $m against the
engine and 4.5e-11 against LibreOffice. In 315 formulas Excel wrote a number in another way, such as 1E-06 as 0.000001
and 0.0 as 0; the value is the same.

**The record** is `data/public/excel_check.json`. The same files, checked again against the same run and with the same
LibreOffice, give the same record, because it holds no time of its own. It names no person and no folder. The saved
files stay on this Mac, because Excel writes the account's name into them. A test builds the workbook, the list and the
engine's numbers again, and compares them with the record, together with the number formats of the seven cells. Numbers
that round to the same ten significant digits count as the same (§38.3); a value near a rounding step can still differ
on another machine (L160). If something changes, the test fails, and the check must be done again in Excel.

**What it does not show.** Two things rest on the files' own word: when the list was written, and that Excel saved them.
The files do not say who worked in Excel. Who did what is in D-243. No person has done the steps by hand; Guohuan waived
that for gate G6 (D-249, L164).
