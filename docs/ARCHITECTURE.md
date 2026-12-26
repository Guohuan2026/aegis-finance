# Architecture and module interfaces

**This is the first design, written on 2026-11-25, before anything was built.** It is kept because the code and the
decisions refer to its sections; a few lines were brought up to date later (D-236, D-239, D-240). How Aegis is built
today is in [TECHNICAL.md](TECHNICAL.md), and section 8 there says where the result differs from this design.

## 1. Design principles

1. **Single source of truth.** Immutable raw snapshots go into one DuckDB database, which feeds every
   module. Modules never fetch data themselves.
2. **Pure calculation core.** Engines are pure functions with typed inputs and outputs and no I/O, so
   they can be tested with known answers and property-based tests.
3. **Lineage on every output.** Each computed row carries the `run_id`, which pins the data
   snapshot, concept-map version, assumption-set hash and git commit.
4. **Facts, assumptions and judgments are different types.** Facts come from filings. Assumptions
   are parameters with a stated basis. Judgments (qualitative scores, illustrative covenants, base-case
   choices) need a named approver.
5. **Views never hold logic.** The Streamlit app, reports and Power BI exports read engine outputs.
   The app's editable controls select from a bounded, precomputed scenario grid and are labelled as
   such, so the hosted demo needs no keys and no live calculation (D-005 as amended).
   The one deliberate exception is the Excel workbook: its formulas re-implement the model
   independently, and CI reconciles the two.
6. **No balancing plug.** Cash comes from the cash-flow statement and the balance-sheet identity is a
   test, never a forced figure.
7. **Minimal infrastructure.** Python, DuckDB, Parquet, Make and GitHub Actions. No orchestration
   framework, no server database, no microservices.

## 2. Layers and data flow

```
           SEC EDGAR       Fed H.15, US Treasury  Bank of Canada   Analyst inputs (local)
               |                  |                   |                     |
        [1 ingest] --- raw snapshots + SHA-256 manifest (data/raw, immutable) |
               |                                                            |
        [2 store] DuckDB: filing, fact (all vintages), macro_obs, price_input
               |
        [3 standardize] concept_map (versioned) -> std_financials (as-first-reported | latest | as-of D)
               |
        [4 accounting QA] identities, roll-forwards, coverage, scale, golden values -> qa_result  ==> GATE
               |
        [5 model] HistoricalStatements + AssumptionSet(bear/base/bull) -> ModelResult (3 statements)
               |                \
        [6 credit]  [7 valuation]  [8 treasury]            [10 excel export] <- formulas, independent
               \        |         /                               |
                [9 portfolio monitor] (20-30 issuers, simulated exposures)   CI: recalc + reconcile
                         |
        [11 reporting] memo / valuation report / committee pack (numbers injected, claim-checked)
        [12 exports]   Streamlit app (reads precomputed outputs), Power BI star schema (Parquet/CSV)
```

## 3. Package layout (proposed)

```
aegis-finance/
  src/aegis/
    ingest/        plan.py, snapshot.py, sec.py, boc.py, frb.py, ust.py  # network I/O lives only here
    store/         schema.sql, db.py, vintages.py
    standardize/   concept_map.csv, statements.py, derive.py
    qa/            checks.py, golden.py
    runlog.py      the run log and the valuation gate (built, D-090); results and evidence lines (D-117)
    release.py     which files may be published, and the check of it (M6, built, D-233)
    reproduce.py   Hershey's case rebuilt from data/public and compared with the approved results (M6, built, D-239)
    model/         assumptions.py, freeze.py (built, D-089), engine.py, schedules.py (debt, PP&E, working capital, tax, equity)
    credit/        quarterly.py (built, D-064), covenants.py (built, D-065), metrics.py (built, D-068),
                   leases.py (built, D-069), adjusted.py (built, D-070), cfads.py (built, D-071),
                   maturities.py (built, D-072), ltm.py (built, D-073), stress.py,
                   risk.py (built, D-088; the planned qualitative.py)
    valuation/     fcff.py (built, D-092), wacc.py (built, D-093), dcf.py (built, D-095), bridge.py (built, D-096), grids.py (built, D-097), price.py (built, D-099), solver.py (built, D-100), reverse_dcf.py (built, D-101), peers.py (built, D-103), comps_inputs.py (built, D-107), multiples.py (built, D-109), comps.py (built, D-110), sensitivity.py
    treasury/      seasonality.py (built, D-074), liquidity.py (3b-i and 3b-ii built, D-077, D-078), coverage.py (3c built, D-079), conversion.py, rate_fx.py,
                   capital_allocation.py
    portfolio/     universe.py, monitor.py, exposures.py
    report/        templates/, render.py, claims.py (numeric-claim checker)
    export/        excel.py, powerbi.py
    app/           case.py (Hershey's case, built, D-240), views.py (the monitor, built, D-172, D-241) and page.py, the
                   only file that imports Streamlit (built, D-173); all read only data/public
    lineage.py     explain(value_ref) -> provenance chain
    cli.py         aegis ingest | build | qa | model | report | export
  tests/           unit/, invariants/, reconciliation/, golden/, network/ (opt-in)
  configs/         ingest.toml (download plan + BoC allowlist, D-029), scenarios/<ticker>_<asof>.yaml
  data/            raw/ (git-ignored, immutable), local/ (git-ignored analyst inputs), manifests/ (committed)
  outputs/         generated artefacts (git-ignored except release snapshots); <ticker>/runs/<run id>/ behind
                   <ticker>/current.json (D-049, D-053, D-060)
  docs/
```

