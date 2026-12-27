# Roadmap: six gated milestones

Status: Phase 0 proposal (2026-11-25). A milestone starts only after the previous gate passes (gate
criteria in `docs/VALIDATION.md` §4). Breadth (more companies, more features) never expands while a
core calculation is unverified.

```
M0 Spec + feasibility --G0--> M1 Data/accounting --G1--> M2 Three-statement --G2--> M3 Credit + valuation --G3-->
      +--> M4 Portfolio + treasury --G4--+
      |                                  +--> M6 Release --G6--> (public only with Guohuan's approval)
      +--> M5 Committee + reporting --G5-+
```

M4 and M5 can overlap after G3. M5's case studies 2–4 need M4's universe pipeline.

**Minimum credible product (MCP):** one company through M1–M3 with a credit memo, a valuation
report, one integrated downside case and a reconciled Excel model. **It has its own release path**
(gate G3-R, D-009): after G3 plus the reproduction, licensing and human-review checks, the pilot can
be released without waiting for the portfolio monitor or committee workflow. General-purpose XBRL
instance parsing, portfolio breadth and committee automation are deferred until the pilot has earned
that investment (Codex review, finding 7).

---

## M0 — Specification and feasibility (current)

- **Deliverables:** RESEARCH, ARCHITECTURE, DATA_SCHEMA, VALIDATION, PILOT_SELECTION, ROADMAP,
  DECISIONS, RISKS, REVIEW; probe script.
- **Status (2026-11-25):** specs reviewed; probe run on real data; filing checks done (debt note
  reconciled, credit agreement and covenant located, transaction and four-year M&A screens); pilot
  confirmed as **HSY** (D-012); H1 and H4 resolved. **Open:** H2 (confirm repo location) and H3
  (price-data policy, needed before M3 outputs).
- **Acceptance (G0):** VALIDATION §4.

## M1 — Validated data and accounting foundation

- **Depends on:** G0.
- **Work:** project scaffold (uv, ruff, pytest, CI); ingest SEC companyfacts, submissions and filing
  index with a hash manifest; DuckDB schema; coherent-filing-basis selection (statement × period)
  with acceptance-time cutoffs; data-exception handling; concept map v1 (≈60 lines); derivation rules
  with component tie-outs; accounting QA; pilot golden file (locked year range, basis and line list,
  cited); **pilot debt instruments and facilities extracted manually from the debt note and credit
  agreement, with citations** (the general instance-document parser is deferred to M4); overrides
  table; `explain()` and dependency records; FRED allowlist and BoC loaders with attribution;
  `docs/ERRORS.md`.
- **HSY-specific actions from G0 (D-012):** data window FY2019–FY2025 plus the 2026 10-Qs (the
  2.300% Notes matured 2026-08-15); the held-for-sale cash line enters the automated cash check for
  FY2020 and FY2021 (instance document or cited override), with tests for both years; confirm the
  missing inputs (per-class shares and EPS, pension obligation, revolver capacity) from instance
  documents or notes; per-class share counts for Common and Class B; debt built from components
  (RESEARCH A23); perimeter-change flags for FY2021→FY2022 and FY2025→FY2026, with acquisition
  details cited from the acquisitions note.
- **Deliverables:** `aegis ingest` and `aegis build`; pilot standardised statements FY2021–FY2025 (as
  first reported and latest); QA report; golden reconciliation report.
- **Acceptance (G1):** VALIDATION §4.
- **Status (2026-11-28): G1 passed (see GATES.md).** Done:
  - Scaffold, lock file and a CI workflow (first run on 2026-12-25, D-246).
  - DuckDB store with an idempotent, hash-verified companyfacts loader.
  - Coherent-filing-basis standardization: as first reported, latest and as of a date.
  - Concept map v1 (58 line items).
  - Twelve accounting checks.
  - 30 cited supplements: held-for-sale cash in FY2020/FY2021, and printed operating lines.
  - Golden files for the locked scope, FY2021–FY2025 on both bases (D-021): 691 printed values.
  - Acceptance times and market-close `as_of` cutoffs (D-022).
  - `explain()`, dependency records and a reviewer sample (D-023).
  - The cited debt-instrument and facility table, with tie-outs (D-024), rolled through the three
    2026 10-Qs with a principal roll-forward (D-027).
  - Per-class share counts from the printed captions, tied to XBRL (D-026).
  - Perimeter-change flags: cited acquisitions and divestitures 2019–2025, both comparisons around
    each event, and growth excluding the disclosed net M&A effect (D-028).
  - `aegis ingest` into immutable, hash-checked snapshots, and the Bank of Canada loader with
    point-in-time reads (D-029).
  - The FRED loader: public-domain series only, FRED's real-time record, point-in-time reads; tested
    offline (D-030).
  - `aegis ingest`, `aegis build`, `aegis explain`, `aegis sample`, `aegis perimeter` and `aegis macro`.

  HSY FY2019–FY2025 passes 84/84 checks on both bases. Closed on 2026-11-28: the reviewer's trace
  of the `explain()` sample (all 15 by Guohuan), approval of the curated data (H9), and the first live
  FRED capture (D-030, L31). Open M1 work outside the G1 criteria: CI had not run (done on 2026-12-25, D-246),
  and the SEC side of `aegis ingest` has not been run live (L29).

## M2 — Three-statement modelling engine

- **Depends on:** G1.
- **Work:** assumption-set schema with basis per assumption; revenue and margin drivers (cocoa and
  price/volume drivers if HSY is confirmed, sourced from filings); opex and tax; working capital
  (DSO/DIO/DPO); capex and D&A (PP&E roll-forward); debt schedule by instrument with revolver valve;
  equity (dividends, buybacks per stated policy); cash flow; Hypothesis invariants; bear/base/bull
  sets; sensitivity tables; Excel builder (live formulas, assumptions tab with sources, checks tab,
  documentation tab); LibreOffice recalculation in CI; Excel–Python reconciliation.
- **Human input:** base-case and scenario judgments (H5) approved before reports use them.
- **Deliverables:** the workbook of the current run, `outputs/<ticker>/runs/<run id>/model.xlsx` behind
  `outputs/<ticker>/current.json` (D-049; no copy elsewhere, D-053 X6); model results; reconciliation report.
- **Acceptance (G2):** VALIDATION §4.
- **Status (2026-11-30): increment 1 of 7 built (D-032); increment 2 built except the MD&A driver
  split (D-034, D-035); the mechanical parts of increments 4 and 6 built (D-037, D-036); increment 2c
  built Codex's review amendments (D-039, D-040); increment 2d built the debt amendments J5 and J9
  (D-042); increment 2e built the buyback ceiling, J6 with K4 (D-042 L5, D-043). G2 was not passed at the first review
  (increment 7c, 2026-12-02, D-055) and **passed at the re-review on 2026-12-03** (D-062, Codex BB; on local
  evidence, a Linux CI run to confirm).
  Decision O's engine changes, decided by Guohuan, are built (engine m2.6, D-056).**
  Codex reviewed J1–J14 on 2026-11-28: five confirmed, nine amended. Guohuan approved the debt and
  buyback redesign the same day.

### M2 implementation plan (2026-11-28)

**Modules** (`src/aegis/model/`, pure calculations, no network):

| Module | Role | Status |
|---|---|---|
| `history.py` | Standardized statements on the `as_of:D` basis, as floats in $ millions, inside the approved history window, with M1's checks rerun on the model's basis (K3, D-040) | Built |
| `assumptions.py` | Assumption-set schema: 35 drivers, one value per year, a basis per driver, content hash, TOML loader, approval rules, check of historical bases against the history | Built |
| `drivers.py` | Historical driver table and the mechanical set (3-year averages, placeholders marked `judgment:pending`; repurchases split by the cited columns, N6) | Built |
| `authorization.py` | Repurchase authorization bridge from `data/curated/buyback_authorizations.csv` (read by `aegis.buybacks`): programs in sequence by approval, known purchases as floors, the visible cap on the mechanical set and refusals of explicit sets (K4, L5, D-043) | Built |
| `schedules.py` | Debt schedule: cited notes by instrument; three short-term tiers (revolver draws, commercial paper, bank borrowings) with the revolver's commitment and maturity; other debt held flat; later snapshots as diagnostics | Built |
| `engine.py` | Annual projection of the three statements, short-term debt and liquidity, debt due and the debt-service shortfall, and 19 checks a year; the average-balance interest benchmark (`interest_basis="average"`) | Built |
| `amortization.py` | Filed amortization: the expense by year and the 10-K's five-year estimate (D-034) | Built |
| `organic.py` | Growth without the disclosed net M&A effect, from the perimeter bridge (D-035) | Built |
| `benchmark.py` | D-006 benchmark: liquidity conclusions under both interest conventions, a six-row hard gate (D-036, D-039, D-040, D-042) | Built |
| `sensitivity.py` | One-driver table that re-runs `project()` (D-037); two-way grids come with the scenario sets | Part built (increment 4) |
| `export/excel.py` | Workbook with live formulas, assumptions tab with sources, checks tab, documentation tab | Increment 5 |
| `runrecord.py`, store tables | Run records: each run's effective inputs pinned, the engine's values beside the workbook; `assumption_set`, `assumption`, `model_run`, `forecast_line` as an index rebuilt from the run folders (D-053) | Built (7a) |
| `export/recalc.py`, `export/reconciliation.py` | The pinned LibreOffice harness, shared with the tests; the reconciliation report of a run (D-054) | Built (7b) |

