# Technical guide

How Aegis is built today. The finance methods are in [METHODOLOGY.md](METHODOLOGY.md), the tables in
[DATA_SCHEMA.md](DATA_SCHEMA.md), the commands in [COMMANDS.md](COMMANDS.md). [ARCHITECTURE.md](ARCHITECTURE.md) is the
first design, from before anything was built; section 8 below says where the result differs.

## 1. From a filing to a report

```text
SEC EDGAR, Federal Reserve Board, US Treasury, Bank of Canada
   |
   |  aegis ingest                 the only command that uses the network
   v
data/raw                           files as received, each with its SHA-256
   |
   |  aegis build                  with data/curated: typed rows, each with its source
   v
DuckDB file                        every reported fact, when each filing was accepted, standardized statements, checks
   |
   |  aegis model, aegis workbook  with configs/assumptions: a value and its basis for every driver and year
   v
outputs/<company>/runs/<run>       forecast, Excel workbook, and a record that pins every input
   |
   |  aegis credit, aegis liquidity, aegis value
   v
outputs/run_log.jsonl              each logged result with the hashes of its inputs; lines are only ever added
   |
   |  aegis deliver, aegis committee
   v
docs/deliverables, docs/committee  reports and packs; every figure is a reference to a log line, never typed
```

The monitor has a second path. It reads the XBRL files of 170 other companies, admits those whose own statements add up,
and applies seven fixed rules to them: `xbrl`, `qa`, `universe`, then `treasury`, `monitor`, `portfolio`, then the Power
BI files and the app page.

## 2. The parts

The code is in `src/aegis`. A folder:

| Folder | What it does | Commands |
|---|---|---|
| `ingest` | downloads into dated folders that are never changed again; only `https`, only the hosts on its lists | `aegis ingest` |
| `store` | the database schema, and loading the SEC's facts and acceptance times | `aegis build` |
| `standardize` | maps the concepts a company reports to one set of statement lines, each statement from one filing | `aegis build` |
| `qa` | checks that statements add up; for any company, by the sums that its own filing states; the issuer gate | `aegis build`, `aegis qa` |
| `model` | drivers, assumption sets and their freezing, the debt schedule, the forecast, the interest benchmark | `aegis model`, `aegis assumptions` |
| `credit` | ratios, adjusted EBITDA, cash available for debt service, the covenant, the maturity ladder, the risk template | `aegis credit` |
| `treasury` | Hershey's quarterly liquidity, covenant and refinancing; funding, rate, currency and leverage tools for the monitor's companies | `aegis liquidity`, `aegis treasury` |
| `valuation` | free cash flow, WACC, DCF, the bridge to value per share, grids, reverse DCF, peers | `aegis value` |
| `deliver` | reports, committee packs and their exact check | `aegis deliver`, `aegis committee` |
| `export` | the workbook with live formulas, its recalculation and comparison, also after a person saved it in Excel; the Power BI files | `aegis workbook`, `aegis excel`, `aegis export` |
| `xbrl` | reads a filing's own XBRL offline, against taxonomy files whose hashes are checked first | `aegis qa`, `aegis treasury` |
| `universe` | which companies the monitor may look at: the ranking, the approvals, the gate, the recount | `aegis universe` |
| `monitor` | seven fixed warning signals and the watchlist | `aegis monitor` |
| `portfolio` | the **simulated** credit book | `aegis portfolio` |
| `app` | the browser page; only `page.py` imports Streamlit, and it reads only `data/public` | `streamlit run` |

A file on its own:

| File | What it does |
|---|---|
| `cli.py` | the command line: reads options, calls the parts, prints. Its parser is the list of commands |
| `lineage.py` | traces a statement value back to its fact, correction or sum, then to the filing (`aegis explain`) |
| `perimeter.py` | which purchases and sales of businesses touch a year-on-year comparison |
| `debt.py`, `shares.py`, `buybacks.py` | the typed debt, share and repurchase tables, each tied to the filing's own figures |
| `macro.py` | interest and exchange rates as known at a date; those from before our first download are marked `reconstructed` |
| `market_calendar.py` | stock exchange sessions and closing times, and the Federal Reserve Board's posting days |
| `runrecord.py` | what a run pins: code version, packages, every input |
| `runlog.py` | the run log and the gate in front of every valuation |
| `reproduce.py` | rebuilds Hershey's case from the public files and compares it (`aegis reproduce`) |
| `release.py` | which files may be published, and the check for private details (`aegis release check`) |

## 3. Where things are kept

| Place | What | In git |
|---|---|---|
| `data/raw` | downloads, never edited | no; the manifests with their hashes are in `data/manifests` |
| `data/curated` | rows typed from filings, approvals, frozen lists | yes |
| `data/local` | the database files, the typed share price, the taxonomy files | no |
| `data/public` | everything a reader needs to rebuild and see Hershey's case | yes |
| `configs/assumptions` | the assumption sets, and `frozen.csv` with the hashes of the frozen ones | yes |
| `configs` | download plans, the simulated book's settings, `release.toml` | yes |
| `outputs` | runs, the run log, drafts | no |
| `docs/deliverables` | approved reports | yes |
| `docs/committee` | the committee's packs: Hershey's and Apple's are signed, Fluor's is declined and unsigned (L143) | yes |

## 4. Rules that the code enforces

