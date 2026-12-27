# Financial data schema and source-provenance system

**Sections 1 to 5 are the first design (2026-11-25), with later corrections; section 6 says what was built.** The tables
that exist are defined in `src/aegis/store/schema.sql`. DuckDB, one database file rebuilt from raw snapshots.
The database is a derived artefact: deleting it loses nothing, and `aegis build` rebuilds it
deterministically.

## 1. Provenance chain (the core requirement)

```
memo / app number
  -> output registry entry      (report_id, placeholder, value_ref)
  -> metric or forecast row     (run_id, metric_id | line_item, period)
  -> model_run                  (assumption_set_id, data_as_of, map_version, code_version)
  -> std_financials row         (derivation, source_fact_ids[])
  -> fact rows                  (concept, unit, period, value, accession)
  -> filing                     (accession, form, filed_date, fiscal period)
  -> source_snapshot            (url, retrieved_at_utc, sha256, path)
```

`aegis.lineage.explain(value_ref)` walks this chain. A test fails if any number rendered in a
report or the app has no complete chain. Assumptions end the chain at an `assumption` row with its
`basis` and `source_ref`. Judgments end it at a named approver.

A `run_id` identifies a run but cannot explain an individual number (Codex review). So the headline
credit, liquidity and valuation outputs also write **dependency records** (`output_dependency`): each
output's direct operands (other outputs, `std_financials` rows, assumptions, price inputs,
overrides) and the calculation and definition version that combined them. M1–M3 start with the
headline outputs and widen coverage later. G1 and G3 require a reviewer to trace at least one credit,
one liquidity and one valuation output end to end.

## 2. Tables

Key: **PK** primary key, **FK** foreign key. Money is stored as `DECIMAL(38,6)` in the units
reported (XBRL facts are in units, not thousands). Engines convert to millions explicitly.

### Raw and reference layer

| Table | Columns | Notes |
|---|---|---|
| `source_snapshot` | **snapshot_id** (sha256), source, url, request_params, retrieved_at_utc, bytes, path, license_class, terms_ref | One row per downloaded file. The raw file is never edited; corrections go to `override`. |
| `entity` | **cik**, name, tickers, sic, fiscal_year_end_mmdd, state_or_country_inc, filer_category, reporting_currency | From SEC submissions. |
| `filing` | **accession**, cik FK, form, filed_date, accepted_at, period_of_report, fiscal_year, fiscal_period, is_amendment, snapshot_id FK | `filed_date` (or `accepted_at`) is the knowledge time used for point-in-time queries. |
| `fact` | **fact_id** (hash of natural key), cik, taxonomy, concept, unit, value, period_start (NULL for instants), period_end, duration_days, accession FK, form, filed_date, fy, fp, frame, dims_json (NULL = entity level), decimals, snapshot_id FK | **All vintages kept.** Natural key: (cik, taxonomy, concept, unit, period_start, period_end, dims_json, accession). |

### Standardisation layer

| Table | Columns | Notes |
|---|---|---|
| `line_item` | **line_item_id**, statement (IS/BS/CF/memo), name, sign_convention, parent_id, aggregation_rule, description | Canonical chart of accounts, about 60 lines. |
| `concept_map` | **map_id**, map_version, line_item_id FK, taxonomy, concept, priority, sign (+1/−1), valid_from_fy, valid_to_fy, cik (NULL = global, else company override), rationale | Versioned. A change creates a new `map_version`; old runs stay reproducible. |
| `std_financials` (view, materialised per run) | cik, line_item_id, period_start, period_end, fiscal_year, fiscal_period, value, basis, as_of, derivation (`reported` / `derived:<rule>` / `override:<id>`), source_fact_ids, map_version | `basis` ∈ as_first_reported, latest, as_of. |
| `override` | **override_id**, cik, line_item_id or concept, period_end, value, reason, citation (accession + section/page), author, approved_by, created_at | The only way to correct data. It never touches `fact`. Every override shows up in QA output and reports. |
| `debt_instrument` | **instrument_id**, cik, description, principal, currency, coupon_type (fixed/floating), coupon_or_spread, issue_date, maturity_date, seniority, secured, source_accession, source_ref, as_of | From instance documents (dimensional) or cited manual extraction. |
| `facility` | **facility_id**, cik, type (revolver/term_loan/cp_program), commitment, drawn, maturity_date, pricing, source (`credit_agreement:<accession>` or `illustrative:<approver>`), as_of | Illustrative facilities are flagged and labelled everywhere. |
| `covenant_def` | **covenant_id**, facility_id FK, metric_expr, operator, threshold, test_frequency, ebitda_definition_ref, source, notes | Definitions are data, not code. |