**Data flow:**

```
data/local/aegis_m1.duckdb: fact, filing_acceptance, override
  -> standardize(as_of:D)               filings accepted by the NYSE close of D only
  -> History                            $ millions; opening balance sheet = last full fiscal year
  -> driver_history                     revenue growth, margins, DSO/DIO/DPO, capex, ... per year
  -> AssumptionSet                      TOML file, or the mechanical set; historical bases re-checked
  +  DebtSchedule                       data/curated/debt_instruments.csv at the opening balance-sheet date
  -> project()                          income statement, balance sheet, cash flow, debt, short-term debt, checks
  -> later: Excel builder -> LibreOffice recalculation -> reconciliation with Python
```

**Increments:**

1. **Engine core (built).** History loader with the point-in-time guard; assumption sets; driver
   table; mechanical set; debt schedule; projection with the revolver valve, which ends at the
   revolver's maturity (D-033); `aegis model`. Tests: a hand-derived one-year known answer; edge
   cases (funding gap, surplus, pre-tax loss, maturity on the year end, current portion, amortization
   above the balance (capped then, refused since 2c), revolver expiry, non-positive EBITDA, refusals); 3 × 1,000 seeded generated sets;
   assumption validation; HSY point-in-time, debt snapshot and mechanical run.
2. **Cited drivers.** The 10-K's five-year amortization estimate and the filed expense by year
   (J4): **built** (D-034, METHODOLOGY §16.8). Growth without the disclosed acquisition effect (R22):
   **built** (D-035, §16.9). Still to do: price, volume/mix, net M&A and FX from the cited MD&A bridges
   (J3), which Codex deferred until its components can be sourced consistently (D-039), so it starts as a
   check of that. New curated rows need approval (H9).
   **2c. Codex's review amendments (built, D-039, D-040, METHODOLOGY §16.12):** the annual-only label
   (J2); refusal of charges above a carrying balance (J4); the loss-year tax rule, restructuring and
   named-asset impairments (J7, K2); the accession as amortization basis (J10); the mixed-basis growth
   label (J11); the five-row benchmark gate (J12, K1); sustained-shock labels (J13); the approved
   history window with a QA rerun (J14, K3).
   **2d. Debt tiers and the revolver's maturity (built, D-041, D-042, METHODOLOGY §16.13; Codex's
   amendments to decision L):** commercial paper, bank borrowings and revolver draws tracked apart, each
   at its own rate, with surplus repaying draws only (J5, L1); repayment at the revolver's maturity
   unless refinanced or rolled over, and a yearly rollover share for bank borrowings (J9, L2); gross and
   net principal due, the debt-service shortfall, a sixth benchmark row and the annual-model line (L3);
   later debt snapshots as diagnostics (L4); the benchmark bridge (D-041).
   **2e. Buyback ceiling (built, D-042 L5, D-043, METHODOLOGY §16.14; Codex's answers to decisions L
   and N):** program and offset purchases apart; authorizations used in sequence, each only after its
   approval (N2); disclosed purchases as floors in every year with disclosures, the rest of the year
   shown as implied (N3); the offset driver from its cited column (N6); a visible cap on the mechanical
   set and refusal of explicit sets above the authorization or below known purchases; end-to-end tests
   of floors, caps and approval dates (N7).
3. **Hypothesis suite**: **built** 2026-12-01 (D-044, METHODOLOGY §16.6). Every invariant over at least
   1,000 distinct projections per template and company (synthetic and Hershey), plus anything an assumption
   set admits; G2 criterion 1 is partial until H5's sets are checked (covenant boundaries moved to G3 by Guohuan, D-057).
   The seeded tests stay as fast regression tests.
4. **Scenario sets and sensitivity.** Bear, base and bull TOML sets with sources, for Guohuan's approval
   (H5); sensitivity grids. The one-driver table is **built** (D-037, §16.11); scenario sets and
   two-way grids wait on H5. Drafts of the three sets, copies of the mechanical set for Guohuan to revise, are in
   `configs/assumptions/` (2026-12-02, D-058). **H5 done 2026-12-02 (D-059):** Guohuan picked the values in a
   guided walk-through and approved the base case; K1 for the bear set was deferred (L68) and decided on 2026-12-03: the rule stands, bear stays failed (D-061). **G2 path step 2 done
   2026-12-02 (D-060):** criteria 1, 2 and 6 on the three sets; the bear run followed from 07022b7, kept but never current.
   **G2 passed 2026-12-03 (D-062).** Left after the gate (Codex BB6): the two-way grids.
5. **Excel builder** (H10 done 2026-12-01; D-045): live formulas only, with a manifest of formula cells,
   in slices, each its own commit. **5a built** (2026-12-01): the operating block, labels, the Checks
   sheet's refusal flags and a test-only evaluator (§16.15). **5b-i built** (2026-12-01, D-046): the notes
   on a Debt sheet, with live dates and fixed re-issue chains (§16.16). **5b-ii built** (2026-12-02,
   D-047): the short-term tiers, the valve with the revolver's refinancing note, interest, tax, cash,
   equity, the totals and the engine's checks (§16.17). **5c built** (2026-12-02, D-048): the repurchase
   bridge as formulas on a protected Bridge sheet, with refusal flags (§16.18). **5d built** (2026-12-02,
   D-049): `aegis workbook` publishes the workbook, its manifest and a run record as one folder,
   `outputs/hsy/runs/<run id>/model.xlsx` and its two sidecars, behind `outputs/hsy/current.json` (§16.19).
   Increment 5 is built; next is increment 6.
6. **Recalculation and reconciliation:** pinned LibreOffice in CI (and locally after H7); Excel vs
   Python on unrounded values; the input-perturbation test; historical columns tied to the golden
   files; tolerances set from the measured residuals. The average-balance interest benchmark of D-006
   (VALIDATION §3) and its tolerance are **built** (D-036, §16.10). Split by Codex (D-050): **6a built**
   (2026-12-02): a History sheet the base column links to, tied to the 208 golden lines, the input-perturbation
   test on the test-only evaluator, and interim residuals (§16.20). **H7 done** (2026-12-02, D-051: LibreOffice 26.8.3.1,
   pinned by SHA-256). **6b built** (2026-12-02, D-052): E4 under LibreOffice for the cases built, workbook
   health after recalculation, the perturbation cases under LibreOffice, the tolerances kept (§16.21); the CI step
   waits for a remote (W6). Increment 6 is built; increment 7 is built (D-053 to D-055).
