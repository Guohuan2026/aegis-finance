# Reproducibility report

**Result so far:** from a fresh copy of the project, one command rebuilds Hershey's case and gets the approved results
again: 21 of 21 checksums are the same. This was done on the Mac on which the case was made, once with the internet
blocked, and on GitHub's Linux machines, which have another processor. No person has done the check in Excel by hand;
Guohuan waived it (last section).

## What was done

| Run | Copy | Installed with | `aegis reproduce` | Test suite |
|---|---|---|---|---|
| 1 | fresh clone of commit `2e8344a`, 2026-12-25 05:51 EST | the packages of `requirements-lock.txt` | 21 of 21 the same, 9 of 9 reports checked, 0 problems, 8.6 seconds | 1,848 passed, 28 skipped, 0 failed |
| 2 | fresh clone of commit `2e8344a`, 2026-12-25 06:00 EST, internet blocked | the lines of [INSTALL.md](INSTALL.md), packages from this Mac's own store | 21 of 21 the same, 9 of 9 reports checked, 0 problems, 7.8 seconds | 1,848 passed, 28 skipped, 0 failed |
| 3 | fresh clone of commit `f92f1b9`, 2026-12-25 06:44 EST | the packages of `requirements-lock.txt` | 21 of 21 the same, 9 of 9 reports checked, 0 problems, 8.8 seconds | 1,894 passed, 28 skipped, 0 failed |
| 4 | fresh clone of commit `cb13879`, 2026-12-25 15:06 EST | the packages of `requirements-lock.txt` | 21 of 21 the same, 9 of 9 reports checked, 0 problems, 8.9 seconds | 1,942 passed, 29 skipped, 0 failed |
| 5 | fresh clone of commit `89a5dc6`, 2026-12-25 17:29 EST | the packages of `requirements-lock.txt` | 21 of 21 the same, 9 of 9 reports checked, 0 problems, 8.5 seconds | 1,975 passed, 32 skipped, 0 failed |
| 6 | GitHub's copy of the public folder, commit `fc70217` (made from `89a5dc6`), on Linux, 2026-12-25 17:35 EST | the lines of [INSTALL.md](INSTALL.md), packages downloaded | 21 of 21 the same, 9 of 9 reports checked, 0 problems, 23.8 seconds | 1,944 passed, 53 skipped, 0 failed |
| 7 | GitHub's copy of the same commit, on a second Linux machine at the same time | pip, as [INSTALL.md](INSTALL.md) says, packages downloaded | 21 of 21 the same, 9 of 9 reports checked, 0 problems, about 23 seconds | not run |
| 8 | fresh clone of commit `90e010e`, the reviewed release version, 2026-12-26 02:31 EST | the packages of `requirements-lock.txt` | 21 of 21 the same, 9 of 9 reports checked, 0 problems, 8.5 seconds | 1,980 passed, 32 skipped, 0 failed |
| 9 | GitHub's copy of the release commit `d0f6cd0` (made from `90e010e`), on Linux, 2026-12-26 02:43 EST | the lines of [INSTALL.md](INSTALL.md), packages downloaded | 21 of 21 the same, 9 of 9 reports checked, 0 problems, 15.4 seconds | 1,948 passed, 53 skipped, 0 failed |
| 10 | GitHub's copy of the same commit, on a second Linux machine at the same time | pip, as [INSTALL.md](INSTALL.md) says, packages downloaded | 21 of 21 the same, 9 of 9 reports checked, 0 problems, about 20 seconds | not run |
| 11 | fresh clone of commit `4fd9481`, the version with the verdict on gate G6, 2026-12-26 02:57 EST | the packages of `requirements-lock.txt` | 21 of 21 the same, 9 of 9 reports checked, 0 problems, 8.6 seconds | 1,980 passed, 32 skipped, 0 failed |
| 12 | GitHub's copy of the published commit `ad89fb7` (made from `4fd9481`), on Linux, 2026-12-26 02:57 EST | the lines of [INSTALL.md](INSTALL.md), packages downloaded | 21 of 21 the same, 9 of 9 reports checked, 0 problems, 23.1 seconds | 1,948 passed, 53 skipped, 0 failed |
| 13 | GitHub's copy of the same commit, on a second Linux machine at the same time | pip, as [INSTALL.md](INSTALL.md) says, packages downloaded | 21 of 21 the same, 9 of 9 reports checked, 0 problems, about 23 seconds | not run |
| 14 | the same commit, downloaded from the public repository without a login, 2026-12-26 03:30 EST | the packages of `requirements-lock.txt` | 21 of 21 the same, 9 of 9 reports checked, 0 problems, 8.3 seconds | not run |