### Market and macro layer

| Table | Columns | Notes |
|---|---|---|
| `macro_series` | **series_id**, source, title, units, frequency, license_class, copyright_flag, attribution_text, snapshot_id | The allowlist is enforced on load: `copyright_flag = TRUE` rejects the series. |
| `macro_obs` | series_id FK, obs_date, value, realtime_start, realtime_end, snapshot_id | Keeps every capture of a value. As built, see below: the captures' times take the place of the real-time periods. |
| `price_input` (local only) | cik, price_date, close, currency, shares_basis, source_name, source_url_or_ref, recorded_by, recorded_at | Git-ignored. Analyst-supplied and dated (D-003). Built (D-099) as `data/local/price_input.csv`, header in `configs/price_input.example.csv`, read by `aegis value price`. |
| `universe_pool` (curated) | block, prelim_rank, cik, entity_name, sic_group, revenue, accession, status (pending / approved), approved_by, approved_on | `data/curated/universe_pool.csv` (D-132): candidates in the data sets' preliminary order, in blocks of 50; only approved rows may be downloaded. |
| `universe_ranked` (curated) | position, tier, cik, name, sic_group, revenue, concept, year_end, accession, status | `data/curated/universe_ranked.csv` (D-135): the frozen 70-name order written by `aegis universe rank --write`, with any exclusions found on verification. |
| `universe_approved` (curated) | file, sha256, approved_by, approved_on, decision | `data/curated/universe_approved.csv` (D-136): Guohuan's approval of the ranked list, by the file's SHA-256; `aegis universe xbrl-plan` refuses any other version. |
| `universe_defects` (curated) | accession, reason, confirmed_by, confirmed_on, decision | `data/curated/universe_defects.csv` (D-139): confirmed filing defects; a refused year of a listed filing is a failed year, any other refused year pauses its tier. |
| `universe_gate` round record (curated) | position, tier, cik, name, sic_group, verdict (admitted / fail / review / cleared), passing_years, blocking_inputs, first_blocking, counted | `data/curated/universe_gate/<round>.csv` with `<round>.manifest.json` (ranked list, approval, defects, reviews and taxonomy manifest hashes, code version, each held issuer's conflict set SHA-256, every zip's accession and SHA-256), written by `aegis universe gate --write` (D-139, D-145); a record, never read back. |
| `universe_groups` (curated) | parent_cik, parent_name, subsidiary_cik, subsidiary_name, accession, evidence | `data/curated/universe_groups.csv` (D-224, D-226): design v2's register of consolidated issuers, one row per pair, each citing a 10-K usable at the cutoff; used only when `universe_approved_v2.csv` holds its SHA-256. |
| `universe_reviews` (curated) | cik, name, conflict_set_sha256, conflicts, reason, package, prepared_by, prepared_on, status (pending / approved / rejected), approved_by, approved_on, decision | `data/curated/universe_reviews.csv` (Codex JJJ, D-145): one row per reconciliation package; only an `approved` row whose SHA-256 and count match the issuer's current conflict set, with a package naming both the SHA-256 and every conflict, clears the issuer. The three decision fields are filled exactly when the row is decided. |
| `treasury_concepts` (curated) | measure, rank, concept, statement (balance_sheet / income_statement / cash_flow / note), period (instant / duration), sign (positive / any), family, definition | `data/curated/treasury_concepts.csv` (D-149): the frozen issuer-neutral map of treasury measures; one measure per concept; approved by SHA-256 (pinned in `aegis.treasury.inputs`). |
| `treasury_issuer_rows` (curated) | candidate (`C<n>` of the audit package), cik, accessions (space-separated; the filings reviewed), measure, concepts (a sum joined by ' + '), use (direct / descriptive), reason | `data/curated/treasury_issuer_rows.csv`, pinned by SHA-256 in `aegis.treasury.inputs` (D-161); applied only to `unmapped` or `other_measure` statement gaps |
| `exposures` config (SIMULATED) | generator (algorithm, seed, currency, rounding, fallback), facilities.term_loan / revolver / bond (probability, amount_min, amount_max; revolver utilization_min, utilization_max), maturity.buckets | `configs/exposures.toml`, pinned by SHA-256 in `aegis.portfolio.exposures` (D-166); rows: simulated, basis, g4_note, config_sha256, cik, facility_id, facility, commitment, funded, undrawn, maturity_bucket, currency |
| `portfolio_exposures` (output, SIMULATED) | the exposure row fields, then name, position, tier, watch, watch_why | `aegis portfolio exposures --write` (D-167); one row per simulated facility; header first |
| `portfolio_exposure_totals` (output, SIMULATED) | simulated, basis, g4_note, config_sha256, watch (on / indeterminate / off / not assessed / all), issuers, facilities, commitment, funded, undrawn, currency | `aegis portfolio exposures --totals-write` (D-167); reconciled with the detail. Design v2's logged result also has `totals_by_count`: the same columns with count (counted / admitted, not counted / all) in place of watch (D-237) |
| Power BI star schema (output) | dim_issuer, dim_signal, dim_watch_state, dim_facility_type, dim_figure, fact_treasury, fact_signal, fact_watch, fact_exposure (SIMULATED), each as CSV and Parquet, plus manifest.json | `aegis export powerbi` (D-169, D-170); columns, keys and relationships in the generated [POWERBI.md](POWERBI.md). Design v1 in `outputs/powerbi`, design v2 in `outputs/powerbi_v2` (D-237). The app page reads design v2's public copy, `data/public/powerbi_v2`, with its one run log line in `data/public/powerbi_v2_log.jsonl` (D-241) |
| `monitor_rules` (curated) | signal, dimension, anchor, test, threshold, unit, inputs, clears_when, meaning | The monitor's seven frozen signal rules (S1-S7): `inputs` are `tool:figure@latest\|prior` from slices 4b-4e, `threshold` one number (two for `below_either`); its SHA-256 and the code constants are pinned by one policy hash (D-156). |
| `monitor watchlist` CSV (output) | position, tier, cik, name, counted, reference, accession, prior_accession, watch, watch_why, signal, dimension, anchor, state, inputs, values, proxy, bound, why | One row per admitted issuer and signal, ranked watchlist first, then fired dimensions, then position; Hershey last as a reference (`reference` yes, never counted). `values` are unrounded in the rule's input order; `bound` names each input that is only a bound (it can fire the signal, never clear it; D-157). An issuer with no usable 10-K has one row with no signal. (D-158) |
| treasury inputs (output, `--write`) | cik, name, accession, accepted, usable_from, fiscal_year_end, staleness_days, map_sha256, measure, offset, start, end, status, value, concept, decimals, caption, detail | One row per issuer, measure and presented period (offset 0 = the latest fiscal year); value as tagged in USD; status as METHODOLOGY §27.1. Not committed. |
| treasury funding (output, `--write`) | cik, name, accession, fiscal_year_end, map_sha256, stress, figure, value, available, proxy, source, why | One row per issuer and figure (dso, dio, dpo, ccc, dso_less_dpo, debt_due_12m, capex, cfo, dividends, usable_cash, cash_upper_bound, need before/after dividends, shortfall and coverage before/after, upper-bound shortfalls); USD, days for the cycle, a ratio for coverage; METHODOLOGY §27.2 (D-150). Not committed. |
| treasury rates (output, `--write`) | cik, name, accession, fiscal_year_end, map_sha256, label, figure, bucket, overlap, scope, value, available, proxy, source, why | One row per issuer and figure (rollover, current_maturities, refinancing, floating_outside, interest_expense, operating_income, usable_cash, cover_base, and per shock +100bp/+200bp/+300bp/-100bp: change, interest, cover, cash_offset), then `info_<concept>` rows for tagged variable-rate shares; USD, a ratio for cover, a fraction for shares; METHODOLOGY §27.3 (D-151). Not committed. |
| treasury FX (output, `--write`) | cik, name, accession, fiscal_year_end, map_sha256, label, figure, value, available, proxy, source, why | One row per issuer and figure (revenue, foreign_revenue, foreign_share, and per move -10pct/-20pct/+10pct: revenue_change and revenue_change_share); USD, fractions for shares; the source gives both facts and the quote direction; METHODOLOGY §27.4 (D-152). Not committed. |
| treasury leverage (output, `--write`) | cik, name, accession, fiscal_year_end, map_sha256, label, figure, value, available, proxy, source, why | One row per yearly figure (operating_income, depreciation_and_amortization, ebitda, current_debt, long_term_debt, usable_cash, net_debt, ratio), each with its own 10-K's accession and fiscal year end, then the summary figures from the latest 10-K (comparability, median_ratio, target_ and net_debt_headroom_ at -1.0x/-0.5x/+0.0x/+0.5x/+1.0x, fcf_less_dividends); USD, ratios as multiples; METHODOLOGY §27.5 (D-153). |
| treasury table (output, `--write`) | tool, cik, name, accession, fiscal_year_end, map_sha256, label, stress, figure, unit, bucket, overlap, scope, value, value_unrounded, available, proxy, source, why | The rows of the four treasury CSVs (funding, rates, fx, leverage) together; `unit` is USD, days, x, fraction, percent as tagged or years; `value_unrounded` is the figure before the slice's display rounding; METHODOLOGY §27.6 (D-154). |
| review package (docs) | Markdown, with the conflict set as JSON | `docs/reviews/cik<cik>_<name>.md` and `docs/reviews/cik<cik>_conflicts.json`: the conflict set as `aegis universe review --cik <cik> --write` gives it (the hashed text, plus a final newline) and Claude's explanation of every conflict. |
| public case (`data/public/hsy/MANIFEST.json`) | per file: url, retrieved_at, bytes, sha256, original_sha256, cut | The four public input files of `aegis reproduce` (D-239) and what was cut from each. |
| public index (`data/public/CHECKSUMS.json`) | about, extract_sha256, entries (id: command), cut_lines (id: places), forecasts (name: approved_run, label, sha256, checksum), results (command: entry, checksum), reports (folder: entry ids), reports_not_checked (folder: reason), results_not_here (command: reason), decisions | What must come out and what can be checked (D-239); made by `scripts/make_public_case.py`. The code names the SHA-256 of this file and of `MANIFEST.json` (`reproduce.PINS`). The log lines themselves are in `data/public/run_log_extract.jsonl`. |
| public forecasts (`data/public/forecasts/<set>.csv`) | group, line, fiscal_year, value | The six approved forecasts, $ millions, byte for byte as their runs wrote them (D-240): the statements, ratios and schedules of the base case, the downside and the four stresses. The app page and `aegis reproduce` read them. |
| reproduction record (output, `report.json`) | same, problems, checksums (name: approved, rebuilt, entry), reports, code (state, commit), platform, machine, packages, seconds, index_sha256 | `aegis reproduce` (D-239), in its own new folder. |
| `peers` (curated) | cik, ticker, name, fiscal_year_end, status (pending / approved / rejected), proposed_by, proposed_on, approved_by, approved_on, reason | `data/curated/peers.csv` (D-103). A decision records who and when; only approved peers may be downloaded. |

