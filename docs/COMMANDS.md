# Commands

Every `aegis` command, grouped by what it needs. Run them from the project's folder with the environment active
([INSTALL.md](INSTALL.md)). `aegis <command> --help` lists a command's options.

| Part | Needs |
|---|---|
| [1. Works at once](#1-works-at-once) | a fresh copy with the package installed |
| [2. Build the Hershey case](#2-build-the-hershey-case) | the same: its inputs are in `data/public` |
| [3. Read the case](#3-read-the-case) | part 2 |
| [4. Needs files that are not here](#4-needs-files-that-are-not-here) | SEC snapshots, a typed share price or the full run log, which this repository does not hold, or Guohuan's approval |

A command ends with exit code 0 when it did its work, 1 when it refused or could not run, and 2 when a check failed.
Codes like D-090 name a decision in [DECISIONS.md](DECISIONS.md), and L68 a limit in [LIMITATIONS.md](LIMITATIONS.md).

## 1. Works at once

### Check the copy

Rebuild Hershey's case and compare every result with the approved one. It needs a clean copy, without changed files
([REPRODUCIBILITY.md](REPRODUCIBILITY.md) shows what comes out):

```bash
aegis reproduce
```

The tests (offline) and the style check:

```bash
python -m pytest -q
```

```bash
ruff check . && ruff format --check .
```

The reconciliation tests also recalculate the model workbook with the pinned LibreOffice 26.8.3.1 when it is
installed, and skip those tests when it is not. This run fails instead of skipping, and records the version and
counts in `outputs/reconciliation/libreoffice_run.json`:

```bash
AEGIS_LIBREOFFICE=required python -m pytest -q -m libreoffice
```

Which files may be published is recorded in `configs/release.toml`. The check reads only; it fails on a file without a
decision, a private detail or a typed closing price (D-233). A copy does not hold the owner's price file, so there the
search for a typed price is left out, and the command says so:

```bash
aegis release check
```

### Look at the results in a browser

The page opens on Hershey's case; four more tabs show the issuer monitor with its **simulated** book. It reads only
[data/public](../data/public/README.md) and runs nothing (D-240, D-241; L130, L161):

```bash
streamlit run src/aegis/app/page.py
```

On a Mac, a double-click on `scripts/demo.command` starts it too and opens the browser. [DEMO.md](DEMO.md) is a tour of
the page in five minutes (D-244).

### Read what is recorded

The qualitative risk template (D-088): ten business and financial factors scored 1 (low risk) to 5 with reasons and
evidence, labelled qualitative judgment, not a credit rating:

```bash
aegis credit risk --cik 47111 --as-of 2026-11-28
```

Freezing (D-089): valuation reads only a frozen set. Freezing records an approved set's content hash in
`configs/assumptions/frozen.csv`; editing the set afterwards unfreezes it. List each set's state:

```bash
aegis assumptions status configs/assumptions/*.toml
```

The comparable companies that Guohuan approved (D-103):

```bash
aegis value peers
```

The issuer monitor's frozen rules (D-156; a rule-based monitor, not a rating or a probability of default):

```bash
aegis monitor rules
```

Every address that a download would fetch, without making a request:

```bash
aegis ingest --config configs/ingest.toml --dry-run
aegis ingest --config configs/ingest_peers.toml --dry-run
```

### The simulated exposure

The decision committee decides whether to hold Hershey's **simulated** exposure, a standalone case drawn by the same
pinned generator as the simulated book but logged apart from it. The stamped exposure note quotes it, with the basis
"simulated, no filing" (D-183):

```bash
aegis portfolio hold --cik 47111 --as-of 2026-11-28 --log outputs/run_log.jsonl
aegis deliver exposure --cik 47111 --as-of 2026-11-28
```

## 2. Build the Hershey case

Load the public files into a local database, `data/local/aegis_m1.duckdb`. The command prints the accounting checks for
each basis, `as_first_reported` and `latest`, and exits with 2 if any check fails:

```bash
aegis build --db data/local/aegis_m1.duckdb --companyfacts data/public/hsy/companyfacts_HSY_CIK0000047111.json --submissions data/public/hsy/submissions_HSY_10K_10Q.json --overrides data/curated/overrides.csv --from-year 2019 --frb data/public/hsy/FRB_h15_extract.zip --ust data/public/hsy/hqm_24_28.xls
```

Run the approved base case and publish it as a workbook of live formulas:

```bash
aegis workbook --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28 --assumptions configs/assumptions/hsy_base.toml
```

That run is now Hershey's current one (`outputs/hsy/current.json` names it), and the commands of part 3 read it.
**Without `--assumptions` the command takes a mechanical draft set instead, and that run becomes the current one.** The
valuation and liquidity commands then refuse, because it is not the approved base; run the line above again.

The downside (D-081) and four stresses that move one driver each (D-084). They fail the D-006 gate on amounts only, so
each command exits with 2 and its run is kept but never made current: they are review evidence, not validated (L84,
L87):

```bash
aegis workbook --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28 --assumptions configs/assumptions/hsy_downside.toml --out outputs/hsy_downside
aegis workbook --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28 --assumptions configs/assumptions/hsy_stress_revenue.toml --out outputs/hsy_stress_revenue
aegis workbook --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28 --assumptions configs/assumptions/hsy_stress_margin.toml --out outputs/hsy_stress_margin
aegis workbook --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28 --assumptions configs/assumptions/hsy_stress_rates.toml --out outputs/hsy_stress_rates
aegis workbook --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28 --assumptions configs/assumptions/hsy_stress_inventory.toml --out outputs/hsy_stress_inventory
```

### What a run leaves behind

`aegis workbook` writes the model as an Excel workbook of live formulas, with its formula manifest and a run record,
into one new folder under `outputs/hsy/runs/` (git-ignored). The workbook's Inputs sheet says whether the engine's
checks and the benchmark passed. Its History sheet holds the standardized history the model starts from, with the
filing behind each statement-year; the base year's column links to it. The run folder also holds the engine's values
and the assumption set at full precision, and the run record pins every input: the commit, package versions, and each
history value's fact or override and raw snapshot. From uncommitted code the command refuses unless `--allow-dirty`,
which labels the run an unverified draft (D-053, D-060).

Rebuild the run index (`data/local/aegis_runs.duckdb`, tables `model_run`, `assumption_set`, `assumption`,
`forecast_line`) from the run folders:

```bash
aegis runs
```

With `--reconcile`, the command also recalculates the workbook with the pinned LibreOffice (D-051) and publishes the
recalculated copy and a cell-level reconciliation report beside it. The report compares the statements and the valve
with the engine and lists the other sheets as out of scope; a failed reconciliation is kept but does not become the
current run (exit 2). It needs LibreOffice 26.8.3.1 on your computer; without it the command stops with exit code 1 and
publishes nothing:

```bash
aegis workbook --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28 --assumptions configs/assumptions/hsy_base.toml --reconcile
```

### The workbook in native Excel

LibreOffice is not Excel. To check the workbook in Excel itself, a person opens it there, changes one input and saves
it (gate check E5). The first command makes two copies of the current run's workbook in `outputs/excel_check`. Before
Excel has opened anything, it also writes down what must come out, and prints the steps with the cells to compare:

```bash
aegis excel prepare --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28 --assumptions configs/assumptions/hsy_base.toml
```

Open the first copy in Excel, compare the printed cells and save it. In the second copy, type the one change (revenue
growth in FY2026, 5% instead of 3.62%), compare again and save. Then let the program read both files:

```bash
aegis excel check --folder outputs/excel_check
```

It compares what Excel stored in the statements and the valve with the engine, and every formula cell with LibreOffice.
It exits with 2 if Excel did not save a file, if a formula, a number format or another input was changed, or if a number
differs. Without LibreOffice the check is incomplete, and it exits with 1. Excel writes your account's name into the
files it saves: keep them on your computer. The record of the check on 2026-12-25 is
[data/public/excel_check.json](../data/public/excel_check.json). Claude did the steps in Excel then; no person has done
them by hand yet (L164).

### The small build that the tests use

The same pilot from the trimmed test files, into `data/local/aegis.duckdb`. It holds no interest rates, so the valuation
does not run on it:

```bash
aegis build --companyfacts tests/fixtures/hsy_companyfacts_trimmed.json --submissions tests/fixtures/hsy_submissions_trimmed.json --overrides data/curated/overrides.csv --from-year 2019
```

## 3. Read the case

These commands read the database and the runs of part 2 and change neither. With `--log outputs/run_log.jsonl` a
command also writes its result to the run log, as evidence that a report can quote.

### The reported statements

Trace any value back to its filing and raw snapshot:

```bash
aegis explain --db data/local/aegis_m1.duckdb --cik 47111 --basis latest --year 2025 --line-item total_debt
```

Write a stratified sample of such traces for a reviewer; [G1_EXPLAIN_SAMPLE.md](G1_EXPLAIN_SAMPLE.md) is the one that
was checked by hand:

```bash
aegis sample --db data/local/aegis_m1.duckdb --cik 47111 --basis latest --per-stratum 5 --seed 2026 --out outputs/explain_sample.md
```

See which acquisitions and divestitures touch each year-on-year comparison, and net-sales growth excluding the
disclosed M&A effect:

```bash
aegis perimeter --db data/local/aegis_m1.duckdb --cik 47111 --basis latest
```

The interest rates as known at a date (`point_in_time`; `reconstructed` for history before the first capture):

```bash
aegis macro --db data/local/aegis_m1.duckdb --as-of 2026-11-28
```

### The three-statement forecast

Project the three statements five years ahead from the last 10-K available at a date:

```bash
aegis model --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28 --assumptions configs/assumptions/hsy_base.toml
```

Without `--assumptions <file.toml>`, it uses a mechanical set of 3-year historical averages and the 10-K's amortization
estimate, printed as a draft: not a base case, not approved and not for any report:

```bash
aegis model --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28
```

Every year is projected from the last annual statements (an annual-only forecast). The model reads only the history
years approved in `data/curated/history_windows.csv` (`--windows` names another file), and reruns the accounting checks
on them. It exits with 2 if any check fails.

The mechanical set's growth driver is a labelled mixed-basis average: it leaves out the acquisition effects the filings
quantify. Short-term debt is shown in three tiers (revolver draws, commercial paper, bank borrowings), with gross and
net principal due and a modelled annual debt-service shortfall; later 10-Q debt snapshots are printed as diagnostics
only. Repurchases are split into program purchases, capped by the cited remaining authorization and bridged for later
authorizations and purchases already disclosed, and offset purchases outside any authorization; the bridge is printed
on its own. The run also prints the interest-convention benchmark of D-006, a hard gate: it must converge, give the
same funding-gap, cash-floor and debt-service shortfall years, and move minimum liquidity and headroom by at most 0.05%
of opening revenue (exit 2 otherwise), with a bridge explaining each move. `--sensitivity` adds a one-driver
sensitivity table (drafts, not scenarios).

**The approved sets.** `hsy_base.toml`, `hsy_bear.toml` and `hsy_bull.toml` in `configs/assumptions` hold Guohuan's
picks from a guided walk-through (D-059); the base case is approved. Bear and bull change only growth and gross margin.
The bear set fails the D-006 benchmark gate on amounts, so `aegis model` exits 2 on it; Guohuan kept the gate as it is
for this set (K1, D-061; L68). Both can be published with `--out outputs/hsy_bear` and `--out outputs/hsy_bull`.

**The downside** (D-081): a cocoa squeeze, volume loss and dearer funding from FY2027, approved by Guohuan. It fails the
D-006 gate on amounts only, so the command exits 2; the case is review evidence, not validated:

```bash
aegis model --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28 --assumptions configs/assumptions/hsy_downside.toml
```

**Four one-factor stresses** (D-084) move one driver of the base from FY2027: sales growth, gross margin, rates and
inventory days, in `configs/assumptions/hsy_stress_<name>.toml` (revenue, margin, rates, inventory). Like the downside,
each fails the D-006 gate on amounts only.

**The macro scenario** (D-086) prices new borrowing off rates usable at the cutoff, with stated spreads. `aegis model`
checks each `macro_link` value against the series and refuses a set whose links do not hold. It too fails the D-006
gate on amounts only (exit 2):

```bash
aegis model --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28 --assumptions configs/assumptions/hsy_macro.toml
```

### Credit

GAAP credit ratios (leverage, coverage on net interest, cash flow to debt) for the approved history and, from the
verified base run for the same cutoff, the forecast years, labelled modelled (D-068):

```bash
aegis credit metrics --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28
```

A second section adds operating leases to debt and EBITDA for the reported years (finance leases are already in
reported debt), with fixed-charge-style coverage; the model does not forecast leases, so the forecast years show
n.a. (D-069). A third section uses Aegis-adjusted operating EBITDA, built from Hershey's audited segment
reconciliation with Guohuan's approved add-backs (not a measure Hershey publishes; D-070). The bridges, line by line:

```bash
aegis credit bridge --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28 --fiscal-year 2025
```

Corporate CFADS (CFO + cash interest − capex), debt service (cash interest + gross scheduled principal) and the DSCR,
for the reported years and the verified run's modelled years, with refinancing shown beside the ratio (D-071):

```bash
aegis credit cfads --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28
```

The debt maturity ladder at the latest balance-sheet date available at the cutoff, with cash, the revolver's
commitment and expiry, commercial paper and an estimated headroom; it exits as a QA failure if a debt tie-out fails
(D-072):

```bash
aegis credit ladder --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28
```

The six reported ratios over the last twelve months at the latest approved quarter end, with the bridge from LTM
EBITDA to the Section 5.03 PTI; a failed check withholds the ratios and exits as a QA failure (D-073):

```bash
aegis credit ltm --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28
```

### Liquidity

Historical quarterly shares of the cash-flow lines the quarterly liquidity schedule allocates, with the basis checks
and the curated seasonality table's approval status; `--detail FY` prints one year's columns for a hand check (D-074):

```bash
aegis liquidity seasonality --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28 --detail 2025
```

The quarterly liquidity schedule: the verified base run's cash flows by quarter from the latest verified position,
with interest and the revolver recomputed at each maturity and quarter end; it reports the first funding gap, the
peak revolver draw and the refinancing need, labelled a modelled estimate (D-077), and explains each year end's
difference from the annual run (D-078):

```bash
aegis liquidity quarterly --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28
```

Section 5.03 (PTI at least 2.0 times interest) over the rolling four quarters to each forecast quarter end, with
headroom, a modelled estimate beside the reviewed actual four quarters (D-079):

```bash
aegis liquidity covenant --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28
```

A run that fails validation is never made current, so the credit and liquidity commands read it by its folder with
`--run` (D-082); every modelled number is then labelled with its set and "review evidence, not validated". `*` stands
for the run's folder and works while there is only one:

```bash
aegis liquidity covenant --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28 --run outputs/hsy_downside/runs/*
```

The headroom table sets the verified base run beside one or more named runs, with each one's change from the base
(D-083, D-085):

```bash
aegis liquidity headroom --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28 --run outputs/hsy_downside/runs/* --run outputs/hsy_stress_revenue/runs/* --run outputs/hsy_stress_margin/runs/* --run outputs/hsy_stress_rates/runs/* --run outputs/hsy_stress_inventory/runs/*
```

The refinanced notes at stressed coupons (D-087): the added interest, the four-quarter covenant ratio at each
December 31, and the spread at which refinancing alone would bring it to 2.0:

```bash
aegis liquidity refinancing --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28
```

### Value

Free cash flow to the firm from the verified run (D-092), the first valuation step; a cash flow, not a value:

```bash
aegis value fcff --cik 47111 --as-of 2026-11-28
```

WACC at the cutoff (D-093): DGS10 and HQMCB10YR usable then, and the cited ERP, beta, target D/E and tax rate from
`data/curated/valuation_inputs.csv` (Damodaran's January 2026 data, D-094; 6.58% at 2026-11-28):

```bash
aegis value wacc --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28
```

The commands below pass the valuation gate first (D-090): the set must be frozen and the run verified and unchanged,
and an entry is written to the run log, `outputs/run_log.jsonl`, before the result is shown. A new run of the base case
counts as new inputs, even when it is equal to the last one: asked for the same value again, the gate then wants a
reason, for example `--revision-reason "built again"`.

The DCF to enterprise value at 2026-09-27 (D-095; 43,002.3 $m):

```bash
aegis value dcf --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28 --assumptions configs/assumptions/hsy_base.toml
```

The bridge to equity and value per share (D-096): debt, cash, pensions and the non-operating cost at 2026-09-27, and
diluted shares from `data/curated/valuation_shares.csv` ($174.58 a share):

```bash
aegis value bridge --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28 --assumptions configs/assumptions/hsy_base.toml
```

Value per share grids (D-097): WACC x g, and gross margin x revenue growth (the model re-projected for each cell):

```bash
aegis value grid --grid wacc-growth --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28 --assumptions configs/assumptions/hsy_base.toml
aegis value grid --grid margin-growth --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28 --assumptions configs/assumptions/hsy_base.toml
```

Print the run log:

```bash
aegis runlog
```

### The draft credit memo and the stress demo

A draft is built only from results in the run log, each figure a typed reference (D-119, D-121). So first log the
results it quotes; the last line also reads the downside and the four stresses of part 2:

```bash
aegis credit ltm --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28 --log outputs/run_log.jsonl
aegis credit ladder --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28 --log outputs/run_log.jsonl
aegis credit risk --cik 47111 --as-of 2026-11-28 --log outputs/run_log.jsonl
aegis liquidity quarterly --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28 --log outputs/run_log.jsonl
aegis liquidity covenant --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28 --log outputs/run_log.jsonl
aegis liquidity refinancing --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28 --log outputs/run_log.jsonl
aegis liquidity headroom --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28 --run outputs/hsy_downside/runs/* --run outputs/hsy_stress_revenue/runs/* --run outputs/hsy_stress_margin/runs/* --run outputs/hsy_stress_rates/runs/* --run outputs/hsy_stress_inventory/runs/* --log outputs/run_log.jsonl
```

Then build both drafts. Each goes to a new folder `outputs/hsy/deliverables/<time>/` with a manifest:

```bash
aegis deliver memo --cik 47111 --as-of 2026-11-28
aegis deliver stress --cik 47111 --as-of 2026-11-28
```

`check` re-reads every figure from the log and renders the draft again, so a moved or swapped figure fails; a later run
of a cited command is printed as a note, not a problem (D-178):

```bash
aegis deliver check --folder outputs/hsy/deliverables/<time>
```

The approved versions, each with its manifest, are in `docs/deliverables/hsy/2026-11-28/` (D-122): the credit memo and
the stress demo, and beside them the exposure note that Guohuan approved for the committee (D-187). `aegis reproduce`
checks them. The valuation report shows a share price, so it is not in the public copy (D-245).

## 4. Needs files that are not here

These commands work on the owner's machine. They are listed so that the method can be followed, and so that a reader who
downloads the same public filings can use them.

### Downloads

`aegis ingest` downloads the files listed in `configs/ingest.toml` into dated, immutable snapshot folders under
`data/raw/` (git-ignored), each with a SHA-256 manifest; a copy of each manifest goes to `data/manifests/` (D-029).

Bank of Canada series (no key; a generic User-Agent):

```bash
aegis ingest --config configs/ingest.toml --source boc
```

US rates (D-236): the Treasury yields and the federal funds rate from the Federal Reserve Board's H.15 file, and the
10-year corporate rate from the US Treasury's HQM file. One file each, no key, a generic User-Agent:

```bash
aegis ingest --config configs/ingest.toml --source frb
aegis ingest --config configs/ingest.toml --source ust
```

SEC files: the SEC requires a declared contact in the User-Agent. It is read from the environment variable
`SEC_USER_AGENT`, sent only as a request header and never stored. Set it in your shell, then run:

```bash
aegis ingest --config configs/ingest.toml --source sec
```

Load the snapshots with `aegis build`, whose options `--boc`, `--frb` and `--ust` each take a file and can be repeated;
then read the series with `aegis macro`.

`scripts/probe_pilot_feasibility.py` measures SEC XBRL data quality for candidate pilots. `scripts/sec_fetch.py`, which
made the 2026-11-25 snapshots, is superseded by `aegis ingest`. See [PILOT_SELECTION.md](PILOT_SELECTION.md).

### A new assumption set

Only an approved set can be frozen, and only a frozen set can be valued (D-089):

```bash
aegis assumptions freeze --assumptions <set.toml> --frozen-by <name> --reason <why>
```

### The share price, the reverse DCF and the peers

Prices are never fetched. The reverse DCF needs a dated close typed by hand (D-003, D-099): copy
`configs/price_input.example.csv` to `data/local/price_input.csv` (git-ignored), add one row, then check it:

```bash
aegis value price --cik 47111 --as-of 2026-11-28
```

The reverse DCF solves for the sustained shift to one driver that matches that close (gated, writes the run log):

```bash
aegis value reverse --solve-for revenue-growth --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28 --assumptions configs/assumptions/hsy_base.toml
```

Cited dividends per Common share in `data/curated/dividends.csv` are subtracted in the roll to the price date (D-115).

Each approved peer's last-twelve-months inputs at a cutoff, read through the cited map
`data/curated/comps_inputs.csv`, and whether it passes the comps QA (D-106, D-108). It reads the peers' own database:
download their files, then load one peer after the other. Each `aegis build` ends with 2 there, because its checks
expect Hershey's statement lines (D-105):

```bash
aegis ingest --config configs/ingest_peers.toml --source sec
aegis build --db data/local/aegis_peers.duckdb --companyfacts <companyfacts.json> --submissions <submissions.json>
aegis value comps-inputs --as-of 2026-11-27
```

The passing peers' trading multiples (EV / revenue, EV / EBITDA, P / E) at their closes on the price date, typed
into the local price input like Hershey's, never fetched (D-109):

```bash
aegis value multiples --as-of 2026-11-27
```

The cross-check: the peer quartiles of each multiple and the Hershey value per share they imply, beside Hershey's
own multiples at its close (D-110, D-111). It reads Hershey's database too, and Hershey's P / E uses the cited
Common-class EPS rows in `data/curated/subject_eps.csv` (D-114):

```bash
aegis value comps --as-of 2026-11-27
```

The draft valuation report is built like the memo (D-120); it quotes the reverse DCF and the comps, which are read at
their 2026-11-27 price date:

```bash
aegis deliver valuation --cik 47111 --as-of 2026-11-28
```

### The committee's packs and the final reports

The decision committee's packs are checked by one command (D-179): every opinion's figures come from pinned
deliverables that pass their exact check, every statement is labelled Fact, Assumption or Judgment with the sources
its label needs, the dissent matches the stances, and Guohuan's approval holds only for the exact pack. Every opinion
and every draft opens with a stamp (the date built, the filing basis, the cutoff and the sources' cutoffs) that both
checks recompute; only the first three approved drafts are older than the stamp and lack one (D-180). The outcome must
follow the stances by rule, every reservation answered by a testable condition, and a role that withholds blocks the
sign-off. Guohuan alone signs off the exact pack reviewed, and a final pack's decision is logged once, for the final
reports (D-182). `<sha256>` is the pack's full hash:

```bash
aegis committee check --folder <pack>
aegis committee approve --folder <pack> --pack <sha256>
aegis committee log --folder <pack>
```

Here `aegis committee check` on a pack finds problems that are not faults of the pack: the results it quotes are in the
owner's run log. `aegis reproduce` checks the packs of Fluor and Apple against the public extract of that log.

Guohuan signed the Hershey pack in `docs/committee/hsy/2026-11-28/` on 2026-12-17 (D-191): four opinions, the
validator's written blind by Codex, and an approval with three conditions (D-190). The final memo built on it, approved
by Guohuan, is in `docs/deliverables/hsy/2026-11-28/final_credit_memo/` (D-193). The equity analyst's opinion and the
final valuation report show a share price, so they are not in the public copy (D-245).

Once Guohuan has signed a pack and its decision is logged, the final memo and the final valuation report are built
from it: every figure from the entry the approved draft pins, the decision from its logged entry, every statement
labelled (D-184, D-185). Before the sign-off, `aegis committee check` runs both finals' own pins on the decision
the record states and names the finals the pack can produce, so a pack that checks can always be finalised
(D-188):

```bash
aegis deliver final-memo --pack docs/committee/hsy/2026-11-28
aegis deliver final-valuation --pack docs/committee/hsy/2026-11-28
aegis deliver check --folder <folder>
```

A case study of Fluor (CIK 1124198) or Apple (CIK 320193) at the monitor's depth, from that issuer's rows of the
monitor's logged entries (D-195), and its final once a committee pack on it is signed (D-196). Fluor's pack declines and
stays unsigned, blocked by a withhold (D-199); Apple's is signed and its final approved, in
`docs/deliverables/aapl/2026-11-28/` (D-204):

```bash
aegis deliver case-study --cik 320193 --as-of 2026-11-28
aegis deliver final-case-study --pack docs/committee/aapl/2026-11-28
```

The presentation quotes only approved deliverables (D-206, D-207). The approved deck shows a share price, so its folder
`docs/deliverables/m5/2026-11-28/presentation/` (D-208) is not in the public copy (D-245). The stress report is the
approved stress demo, stamped and labelled for the G5 review (D-210); it is in
`docs/deliverables/hsy/2026-11-28/stress_report/` (D-211):

```bash
aegis deliver presentation --as-of 2026-11-28
aegis deliver stress-report
```

### A filing's own XBRL, and the issuer gate

Issuer-neutral data QA (D-127) reads a filing's own XBRL offline through Arelle, against the hash-checked taxonomy
snapshot in `data/local/taxonomy`, and foots its three primary statements by its own calculations:

```bash
aegis qa taxonomy
aegis qa filing --folder <folder>
aegis qa filing --zip data/raw/sec/<date>/<ticker>/<filing>-xbrl.zip
```

Filings that import taxonomy years the snapshot lacks are refused. `aegis ingest --taxonomy-for <folder>` (Guohuan runs
it, with `SEC_USER_AGENT` set) fetches only the missing files into `data/local/taxonomy-staging`; after review,
`aegis qa taxonomy --adopt data/local/taxonomy-staging` adds them to the cache and rewrites its manifest (D-129). A
later fetch may use its own folder with `--stage` (D-138).

The issuer gate foots every issuer's 10-Ks in a snapshot folder and admits an issuer on three passing fiscal years
(D-130); on Hershey and the eight peers it admits four:

```bash
aegis qa gate --folder data/raw/sec/2026-12-14-2
```

### The universe of the monitor

The universe is chosen by a rule frozen before any screening (D-131, D-132; [METHODOLOGY.md](METHODOLOGY.md), section
26). Candidates and their FY2025 revenue come from SEC's as-filed data sets (`configs/ingest_fsds.toml`); they are
verified from their own submissions indexes in blocks of 50, each approved by Guohuan in
`data/curated/universe_pool.csv` before `aegis ingest` will fetch it:

```bash
aegis universe pool --fsds data/raw/sec/<date>/fsds
aegis universe rank --fsds data/raw/sec/<date>/fsds
```

Once Guohuan has approved the ranked list (`data/curated/universe_approved.csv`, D-136), each release's 10-K XBRL
download plan is written from it:

```bash
aegis universe xbrl-plan --tier primary
```

The universe gate judges the released issuers with the frozen issuer gate and names the next step: download a tier,
fetch taxonomy files, investigate a year that could not be read, or stop when 20 count or the reserve is spent (D-139):

```bash
aegis universe gate --write outputs/universe_gate.csv
```

Design v2 (D-221) judges all 170 places at once, from a clean commit, with the approved list and register of groups:

```bash
aegis universe gate --design v2 --write outputs/universe_gate_v2.csv
```

An issuer held for review is cleared only by Guohuan's approval of a reconciliation package bound to its conflict
set (D-145). This lists the conflicts and prints the set's SHA-256 that the approval row must carry:

```bash
aegis universe review --cik 797468
```

### Treasury analytics, the monitor, the simulated book and Power BI

Treasury inputs (D-149) judge the universe gate again (about three minutes), then read each counted issuer's latest
10-K usable at the cutoff through the frozen concept map and the approved issuer rows (D-161; `--issuer-rows`);
`--zip` reads one filing, and `--reconcile` checks it against M1 (the Hershey reference):

```bash
aegis treasury inputs --write outputs/treasury_inputs.csv
aegis treasury inputs --zip data/raw/sec/2026-12-14-2/hsy/Archives__edgar__data__47111__000162828026008586__0001628280-26-008586-xbrl.zip --reconcile data/local/aegis_m1.duckdb
```

The cash conversion cycle and the fiscal-year-end no-rollover funding stress (D-150) read the same inputs;
`--zip` runs one filing as a reference:

```bash
aegis treasury funding --write outputs/treasury_funding.csv
```

Interest-rate shocks on the debt each issuer refinances within twelve months (D-151; a partial sensitivity, not a
forecast):

```bash
aegis treasury rates --write outputs/treasury_rates.csv
```

Currency translation on revenue (D-152; an illustrative proxy from geographic revenue):

```bash
aegis treasury fx --write outputs/treasury_fx.csv
```

Own-history target leverage and signed net-debt headroom (D-153; not a rating, recommendation or covenant):

```bash
aegis treasury leverage --write outputs/treasury_leverage.csv
```

The universe treasury table (the four above together) with the Hershey cross-check against M3, and one evidence line
(D-154); the second command runs the cross-check alone:

```bash
aegis treasury table --check --write outputs/treasury_table.csv --log outputs/run_log.jsonl
aegis treasury check
```

The monitor over every admitted issuer, the watchlist, Hershey as a reference and the G4 count applied again
(D-158; exits with 2 if fewer than 20 still count, naming the next reserve; it never downloads):

```bash
aegis monitor watchlist --write outputs/monitor_watchlist.csv --log outputs/run_log.jsonl
```

With `--design v2` the same command is design v2's **one** logged recount (D-226): once it is in the run log, the
command only shows it again. Leave `--write` out then, or name a new file: design v2 never writes over one.

A **simulated** credit book (never real positions; D-165, D-166) for every admitted issuer, joined to the pinned
watchlist entry, with totals by watch state reconciled with the detail; every row and view says it is simulated and
where G4 stood for its design (D-167, D-237):

```bash
aegis portfolio exposures --write outputs/portfolio_exposures.csv --totals-write outputs/portfolio_exposure_totals.csv --log outputs/run_log.jsonl
```

The Power BI star schema (CSV and Parquet, a manifest; exposures **simulated**, DAX unverified) from the three
pinned logged results; the data dictionary is [POWERBI.md](POWERBI.md) (D-168 to D-170):

```bash
aegis export powerbi --out outputs/powerbi --log outputs/run_log.jsonl
```

The same three outputs on the 46 issuers that design v2 admitted, of which 23 count for G4 (D-237). Each could be
logged once only, all three from one clean commit, and they are (D-238: entries d905f8c5d8b6, 52e16bb7fee5 and
bf47b543c90a), so these commands now only name their entry. Without `--log` they make a lost file again:

```bash
aegis treasury table --design v2 --write outputs/treasury_table_v2.csv --log outputs/run_log.jsonl
aegis portfolio exposures --design v2 --write outputs/portfolio_exposures_v2.csv --totals-write outputs/portfolio_exposure_totals_v2.csv --log outputs/run_log.jsonl
aegis export powerbi --design v2 --log outputs/run_log.jsonl
```

The app page (part 1) shows the last one from its public copy in `data/public/powerbi_v2` (D-238, D-241).

### The public copy

The public repository is a copy of the owner's private one. The owner makes it with the next command. It takes one saved
version, copies the files that `configs/release.toml` lets out into a new folder, compares each one with the saved
version, and runs the release check again on the copy (D-245, D-247).
It needs the owner's price file, to search every file for a typed price, so it stops in a copy:

```bash
aegis release export --out ../aegis-finance-public
```