## 4. Module interfaces (Python contracts)

Types are frozen dataclasses. Tabular payloads are pandas DataFrames whose column contracts are
checked at module boundaries by a small in-house validator (no extra dependency unless one proves
necessary).

```python
# ---- 1 ingest (only module allowed network access) ----
def fetch_sec_companyfacts(cik: int, *, user_agent: str, raw_root: Path) -> Snapshot
def fetch_sec_filing_index(cik: int, *, user_agent: str, raw_root: Path) -> Snapshot
def fetch_sec_instance(accession: str, *, user_agent: str, raw_root: Path) -> Snapshot  # dimensional data
def fetch_us_rates(source: str, *, raw_root: Path) -> Snapshot   # built as aegis.ingest.frb and ust: one keyless file each (D-236)
def fetch_boc(series: str, *, raw_root: Path) -> Snapshot

@dataclass(frozen=True)
class Snapshot:
    snapshot_id: str        # sha256 of bytes
    source: str             # "sec.companyfacts" | "sec.instance" | "boc.valet" | "frb.h15" | "ust.hqm" | ...
    url: str
    retrieved_at_utc: datetime
    path: Path
    license_class: str      # "public_domain" | "attribution_required" | "local_only"

# ---- 2 store ----
def load_snapshot(con: duckdb.DuckDBPyConnection, snap: Snapshot) -> int        # rows inserted, idempotent

# ---- 3 standardize ----
Basis = Literal["as_first_reported", "latest", "as_of"]
def historical_statements(con, cik: int, *, basis: Basis, as_of: date | None = None,
                          freq: Literal["FY", "Q"] = "FY") -> HistoricalStatements

@dataclass(frozen=True)
class HistoricalStatements:
    cik: int
    periods: tuple[Period, ...]          # actual start/end dates
    lines: pd.DataFrame                  # [line_item, period_end, value, derivation, source_fact_ids]
    map_version: str
    as_of: date | None

# ---- 4 accounting QA ----
def run_accounting_checks(hist: HistoricalStatements) -> list[CheckResult]   # identity, roll-forwards, coverage, scale
def reconcile_golden(hist: HistoricalStatements, golden_csv: Path) -> list[CheckResult]

# ---- 5 three-statement model ----
@dataclass(frozen=True)
class AssumptionSet:
    assumption_set_id: str               # content hash
    cik: int
    scenario: str                        # "bear" | "base" | "bull" | "stress:<name>"
    as_of: date
    horizon_years: int                   # default 5
    values: Mapping[str, tuple[float, ...]]   # e.g. revenue_growth, gross_margin, dso, capex_pct_rev, ...
    basis: Mapping[str, str]             # per key: "hist_3y_avg" | "guidance:<accession>" | "judgment:<approver>" | "macro_link"
    approved_by: str | None              # judgment-based sets need a human approver before reports are published

def project(hist: HistoricalStatements, a: AssumptionSet, debt: DebtSchedule) -> ModelResult

@dataclass(frozen=True)
class ModelResult:
    run_id: str
    income_statement: pd.DataFrame       # [line_item, period, value]
    balance_sheet: pd.DataFrame
    cash_flow: pd.DataFrame
    schedules: Mapping[str, pd.DataFrame]   # debt, ppe, working_capital, tax, equity
    checks: list[CheckResult]            # identity and roll-forward residuals per period

# ---- 6 credit ----
def credit_metrics(m: ModelResult, hist: HistoricalStatements, policy: MetricPolicy) -> pd.DataFrame
def cfads(m: ModelResult) -> pd.DataFrame
def maturity_ladder(instruments: pd.DataFrame, m: ModelResult, facilities: pd.DataFrame) -> pd.DataFrame
def test_covenants(m: ModelResult, covenants: Sequence[CovenantDef]) -> pd.DataFrame  # value, threshold, headroom %
def stress(hist, base: AssumptionSet, debt, shocks: Sequence[Shock]) -> StressResult      # re-runs project()

@dataclass(frozen=True)
class CovenantDef:
    covenant_id: str
    metric: str                          # e.g. "consolidated_ebitda / consolidated_interest_expense"
    operator: Literal[">=", "<="]
    threshold_schedule: Mapping[date, float]   # step-downs by test date
    test_frequency: Literal["quarterly_ltm", "annual"]
    applicability: str                   # when the test applies (e.g. only while drawn, springing above x% usage)
    ebitda_definition: str               # line-by-line addback policy incl. caps, from the agreement
    cash_netting: str | None             # permitted netting of cash, with any cap
    source: str                          # "credit_agreement:<accession>#<section>" or "illustrative:<approver>"
    amendments: tuple[str, ...]          # accession numbers of amendments applied, in order

def reconstruct_covenant(hist: HistoricalStatements, cov: CovenantDef, test_date: date) -> CovenantBridge
    # line-by-line bridge from reported figures to the covenant ratio at a named test date (hand-checked in G3)

# ---- 7 valuation ----
def fcff(m: ModelResult) -> pd.DataFrame
def wacc(inputs: WaccInputs) -> WaccResult       # rf (Treasury), ERP (cited), bottom-up beta at peer target D/E, Kd
def dcf(m: ModelResult, w: WaccResult, terminal: TerminalSpec, bridge: EquityBridge) -> DcfResult
    # TerminalSpec ties reinvestment to growth: reinvestment rate = g / RONIC (stated), so terminal
    # growth is never free. EquityBridge is dated: debt, leases (if in FCFF definition), pensions,
    # NCI, cash, investments, and an explicit treatment of each share class.
def reverse_dcf(hist: HistoricalStatements, base: AssumptionSet, debt: DebtSchedule, w: WaccResult,
                terminal: TerminalSpec, bridge: EquityBridge, price: PriceInput,
                solve_for: Literal["revenue_growth", "ebit_margin"],
                bounds: tuple[float, float]) -> ReverseDcfResult
    # Re-runs project() at every trial value, so reinvestment and cash flows stay consistent.
    # ReverseDcfResult: implied_value | None, price_residual, status ("solved" | "no_solution" |
    # "multiple_solutions"), all roots found within bounds.
def comps(universe: pd.DataFrame, prices: pd.DataFrame, as_of: date) -> pd.DataFrame  # LTM multiples only
def sensitivity(fn: Callable[..., float], grid: Mapping[str, Sequence[float]]) -> pd.DataFrame

# ---- 8 treasury ----
def liquidity_schedule(hist_q: HistoricalStatements, m: ModelResult, instruments: pd.DataFrame,
                       facilities: pd.DataFrame, min_cash: float) -> LiquidityResult
    # Quarterly: unrestricted cash, dated maturities, net drawable commitments after usage and
    # restrictions, operating cash bridged to CFADS; reports first funding gap, peak draw, refinancing need
def cash_conversion(hist: HistoricalStatements, m: ModelResult) -> pd.DataFrame       # DSO, DIO, DPO, CCC
def rate_shock(m: ModelResult, instruments: pd.DataFrame, bp: Sequence[int]) -> pd.DataFrame
def fx_sensitivity(segment_currency_mix: pd.DataFrame, shocks: Sequence[float]) -> pd.DataFrame

# ---- 9 portfolio ----
def screen_universe(con, ciks: Sequence[int], as_of: date) -> pd.DataFrame   # QA-gated; failures listed, not patched
def monitor(screen: pd.DataFrame, exposures: pd.DataFrame, rules: Sequence[WatchRule]) -> pd.DataFrame

# ---- 10-12 outputs ----
def build_workbook(hist, a: AssumptionSet, debt, path: Path, authorization=None) -> Built  # live formulas; Built = path, manifest, input hash (D-045)
def recalc_and_read(path: Path) -> pd.DataFrame                                      # LibreOffice headless
def render_report(kind: str, ctx: ReportContext, out: Path) -> Path                  # numbers injected by reference
def check_numeric_claims(text: str, registry: OutputRegistry) -> list[Unmatched]
def explain(value_ref: str) -> list[LineageStep]                                     # memo number -> raw bytes
```