### Model, analytics and audit layer

| Table | Columns | Notes |
|---|---|---|
| `assumption_set` | **assumption_set_id** (content hash), cik, scenario, as_of, horizon_years, parent_id, created_by, approved_by, status (draft/approved/frozen), frozen_at, rationale | A set is frozen (hash recorded) before its valuation output is viewed, so changes can't be tuned to a result (see risk R8). Built (D-089) as the committed ledger `configs/assumptions/frozen.csv` (set_id, cik, scenario, as_of, file, approved_by, frozen_by, frozen_at, reason): a set is frozen while its current content hash has a row; the TOML keeps status draft or approved. |
| `assumption` | assumption_set_id FK, key, period_index, value, unit, basis, source_ref, rationale | `basis` ∈ `hist_avg_Ny`, `guidance:<accession>`, `macro_link:<series>`, `judgment:<approver>`. |
| `model_run` | **run_id**, engine (python/excel), assumption_set_id, data_as_of, snapshot_ids, map_version, code_version (git SHA + dirty flag), started_at, status | Published outputs require a clean tree. |
| `forecast_line` | run_id FK, statement, line_item_id, period, value | |
| `metric` | run_id FK, metric_id, period, value, definition_version | Definitions in `docs/METHODOLOGY.md` (from M2). |
| `qa_result` | run_id or snapshot_id, check_id, cik, period, status (pass/warn/fail), observed, expected, tolerance, message | Gates read this table. |
| `exposure_sim` | portfolio_id, cik, facility_type, exposure_amount, currency, simulated (always TRUE unless authorised holdings exist), generation_rule, seed | Labelled "simulated" in every view. |
| `run_log` | run_id, command, input_manifest_hash, config_hash, started_at, finished_at, outcome, error, approved_assumption_hash, revision_reason | Records approved assumption and run hashes before valuation outputs are published (G3). Built (D-090) as append-only JSON lines in `outputs/run_log.jsonl`: a "started" entry (entry_id, seq, command, cik, as_of, run_id, input_manifest_sha256, approved_assumption_hash, frozen_at, config and config_hash, code, started_at, revision, revision_reason) written by the valuation gate before a result, and a "finished" line (outcome, error, finished_at). |
| `output_dependency` | output_ref, operand_ref, operand_kind (output / std_financials / assumption / price_input / override), calc_id, definition_version | Per-number explanation for headline outputs |
| `data_exception` | exception_id, cik, concept, period, accession, kind (conflicting_duplicate / tie_out_break / scale_jump / missing_required), detail, status (open / resolved), resolution_ref | Open exceptions on required lines block G1 |

