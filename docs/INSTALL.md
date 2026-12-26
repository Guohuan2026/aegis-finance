# Install and first run

Most of the time goes into downloading the packages. After the installation nothing here needs a connection, a key or an
account.

## What you need

| | |
|---|---|
| A computer | a Mac with an Apple chip, or Linux (tried on Ubuntu 24.04 with an x86-64 processor); Windows has not been tried ([L160, L162](LIMITATIONS.md)) |
| `git` | to copy the project |
| [uv](https://docs.astral.sh/uv/getting-started/installation/) | to install Python 3.12 and the packages |
| Disk space | about 500 MB |

## Install

Type each line in a terminal.

1. Copy the project and go into its folder. Use `git clone`, not a downloaded ZIP file: the commands ask git which
   version of the code they are:

   ```bash
   git clone https://github.com/Guohuan2026/aegis-finance.git
   cd aegis-finance
   ```

2. Make a private folder for the packages, `.venv`. uv downloads Python 3.12 if you do not have it:

   ```bash
   uv venv --python 3.12
   ```

3. Install the 53 packages of the lock file, each in the exact version that was tested. `--no-deps` means nothing beyond
   the list, and `--only-binary :all:` means finished packages only, so no package runs its own setup code:

   ```bash
   uv pip install --no-deps --only-binary :all: -r requirements-lock.txt
   ```

4. Install Aegis itself from this folder:

   ```bash
   uv pip install --no-deps -e .
   ```

5. Switch the environment on. Do this again in every new terminal window:

   ```bash
   source .venv/bin/activate
   ```

## Check that it works

One command rebuilds Hershey's case from the public files, all of it that needs no share price, and compares it with the
approved results. It takes about ten seconds on a Mac and took 15 to 24 on GitHub's Linux machines:

```bash
aegis reproduce
```

You should see 21 lines that begin with `same`, and this last line:

```text
The same: 0 problems; record outputs/reproduce-<time>/report.json
```

It also names five reports that it does not check. That is expected: they rest on a share price, which is not published
([why](REPRODUCIBILITY.md#what-it-does-not-show)).

## Look at the case

```bash
streamlit run src/aegis/app/page.py
```

The terminal shows a local address, normally `http://localhost:8501`. Open it in your browser. Press Ctrl and C in the
terminal to stop. The page stays on your computer and sends no usage statistics.

On a Mac you can double-click `scripts/demo.command` in the Finder instead: it starts the page and opens it in the
browser. [DEMO.md](DEMO.md) is a tour of the page in five minutes.

The first tab shows Hershey's case. The other four show the monitor of 46 other companies, for example its watchlist:

![The watchlist tab: rule-based signals on companies, with simulated exposures](images/app_page_watchlist.png)

## Work with the case

Two commands build the database and the approved forecast from the public files:

```bash
aegis build --db data/local/aegis_m1.duckdb --companyfacts data/public/hsy/companyfacts_HSY_CIK0000047111.json --submissions data/public/hsy/submissions_HSY_10K_10Q.json --overrides data/curated/overrides.csv --from-year 2019 --frb data/public/hsy/FRB_h15_extract.zip --ust data/public/hsy/hqm_24_28.xls
aegis workbook --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28 --assumptions configs/assumptions/hsy_base.toml
```

Now you can ask questions. For example, where does total debt come from, and how does the enterprise value become a
value per share?

```bash
aegis explain --db data/local/aegis_m1.duckdb --cik 47111 --basis latest --year 2025 --line-item total_debt
aegis value bridge --db data/local/aegis_m1.duckdb --cik 47111 --as-of 2026-11-28 --assumptions configs/assumptions/hsy_base.toml
```

The Excel workbook with live formulas is in the newest folder under `outputs/hsy/runs/`. All commands are in
[COMMANDS.md](COMMANDS.md).

## Run the tests

All tests take about four minutes in one run on a Mac, and took 8 to 13 on GitHub's Linux machines. None needs a
connection:

```bash
python -m pytest -q
```

36 tests are skipped in a fresh copy, because the files they read are not published. Without LibreOffice 26.8.3.1, which
recalculates the workbook, 17 more are skipped. Each one says why.

## With pip instead of uv

GitHub's Linux machine followed this way on 2026-12-26 and rebuilt Hershey's case (run 10 of the
[reproducibility report](REPRODUCIBILITY.md)). It has not been tried on a Mac (L162):

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-lock.txt
python -m pip install --no-deps -e .
```

## If something goes wrong

| You see | What it means | What to do |
|---|---|---|
| `no reproduction: the checkout is dirty` | a file of the project was changed, so the commit no longer names the code | undo the change, or make a fresh copy |
| `no reproduction: the checkout is unknown` | git cannot name the version, for example in a downloaded ZIP file | use `git clone` |
| `data/local/aegis_m1.duckdb not found` | the database is not built yet | run the two commands under "Work with the case" |
| `the run is not the approved base` | a later `aegis workbook` without `--assumptions` replaced the current run | run its line under "Work with the case" again |
| `was logged before with other inputs: a revision needs a stated reason` | the base case was run again since you last asked for this value, and every run counts as new inputs | add `--revision-reason "built again"` to the command |
| `no DGS10 observation in percent usable at the cutoff` | the database was built without the interest rate files | build it with the line under "Work with the case" |
| `taxonomy snapshot does not match its manifest` | the command needs files that are not in this repository | see [part 4 of the commands](COMMANDS.md#4-needs-files-that-are-not-here) |
| `No module named 'aegis'` on a Mac, in a folder that iCloud syncs (Documents or Desktop) | iCloud hides files in `.venv`, and Python 3.12 then skips the one that names the project | keep the environment elsewhere: delete `.venv`, run `uv venv ~/.venvs/aegis --python 3.12`, then `ln -s ~/.venvs/aegis .venv`, and go on from step 3 |

To remove everything, delete the project's folder.