Runs 1 to 5, 8, 11 and 14 were on macOS 27.2.1 on an Apple chip (arm64), with Python 3.12.14, duckdb 2.0.1, numpy 2.5.5,
openpyxl 3.1.5 and pandas 3.1.1, and with an empty home folder, so that no setting of the owner's account could help.
Runs 6, 7, 9, 10, 12 and 13 were on six new machines of GitHub with Ubuntu 24.04, an x86-64 processor, Python 3.12.16 and
the same packages (D-246, D-250, D-251). The tests of run 6 took 13 minutes, those of run 9 took 7.5 and those of run 12
took 12.5. The commit of runs 6 and 7 was a trial in a private repository, so a reader cannot open it (D-248). Runs 9 and
10 are run 51917057875 of the public repository, and runs 12 and 13 are run 51918546190. Their logs can be read there
while GitHub keeps them.

To do it yourself, follow [INSTALL.md](INSTALL.md). Your own record is written to
`outputs/reproduce-<time>/report.json`: the commit, the platform, the package versions and every checksum.

## What must come out

`aegis reproduce` prints the checksum of each result. These are the approved ones; they are read from
[CHECKSUMS.json](../data/public/CHECKSUMS.json), which holds them in full. The last column names the approved run, or
the entry of the run log that the result was approved in.

| Result | What it is | Checksum | Approved in |
|---|---|---|---|
| forecast hsy_base | base case | `82d1a4a72c2f` | run `623c2fe45b7c` |
| forecast hsy_downside | downside | `63e00d1470bb` | run `2d27eb8adf0c` |
| forecast hsy_stress_revenue | stress: sales growth | `a618d07d4da6` | run `e060f21b5374` |
| forecast hsy_stress_margin | stress: gross margin | `868e822735aa` | run `024c196d9115` |
| forecast hsy_stress_rates | stress: interest rates | `39a4445be917` | run `f83d2e20149a` |
| forecast hsy_stress_inventory | stress: inventory days | `a843650ef3ad` | run `453e93a78448` |
| credit metrics | credit ratios, reported and forecast | `f53d70e5fbb2` | entry `4daa3c77e2e6` |
| credit bridge | EBITDA and covenant bridges, FY2025 | `bf4d9105dd20` | entry `9a548b197523` |
| credit cfads | cash available for debt service | `e7b3d4324162` | entry `0545260359c3` |
| credit ladder | debt maturity ladder | `aa646ff81639` | entry `069384d7db1f` |
| credit ltm | ratios, last twelve months | `129c5972b345` | entry `ad081214d9f3` |
| credit risk | qualitative risk template | `fe0f086e3911` | entry `7794d4bdfe4f` |
| liquidity quarterly | quarterly liquidity schedule | `dbbc43d81f98` | entry `234bec88163a` |
| liquidity covenant | covenant by quarter | `2f3636ec5137` | entry `c524e74638bf` |
| liquidity refinancing | refinancing at stressed coupons | `b0b872555c25` | entry `868c1b3bd8c8` |
| liquidity headroom | base case beside downside and stresses | `a2f13c88fde1` | entry `9eada2f929db` |
| value wacc | discount rate | `30bcf461cd3b` | entry `4b865e5b80b3` |
| value dcf | enterprise value | `cee630356f50` | entry `b3f35efe86a3` |
| value bridge | value per share | `f7c9ad9b47a2` | entry `d11b03cce590` |
| value grid wacc-growth | grid: discount rate and long-term growth | `331cafd63f60` | entry `689af3fc4e0c` |
| value grid margin-growth | grid: gross margin and sales growth | `5760cdf98fad` | entry `b4ea06a32047` |

## What "the same" means

Two runs never agree in every byte, because each run's name holds its time. So the command compares what the results
say:

- every measured number to ten significant digits, because another machine may differ in the last ones;
- every date, text, whole number and missing value exactly;
- in forecasts and in part of the liquidity schedule, less than a tenth of a cent counts as zero;
- of a run's name only the part that stands for its content, not its time or its folder;
- two small fields that the approved log lines are too old to hold (whether a grid refused a cell, and where a lease is
  counted) are left out, after the new result was checked for them.

A difference that is larger is a failure: the command names the field with both values and ends with exit code 2. The
exact rules are in [METHODOLOGY.md](METHODOLOGY.md), section 38.3.

## Reports

A report's figures are not typed; each one names an entry of the run log. The command reads every figure of a report
again from the public extract of that log and compares it.

| Checked | Not checked, and named |
|---|---|
| Hershey: credit memo, exposure note, stress demo, stress report | Hershey: valuation report, final credit memo, final valuation report, committee pack |
| Apple: case study, final case study, committee pack | the presentation |
| Fluor: case study, committee pack | |

## What it does not show

- **Five documents and three results stay unchecked.** The results are the reverse DCF, solved for two drivers, and the
  comparison with peers. They and the documents rest on Hershey's share price, which a Claude session read on a website
  at Guohuan's direction and typed in. Guohuan decided not to publish it (H3, D-245). Four of these papers show it and
  are not in the public copy: the valuation report, its final, the presentation, and one of the four opinions in
  Hershey's committee pack. The value per share does not need it.
- **It cannot prove where the files came from.** It shows that the published files and code give the approved figures.
  Whether the SEC sent those files, a reader can only compare on the SEC's own pages, which show newer data today
  (L160).
- **It covers Hershey's case, not the monitor.** The tables of 46 companies need several hundred SEC files that are not
  in this repository. The page shows the tables as they were logged (L161).
- **Two kinds of machine only.** Numbers at the edge of the tenth digit could still differ on a third.
- **32 tests were skipped in runs 5, 8 and 11** (28 in the first three, 29 in the fourth). They read files that are not
  published: 16 the raw files as they were downloaded, 9 the whole run log, 1 both, 2 the monitor's export as it was
  logged, 1 the workbooks that Excel saved, and 3 the typed share prices. In the public copy 36 are skipped: 6 more need
  one of the four papers that are left out, and 2 of the 32 are not in it. In runs 6, 9 and 12 it was 53: those 36, and
  17 that need LibreOffice, which GitHub's machine does not have.

## Before the release

Gate G6 ([VALIDATION.md](VALIDATION.md), section 4) asks for more than a rebuild. It was closed with one waiver on
2026-12-26 ([GATES.md](GATES.md), D-250):

| Check | State |
|---|---|
| Rebuild from a fresh clone with the documented commands | done before the verdict, runs 1 to 10; runs 8 to 10 on the reviewed release version. Runs 11 to 14 came after it, on the version that was published |
| The same on a second machine | done, runs 6, 7, 9 and 10 on GitHub's Linux machines; 9 and 10 on the reviewed release commit `d0f6cd0` (D-250). Runs 12 and 13 on the published commit `ad89fb7` (D-251) |
| CI on Linux, green on the release commit | green on the reviewed release commit `d0f6cd0` (run 51917057875, D-250): install, rebuild, lint and tests. The commit with the verdict, `ad89fb7`, changes documents only; its own run 51918546190 is green too (D-251, L15) |
| Opening, editing and recalculating the workbook in native Excel | Excel for Mac agrees with the model and with LibreOffice (2026-12-25, D-243, [record](../data/public/excel_check.json)). Claude worked in Excel; the rule asks for Guohuan's own hand. Guohuan waived that on 2026-12-26: an exception, not a pass (D-249, L164) |
| Limits complete | read in full on 2026-12-25 (D-242) and again on 2026-12-26 (D-249) |
| Licences of every shipped file | reviewed 2026-12-23 (D-233), again for each file added since, and looked through on 2026-12-26 (D-249); `aegis release check` fails on a file without a recorded decision, but it does not read the terms |
| The typed share prices, compared with a second source | done 2026-12-26: all seven are the same (D-248, L101). The prices are not published, so a reader cannot repeat it |
| Guohuan's approval of the public release (H8) | done 2026-12-26 (D-251): Guohuan approved exactly the commit `ad89fb7` and made the repository public by their own hand |