## 3. Point-in-time semantics

**Coherent filing basis (revised after Codex review).** Choosing the latest fact per concept can
blend a restated line with an older subtotal and still pass an identity check. So the unit of
selection is a **statement × period**: every line of one statement for one period comes from one
filing.

- **As first reported:** the original 10-K (or 10-Q) for that period.
- **Latest:** the most recent filing that presents that statement for that period, for example
  the next year's 10-K comparative column.
- **As of D:** the latest filing whose SEC **acceptance time** is on or before the cutoff (D at
  23:59:59 US Eastern), not just the filed date.

Cross-filing substitution (a line missing from the selected filing but present in another) is
allowed only for documented reasons, and each substitution is listed in the QA report. Two
different values for the same concept, period and filing are recorded as a `data_exception`, never
auto-picked. Derived totals (for example total liabilities) must tie to independent component sums
or to a figure printed in the filing; deriving a total from the identity it is then used to test is
circular and not accepted as evidence. Reports state their basis and as-of date. A historical
analysis dated D never uses a filing accepted after D (inherited from the AlphaLab point-in-time
rule). The data probe already uses the as-first-reported basis and treats conflicts as exceptions.

## 4. Identifiers and determinism

- `fact_id`, `snapshot_id` and `assumption_set_id` are content hashes, so rebuilding from the same
  snapshots yields identical IDs and tables. A reproducibility test compares canonical, sorted table
  exports across two clean builds. This is logical reproducibility: DuckDB file bytes are not
  compared, and volatile metadata (load timestamps) is excluded and listed.