7. **Run records and the reconciliation report;** the current run's workbook; G2 review. Split by Codex (D-053,
   X1): **7a built** (2026-12-02): the run record pins every effective input (code revision, packages, each history
   value's fact or override and raw snapshot, concept map, curated tables) with an input hash free of local paths;
   the engine's values and the assumption set sit beside the workbook; a run from uncommitted code is an unverified
   draft; `aegis runs` rebuilds the index tables (§16.22). **7b built** (2026-12-02, D-054): `aegis workbook
   --reconcile` recalculates with the pinned LibreOffice and publishes the recalculated copy and a cell-level report,
   the statements and the valve compared and the rest stated out of scope (§16.23). **7c built** (2026-12-02,
   D-055): the G2 review in GATES (X7): not passed; criteria 1, 2 and 7 need H5, three are met locally, and the path
   to G2 is stated there. Codex was at its usage limit, so decision Z is Claude's, for Guohuan to confirm. Typed
   keys for the other groups are a later slice (Y2). The deliverable stays the current run's folder (X6). **G2 re-review
   done 2026-12-03 (D-062, Codex BB): passed.**

**Open design questions:**

- J1–J14 (D-032 to D-038) were reviewed by Codex (D-039, D-040; REVIEW.md §5). J5 and J9 are built
  (increment 2d, D-042, to Codex's answer to decision L; REVIEW.md §6), and J6 with K4 (increment 2e,
  D-043, with Codex's answer to decision N; REVIEW.md §7). Not built yet: J10's reconciliation to the
  printed note; J2's quarterly comparison (M3). J1's run record is built (increment 7a, D-053).
- D-041: Codex kept K1 (answer B, with the bridge), although 2,776 of 3,000 generated stress sets fail the gate. Whether a
  valve-heavy scenario should use average balances changes D-006, so it is Guohuan's decision; for the bear set
  Guohuan kept D-006 and K1 (D-061).
- Later: the source and licence of any cocoa price series (J3 option C); the 2026 stub against the
  10-Q year-to-date figures (J2 option C, needs quarterly statements); interest on finance leases;
  52/53-week fiscal years.
- Reserved for Guohuan: H5 (base case and scenarios), H7 (LibreOffice locally). H10 (Hypothesis and
  openpyxl) was done on 2026-12-01.

## M3 — Credit and valuation engines

- **Depends on:** G2.
- **Credit work:** metric policy (reported and lease-adjusted; GAAP, management-adjusted and
  covenant EBITDA bridges); CFADS; maturity ladder against liquidity sources (cash, revolver
  availability, FCF); **quarterly pilot liquidity schedule** (unrestricted cash, dated maturities, net
  drawable commitments with restricted cash excluded from drawable liquidity, first funding gap,
  peak draw, refinancing need); refinancing exposure at
  stressed rates; **one applicable covenant reconstructed** at a named test date from the executed
  agreement and its amendments (line-by-line bridge, hand-checked). If no maintenance test applies,
  the memo says so, and any hypothetical covenant goes in a separately labelled financing case (H6).
  One integrated downside case first, then the stress library (revenue, margin/commodity, rates,
  working capital, combined macro scenario linked to FRED/BoC series); headroom tables; qualitative
  business and financial risk template (scored with rationale and labelled qualitative).
- **Valuation work:** FCFF; WACC (Treasury rf, cited ERP, bottom-up beta at peer target D/E, Kd from
  the company's own debt or a cited spread table); terminal value (Gordon growth capped at long-run
  nominal growth, terminal reinvestment = g / RONIC, exit-multiple cross-check); dated EV-to-equity
  bridge consistent with the FCFF definition, with explicit treatment of each share class; WACC × g
  and margin × growth grids; reverse DCF that re-runs the forecast at each trial value and reports
  solve status; LTM comps on 6–10 peers (peers need only LTM data and local prices; peers pass the M1
  QA checks first).
- **Release option:** gate G3-R (pilot release; see the MCP note above).
- **Status (2026-12-03):** planned (D-063, Codex CC; REVIEW §22). Increment 1 is sliced by Codex (D-064, DD1 B):
  **1a built** (the four-quarter covenant inputs, METHODOLOGY §17.1). Slice 1b is split by Codex (D-065, EE1 B):
  **1b-i built** (the covenant's arithmetic, the adjustment table's schema and the boundary tests, §17.2);
  **1b-ii built** (the candidate adjustments and the review record, D-066, §17.3); **1c done** (Guohuan's
  approvals and hand check, D-067, §17.4): Section 5.03 at 2026-09-27 passes, 12.25 times, reviewed. Increment 1
  is complete. Increment 2 is sliced by Codex (D-068, GG1 A): **2a built** (reported-debt metrics on history and
  the verified forecast, §17.5); **2b built** (lease-adjusted, history only, D-069, §17.6); **2c
  built** (Aegis-adjusted operating EBITDA from the segment note and the FY2025 covenant bridge, D-070, §17.7); 2d split
  in two (D-071): **2d-i built** (corporate CFADS and DSCR, history and forecast, §17.8); **2d-ii built**
  (the maturity ladder and dated liquidity at the latest snapshot, D-072, §17.9); **2e built** (LTM
  ratios at the latest approved quarter and the four-quarter covenant comparison, D-073, §17.10); increment 2 is
  complete. G2 passed the same day (D-062).

### M3 implementation plan (2026-12-03)

**Facts the plan rests on** (checked 2026-12-03 in the raw snapshot of 2026-11-25):

- Hershey's executed Five Year Credit Agreement (8-K `0001628280-25-045714`, exhibit 10.1, dated 2025-10-21; the
  $1.875bn revolver to 2030-10-21) has exactly one maintenance covenant, Section 5.03: at each fiscal quarter end,
  Pre-Tax Income from Continuing Operations over Consolidated Interest Expense, both for the four quarters then
  ended, of not less than 2.0 to 1.0. The defined terms add back net interest, income tax and non-recurring non-cash
  charges to net income from operations, and allow a LIFO estimate in quarterly certificates. The 10-K and the three
  2026 10-Qs report compliance at each quarter end (cited in `data/curated/debt_instruments.csv`). No amendment is
  seen: no 8-K with item 1.01 after 2025-10-21 in the filing index (to 2026-11-23), and no credit exhibit in the 2026
  10-Qs; this is confirmed again before the test date is fixed. A maintenance test applies, so no illustrative
  covenant (H6) is needed.
- The store holds Hershey's 10-Q facts through 2026-09-27 and 10-K facts through FY2025; the cited debt table has the
  three 2026 quarter-end snapshots (D-027). FRED's 2026-11-28 capture holds DGS2, DGS5, DGS10, DFF and HQMCB10YR with
  their real-time record (replaced on 2026-12-23, D-236). No vendor prices in the repo (D-003): prices and
  shares are analyst-supplied, dated and cited, in a git-ignored file.

**Increments** (each its own commit, or split into slices; credit first, valuation after, and freezing before the
first valuation output: Codex CC1):

1. **Quarterly history and the covenant.** Quarterly statements from the 10-Q and 10-K facts (the fourth quarter as
   the year less nine months), each value eligible only once its filing is accepted by the run's cutoff, with M1's
   checks rerun on the quarterly basis. Section 5.03 as a cited covenant definition (`credit/covenants.py`,
   ARCHITECTURE §4), reconstructed line by line at 2026-09-27 (the four quarters to that date), with FY2025 and the
   2026 first and second quarters as further cases (CC3). Add-backs come only from a cited table of contract-eligible
   adjustments by quarter (`data/curated/covenant_adjustments.csv`), each row with its filing, reason, sign and the
   treatment of gains and losses; unsupported adjustments are left out; Guohuan approves the rows (H9, CC4).
   Known-answer tests at exactly 2.0, just below it and with a non-positive denominator (CC5; the covenant
   boundaries moved from G2, D-057). Guohuan hand-checks the 2026-09-27 bridge against the filings, logged like G1's
   traces; inputs only the compliance certificate shows (the LIFO estimate) are named as unavailable (CC3).
2. **Credit metrics and CFADS.** The metric policy: reported and lease-adjusted leverage and coverage; GAAP EBITDA,
   management-adjusted EBITDA from cited non-GAAP reconciliations (new rows approved under H9) and the covenant
   measure's bridge; CFADS; the maturity ladder against cash, revolver availability and free cash flow.
3. **Quarterly pilot liquidity schedule** (G3). From the latest verified quarter, the remaining annual operating and
   investing drivers are allocated to quarters with cited seasonality (historical quarterly shares, new rows under
   H9); interest and funding are recomputed quarter by quarter around dated maturities, with the revolver as the
   valve; the allocated inputs reconcile to the annual plan, and financing differences are explained rather than
   forced to match (CC2). Reports the first funding gap (if any), the peak revolver draw and the refinancing need.
   Rolling four-quarter covenant coverage and headroom at each forecast quarter end, labelled a modelled estimate
   (CC5). Sliced by Codex (D-074, LL1 B): **3a built** (historical quarterly shares and the proposed seasonality
   table, METHODOLOGY §18.1; Guohuan approved three historical rows, D-075, and two judgment rows for repurchases,
   D-076; the table is fully approved); **3b-i built** (the quarterly schedule, `aegis liquidity quarterly`,
   METHODOLOGY §18.2, D-077, decided by Claude while Codex was unavailable); **3b-ii built** (the year-end comparison
   with the annual run, METHODOLOGY §18.3, D-078, also Claude's); **3c built** (rolling four-quarter covenant
   coverage, `aegis liquidity covenant`, METHODOLOGY §18.4, D-079, also Claude's). Increment 3 is complete;
   Codex has not yet reviewed D-077 to D-079.
4. **Downside case and stress.** One integrated downside set with linked operating and financing shocks, built with
   Guohuan in a guided walk-through and approved (CC10); the D-006 gate runs under the existing rule, and a failure is
   kept as review evidence without presenting the case as validated (as D-061). Then the stress library (revenue,
   margin and cocoa, rates, working capital, a combined macro scenario linked to FRED and BoC series), headroom
   tables, refinancing at stressed rates, and the qualitative risk template (scores are Guohuan's, labelled
   qualitative). Not a G3 criterion. Sliced by Claude while Codex was unavailable (D-080; Codex to review):
   - **4a, the guided downside walk-through.** Claude shows the facts with sources (FY2023-FY2025 growth, margins and
     cocoa costs from the filings, the 2026-11-28 rates, the facility terms) and builds menus; Guohuan picks one
     linked set of shocks with buttons and approves it (`configs/assumptions/hsy_downside.toml`). It runs through
     `aegis model` and the D-006 gate; the run is kept, never made current. **Built** (D-081, METHODOLOGY §19.1):
     Guohuan picked five drivers and approved the set, Claude chose four at Guohuan's instruction; it fails the
     gate on amounts only; no run is published yet (4b).
   - **4b, the downside through the credit tools.** `aegis liquidity quarterly`, `aegis liquidity covenant` and the
     credit commands read a named kept run (refused unless its set is approved), labelled with its scenario and
     gate status; a headroom table sets base beside downside (minimum liquidity, first funding gap, peak draw,
     refinancing need, tightest covenant window, DSCR, leverage). Split by Claude (D-082): **4b-i built** (named
     runs, `--run`; the downside run kept in `outputs/hsy_downside`; METHODOLOGY §19.2); **4b-ii built**, the
     headroom table (`aegis liquidity headroom`, D-083, METHODOLOGY §19.3). Slice 4b is complete.
   - **4c, the one-factor stress library** on the approved base: revenue, gross margin and cocoa, rates, working
     capital, each a sustained shock (the sensitivity mechanics, D-037), sizes approved by Guohuan, into the same
     headroom table. Split by Claude (D-084), sizes Claude's under Guohuan's standing instruction: **4c-i built**
     (the four sets, METHODOLOGY §19.4); **4c-ii built** (their runs in the headroom table, D-085, §19.5). Slice 4c
     is complete.
   - **4d, the combined macro scenario and stressed refinancing.** A scenario whose rates and growth are linked to
     FRED and Bank of Canada series (`macro_link` bases), and the maturity ladder refinanced at stressed rates
     (the added interest and its effect on coverage). Split by Claude (D-086): **4d-i built** (the "rates stay
     high\" scenario, links checked against the series, METHODOLOGY §19.6); **4d-ii built** (`aegis liquidity
     refinancing`, D-087, §19.7). Slice 4d is complete.
   - **4e, the qualitative risk template.** Business and financial risk categories with a rubric (Claude); scores
     and reasons are Guohuan's, labelled qualitative. **Built** (`aegis credit risk`, D-088, METHODOLOGY §19.8):
     rubric and scores Claude's under Guohuan's standing instruction. Increment 4 is complete.
5. **Freezing and the run log** (before any valuation output, CC1 and CC9). Valuation reads only an approved,
   immutable assumption set; its hash and the run's effective-input hash are recorded before a valuation result is
   shown; a test proves that a changed input needs a new record (DATA_SCHEMA R8). Sliced by Claude (D-089, PP1 A;
   Codex did not reply in time): **5a built** (`aegis assumptions freeze` and `status`, the committed ledger of frozen
   set hashes, METHODOLOGY §20.1); **5b built** (the run log and the valuation gate, `aegis runlog`, D-090, §20.2).
   Increment 5 is complete.
6. **Valuation core.** FCFF; WACC (CC6): the latest DGS10 observation eligible at the cutoff, a dated and cited ERP,
   one cited unlevered industry beta relevered at consistent peer target weights (D-003), and for the cost of debt a
   dated issuer yield when available, otherwise HQMCB10YR labelled as a proxy, with the weighted coupon of the cited
   notes as a historical comparison; terminal value (Gordon growth capped at long-run nominal growth, reinvestment =
   g / RONIC, an exit-multiple cross-check); the dated EV-to-equity bridge with each share class (D-026); WACC × g and
   margin × growth grids. Known answers (E2): Gordon growth, mid-year convention, WACC, relevered beta, the
   treasury-stock method. Planned by Claude (D-091, decision QQ; Codex did not reply in time, for its review):
   - **6a, FCFF** from the verified run: EBIT x (1 - the run's tax rate) + D&A - capex - change in operating working
     capital, operating leases left operating (QQ3 A); known answers; no value, so no gate. **Built** (`aegis value
     fcff`, D-092, METHODOLOGY §21.1).
   - **6b-i, WACC mechanics**: CAPM, beta relevered at the peer target D/E, after-tax cost of debt (HQMCB10YR
     labelled a proxy, the cited notes' weighted coupon as comparison), weights; known answers; inputs from a
     curated cited table `data/curated/valuation_inputs.csv`, each row with its source and a publication date on or
     before the cutoff. **Built** (`aegis value wacc`, D-093, METHODOLOGY §21.2); it refuses until 6b-ii fills the table.
   - **6b-ii, the cited inputs**: Damodaran's January 2026 implied ERP and US Food Processing unlevered beta and
     D/E (QQ4 A). Reading the source pages is a download: it waits on Guohuan's approval. **Built** (Guohuan approved,
     D-094, METHODOLOGY §21.3): ERP 4.23%, beta 0.47, D/E 0.4373, tax 27%; Hershey's WACC 6.58%.
   - **6c, the DCF**: the base set frozen as a logged step (PP3 A), the valuation gate (D-090), value at the latest
     verified balance sheet, 2026-09-27 (QQ2 A): Q4 2026 from the quarterly allocation, then FY2027-FY2030 mid-year;
     terminal value by Gordon growth capped at DGS10 at the cutoff, reinvestment g / RONIC (QQ5 A), an exit-multiple
     cross-check; enterprise value. **Built** (`aegis value dcf`, D-095, METHODOLOGY §21.4): base set frozen; g 2.5%,
     RONIC 12%; enterprise value 43,002.3 $m at 2026-09-27.
   - **6d, the bridge**: debt, cash, investments, pensions and NCI from the 2026-09-27 balance sheet; each share
     class (D-026), with 10-Q share counts at that date as new curated rows; value per share rolled forward to the
     cutoff at the cost of equity, labelled. **Built** (`aegis value bridge`, D-096, METHODOLOGY §21.5): equity
     35,180.0 $m, $174.58 a share at 2026-09-27, $176.75 rolled to 2026-11-28.
   - **6e, the grids**: WACC x g and margin x growth, each one gated run log entry with the grid in its settings.
     **Built** (`aegis value grid`, D-097, METHODOLOGY §21.6): $126.69 to $310.60 (WACC x g), $136.06 to $218.42
     (margin x growth), centre $174.58. Increment 6 complete.
7. **Reverse DCF** (G3). Re-runs `project()` at each trial value and reports the implied value, the residual and the
   solve status (solved, no solution, several solutions), every root within the bounds; the price comes from
   Guohuan's dated local input (D-003). Planned by Claude (D-098, decision TT; Codex did not reply in time, for its
   review):
   - **7a, the price input**: `data/local/price_input.csv` (git-ignored; cik, price_date, close, currency,
     shares_basis, source_name, source_url_or_ref, recorded_by, recorded_at), the latest row dated on or before the
     cutoff, every field required, `aegis value price` to show it; Guohuan types the row, the platform never fetches
     a price (D-003, TT5 A). **Built** (`aegis value price`, D-099, METHODOLOGY §22.1); no Hershey price typed yet.
   - **7b, the solver**: scan the bounds, bracket every sign change, refine each root by bisection; solved, no
     solution or several solutions, with every root, the residual and any gaps; known answers on synthetic
     functions (one root, none, two, a root on a bound, a gap); no data. **Built** (`aegis.valuation.solver`, D-100,
     METHODOLOGY §22.2).
   - **7c, the reverse DCF**: `aegis value reverse --solve-for revenue-growth|gross-margin`, gated, one run log entry
     each with the price row in its settings. Each trial adds one sustained shift to the driver in every forecast year
     (TT2 A), re-projects the model and reruns the stub, FCFF, DCF and bridge; bounds -10 to +10 points scanned every
     0.5 point, roots to 0.0001 point (TT3 A); value per share rolled to the price date at the cost of equity, against
     the close (TT4 A). **Built** (`aegis value reverse`, D-101, METHODOLOGY §22.3), solved against the typed close of
     2026-11-27; the two shifts are in the valuation report, which is private (H3, D-245). **Increment 7 is
     complete.**
8. **Comps, last** (CC7). LTM multiples on 6–10 peers that Guohuan approves, ingested live with Guohuan's SEC
   User-Agent (environment variable only), each passing M1's QA, with dated local prices. Not a G3 criterion, so G3
   does not wait on it. Planned by Claude (D-102, decision UU; Codex did not reply in time, for its review):
   - **8a, the peer list**: eight US 10-K filers in branded packaged food and snacks proposed by Claude (MDLZ, GIS,
     KHC, SJM, CPB, CAG, MKC, HRL) in a curated CSV marked pending; ingest plan entries, dry run only. Nothing is
     downloaded until Guohuan approves the list. **Built** (`aegis value peers`, the guard in `aegis ingest`, D-103,
     METHODOLOGY §23.1); all eight approved by Guohuan (D-104).
   - **8b, the live ingest**: Guohuan runs `aegis ingest` with their own SEC_USER_AGENT (environment variable only),
     then M1's QA on each peer; a peer that fails QA is dropped and recorded, never patched. **Downloaded**
     2026-12-14 (D-105): all eight CIKs confirmed, but every peer fails M1's Hershey-shaped footing checks; the QA
     gate for peers is decision VV: Guohuan chose a comps QA over the numbers comps use (D-106).
   - **8c, LTM metrics and the comps QA**: four quarters of revenue, operating income, D&A and diluted EPS per peer,
     point in time, each peer passing the comps QA of D-106 (inputs reported, quarters adding to the year, the balance
     sheet used balancing) or dropped and recorded. Split (D-107): **8c-i built**, the engine and QA on a synthetic
     company; **8c-ii built** (D-108): the cited map and `aegis value comps-inputs`; at 2026-11-27 six peers pass,
     McCormick and Hormel are dropped (no share count reported). **8d built** (D-109): `aegis value multiples`; waits
     on the six peer closes for 2026-11-27 (Guohuan's). **8e-i built** (D-110): quartiles and the implied value per
     share, synthetic; **8e-ii built** (D-111): Hershey's inputs and `aegis value comps`; at 2026-11-27 EV / revenue
     gives a range a share, which rests on typed closes and is not shown (D-245). **Increment 8 complete.**
   - **8d, multiples**: peer closes typed into the local price input (D-003), then EV / revenue, EV / EBITDA and
     P / E at each close; EV from the latest balance sheet filed by the price date.
   - **8e, the cross-check**: median and quartiles, Hershey's own multiples at its close, and the value per share the
     peer quartiles imply, beside the DCF and never blended into it.
9. **G3 review**, as G2's (GATES). Planned (D-112; question XX):
   - **9a, the evidence run**: from a clean commit, the gated valuation chain at the 2026-11-28 cutoff (assumption gate,
     DCF, bridge, both grids, the reverse DCF on both drivers) logged to `outputs/run_log.jsonl`, the first real
     entries there (every run so far used a scratch log), so criterion 5 has evidence. The base run folder pinned by
     [another project] is not touched. **Done** 2026-12-14 01:22 EST from clean commit d3b5bcb: six entries, each
     started then shown (RUN_SUMMARY).
   - **9b, the criteria table**: GATES.md gains a G3 section with the five VALIDATION §4 criteria, each with its
     evidence level and links (tests, run records, the covenant review D-067, the liquidity schedule D-077 to D-079,
     the reverse DCF D-101, the run log of 9a), and the full offline suite from the clean commit. Comps (increment 8)
     are listed as built context, not a criterion (CC7).
     **Done** 2026-12-14 (GATES.md G3 section; suite from clean 3f8e890: 928 passed).
   - 9c: **provisionally passed by Claude** (D-113), pending Codex review (YY) and Guohuan's decision to commit it.
     **Codex confirmed: G3 passed** (YY, D-114). Increment 9 complete; the comps were revised to Codex's WW (D-114), the solver and the roll to its TT (D-115).
   - **9c, the verdict**: Codex reviews the table and gives the verdict; if Codex does not answer, Claude gives a
     provisional verdict marked for Codex review, and Guohuan decides whether to commit it. Guohuan's commit records it.
10. **Deliverables** (after G3; D-112): the draft credit committee memo, the draft equity valuation report and the
    stress-test demo, each built only from logged runs. Planned (D-116; Codex ZZ, all A with its amendments):
    - **10a, the evidence log**: every command a deliverable cites (credit, liquidity, comps and valuation) writes a
      run log entry with its inputs (run folder and input hash, the curated CSVs' SHA-256s, code commit) and a hashed,
      machine-readable result (the figures themselves, which today's valuation entries do not hold). Then the
      valuation chain is rerun into the real log from a clean commit, since D-115 changed the reverse DCF.
      Split by Claude (D-117): **10a-i built** (results in the run log; the valuation commands record their figures),
      **10a-ii built** (evidence lines from twelve credit, liquidity and comps commands with `--log`, D-118); **10a-iii
      done** 2026-12-14 04:58 EST from clean commit 79849b5: 18 entries in `outputs/run_log.jsonl` (RUN_SUMMARY).
      Slice 10a is complete.
    - **10b, the generator core and the credit memo**: `aegis deliver memo --as-of`, Markdown from a fixed template;
      every figure is a typed reference (log entry, field, period, unit, scenario), checked against its source entry
      by a test, not only a scan for digits; prose by Claude, labelled DRAFT, not investment advice, no claim of
      regulatory approval. **10b built** 2026-12-14 (`aegis deliver memo`, `aegis deliver check`, D-119); the real
      draft follows a rerun of its seven commands into the log from the clean commit.
    - **10c, the valuation report**: DCF, bridge, grids, reverse DCF, and comps as a labelled cross-check never
      blended into the value; L101 (the dividend gap, the single-source closes) disclosed wherever a rolled or
      implied value appears. **10c built** 2026-12-14 (`aegis deliver valuation`, D-120).
    - **10d, the stress demo**: `aegis deliver stress`, the base beside the downside, the four stresses and the macro
      set: covenant headroom, first funding gap, peak draw and refinancing need; sets failing D-006 labelled
      unvalidated, kept apart from shortfalls the model actually produces. **10d built** 2026-12-14 (`aegis deliver stress`, D-121).
    - **10e, review and close-out**: drafts and their manifests stay local (`outputs/<ticker>/deliverables/<time>/`,
      git-ignored); a copy goes to `docs/deliverables/` only after Guohuan's review, and a copy that shows a price
      only after Guohuan clears it under H3. Then M3 closes. **10e done** 2026-12-14 (D-122): Guohuan approved all three drafts and
      cleared the valuation report under H3; copies in `docs/deliverables/hsy/2026-11-28/`. **M3 complete.**

**Outputs** (CC8): Python only in M3. The covenant bridge, the liquidity schedule and the valuation are published as
run-folder sidecars and entries in the run record; a workbook extension comes later, once the methods are reviewed.

**Guohuan's part:** the covenant adjustment, seasonality and non-GAAP rows (H9); the hand check of the covenant
bridge; the downside set (guided, then approval); the stress sizes and qualitative scores; the ERP source and the
price input (D-003, H3); the peer list and the SEC User-Agent for peer ingest; for a later rate than
2026-11-28's, a new download (no key since D-236). Codex decides design questions first (CLAUDE.md).
- **Deliverables:** draft credit committee memo; draft equity valuation report; stress-test demo.
- **Acceptance (G3):** VALIDATION §4.

## M4 — Portfolio and treasury analytics

- **Depends on:** G3.
- **Work:** XBRL instance-document parser for dimensional data (EdgarTools vs Arelle spike, ≤1 day,
  judged on reproducing the pilot's manually extracted debt table); treasury module (cash conversion
  cycle, funding needs, rate
  shock on floating debt and refinancing, FX sensitivity from geographic disclosures, capital
  allocation at target leverage); universe of 20–30 screened nonfinancial issuers across sectors, each
  QA-gated (exclusions listed with reasons); issuer monitor with rule-based watchlist signals (labelled
  not a rating or PD); simulated exposures (seeded, labelled); Power BI star schema export.
- **Deliverables:** portfolio monitor dataset and app page; Power BI files with data dictionary.
- **Acceptance (G4):** VALIDATION §4.
- **Status (2026-12-21): route 2 under way, G4 still failed.** Guohuan chose one batch of 100 more issuers under the
  same rules (D-221; terms frozen in `docs/reviews/g4_design_v2_terms.md`). The
  170-name list is approved (D-224); the 300 new 10-Ks are downloaded (D-225), the judging
  commands, the register of pairs and the taxonomy files are ready (D-226, D-227). Round 7 judged all 170 and paused
  on five unreadable filings; those are recorded as defects and the three held issuers are cleared (D-228). Round 8,
  the one finished round: 46 of 170 admitted (D-229). The one recount: 23 count, 20 needed (D-230).
- **Status (2026-12-23): G4 passed under amended design v2**, recorded by Guohuan (D-231). v1's failure stays on record.
- **Status (2026-12-19): G4 still failed** (D-217, recorded by Guohuan): route 1, reserve 4, admitted 2 of 10 and
  left 12 of 23 eligible with no reserve left (D-214 to D-216). Only route 2, a change to the pre-registered design,
  remains; it is Guohuan's call.
- **Status (2026-12-16): built; G4 failed** (D-164: 11 of the 21 admitted issuers are eligible, below 20; criteria
  reviewed and confirmed by Codex, D-175, D-176; the routes that could reopen it are in GATES). Whether M5's case
  studies 2-4 may draw on this universe is left to M5 planning.
- **Status (2026-12-14):** planned (D-123, Codex AAA). Increment 1 diagnosed (D-124, Codex BBB): footings need
  each filing's calculation relationships, so the parser spike (increment 2) runs first, then increment 1 is built
  on it. Spike done (D-125, Codex CCC): Arelle reads the filings, EdgarTools is dropped; adding Arelle to the project
  waits on Guohuan's approval. Arelle added (D-126). Increment 1 sliced (D-127, Codex DDD): 1a footing engine built;
  1b Guohuan ingests the filings' XBRL and any further taxonomy years (planned, D-128, Codex EEE: 1b-i the 27-zip
  download, done; 1b-ii the zip reader and a taxonomy source inside ingest, built D-129; 1b-iii the taxonomy fetch,
  done: 106 files); 1c the issuer gate, built (D-130, Codex FFF): 4 of the 9 admitted. Increment 1 complete.
  Increment 3 planned (D-131, Codex GGG): 30 primary + 40 reserve candidates ranked by a frozen revenue rule;
  slices 3a to 3e. 3a built (D-132, Codex HHH): the rule as code; frames dropped for SEC's as-filed data sets;
  candidates verified in blocks of 50. 3b: Guohuan downloads the data sets (7 zips, 611 MB; done, D-133), then approves
  and downloads each block's submissions indexes until the first 70 places are verified (two blocks, all 70
  verified, D-134, D-135; order in `data/curated/universe_ranked.csv`). 3c: Guohuan approved the 30 + 40 (D-136).
  3d-i: `aegis universe xbrl-plan` (D-136); the primary plan has 90 zips. 3d-ii: downloaded (D-137, 98 MB); a gate preview admits 7 of 30 before the
  taxonomy fetch. 3d-iii: 8 SEC taxonomy files fetched and adopted (D-138, snapshot 114 files); the preview
  admits 8 of 30. 3e-i: `aegis universe gate` (D-139, Codex III). 3e-ii: round 1 recorded from a clean commit,
  8 of 30 admitted; reserve 1 released (D-140). Round 2: 12 of 40 admitted, Occidental held for review; reserve 2
  released (D-141). Reserve 2 downloaded, 3 taxonomy files adopted (D-142). Round 3: 17 of 50 admitted; reserve 3
  released (D-143). Round 4: 20 of 60 admitted and all count; the universe condition is met, reserve 4 not
  released (D-144). Review clearances built (`aegis universe review`, `data/curated/universe_reviews.csv`); Occidental's
  package of all 18 conflicts prepared (D-145) and approved by Guohuan (D-146); a trial gate run clears it and 21
  count. Round 5 recorded from the clean commit dc29fea: 21 of 60 admitted and all count, Occidental cleared
  (D-147). Increment 3 complete. Increment 4 planned (D-148, Codex KKK): slices 4a to 4f, the 21 counted
  issuers with Hershey as the reference. 4a built (D-149, Codex LLL): `aegis treasury inputs`, the frozen concept
  map (SHA-256 437eb722188a), Hershey 53 of 53 values equal to M1; all 21 issuers read. 4b built (D-150, Codex
  MMM): `aegis treasury funding`, the cash conversion cycle and the fiscal-year-end no-rollover funding stress.
  4c built (D-151, Codex NNN): `aegis treasury rates`, shocks on debt refinanced within twelve months; floating
  debt beyond that unavailable (partial). 4d built (D-152, Codex OOO): `aegis treasury fx`, translation of non-US
  revenue, an illustrative proxy; 10 of 21 issuers. 4e built (D-153, Codex PPP): `aegis treasury leverage`, own
  median net debt / EBITDA over three comparable 10-Ks and signed net-debt headroom; 2 of 21 issuers. 4f built
  (D-154, Codex QQQ): `aegis treasury table` and `aegis treasury check`; Hershey 16 of 16 equations hold.
  Clean evidence run logged (entry 97a1e53122c4, from ea02d0e). Increment 4 complete. Increment 5 planned
  (D-155, Codex RRR): 5a frozen rules and eligibility, 5b input QA and engine, 5c watchlist run. 5a built
  (D-156, Codex SSS): `data/curated/monitor_rules.csv` and the constants under one policy hash, `aegis monitor
  rules`. 5b built (D-157, Codex TTT): `aegis.monitor.engine`, bounds fire but never clear (policy now
  073a48dfc578), `admit.judge(through=...)`, the count applied again; synthetic tests only. 5c-i built (D-158,
  Codex UUU): `aegis monitor watchlist`; the preview has 9 of 21 eligible, so G4's universe criterion fails as
  frozen (reserve 4 cannot reach 20; Codex VVV1 A). 5c-ii logged the baseline (entry a74ee6b83235, exit
  QA_FAILED). Increment 5 stops here: G4's universe criterion fails as frozen. Next: Guohuan's call on a
  concept-map revision (or another design change) before any further download. Planned (D-159, Codex WWW):
  5d-i audit package, 5d-ii Guohuan approves map rows (new pinned hash; Hershey checks must hold), 5d-iii treasury
  table rerun, 5d-iv watchlist rerun; the result stands. Codex WWW (all A amended) applied: new proxies
  descriptive only, strict sums, every S1-S7 dependency in scope. Approved by Guohuan (D-160). 5d-i built:
  `docs/reviews/map_revision_2026-12.md`, candidates C1-C15. 5d-ii built (D-161, relayed "Take your
  recommendations"): map pin 826badc8b268 (C15 only), issuer rows `data/curated/treasury_issuer_rows.csv` pin
  5c41584865c3 (C1, C3-C11, C14); C2 pending, C12-C13 held (sign). 5d-iii part 1 (D-162): the logged rerun (entry
  8e6b4568714a, superseded) found summed rows losing a part's name; fixed. Part 2: logged again from clean
  4e82e94 (entry 367792fa4043), differing only in Quanta's two source labels. 5d-iv (D-163): watchlist logged from clean dde9bfc (entry
  3f534829f9ef), 11 of 21 eligible (was 9), exit QA_FAILED; the result stands, G4's universe criterion still fails.
  Slice 5d complete. **G4 recorded as failed by Guohuan (D-164)**: reserve 4 not downloaded; rules stay frozen.

**Increments** (each its own commit, or split into slices; data quality first, then the universe, then the tools):

1. **Issuer-neutral data QA** (AAA1 A, AAA2 A amended): rework the concept map and the footing checks so they hold
   for any US nonfinancial filer, not only Hershey's own lines; a line that is not reported is missing, never zero;
   rules frozen (and tested on Hershey and the eight downloaded peers) before any screening. No download. An issuer
   that still fails is an exclusion with its reason, never patched.
2. **Parser spike** (AAA4 A): one day at most, EdgarTools against Arelle in a scratch environment, each judged on
   reproducing Hershey's instrument-level debt table; installing either is Guohuan's call; the winner, if any, is
   adopted only by a later decision.
3. **Universe** (AAA3 A): Claude proposes 30 US nonfinancial issuers across sectors (no banks, insurers or REITs),
   with a common cutoff and filing-freshness rules; Guohuan approves the list and runs the download; each issuer runs
   the frozen QA; exclusions listed with reasons; the pool widens if fewer than 20 pass. Below 20, G4 fails.
   Rule fixed in D-131: 30 primary + 40 reserve ranked in advance, released in batches of ten; one-third cap per
   SIC division, also among the admitted.
4. **Treasury module**: cash conversion cycle, funding needs, a rate shock on floating debt and refinancing, FX
   sensitivity from geographic disclosures, capital allocation at target leverage; point-in-time, with tests.
   Planned in D-148 (Codex KKK): the 21 counted issuers, Hershey as an independent reference against M3; each
   issuer's latest 10-K before the cutoff, anchored at its fiscal year end; no download.
   - 4a: issuer-neutral concept map `data/curated/treasury_concepts.csv` (concept, unit, context, sign), frozen and
     tested on Hershey first; `aegis treasury inputs`; scope checked against each filing's presentation and
     calculation relationships; missing never zero; point-in-time test.
   - 4b: cash conversion cycle (average balances, actual fiscal days); 12-month funding need as a static
     no-rollover stress, before and after dividends, against usable cash.
   - 4c: rate shock (+100/+200/+300 bp, annualized) on identifiable floating-rate principal, apart from
     refinancing exposure, overlaps removed; unidentified floating debt stays unavailable.
   - 4d: FX as revenue sensitivity only (non-US revenue from tagged geography).
   - 4e: capital allocation at target leverage: own median net debt/EBITDA over three comparable positive-EBITDA
     years, grid +/-0.5x and +/-1.0x; headroom shown apart from FCF less dividends.
   - 4f: the universe treasury table, its run-log entry and the Hershey cross-check against M3.
5. **Issuer monitor and watchlist**: rule-based signals across the universe, each rule documented and unit-tested,
   labelled not a rating or a probability of default.
   Planned in D-155 (Codex RRR): the counted issuers; signals only from slice 4a-4e figures; each issuer's latest
   10-K usable at the as-of close and the one before it, both chosen after filtering by usable close, each as filed;
   no download unless the count falls below 20.
   - 5a: freeze together, before any monitor result: the signal rules and exact thresholds, their risk dimensions,
     and the eligibility rule (a minimum usable set: at least two assessable, independent dimensions, one of them
     profitability (S2) or funding (S4); required-input failures exclude the issuer from the G4 count, optional
     gaps stay unavailable). Rules: S1 net debt / EBITDA up >= 0.5x; S2 EBITDA <= 0; S3 interest cover < 3.0x or
     < 2.0x at +300bp (either breach fires; both legs must be assessed to clear); S4 funding need after dividends
     above usable cash; S5 FCF less dividends < 0; S6 cash conversion cycle up >= 15 days; S7 revenue down >= 10%.
     Changes need comparable periods. Filing freshness is data quality, not a signal.
   - 5b: the monitor's input QA and signal engine; reapply the counted rule (`admit.counted`, one-third SIC cap)
     after exclusions and, if fewer than 20 count, release reserve 4 (its download is Guohuan's call); tests for
     the missing-data logic, exact thresholds, the cap and reserve transitions; synthetic data only.
   - 5c: the clean, logged universe run: the watchlist (S2 or S4 alone, else two distinct risk dimensions; shown
     indeterminate when unavailable signals could change a negative result), ranked by breadth then frozen
     position, with coverage shown; Hershey as the reference; labelled a rule-based monitor, not a rating or a
     probability of default. Earlier as-of dates on the frozen November cohort are fixed-cohort diagnostics only
     (membership used later information); a test that a later filing cannot change earlier inputs.
6. **Simulated exposures**: seeded, flagged simulated on every row and in every view. Planned (D-165, Codex
   YYY): a simulated credit book (term loans, revolvers committed and drawn, bond holdings; funded and undrawn kept
   apart), sized independently of the filings from a frozen, hashed seed and ranges, stable per CIK; all 21
   admitted issuers, Hershey excluded; G4-failed noted everywhere.
   - 6a: `configs/exposures.toml` (pinned) and the generator; tests for repeatability, order independence, limits
     and labels (synthetic). Built (D-166): `aegis.portfolio.exposures`, SHA-256 draws, seed 20261216.
   - 6b: `aegis portfolio exposures`: pinned watchlist entry, one watch state per issuer, many-to-one join, totals
     by watch state reconciled with the detail, config and output hashes logged; tests for cardinality, missing
     and conflicting states and totals; a clean logged run. Built (D-167); logged from clean aab4153 (entry
     af6e1196fb30). Increment 6 complete.
7. **Power BI star schema** (AAA5 A): CSV and Parquet, tested keys, relationships and measures, a data dictionary;
   native Power BI rendering unverified (macOS). Planned (D-168, Codex ZZZ): facts only from the three pinned logged
   results (treasury 367792fa4043, watchlist 3f534829f9ef, exposures af6e1196fb30), cross-checked; five dimensions
   and four facts, treasury keyed by CIK x figure x fiscal year end; CSV and Parquet (DuckDB) staged with a manifest
   and published together; exact source text beside typed values; nulls kept; simulated and G4 labels in every view.
   - 7a: schema definition, builder and tests on synthetic multi-year and reference fixtures. Built (D-169):
     `aegis.export.powerbi`, DuckDB writes both formats; a scratch build from the real results ties to the logs.
   - 7b: `aegis export powerbi` over the pinned entries, the generated `docs/POWERBI.md`, a clean logged run.
     Built (D-170). Logged run: entry 2db799321329 (code e3836c2), 9 tables in `outputs/powerbi`, ties to the logs.
8. **App page** (AAA6 B): a read-only Streamlit page over `outputs/`; adding Streamlit is Guohuan's call.
   Planned (D-171, Codex AAB): reads only the logged Power BI export (entry 2db799321329), every hash verified,
   an error and no data on mismatch; logic in `aegis.app.views`, tested without Streamlit; Streamlit a pinned
   optional extra.
   - 8a: `aegis.app.views` (watchlist by state, issuer drill-down, simulated book totals, data-quality panel) and
     tests on synthetic exports, including tampered files; no new dependency. Built (D-172); on the real export the
     views tie to the logs.
   - 8b: after Guohuan approves and installs the `app` extra: the Streamlit page, a headless AppTest smoke test,
     a screenshot in the docs. Built (D-173): Streamlit 1.68.0 approved and installed by Guohuan (20 packages);
     `src/aegis/app/page.py`, local-only config, AppTest tests, screenshot. Increment 8 complete.
9. **G4 review**: the criteria table in GATES, then the verdict. Planned (D-174, Codex AAC): every criterion re-checked
   from one clean commit with its commands, results and evidence hashes, each with its own status; the verdict stays
   failed (D-164, 11 eligible).
   - 9a: built (D-175): the evidence re-run at 1a94295 and the criteria table in GATES (Claude's provisional
     review): the universe criterion failed, the other three met; the verdict stays failed.
   - 9b: built (D-176): Codex re-ran the evidence and confirmed the verdict; GATES keeps the two routes to reopen G4
     apart (reserve 4 under the frozen rules, or a design change; both Guohuan's call); README status brought up to
     date; M5's case studies 2-4 left to M5 planning.

   **Codex confirmed: G4 failed** (AAD, D-176). Increment 9 complete; M4 built with G4 failed.

## M5 — AI-assisted decision committee and reporting

- **Depends on:** G3 (and M4 for case studies 2–4).
- **Work:** committee workflow (credit officer, equity analyst, treasury, independent validator
  roles), each producing a structured opinion with dissent; humans sign off. Numbers are injected
  from the output registry and never typed by a model. Numeric-claim checker. Three or four case
  studies: the pilot plus 2–3 (for example RSG, PKG and a Canadian issuer if its 40-F XBRL passes
  QA). Executive presentation.
- **Deliverables:** committee packs, final credit memo, final valuation report, presentation.
- **Acceptance (G5):** VALIDATION §4.
- **Status (2026-12-16):** planned (D-177, Codex AAE, all A amended). Opinions are drafted in-session, never by
  code: Claude drafts the credit officer, equity analyst and treasury opinions; Codex, a different model, drafts the
  independent validator's before seeing them; Guohuan signs off each exact pack. Case studies: Hershey at full
  depth; Fluor (on the watchlist) and Apple (off) at the depth M4 built, labelled under the failed G4. No new
  dependency.
  1. **Checker and committee record.** 1a **built** (D-178): the claim check made exact (each figure in its slot, for its
     issuer, period, scenario and unit; swap tests; L132 closed). 1b: the committee record (role, stance, reasons,
     conditions, dissent, sign-off bound to the pack's hash), fact, assumption and judgment tags, and a date, basis
     and as-of stamp on every report; 1b-i **built** (D-179: the record, the labels and `aegis committee check`, on
     synthetic packs), 1b-ii **built** (D-180: the stamp on every new draft and opinion, recomputed by the checks;
     only the three approved M3 drafts may lack one). Increment 1 complete.
  2. **The Hershey committee pack** and the final credit memo and valuation report (the approved M3 drafts plus the
     committee's decision). Planned (D-181, Codex AAI): the committee decides whether to hold the simulated credit
     exposure the pinned generator gives Hershey, a standalone case (the M4 book and the G4 count unchanged); the
     outcome follows a checked rule, and an unresolved withhold blocks sign-off; the validator's opinion is drafted
     blind; Guohuan alone approves the exact pack; the finals are built from the entries the approved drafts pin and
     the logged decision, with every statement labelled. Slices: 2a-i the committee side (the outcome rule,
     `aegis committee approve`, `aegis committee log`); 2a-ii the deliverables side (Hershey's simulated exposure and
     its note, the final kinds); 2b the Hershey pack, signed by Guohuan; 2c the finals. 2a-i **built** (D-182, Codex AAJ:
     reservation ids, explicit pass criteria, command lines parsed, the decision logged once and from clean code only).
     2a-ii **built** (D-183, Codex AAK: Hershey's simulated hold case, logged apart from the M4 book with the basis
     "simulated, no filing", and its stamped, labelled exposure note); the finals become slice 2a-iii.
     2a-iii-a **built** (D-184, Codex AAL: the final memo of a signed pack, every figure from the entry its approved
     draft pins, the decision listed under Sources and stamped, the M3 template mapped by reversible edits and
     labelled). 2a-iii-b **built** (D-185, Codex AAM: the final valuation report on the same machinery, the comps
     at their own cutoff, the observed close a Fact set apart from what it implies). 2b splits in two (D-186, Codex
     AAN): 2b-i Hershey's hold case logged and its exposure note built and reviewed; 2b-ii the three opinions fixed
     before Codex's blind validator opinion, a committee check that no quote in the decision clashes with a final's
     pins, the record, and Guohuan's sign-off. 2b-i **done** (D-187: the hold case logged as run log entry
     7e3e1f71d31b, and its exposure note, approved by Guohuan, in `docs/deliverables/hsy/2026-11-28/`).
     2b-ii-a **built** (D-188, Codex AAO: the committee's check runs the finals' own pins before the sign-off and
     names the finals a pack can produce); 2b-ii-b **done** (D-189 to D-191: the opinions fixed blind both ways,
     the record, and Guohuan's sign-off of the pack in `docs/committee/hsy/2026-11-28/`); 2c: the decision logged
     (D-192, entry 05ef8dfc2440) and the finals' wording fixed; both finals **approved** by Guohuan and in
     `docs/deliverables/hsy/2026-11-28/` (D-193). Increment 2 **complete**.
  3. **Case studies:** Fluor and Apple. Planned (D-194, Codex AAQ): a `case-study` deliverable per issuer from
     hash-bound extracts of the three M4 entries, keeping the failed G4 and saying what the case cannot say; a
     committee pack per issuer on its simulated exposure, signed by Guohuan; a final case study with the logged
     decision, blocked by an unresolved withhold. Slices: 3a the kind and its final; 3b Fluor; 3c Apple.
     3a-i **built** (D-195, Codex AAR: universe-wide M4 entries quoted by each issuer's own rows, the
     watchlist's release exit, the book's pinned watchlist, totals summed); 3a-ii **built** (D-196: the final case
     study, the case study's template plus listed edits and the decision). 3b: Fluor's case study **approved**
     by Guohuan and in `docs/deliverables/flr/2026-11-28/` (D-197); its pack: Claude's three opinions fixed by
     hash (D-198), then Codex's blind validator opinion; the validator opposes, so the pack declines, and the
     equity analyst's withhold leaves it unsigned and not final, with no Fluor final (D-199, Codex AAT1 A; L143).
     3b **done**. 3c: Apple's case study **approved** by Guohuan and in `docs/deliverables/aapl/2026-11-28/`
     (D-200); its pack: Claude's three opinions fixed by hash (D-201), then Codex's blind validator opinion and the record:
     approve with conditions (D-202), signed by Guohuan (D-203); the decision logged and Apple's final case study **approved** and in
     `docs/deliverables/aapl/2026-11-28/` (D-204). Increment 3 **complete**.
  4. **Executive presentation:** Markdown slides from the same checked renderer. Planned (D-205, Codex AAV): a
     `presentation` deliverable quoting only approved deliverables, each source bound to its issuer, kind and
     manifest hash; stamped from all its sources; warnings on the slides they affect; Fluor's unsigned decline stated
     as a Fact. Slices: 4a the kind on synthetic sources; 4b the real deck, approved by Guohuan. 4a **built**
     (D-206: sources bound and re-checked, finality claims checked against the packs, warnings as fixed markers,
     the stamp from every source; the command line comes with 4b). 4b: the deck and its command built (D-207);
     Guohuan approved the deck, in `docs/deliverables/m5/2026-11-28/presentation/` (D-208). Increment 4 is
     **complete**.
  5. **G5 review.** Planned (D-209, Codex AAW): one clean commit, every check re-run and recorded in GATES; Claude
     drafts the review, Codex reviews it, Guohuan records the verdict. The approved stress demo has no stamp or
     labels and three signed Hershey opinions quote it, so G5 waits for a stamped, labelled stress report (AAW2 B);
     the dissent criterion holds for all three packs, Fluor's included (AAW3 A). Slices: 5a the final stress report
     of the signed Hershey pack, approved by Guohuan; 5b the evidence re-run and criteria table; 5c Codex's review;
     then Guohuan's verdict. 5a **built** (D-210, Codex AAX: the stress report outside the committee's finals, since a
     final would break L138's one-entry rule); Guohuan approved the report, in `docs/deliverables/hsy/2026-11-28/`
     (D-211). 5a **done**. 5b **done** (D-212: all four criteria met at 8a82a00, the three M3 drafts named; provisional
     verdict passed, in GATES). 5c: Codex reproduced it and confirmed (AAY). Guohuan recorded **G5 passed** (D-213).
     M5 is **complete**.

## M6 — Public release and reproducibility audit

- **Depends on:** G4 and G5. Both passed (G5 on 2026-12-18, D-213; G4 under amended design v2 on 2026-12-23, D-231).
  **Planned (D-232, Codex BAI); increments 1, 1b and 2 to 7 built (D-233, D-236 to D-244); 8, the release, done
  (D-245 to D-252). G6 closed with one waiver on 2026-12-26 (D-250); public since then (H8, D-251).**
  M5's approved reports were written before the pass, and those that mention G4 still say it failed (L153).
- **Work:** a keyless **public fixture** built only from inputs cleared for redistribution (if no
  price is cleared under H3, the public DCF and credit case stay populated and reverse DCF needs a
  local price input); clean-machine reproduction of the fixture to canonical checksums;
  reproducibility report; README and install guide; technical documentation; Streamlit app opening
  on the populated pilot case, with controls over a bounded precomputed scenario grid (no live API
  keys); mandatory native Excel check; demo script; licensing review of every shipped file;
  LIMITATIONS; and one private item (D-246).
- **Human approval (H8):** public GitHub repository and any hosted app.
- **Acceptance (G6):** VALIDATION §4.
- **Increments** (each its own commit, or split into slices):
  1. **Screening and a clean clone.** A list of every tracked file with its source and whether it may be shipped, the
     terms of each data source read and cited, and a scan for private details; from it, the release allowlist. The 7
     tests that fail in a fresh clone (L154) are fixed without hiding them: each runs on a committed fixture or skips
     with its reason. CI actions pinned to commit SHAs (L16). Guohuan chose the MIT licence. **Built**
     (D-233): `aegis release check` over `configs/release.toml`, terms in `docs/RELEASE_SOURCES.md`; a new environment
     with an empty home folder and no local data passes the suite.
  1b. **Rates from their own publishers** (D-234, Codex BAJ1). FRED's terms bar how it was used. The Treasury yields and
     the federal funds rate come from the Federal Reserve Board's H.15, and the corporate rate from the US Treasury's
     HQM file, each with its own strict reader and its own rule for when a rate counts as published. **Built** (D-236,
     Codex BAK): the WACC, the DCF, the bridge, the grids, the reverse DCF and the macro scenario run again and give the
     approved figures. The FRED data were deleted first (D-235); its loader and the holds that named it are gone.
     Whether to write to the Bank is Guohuan's decision.
  2. **M4 on design v2** (L153). The treasury table, simulated book and Power BI export are rebuilt once from the
     existing recount (entry 8c6233959439) as new logged entries, with 46 admitted and 23 counted kept apart and the
     notes corrected. No rule, map or exposure setting changes. v1's entries and M5's approved reports stay. **Built**
     (D-237, D-238, Codex BAN): entries d905f8c5d8b6, 52e16bb7fee5 and bf47b543c90a, each logged once from one
     clean commit, and the app page shows them.
  3. **The public fixture.** Hershey's quarterly facts and the few rate observations the case needs are added, if
     their terms allow it; one command rebuilds the case from statements to DCF and grids, without a key, and compares
     canonical checksums. A read-only extract of the cited run log entries lets a clone check the reports. Reverse DCF
     and comps stay local unless Guohuan clears closing prices (H3; not cleared, D-245). **Built** (D-239, Codex BAT):
     `aegis reproduce` over `data/public/`; 6 forecasts and 15 results are the same as approved, and 9 of 14 reports
     and packs can be checked. The other five need the typed close (L160).
  4. **The app** opens on the Hershey case, with a bounded grid of scenarios computed in advance. No live key. **Built**
     (D-240, D-241, Codex BAW): six approved scenarios and two approved grids of 25 values, read from `data/public/`;
     the monitor's tabs read a public copy of design v2's logged export, so the whole page works in a clone.
  5. **Documents.** A short README for a first-time reader, install guide, technical documentation, reproducibility
     report, and a full pass over LIMITATIONS. **Built** (D-242, Codex BAZ): with a guide to every command, and tests
     that hold the documents to the code and the data. The guides were followed line by line in a new place. The
     reproducibility report names the second machine since increment 8 (D-246).
  6. **The Excel check** (E5): Guohuan opens, edits and recalculates the workbook in Excel; the result is logged.
     **Built** (D-243, Codex BBC): `aegis excel` prepares two copies and compares what Excel stored with the model and
     with LibreOffice. Excel for Mac agrees with both. Claude worked in Excel on Guohuan's word. No person has done it
     by hand, and Guohuan waived that for gate G6 (D-249).
  7. **Demo script.** It claims nothing the gates do not show. **Built** (D-244): `docs/DEMO.md`, a tour of the page in
     five minutes with the words to say, and `scripts/demo.command` to start it with a double-click on a Mac. Tests hold
     every figure to the page and the approved results. A private part of this step is not described here (D-246).
  8. **Release.** Guohuan creates a private repository from the allowlist (H2); CI must be green on the exact release
     commit; the fixture is reproduced on a second machine; then the G6 review and Guohuan's decision on making it
     public (H8). Hosting an app is a separate approval. **Done** (D-245 to D-252): Guohuan decided to publish no share
     price (H3) and allowed a private repository (H2). `aegis release export` makes its files. A first upload on
     2026-12-25 was a trial, green on GitHub's Linux machine (D-246), and Codex reviewed the step (D-247). The typed
     closes agree with a second source, Codex's condition at G3 (D-248, L101). On 2026-12-26 Guohuan made the public
     repository anew, without the trial. Its first run is green, the case is the same there, G6 is closed with one
     waiver, and Guohuan made it public by their own hand (H8, D-250, D-251). On 2026-12-27 Codex reviewed the waiver,
     the verdict and the public files: the verdict stands, and its corrections are made (D-252).
