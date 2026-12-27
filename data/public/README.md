# Public files

Everything `aegis reproduce` needs to rebuild Hershey's case, from the reported statements to the DCF and its grids,
everything the app page shows, and the record of the check in Excel. No key and no network.
`scripts/make_public_case.py` made the files below, except `excel_check.json`, which `aegis excel check` wrote; no value
in them was typed or changed by hand.

| File | What it is | From |
|---|---|---|
| `hsy/companyfacts_HSY_CIK0000047111.json` | Hershey's reported facts, the whole file | SEC EDGAR, 2026-11-25 |
| `hsy/submissions_HSY_10K_10Q.json` | When Hershey's 10-K and 10-Q filings were accepted, cut from the SEC's list of its filings | SEC EDGAR, 2026-11-25 |
| `hsy/FRB_h15_extract.zip` | Treasury yields (2, 5 and 10 years) and the effective federal funds rate from 2026-10-01, cut from the H.15 package | Board of Governors of the Federal Reserve System, 2026-12-23 |
| `hsy/hqm_24_28.xls` | Corporate bond spot rates by month, the whole file | US Department of the Treasury, 2026-12-23 |
| `hsy/MANIFEST.json` | For each of the four: its address, time, size and SHA-256, and what was cut | this project |
| `run_log_extract.jsonl` | The approved results: 26 lines of this project's run log, 25 of them unchanged; from one line a private folder is cut in two places | this project |
| `CHECKSUMS.json` | What must come out: a checksum for each result, and which entries each report is checked against | this project |
| `forecasts/` | The six approved forecasts in $ millions, one file each: the base case, the downside and four stresses. Modelled estimates, not predictions | this project |
| `excel_check.json` | What Microsoft Excel calculated in the base case's workbook, as published and with one input changed, compared with the model (448 cells), with 4 reported figures of the opening year, and with LibreOffice (all 4,411 formula cells). Claude worked in Excel. No person has done it by hand, which Guohuan waived (`docs/LIMITATIONS.md`, L164). The files Excel saved are not here, because they hold the name of its user | this project |
| `powerbi_v2/` | The issuer monitor as it was logged: nine tables, each as CSV and Parquet, and their manifest. The figures of 46 companies come from their SEC filings; every exposure is **simulated** | this project, from SEC filings |
| `powerbi_v2_log.jsonl` | The line of this project's run log that names those tables and their hashes, unchanged | this project |

**The two cut files are this project's cuts.** The SEC and the Board did not make them and are not answerable for them.

**The federal funds rate.** The Federal Reserve Bank of New York calculates it and asks for this notice: The effective
federal funds rate is subject to the Terms of Use posted at newyorkfed.org. The New York Fed is not responsible for
publication of the effective federal funds rate by this project, does not sanction or endorse any particular
republication, and has no liability for your use.

**What is not here.** Three approved results hold a share price, which is not published (D-245). The five reports that
rest on them are named in `CHECKSUMS.json`. The log lines are a selection, so they do not show what else was logged.

**The monitor is not a rating.** It applies fixed rules to filed figures. It gives no rating, no recommendation and no
probability of default, and a figure that a filing does not give stays empty. The columns are explained in
`docs/POWERBI.md`.

**What the hashes show.** They show that a file or a log line here is the one that this version of the project names,
and that the approved reports name the same results. They cannot show that the project is honest about where a file came
from: compare the SEC's, the Board's and Treasury's own pages for that.

The terms of each source are in `docs/RELEASE_SOURCES.md`; how the checksums are made is in `docs/METHODOLOGY.md`,
section 38.