- Every `run_id` is the hash of a canonical **input manifest** listing every effective input:
  snapshot IDs, concept-map version, assumption-set hash, the selected `price_input` and `override`
  rows, metric, covenant and EBITDA definition versions, engine, and code version. A changed local
  price or override therefore changes the run ID. As built (D-049, D-053, Codex X4), the run id is
  `<UTC time>-<engine input hash, 12 characters>`, and the run record's `input_manifest_sha256` is that canonical
  manifest's hash, without machine-local paths or timestamps: runs with equal inputs share it.

## 5. Power BI export (star schema)

As built, for the monitor's companies: [POWERBI.md](POWERBI.md). The first design was:

`dim_company`, `dim_period`, `dim_line_item`, `dim_scenario`, `dim_metric`; facts `fact_financials`
(historical, with basis), `fact_forecast`, `fact_metrics`, `fact_covenant_test`, `fact_exposure_sim`.
Written as Parquet and CSV with a data dictionary. The simulated flag and lineage `run_id` are kept
on every fact row.

## 6. What was built

Implemented in `src/aegis/store/schema.sql`. Where the code differs from the design above, the code
is a deliberate first slice:

| Table | Implemented | Differences from §2 |
|---|---|---|
| `source_snapshot` | snapshot_id (sha256), source, url, retrieved_at, bytes, path, license_class | No request_params or terms_ref yet |
| `filing` | accession, cik, form, filed_date, fy, fp (from companyfacts) | Acceptance times are in `filing_acceptance` |
| `filing_acceptance` | accession, cik, form, filing_date, accepted_at (UTC), snapshot_id, from the submissions feed | Only the feed's `recent` block (L5) |
| `fact` | Natural key (cik, taxonomy, concept, unit, start, end, accession) hashed into fact_id; value `DECIMAL(38, 6)`; all vintages | Dimensional and extension facts absent (L1) |
| `data_exception` | conflicting_duplicate, snapshot_value_change, macro_value_change | A macro row has cik 0 (not issuer data) and the series id as its concept |
| `override` | override_id, cik, **kind** (correction / supplement), line_item, fiscal_year, **accession**, value (standardized sign), reason, citation, author, approved_by | Keyed by filing, fiscal year and line item rather than period_end (D-015) |
| `std_financials` | A table (not a view): cik, basis, fiscal_year, period_start, period_end, statement, line_item, value, source (fact / override / derived), concept, accession, override_id, fact_id | Lineage is in `output_dependency` |
| `output_dependency` | cik, basis, output_ref, operand_ref (fact, override or std), operand_kind, sign, calc_id, definition_version | References use `\|` as the separator; no run_id yet (D-023) |
| `debt_instrument` | instrument_id, cik, as_of, accession, kind, description, coupon_pct, maturity_date, amount, limit_amount, terms, citation, author, approved_by | One table for instruments and facilities, one snapshot per balance-sheet date (10-K and 10-Q, D-027); covenant terms are text for now (D-024) |
| `qa_result` | cik, basis, fiscal_year, check_name, statement, expected, computed, residual, tolerance, status (pass / fail / missing_input), detail | No run_id yet |
| `macro_series` | series_id, source (`boc.valet` / `frb.h15` / `ust.hqm`), title, description, units, frequency, license_class, attribution_text, terms_url, snapshot_id (D-029, D-236) | No copyright_flag: each source's terms are in `docs/RELEASE_SOURCES.md`. The allowlists are the `[boc]`, `[frb]` and `[ust]` lists in `configs/ingest.toml`. A series stored from one source is refused from another |
| `macro_obs` | series_id, obs_date, value `DECIMAL(38, 6)`, available_at (UTC), retrieved_at (UTC), snapshot_id; one row per snapshot and date | Vintages are our captures, not source real-time periods: realtime_start is retrieved_at, and the end of a version is derived in `aegis.macro`, not stored |
| ~~`macro_vintage`~~ | Removed 2026-12-23 (D-236): it held FRED's real-time periods. A database file made before that keeps the empty table | None |