## 5. Key modelling conventions (proposed; see DECISIONS.md)

- **Units.** Model in the reporting currency, in millions, at full floating-point precision. Rounding
  happens only for display.
- **Horizon.** Five annual forecast years. In M3 the pilot also gets a **quarterly liquidity
  schedule** built from quarterly history and dated maturities, not an annual figure spread over
  quarters. A year-end cash balance can be positive while one quarter is short, and lenders care
  about that quarter (Codex review; a test covers exactly this case).
- **No circularity (D-006, resolved).** Interest is computed on opening balances plus explicit,
  time-weighted scheduled debt movements (a bond maturing mid-year accrues interest for the part of
  the year it is outstanding). Discretionary revolver draws and repayments happen at the close of each
  modelled period. Quarterly periods are used where funding timing matters. Python and Excel share
  this waterfall without iterative calculation. An average-balance fixed-point solve with matched rate
  and timing assumptions is the validation benchmark. The gate is whether the convention changes a
  funding-gap or covenant conclusion (VALIDATION §3), not a percentage of interest expense.
- **Revolver as the funding valve.** A minimum cash balance is held. Shortfalls draw the revolver up to
  its undrawn commitment (less the commercial paper it backstops); surpluses repay revolver draws
  only, then stay as cash. Commercial paper and bank borrowings are repaid when due, each by its own
  rollover assumption. If a shortfall exceeds revolver availability, the model reports a pro forma
  funding need (funding gap); a modelled annual debt-service shortfall before distributions is
  reported separately. It never fabricates funding (D-042).