1. **Only what was known.** A figure counts from the first stock exchange close after the SEC accepted its filing. A
   rate counts from the close of the first stock exchange session after its posting day. That day is a rule, not a
   recorded time, because the publishers' files do not say when a value was posted (L27, L157). A command that is asked
   for a date uses nothing later. One case is marked, not avoided: a rate from before our first download is
   `reconstructed`. Its value is the one we downloaded, so a correction made in between would be in it.
2. **One filing per statement.** Lines from two versions of a statement are never mixed.
3. **No typed figure without a source.** A correction names the filing, the place in it and the approver. It is stored
   beside the reported fact and never replaces it.
4. **No plug.** Cash comes out of the cash flow statement, and the balance sheet must balance as a test. A shortfall
   draws the bank credit line up to its limit. What is left is shown as a funding gap.
5. **Two ways to the same number.** The Excel workbook calculates the forecast again with its own formulas. LibreOffice
   recalculates it in the tests, and in a run that asks for it (`aegis workbook --reconcile`). Every forecast is also
   run under a second interest method; when the two differ too much, the run is marked as failed.
6. **Frozen before valued.** A valuation runs only on an approved set whose hash is recorded, and on a run whose record
   still matches its files. The log entry is written before the result is shown, and a second try with other inputs
   needs a stated reason.
7. **Figures by reference.** A report template holds no numbers. Each figure names a log entry, a field, a unit and a
   period, and the check renders the whole report again and compares it.
8. **Signed by hash.** A committee approval holds for the exact bytes of one pack.
9. **Exit codes.** 0 done, 1 refused or could not run, 2 a check failed.

## 5. Tests

`python -m pytest -q` runs everything that needs no network. The kinds, with an example of each:

| Kind | Example |
|---|---|
| Against the printed filing | 691 values from five printed 10-Ks (`tests/golden`) |
| Known answers | a discounted cash flow worked out by hand (`test_valuation_dcf.py`) |
| Rules that must always hold | the balance sheet balances in every year of more than 1,000 generated forecasts per scenario (`test_model_hypothesis.py`) |
| A second calculation | LibreOffice recalculates the workbook (`tests/reconciliation`; skipped without LibreOffice); what Excel stored is on record, and a test holds the record to today's workbook |
| Edges and refusals | a filing accepted after the cutoff, an edited log line, an unfrozen set |
| Whole case | `aegis reproduce` on the public files (`test_reproduce.py`) |
| Documents | commands, links, figures and checksums in the documents are held to the code and the data (`test_docs.py`) |

Tests are also tested: faults are planted in a copy of the code, and each must make a test fail. The counts are in
[VALIDATION.md](VALIDATION.md).

## 6. Packages

Exact versions are in `requirements-lock.txt`. The ones Aegis uses directly:

| Package | Version | Used for |
|---|---|---|
| `arelle-release` | 2.48.1 | reading XBRL filings |
| `duckdb` | 2.0.1 | the database file |
| `openpyxl` | 3.1.5 | writing the Excel workbook |
| `pandas` | 3.1.1 | tables |
| `xlrd` | 2.0.2 | the US Treasury's old-format Excel file |
| `streamlit` | 1.68.0 | the browser page only |
| `hypothesis` | 6.170.15 | tests only |
| `pytest` | 9.2.0 | tests only |
| `ruff` | 0.17.6 | style check only |

LibreOffice 26.8.3.1 is optional: it recalculates the workbook in tests and with `aegis workbook --reconcile`.

## 7. Safety and privacy

- No key or password is needed or stored. The contact that the SEC asks for is read from the environment, sent as a
  header and written nowhere.
- A download goes only to a listed host over `https`, also after a redirect, and into a new folder.
- A filing's ZIP file is opened only if its hash matches; the names and sizes inside are checked while it is read.
- The page listens on your own computer only and sends no usage statistics.
- The CI recipe pins its actions by commit and has a read-only token.
- `aegis release check` looks for private details, keys and the typed share prices before anything is published. It
  knows their usual forms, not every possible one, so the release has to be read as well (L156, L166, L168).
- The public repository is a copy. `aegis release export` makes it from one saved version and compares every file with
  what git saved; the private history and fourteen files stay with the owner ([RELEASE_SOURCES](RELEASE_SOURCES.md),
  D-245, D-247).

## 8. What differs from the first design

| First design | Built |
|---|---|
| a `report` package | `deliver` |
| monitor, universe and exposures inside `portfolio` | `monitor` and `universe` stand on their own |
| `credit/stress.py` | stresses are assumption sets that run through the same engine; `treasury/headroom.py` compares them |
| `treasury/conversion.py`, `rate_fx.py`, `capital_allocation.py` | `funding.py`, `rates.py`, `fx.py`, `leverage.py` |
| scenario files in YAML | assumption sets in TOML, with a basis for every value |
| run log and price input as database tables | a JSON Lines file, and a local CSV file |
| standardized quarterly statements | annual only; the quarterly figures that liquidity and the covenant need are read on their own |
| `make` | not used; `aegis` commands |
| tests in `unit` and `invariants` folders | one flat folder, plus `golden` and `reconciliation` |

## 9. When you change something

| You add | Also do |
|---|---|
| a command | describe it in [COMMANDS.md](COMMANDS.md) |
| a folder or file directly under `src/aegis` | add it to section 2 |
| any new file | give it a decision in `configs/release.toml` |
| a limit | add a row to [LIMITATIONS.md](LIMITATIONS.md) with its effect; numbers are never used again |
| a decision | add a row to [DECISIONS.md](DECISIONS.md) |

A test or `aegis release check` fails when one of the first four is missing.