Per-class share counts (D-026) are a curated CSV, `data/curated/share_counts.csv` (cik, as_of, accession,
share_class, kind, shares, citation, author, approved_by), read by `aegis.shares`; there is no store
table for them yet. Perimeter events and MD&A acquisition contributions (D-028) are also curated
CSVs, `data/curated/perimeter_events.csv` and `data/curated/acquisition_contributions.csv`, each row
with a citation and verbatim quotes, read by `aegis.perimeter`. Repurchase disclosures (K4, L5; D-042,
D-043) are a curated CSV too, `data/curated/buyback_authorizations.csv` (event_id, cik, accession, kind:
`program_purchases`, `offset_purchases`, `remaining` or `authorized`; program, period_start, period_end,
date_precision, amount in dollars, rounding, citation, quotes, author, approved_by), read and validated by
`aegis.buybacks`. The qualitative risk template (D-088) is two curated CSVs read by `aegis.credit.risk`:
`data/curated/risk_rubric.csv` (factor_id, family, factor, score_1_low_risk, score_3, score_5_high_risk) and
`data/curated/risk_scores.csv` (cik, as_of, factor_id, score, reason, evidence, scored_by, scored_in). The cited
valuation inputs (D-093) are `data/curated/valuation_inputs.csv` (input_id: erp, beta_unlevered,
target_debt_to_equity or marginal_tax_rate; value, unit, source, published, approved_by, note), read by
`aegis.valuation.wacc`; filled in slice 6b-ii.

Some tables of §2 became files instead: `standardize/line_items.csv` (58 line items) and
`standardize/concept_map.csv` (75 mappings) in git, `price_input` as a local CSV file (D-099), `run_log` as a JSON
Lines file (D-090) and `exposure_sim` as part of the monitor's export (D-166, D-169). `entity`, `facility`,
`covenant_def` and `metric` have no table. `assumption_set`, `assumption`, `model_run` and `forecast_line` are built
(increment 7a, D-053) as an index that `aegis runs` rebuilds from the published run folders into
`data/local/aegis_runs.duckdb`; the folders are the record of truth (Codex X2). As built, `model_run` holds run_id,
folder, cik, as_of, scenario, assumption_set_id, engine_version, input_hash, input_manifest_sha256, code_commit,
code_state (clean / dirty / unknown), publication (verified / unverified draft), validation, workbook_sha256,
created_at, and (increment 7b, D-054) reconciliation (passed for reported scope / failed / not run),
reconciliation_compared, reconciliation_eligible and reconciliation_largest_residual; `assumption_set` holds id, cik, scenario, as_of, status and label; `forecast_line` holds run_id, group
(IS, BS, CF, VALVE, DEBT), line, fiscal_year and value; `assumption` as in §2 without rationale.