- **Repurchases under their authorizations (K4, L5; D-042, D-043).** Program purchases are capped by
  the cited remaining authorization, bridged for authorizations added later (used in sequence, never
  for purchases made before their approval) and for purchases already disclosed in a forecast year,
  which floor that year. Offset purchases replace shares issued under incentive plans and use no
  authorization. The mechanical set is capped visibly; an explicit set beyond the authorization is
  refused, since a new authorization is an assumption that needs approval (H5).
- **Scenarios** are complete assumption sets (bear/base/bull), not multipliers on base outputs. Stress
  tests are named shocks applied to an assumption set and re-run through the same engine.
- **Labels.** Heuristic scores are labelled "rule-based indicator — not a probability of default or a
  credit rating". Illustrative loan structures are labelled "illustrative — not an actual facility".

## 6. Specialist responsibilities (how work is organised)

| Role | Owns | Evidence it must produce |
|---|---|---|
| Data engineering | ingest, store, snapshots, manifests | Hash manifest; idempotent loads; network tests |
| Accounting and reporting | concept map, standardisation, QA | Identity and roll-forward checks; golden-value reconciliation with citations |
| Corporate-finance modelling | model engine, schedules, Excel builder | Invariant tests; Excel–Python reconciliation |
| Credit underwriting | credit metrics, covenants, stress, memo | Covenant definitions cited to the agreement; headroom tables; labelled heuristics |
| Equity research | DCF, WACC, comps, reverse DCF, thesis | Known-answer valuation tests; sensitivity grids; dated thesis with counter-thesis |
| Treasury and risk | liquidity, conversion, rate and FX stress, portfolio monitor | Funding-gap tests; rule definitions |
| Independent validation | validation suite, re-implementations, review log | Tests written from filings and formulas, not from the engine's own outputs |
| Executive reporting | templates, committee pack, release docs | Numeric-claim checker passing; facts, assumptions and judgments marked |

These are responsibilities, not separate programs. Agent reviews (for example by Codex) are
recorded, but they never replace the evidence in the right-hand column (see `docs/VALIDATION.md`).

## 7. Audit trail

- `docs/DECISIONS.md`: human and delegated decisions (date, question, answer, action).
- DuckDB `override` and `qa_result` tables in the store; `run_log` comes with M3 (see `docs/DATA_SCHEMA.md`).
- Run records (D-053): each published run folder holds `model.run.json` with every effective input pinned and
  the engine's values beside the workbook; `aegis runs` rebuilds the index tables `model_run`, `assumption_set`,
  `assumption` and `forecast_line` from the folders. With `--reconcile`, the folder also holds LibreOffice's
  recalculated copy and the reconciliation report (D-054).
- Git history is preserved (no rewrites). Every run records the commit SHA and the tree's state; a run from a
  dirty or unknown tree is published only with `--allow-dirty`, as an unverified draft.
- `docs/ERRORS.md` (from M1): data errors found, how they were detected, and the cited correction.
