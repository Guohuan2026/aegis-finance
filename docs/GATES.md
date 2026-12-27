# Gate status

Criteria are defined in [VALIDATION.md](VALIDATION.md) §4. A gate passes only when every criterion
is met with evidence; agent agreement is not evidence.

## G1 Data and accounting foundation: **passed** (2026-11-28)

Every criterion is met with evidence. The curated data was approved on 2026-11-28 (H9), and all 15 `explain()` traces were done by a person: Guohuan traced each against the SEC filing (Claude had checked 7–15 first, D-031, which does not count on its own).

| Criterion | Status | Evidence |
|---|---|---|
| Golden file locked (year range, basis, line list) and 100% within tolerance (E1) | **Met** (caption map approved 2026-11-28, H9) | Scope locked by Codex's recommendation (D-021): FY2021–FY2025, both bases, 30 statement-periods (`tests/golden/locked_scope.csv`). Five golden files from the printed 10-Ks, 691 values. All 5 foot internally. Every standardized value in scope matches its printed value to within $500 and comes from the locked filing: 265 values as first reported and 262 latest (`tests/test_golden.py`). The extractor reproduces the hand-typed FY2025 file exactly (133/133). |
| Historical identity and cash roll-forward pass all years on the coherent filing basis | **Met** (supplements approved 2026-11-28, H9) | 84/84 checks pass for FY2019–FY2025 on `as_first_reported` and on `latest`, with 30 cited supplements. Without them, exactly the untagged printed lines fail, by their printed amounts (`test_without_supplements_exactly_the_untagged_lines_fail`). |
| Derived totals tie to independent component sums or the filing | **Met** | `total_debt` ties to the cited instruments plus finance leases and adjustments, and the instruments tie to the XBRL maturity ladder: 11/11 tie-outs with zero residual, and each 2026 quarter-end snapshot ties to its 10-Q: 15/15 (`tests/test_debt.py`). Per-class share counts tie to the XBRL totals in 20 of 21 checks; the one failure is a filer tagging error (E-003, `tests/test_shares.py`). `other_operating` equals the cited printed lines in every year on both bases. |
| Conflicting duplicates resolved | **Met** | HSY snapshot: 0 conflicting duplicates and 0 value changes. The two SEC feeds agree on every filing date. The mechanisms are tested on synthetic conflicts. |
| Every override cited | **Met** (approved 2026-11-28, H9) | 30/30 supplements cite the accession, the statement page or printed document, the printed caption, the amount and the column. |
| Logical reproducibility (two clean builds, identical canonical exports) | **Met** | `test_two_clean_builds_give_identical_tables`: the full HSY build, run twice, gives identical checksums for eight tables, including acceptance times and dependency records. |
| `explain()` traced by a reviewer for a stratified sample | **Met** (2026-11-28): all 15 traced by Guohuan against SEC's filings, and all match (Claude had checked 7–15 first, D-031) | `aegis explain` traces every value to its fact, override or formula terms, then to the filing (acceptance time, first usable close) and the raw snapshot (`tests/test_lineage.py`). `docs/G1_EXPLAIN_SAMPLE.md`: 15 traces (5 facts, 5 overrides, 5 derived lines, seed 2026), all ticked 2026-11-28: checks 1–6 by Guohuan, 7–15 by Claude (D-031). |
| Pilot debt instruments and facilities captured with citations | **Met** (approved 2026-11-28, H9) | `data/curated/debt_instruments.csv`: 19 cited rows at 2025-12-31 (13 notes and debentures, finance leases, carrying adjustment, short-term borrowings, the $1.875 billion revolver to 2030-10-21, bank lines). Rolled forward through the three 2026 10-Qs (D-027): 54 more cited rows; the only principal movement is the 2.300% Notes maturing 2026-08-15, confirmed by the Q3 10-Q. |

Also built for M1 (a D-012 action, not a G1 criterion): perimeter-change flags with cited events and
the disclosed net M&A effect on growth (D-028, `tests/test_perimeter.py`); `aegis ingest` and the Bank
of Canada loader with point-in-time reads (D-029, `tests/test_ingest.py`, `tests/test_macro.py`); the
FRED loader with FRED's real-time record, tested offline and on the first live capture of
2026-11-28 (D-030, `tests/test_fred.py`; replaced on 2026-12-23 by the publishers' own files, D-236,
`tests/test_us_rates.py`).

Commands used for the evidence above (offline, on the committed fixtures):

```bash
python -m pytest -q
```

On the full raw snapshots (hashes re-checked against MANIFEST.json):

```bash
aegis build --companyfacts data/raw/sec/2026-11-25/companyfacts/companyfacts_HSY_CIK0000047111.json --submissions data/raw/sec/2026-11-25/hsy_filings/submissions__CIK0000047111.json --overrides data/curated/overrides.csv --from-year 2019 --db data/local/aegis_m1.duckdb
```

```bash
aegis sample --db data/local/aegis_m1.duckdb --cik 47111 --basis latest --per-stratum 5 --seed 2026 --out docs/G1_EXPLAIN_SAMPLE.md
```

## G6 Release: **closed with one waiver** (2026-12-26; recorded by Guohuan, D-250)

The work is done in one private repository. The release is a second one: a copy of the files that may be published, made
from one saved version (METHODOLOGY §36.1). A first upload on 2026-12-25, `fc70217`, was a trial. It has another name
now and stays private. The public repository was made anew on 2026-12-26 and starts with one clean commit, `d0f6cd0`,
made from the saved version `90e010e`. That is the release commit that was reviewed.

A commit cannot hold the verdict on itself. So `d0f6cd0` still says "under review", and the verdict stands in the next
commit, `ad89fb7`. That one changes documents only, which was checked on its difference. It has a green run of its own
and was searched like the first (D-246, D-247), and Guohuan made it public on 2026-12-26 (D-251). A later commit that
only makes the evidence clearer is checked on its difference in the same way. A change of a criterion, the verdict, a
calculation or what is published opens the review again (Codex BBI6).

One criterion is waived: the Excel check by a person's own hand (E5, D-249). A waiver does not turn a criterion into a
pass (VALIDATION §1), so this gate is not recorded as passed. Every other criterion holds, and Guohuan closed it with
one waiver.

Codex reviewed the steps of the release before the verdict (BBG, BBH). When the gate was closed it was out of service,
and Guohuan told Claude to go on alone. On 2026-12-27 it reviewed the waiver, the verdict and the public files (BBI):
the gate stays closed with one waiver, and nothing has to be withdrawn. It named sentences here and in other documents
that said more than the evidence shows. They are corrected (D-252).

| Criterion | Status | Evidence |
|---|---|---|
| On a clean machine, a fresh clone plus the documented commands and pinned tool versions reproduce the public fixture to canonical checksums | **Met** | A new Linux machine of GitHub (Ubuntu 24.04, x86-64) cloned the release commit, installed it with the lines of `docs/INSTALL.md` (uv 0.13.7, the lock file) and ran `aegis reproduce`: 21 of 21 checksums the same, 9 of 9 reports checked, 0 problems. A second one did the same with pip. Eight fresh clones on the owner's Mac gave the same (`docs/REPRODUCIBILITY.md`, runs 1 to 5, 8, 11 and 14). It needs no key and no connection, and it reads only files of the release: the public case, the assumption sets in `configs`, the cited tables in `data/curated`, and the reports with the two lists they cite. Codex agrees that a fresh machine of GitHub counts as a clean one (BBG3). |
| CI green on the release commit | **Met** | Run 51917057875 on `d0f6cd0` (2026-12-26): both installs, both rebuilds, lint, format, and 1,948 tests passed, 53 skipped, none failed. Run 51918546190 on `ad89fb7`, the commit with the verdict, gave the same (D-251). The 53 need LibreOffice or files that are not published, and each says so (L15, L64). |
| Native Excel: open, edit and recalculate (E5), logged | **Not met; waived by Guohuan** (2026-12-26, D-249) | The exception: E5 asks for Guohuan's own hand, and no person has done the check. The reason: Claude did the steps in Excel for Mac on Guohuan's word, and what Excel stored was compared by a program, as published and after one change: in the 452 cells of the statements and the valve with the model's 448 values and 4 reported ones of the opening year, and in all 4,411 formula cells with LibreOffice (D-243, `data/public/excel_check.json`). The approver: Guohuan, asked whether that is enough although the rule wants a person (L164). |
| LIMITATIONS complete | **Met** | The list has 168 numbered limits. 16 are closed, and the ten main ones stand first. Claude read the first 167 again on 2026-12-26 (D-249). L168 came with this verdict: what a person has read of the release. |
| Licensing review of every shipped file | **Met** as a written review | `configs/release.toml` gives each file its decision, source and reason, `docs/RELEASE_SOURCES.md` the terms that were read; `aegis release check --final`: 0 problems (D-233, D-245). On 2026-12-26 the source of each of the 857 files was compared with that table: each has its terms there (D-249). A test fails on a new file without a decision. This is a review by Claude, not legal advice. |
| Nothing that was taken out can be read in an earlier commit or in the log of a run | **Met** as a written search of `d0f6cd0` and `ad89fb7` | At publication on 2026-12-26 the repository had one branch, two commits and no tag. Both commits, with author and message, their files, the logs of both runs, and the page were searched for private files, private details, typed closes and the wording that was taken out. The search found nothing, before the repository became public and again after it (D-250, D-251). The runs had no summary and no files, and there was no release, issue or pull request. A search finds only the forms it knows, so this is no proof that nothing is there (L156, L166, L167). The trial, whose commit still holds that wording, has another name and is private (D-248; METHODOLOGY §36.1; Codex BBH1, BBH2, BBI3). |
| Guohuan approves the public release (H8) | **Met** (2026-12-26, D-251) | Guohuan approved it in two steps. At the verdict they said that the project becomes public if the run is green and the search finds nothing (D-250). After both they approved exactly this repository, by GitHub's own id, and exactly the commit `ad89fb7`, and made it public by their own hand (D-251). Before it they had read the README (L168). |
| The condition of G3: the typed closes are compared with a second source | **Met** (2026-12-26, D-248) | Seven closes of 2026-11-27, Hershey's and six peers', were read on one website and typed. A Claude session read them on a second one, StockAnalysis, at Guohuan's direction (Codex BBH3): 7 of 7 are the same, to the cent, with the same listing and currency and without adjustment for dividends. The closes of the trading days before and after differ. This comparison kept no price. The typed closes themselves stay in a private file and are not published (L101). |

The last row is older than this gate. When G3 passed, Codex asked for a second source for the typed closes before any
public release (D-114), and it confirmed this on 2026-12-26 (BBG4): that no close is published, nor a number from which
one could be worked out (H3, D-245, L166), does not show that they are right.

## G5 Reporting: **passed** (2026-12-18; recorded by Guohuan, D-213; criteria reviewed, D-212, Codex AAY)

Eleven reports are in `docs/deliverables` and three committee packs, with twelve rendered opinions, in
`docs/committee`. Every one passes its exact check. The eight reports M5 issued and all twelve opinions are stamped
and labelled. The three M3 drafts Guohuan approved before M5 (D-122) are neither, and stay as approved; each now has
a stamped, labelled issue, the memo and valuation report as finals of the signed Hershey pack (D-193) and the stress
demo as the stress report (D-211), which Codex required because three signed opinions quote it (D-209, AAW2 B).

| Criterion | Status | Evidence |
|---|---|---|
| Numeric-claim checker passes with correct bindings on every report | **Met** | `aegis deliver check` on all 11 reports: 0 problems each (case studies: Apple 81 figures, manifest c53a7564b5b5; Fluor 89, 922667d041b1; Apple's final 91, ec0d509b3bd8; Hershey: memo draft 82, 38fc718fcd4c; valuation draft 148, 4c42aa9fb503; stress demo 142, 22ce410af28c; exposure note 21, 6097999b2a99; final memo 97, 8fade02b907d; final valuation report 163, db7869e0c45d; stress report 142, bba7b902e19c; the deck 40, 118e3b55532e). The check is exact: each figure in its slot, for its issuer, period, scenario and unit (D-178); a final is checked through its signed pack and its draft's pins (D-184), the stress report through the demo's pins (D-210), the deck through its sources and the packs (D-206). `aegis committee check` on the three packs: 0 problems each (Hershey ecc65ffa3e72, Fluor 66feb747791e, Apple 93e617eefa28); it checks every opinion's quotes against the pack's sources (D-179). |
| Every report dated and stamped with basis and as-of | **Met** (the three M3 drafts excepted; see above) | The first line of each of the 8 M5 reports and the 12 opinions is a stamp v1 with its build date, filing basis, as-of 2026-11-28 and source cutoffs (2026-11-27 where the comps are quoted); the checks recompute every field (D-180). The three M3 drafts carry no stamp (D-180, AAH3, exempted them); each has a stamped issue as above. |
| Facts, assumptions and judgments visibly distinguished | **Met** (the three M3 drafts excepted; see above) | Every prose statement of the 8 M5 reports and the 12 opinions starts with **Fact.**, **Assumption.** or **Judgment.**, and a Fact cites a decision or limitation, an Assumption a frozen set or decision (D-179); tables and the code-written Sources list are data. Enforced by the build and the check for the finals, the stress report and the deck (D-184, D-206, D-210), by `aegis committee check` for the opinions, and by tests for the case studies and the exposure note (`test_case.py`, `test_hold.py`); each template is fixed by its hash in the exact check. The labels are checked for form, not truth (L133). |
| Committee record states whether dissent exists and what it was | **Met** | Each of the three records states its dissent, which `aegis committee check` requires to name every oppose and withhold and, under a decline, the supporters (D-182): Hershey and Apple record none, and their finals say "No member dissents"; Fluor records four entries, the validator's oppose, the equity analyst's withhold, and the credit officer and treasury who would have held. Fluor's pack is unsigned, as its withhold requires (D-199, L143); finality is not a G5 criterion (AAW3 A). |

**Review (slice 5b, D-212; Claude's provisional review, for Codex to check in 5c).** Re-run on 2026-12-18 at the clean
commit 8a82a00, without changing any input or output: all four criteria are met, so **the provisional verdict is
passed**, with the three M3 drafts named above. The verdict is Guohuan's to record. G5 passing does not reopen G4,
which stays failed (D-164); M6 depends on both.

Commands (from the repository root; none changes an input or output):

```bash
python -m pytest -q tests/test_deliver.py tests/test_final.py tests/test_final_case.py tests/test_case.py tests/test_presentation.py tests/test_stress_report.py tests/test_committee.py
for f in docs/deliverables/*/2026-11-28/*/; do aegis deliver check --folder "$f" | head -1; done
for p in hsy flr aapl; do aegis committee check --folder docs/committee/$p/2026-11-28; done
for f in docs/deliverables/*/2026-11-28/*/*.md docs/committee/*/2026-11-28/*.md; do head -1 "$f"; done
python -m pytest -q tests/test_hold.py
```

The first gave 111 passed and the last 7 passed; `test_hold.py` covers the exposure note's labels. The stamp and label counts were read
from the files the checks verified.

**Codex's review (slice 5c, D-213, AAY1, AAY2 A).** Codex re-ran the commands above at the clean commit 8eed7b2 and
got the same results: all 11 reports and 3 packs with 0 problems, every recorded hash matching, 111 and 7 tests
passing, the Hershey and Apple packs final and Fluor's unsigned with four dissent entries. It confirms the four
statuses and the verdict, and accepts the three M3 drafts as superseded, each with a stamped, labelled successor.

**Verdict.** Guohuan recorded **G5 passed** on 2026-12-18 (D-213). G4 was then failed (D-164, D-217); it passed
under amended design v2 on 2026-12-23 (D-231). M6 depends on both.

## G4 Portfolio and treasury: **passed under amended design v2** (2026-12-23; recorded by Guohuan, D-231; design v1 failed, D-164, D-217)

**This pass follows two recorded failures.** Design v1 (70 issuers) failed on its universe criterion, and that record
stands below. Guohuan then chose one larger sample, 170 issuers, under the same rules (D-221) and one more that can
only lower the count (D-224). The terms were frozen before any new filing was read
(`docs/reviews/g4_design_v2_terms.md`).

| Criterion | Status under v2 | Evidence (2026-12-23) |
|---|---|---|
| At least 20 issuers pass data QA; below 20 the gate fails | **Met: 23** | Round 8 (`round8_design_v2.csv`, clean commit 17f5d0a) judged all 170 and admitted 46. The one logged recount (entry 8c6233959439, result 67c6bcd87e02, clean commit 6540296) finds 23 eligible, 23 businesses, 23 under the one-third cap. The 124 failed issuers have their first blocking input in the round's table, and the 23 not assessed have their reason in the entry. Nothing was patched: map 826badc8b268, rules 2b9281ab3165 and policy 073a48dfc578 are v1's. Tests: `test_universe.py` and `test_universe_design_v2.py`, 101 passed. |
| Watchlist rules documented and unit-tested | **Met** | Unchanged since v1. `aegis monitor rules` shows the same hashes, and "not a rating, a recommendation or a probability of default". Tests as listed below, 101 passed. |
| Exposures flagged simulated everywhere | **Met** | Unchanged since v1; the logged book and export still match their hashes. Tests as listed below, 107 passed. They cover v1's 21 issuers. Since 2026-12-24 the same outputs exist for v2's 46 issuers, with the same labels (D-238). |
| Funding-gap logic tested | **Met** | `test_treasury_funding.py`, 20 passed; `aegis treasury check`, 16 of 16. |

What a reader should know beside the word "passed" (Codex BAH3):

- The sample was enlarged after the failure. The rules stayed, and one was added that can only lower the count: one
  business counts once (Amendment 1, L148). The count is 23 with it and without it. There was one count, final either
  way.
- 23 of 170 issuers, about 14%, are usable. Most fail because their filings lack inputs the frozen rules require.
- 20 of the 23 are "indeterminate": the monitor cannot say on or off (L152).
- Three held issuers were cleared by packages Guohuan approved (D-228). PayPal's holds a labelled inference. Without
  those three, 21 count.
- Two pairs of listed issuers merged by the cutoff (L149). The count is 23 either way.
- At the pass, M4's outputs were still built on v1 and said "G4 failed". They were rebuilt on v2 on 2026-12-24 (D-238).
  M5's approved reports were written before the pass, and those that mention G4 keep that note (L153).

Check the logged result (changes nothing):
`python -c "from aegis import runlog; print(runlog.result_of('8c6233959439')['result']['count']['message'])"`

## G4 under design v1: **failed** (2026-12-16; recorded by Guohuan, D-164; criteria reviewed, D-175, D-176; recorded again by Guohuan after route 1, 2026-12-19, D-217)

G4's first criterion requires at least 20 issuers that pass data QA, and VALIDATION §4 says the gate fails below 20;
it does not pass with a smaller universe. Applied again after the monitor's input QA, only 11 of the 21 admitted
issuers are eligible, so **the universe criterion fails and with it the gate.** Guohuan chose to record this rather
than download reserve 4, which would have needed 9 of its 10 issuers to qualify.

| Criterion | Status | Evidence |
|---|---|---|
| At least 20 issuers pass data QA; below 20 the gate fails | **Failed** | Admission: gate rounds 1-5 (D-140 to D-147; round 5 recorded from clean commit dc29fea) judged 60 issuers and admitted 21 (20 passed, and Occidental was cleared by its review in round 5), all counted; each of the other 39 has its first blocking input listed. The monitor's input QA then applies the count again (entry 3f534829f9ef, result 2a651da9f22d): 11 are eligible (1 on, 9 indeterminate, 1 off) and 10 are not assessed, each with its reason (9 were eligible at the baseline entry a74ee6b83235, before the approved concept-map revision of D-159 to D-162). The entry's count reads "fewer than 20 count after the monitor's input QA (11 eligible admitted): release reserve 4; its download is Guohuan's call" (exit 2); its `gate: met` is the admission rounds' outcome before this recount. Nothing was patched: the map (826badc8b268) and issuer rows (5c41584865c3) equal their approved pins, and the treasury table (entry 367792fa4043) was built with that map. Tests: `test_universe.py`, `test_monitor_engine.py` and `test_monitor_watchlist.py`, 114 passed (among them: the recount drops the ineligible and names the next reserve; an ineligible issuer is not assessed, never off; the SIC cap binds after a drop; not-assessed issuers leave the count). **Route 1, tried (D-214 to D-216):** Guohuan released reserve 4; round 6 (`--through "reserve 4"`, from clean commit e900f35, `round6_reserve4.csv`) judged 70 issuers, and its rows 1-60 equal round 5's: reserve 4 admits 2 of 10 (Target, Salesforce), the other 8 each with a first blocking input. The recount (entry 7fa309a3ca5d, result 0c367d9d4fa7, exit 2) leaves 12 of 23 admitted issuers eligible (1 on, 10 indeterminate, 1 off) and 11 not assessed (Target among them), and reads "the reserve is spent and fewer than 20 count: G4 fails". Still failed. |
| Watchlist rules documented and unit-tested | **Met** | Rules S1-S7, their dimensions and eligibility were frozen under one policy hash in slice 5a (D-156); the rules file has not changed since (its only commit is b016cf5). `aegis monitor rules` shows rules SHA-256 2b9281ab3165 and policy 073a48dfc578 (approved) and calls the monitor "not a rating, a recommendation or a probability of default"; METHODOLOGY §28 documents S1-S7. Tests: `test_monitor_rules.py`, `test_monitor_engine.py` and `test_monitor_watchlist.py`, 101 passed. |
| Exposures flagged simulated everywhere | **Met** | The simulated book, entry af6e1196fb30 (result 08804a389e33): 36 facility rows over 21 issuers, each flagged simulated with its basis and the G4 note; configuration 45561f89a954 as logged; both CSVs match their logged hashes and flag every row. The Power BI export, entry 2db799321329 (result 956fcfdcdefe): entry, manifest and all 18 files verified; all 36 exposure rows are flagged simulated and carry the G4 note and the monitor disclaimer, every facility type is flagged simulated, and the manifest flags simulated exposures. The app page shows the simulated, G4 and monitor labels above its tabs. Tests: `test_portfolio_exposures.py`, `test_portfolio_book.py`, `test_powerbi.py`, `test_powerbi_export.py`, `test_app_views.py` and `test_app_page.py`, 107 passed. |
| Funding-gap logic tested | **Met** | Slice 4b (D-150). Tests: `test_treasury_funding.py`, 16 passed (among them: the cash cycle on average balances and the year's days; debt due from scheduled principal, never double counted; usable cash counting investments once and restricted cash only as an upper bound; the need, shortfall and coverage; common-only dividends marked partial, and missing dividends leaving the pre-dividend result; buybacks outside the need; the Hershey FY2025 reference). The inputs are cross-checked on Hershey against M1's approved history and M3's credit components: `aegis treasury check`, 16 of 16 equations hold (borrowings, current debt, cash, CFO, capex, dividends and FCF among them). In the treasury table (entry 367792fa4043, result 2e9645ae2535), 253 of the 399 funding rows are available; the other 146 are left empty, each with its reason, never filled with zero. |

What would change this (D-176, Codex AAD2): two separate routes, both Guohuan's call. Route 1 was taken and is spent (D-214 to D-216: 12 of 23 eligible, no reserve left; Codex AAZ2 A: G4 stays failed); only route 2 remains. Guohuan recorded G4 as failed again on 2026-12-19 (D-217). **Route 2 was chosen by Guohuan on 2026-12-21 (D-221):** one batch of 100 more issuers under the same rules, judged once; the terms are frozen in `docs/reviews/g4_design_v2_terms.md`. That result is in, and Guohuan recorded the pass on 2026-12-23 (D-230, D-231); the v1 failure is kept.

1. **Reserve 4 under the frozen rules.** It is the next tier in the pre-registered order (10 issuers, ranked 61-70,
   across seven SIC groups), and the watchlist entry names it; it is released only by Guohuan's decision to download
   it (D-164 chose to record the failure instead). The criterion would be met only if at least 9 of the 10 pass the
   same admission gate and the monitor's input QA. The one-third cap per SIC group would not bind: the 11 eligible
   issuers and all 10 of reserve 4 hold at most 4 in any group, under a third of 20.
2. **A change to the pre-registered design**: the eligibility rule, further concept-map rows, a smaller universe for
   G4 (which means formally changing VALIDATION §4), or a new universe; logged as a design change.

Codex recommended keeping the rules frozen and recording the failure (VVV1 A).

**Review (slice 9a, D-175; Claude's provisional review, for Codex to check in 9b).** The evidence above was re-run
on 2026-12-16 at the clean commit 1a94295, without changing any input or output. Three criteria are met and one
fails, so **the verdict stays failed** (D-164): the universe criterion alone decides it, whatever the others show.
M4's deliverables exist all the same: the monitor dataset (watchlist entry 3f534829f9ef), the Power BI files with
their dictionary (entry 2db799321329, `docs/POWERBI.md`) and the read-only app page (D-173); the export and the page
carry the G4 note.

Commands (from the repository root; none changes an input or output):

```bash
python -m pytest -q tests/test_universe.py tests/test_monitor_engine.py tests/test_monitor_watchlist.py
python -m pytest -q tests/test_monitor_rules.py tests/test_monitor_engine.py tests/test_monitor_watchlist.py
python -m pytest -q tests/test_portfolio_exposures.py tests/test_portfolio_book.py tests/test_powerbi.py tests/test_powerbi_export.py tests/test_app_views.py tests/test_app_page.py
python -m pytest -q tests/test_treasury_funding.py
aegis monitor rules
aegis treasury check
python -c "from aegis import runlog; [print(i, runlog.result_of(i)['result_sha256'][:12]) for i in ('3f534829f9ef', '367792fa4043', 'af6e1196fb30', '2db799321329')]"
python -c "from aegis.app import views; ex = views.load(); print(ex.entry_id[:12], len(ex.tables), 'tables verified')"
```

`runlog.result_of` refuses an entry whose result no longer matches its hash, and `views.load` also checks the
export's manifest and every file; the counts in the table were read from those verified results.

**Codex's review (slice 9b, D-176, AAD1 A).** Codex re-ran every command above at the clean commit e69ff55 and got
the same results (114, 101, 107 and 16 tests pass, 16 of 16 equations hold, the export's nine tables verified). It
confirms the four statuses and the verdict: **G4 failed**, because only 11 of the 21 admitted issuers are eligible
and 20 are required.

## G3 Credit and valuation: **passed** (2026-12-14; Codex YY confirmed Claude's provisional verdict, D-114)

**Codex's verdict (YY, given at 01:36 EST, read from its thread at 01:50 because Agent HUD could not deliver it):
G3 passed at `03fd0fb`.** Codex found all five criteria met, ran 406 focused tests itself (all passed), checked the six
run-log entries against the frozen set, run manifest, configuration hashes and event order, and found no decision
from D-077 to D-112 that blocks G3. Its conditions: the stress scenarios that fail D-006 stay labelled unvalidated,
and the second-source check of the typed closes (L101) is done before any public release.


**Provisional verdict (Claude, D-113), since confirmed by Codex (D-114): passed.** Codex was asked for the verdict (question YY,
01:35 EST) and had not answered when the run stopped at 01:42, so under D-112 (XX2 A) Claude gives this verdict and
Guohuan decides whether to commit it. Each criterion below has its evidence, the suite passed from a clean commit
and no hard failure was found. The verdict is not final: G3 counts as passed for later work only once Codex confirms
it or Guohuan accepts it without Codex; a Codex objection reopens it. Many decisions behind the evidence (D-077 to
D-112) were taken by Claude while Codex did not answer, and are listed for Codex's review.


Evidence run: the full offline suite from the clean commit `3f8e890` (928 passed, 2 live-network tests deselected, in
156 s, 2026-12-14 01:29 EST), and the gated valuation chain at the 2026-11-28 cutoff logged to `outputs/run_log.jsonl`
from the clean commit `d3b5bcb` (slice 9a). No verdict is given here: Codex reviews this table (9c); if Codex does not
answer, Claude gives a provisional verdict marked for Codex review and Guohuan decides whether to commit it.

| # | Criterion (VALIDATION §4) | Evidence |
|---|---|---|
| 1 | Known-answer and controlled one-driver tests pass, including covenant boundaries exactly at threshold (D-057) | The suite above. Covenant boundaries: `tests/test_credit_covenants.py` (a ratio of exactly 2.0 passes and a dollar less fails; a loss fails; headroom and the decline to threshold). Known answers: the credit metrics, CFADS and ladder tests (D-068 to D-073), WACC, DCF, bridge and grids by hand (`tests/test_valuation_wacc.py`, `_dcf`, `_bridge`, `_grids`). One-driver: the four one-factor stress sets (D-084, D-085), each changing one driver against the base |
| 2 | One applicable covenant reconstructed at a named test date from the executed agreement and amendments, with a line-by-line bridge and a hand-checked result | Section 5.03 at 2026-09-27: 12.25x, passes; the line-by-line bridge (`aegis credit ltm`, D-073), the reviewed candidate adjustments (D-066) and Guohuan's hand check and approvals (D-067) |
| 3 | Quarterly pilot liquidity schedule shows the first funding gap (if any), peak revolver draw and refinancing need | `aegis liquidity quarterly` (D-077), the year-end comparison (D-078), rolling covenant coverage (D-079), refinancing (D-087); `tests/test_treasury_liquidity.py` (the revolver expiry is the first gap; draws respect capacity and surplus repays them; maturities paid on their dates; point in time) |
| 4 | Reverse DCF re-runs the forecast at each trial value and reports implied value, residual and solve status | `aegis value reverse` (D-101) on the solver (D-100); `tests/test_valuation_reverse.py` and `tests/test_valuation_solver.py`; slice 9a entries 26399264656f (revenue growth [shift, not published, D-245], solved, residual +0.0002) and 5ce65f22fc97 (gross margin [shift], solved, residual +0.0002), 55 trials each, every trial a re-run of `project()` |
| 5 | Approved assumption-set and run hashes recorded in `run_log` before valuation outputs are published, with reasons for any revision | The valuation gate and run log (D-090), assumption freezing (D-089), the frozen base set 45040ec5934d (D-095); `tests/test_runlog.py` and `tests/test_freeze.py`; slice 9a: six entries in `outputs/run_log.jsonl`, each recorded as started before it was shown, with the set, run, inputs and code hashes (RUN_SUMMARY, SHA-256 3a86bad3) |

Built and not a criterion: the comps cross-check of increment 8 (CC7; D-102 to D-111). Open and recorded: Codex's
review of D-077 to D-112 (decisions Claude took while Codex did not answer), and the second-source check of the
typed closes (L101; done on 2026-12-26, all seven the same, D-248).

## G2 Three-statement engine: **passed** (2026-12-03, re-review, D-062; increments 1–3 and 5–7, and part of 4, built)

The engine, the workbook, its recalculation by the pinned LibreOffice and the run records are built (increments
1–3 and 5–7; of increment 4, the one-driver table). Every criterion is met with evidence: five met locally (on
this Mac with the pinned LibreOffice; a Linux CI run is to confirm) and two met (measured tolerances; H5's base-case
judgments). The re-review after the table (2026-12-03, D-062) gives the verdict; the first review (increment 7c,
2026-12-02) follows it, kept as written then.

| Criterion | Status | Evidence so far |
|---|---|---|
| Invariants over at least 1,000 Hypothesis examples per scenario, plus the edge cases of VALIDATION §2 | **Met locally** (2026-12-02, D-060, Codex O1 and AA1–AA2; before H5: Partial, D-044) | **The Hypothesis suite** (`tests/test_model_hypothesis.py`, increment 3): every invariant of VALIDATION §2 recomputed from the published tables by test code independent of the engine (`tests/model_invariants.py`), over each template (bear, base, bull) on a synthetic company of three sizes and on Hershey's own balance sheet, cited debt and repurchase bridge: 1,111 to 1,165 distinct projections per template and company under engine m2.6 (at least 1,000 required, counted by their results), no invariant broken, largest accounting residual 1.4e-09 $m; plus 790 projections and 323 predicted refusals over anything an assumption set admits (re-measured 2026-12-02 after decision O's engine changes, D-056; METHODOLOGY §16.6). It can fail: moving any published number by $1,000 is noticed, ten planted bugs are found, and a one-off mutation run is reported in METHODOLOGY §16.6. Covenant boundaries are checked at G3, not here (Guohuan, D-057: covenants are built in M3, which depends on G2). **Since H5 (D-060):** each of Guohuan's three sets runs as a deterministic case on Hershey's position through the independent checker, under the model's convention and the benchmark's, every invariant holding; a permanent test holds each set inside the ranges its template searches from Hershey's position, driver by driver and year by year. Only amortization fell outside (the 10-K's estimate, 93.8–99.9 $m, against 0–70.2 $m), so the Hershey-position templates were widened for it alone (0–9 per $1bn of revenue, AA1) and rerun: 1,126 (base), 1,165 (bear) and 1,121 (bull) distinct projections, none refused, no invariant broken, every named situation still reached, the widened part searched in 498 to 594 of each template's 1,250 runs (METHODOLOGY §16.6). Before it, seeded standard-library property tests: 1,000 generated sets for each of the bear, base and bull templates, 5 years each, 18 checks a year, all pass; the largest residual is 1.8e-12 $m; 1,000 more sets whose charges can exhaust intangibles are refused exactly when the balance would go below zero (`tests/test_model_invariants.py`). Edge cases so far: exhausted revolver capacity, funding gap, surplus, pre-tax loss with and without an assumed tax benefit, impairments and charges above a carrying balance, mid-year and year-end maturities, revolver expiry (with refinancing, rollover and repayment that day), debt that cannot be paid when due, EBITDA of exactly zero and negative EBITDA (`tests/test_model_engine.py`). Controlled one-driver tests derived by hand: gross margin, growth, receivable days, capex and tax (`tests/test_model_sensitivity.py`). Covenant boundaries: at G3 (D-057). Not G2 evidence (J8, L43). |
| Excel = Python within tolerance, all lines and periods, bear/base/bull | **Met locally** (2026-12-02, D-060, Codex AA3; Linux CI pending; before H5: Partial, D-052) | Slices 5a to 5d (D-045 to D-049): every statement and valve cell (Hershey: 430), recomputed from the workbook by a test-only evaluator, matches the engine within VALIDATION §3 (Hershey: 4.6e-12 $m at most); the debt table matches link by link and tier by tier (Hershey: 72 link-years, 15 tier rows); the repurchase bridge's plan matches line by line, with which programs open, count and are eligible exactly (Hershey: 70 cells, 1.7e-13 $m at most); since 6a the base column's 18 balance-sheet links to the History sheet match the engine's opening balance sheet exactly (D-050); synthetic cases reach every branch of the year-end step and every path of the bridge, and sixteen edits match fresh engine runs without a rebuild; the workbook `aegis workbook` publishes reconciles the same way (D-049). Interim residuals by line class are recorded in VALIDATION §3 (Codex U5). Under LibreOffice 26.8.3.1 (`tests/reconciliation/test_libreoffice.py`, D-052) the same reconciliation passes on the saved values of the synthetic set, valve case A, the synthetic bridge and Hershey's mechanical set, and of a published workbook (Hershey: 4.5e-11 $m at most; VALIDATION §3). Evidence counts only from a run where these tests ran: `AEGIS_LIBREOFFICE=required` fails rather than skips and records the version and counts. **Since H5 (D-060):** Guohuan's bear, base and bull sets reconcile on every statement, valve, debt-table and bridge line, under the test-only evaluator (7.3e-12 $m at most) and on the saved values of the pinned LibreOffice (5.1e-11 $m at most, bear), with no flag raised, the History sheet tied out, and each set's id and status (approved base, draft bear and bull) on its Inputs sheet. Published, reconciled runs from the clean checkout 64683d7: base, now Hershey's current run (`outputs/hsy`, 20261202T210421.356488Z-623c2fe45b7c), and bull (`outputs/hsy_bull`, 20261202T210431.812214Z-eff58e5be69d), each "passed for reported scope" (452 of 4,411 cells; 4.5e-11 and 4.4e-11 $m) with workbook health clean. The bear run, from the clean checkout 07022b7 into `outputs/hsy_bear` (20261203T164848.098643Z-6dc74bbb0406): reconciliation "passed for reported scope" (452 of 4,411 cells; 5.1e-11 $m) with workbook health clean, validation FAILED on the D-006 benchmark (4/6), exit 2; kept, and no `current.json` written (Codex AA4). |
| Workbook health clean | **Met locally** (increment 6b, 2026-12-02, D-052; Linux CI pending, Codex W6) | Every manifest cell holds a formula in the restricted subset and no other cell is a formula, and no formula depends on itself in any branch (D-006); a Checks sheet flags any edit the engine would refuse, repurchases the bridge refuses included, and recomputes the engine's 19 checks each year, with separate counts (D-045, D-047, D-048); each export records its manifest, a canonical content hash and the file's SHA-256, and shows on its Inputs sheet whether the engine's checks and the D-006 benchmark passed (D-049); the base column's inputs are links to the History sheet, listed in the manifest (Hershey: 4,411 formula cells; D-050). After the pinned LibreOffice recalculates them (the E4 cases, Guohuan's three H5 sets among them since D-060, and a published workbook): no spreadsheet error on any sheet; the formula cells exactly the manifest, each keeping its formula (only number spellings and single-cell ranges written differently, Codex W2) with a cached result of its type (D-052). |
| Input-perturbation test passes | **Met locally** (increments 6a and 6b, 2026-12-02, D-050, D-052; Linux CI pending) | `tests/reconciliation/test_input_perturbation.py`: four hand-derived cases (growth moves revenue by 1% of the base year's; a tax-rate change moves tax and net income by the change times pre-tax income; a dividend change moves cash and equity by the same amount in a year where the valve is idle; a History value reaches the forecast through the base column), each on a saved, edited copy of the workbook, through every recalculator in the harness. They pass under the test-only evaluator and under the pinned LibreOffice 26.8.3.1, read from its saved values (Codex W7). Also a different test: doubling the FY2025 10-K's values changes models dated after its acceptance and leaves earlier ones unchanged; a made-up later filing leaves a full projection, its benchmark and its sensitivity table identical (point in time, `tests/test_model_hsy.py`). |
| Historical columns in Excel tie to the golden file | **Met locally** (increments 6a and 6b, 2026-12-02, D-050, D-052; Linux CI pending) | The workbook's History sheet holds every value of the history (Hershey: FY2019–FY2025, 387 values) with the filing behind each statement-year; all 208 printed lines of FY2022–FY2025 equal their History cells within half a thousand, each against the golden file of the filing the sheet names; the base column links to it (`tests/reconciliation/test_historical_columns.py`). The same checks pass on the copy the pinned LibreOffice saves after recalculating (D-052). Before it, the Python model's history ties to the golden files: all 208 printed lines of FY2022–FY2025 (income statement, balance sheet, cash flow), each compared with the 10-K the history took it from, to the thousand; the opening balance sheet equals the printed FY2025 balance sheet (`tests/test_model_hsy.py`). |
| Measured tolerances recorded | **Met** (2026-12-02, D-052; re-measured on H5's sets, D-060, Codex AA6) | Python-side residuals are measured and recorded (METHODOLOGY §16.6). The D-006 average-balance benchmark is a six-row hard gate with Codex's tolerance, 0.05% of opening revenue (K1, D-040): HSY's conclusions move by $4.851m against $5.85m as of 2026-11-28 and by $0.046m as of 2026-02-18 (after increment 2e's repurchase bridge), and 2,776 of 3,000 generated stress sets fail it (2,701 on amounts only, 75 on timing); a bridge explains each move (METHODOLOGY §16.10, D-041). Excel-vs-Python residuals are recorded by line class in VALIDATION §3, from the test-only evaluator (Hershey: 4.5e-12 $m at most, D-050) and from the pinned LibreOffice (Hershey: 4.5e-11 $m at most, D-052), dates and flags exact; §3's tolerances stay final, about 20,000 times the largest LibreOffice residual (Codex W5). **Re-measured on H5's sets (D-060):** evaluator 7.3e-12 $m at most, LibreOffice 5.1e-11 $m (bear's balance sheet), dates and flags exact; the published runs' reports 4.5e-11 (base) and 4.4e-11 $m (bull); the tolerances are unchanged. The D-006 differences, recorded apart (AA2): base −4.851 $m and bull 0.000 against 5.846, bear −27.207, which fails the gate on amounts with every timing conclusion the same (L68). |
| Base-case judgments approved (H5) | **Met** (2026-12-02, D-059) | Guohuan picked the twelve open drivers and reviewed six key averages in a guided walk-through, then approved the base case: `configs/assumptions/hsy_base.toml`, status approved, approved_by Guohuan, set 45040ec5934d. Bear and bull are built from it (bear fails the D-006 gate on amounts only; Guohuan kept K1 for it on 2026-12-03, D-061, L68). Before that, only the mechanical set existed: draft, labelled not a base case, with eleven `judgment:pending` placeholders (L44; the current run's record lists them: bank_rollover_share, buyback_new_authorization, cash_rate, cp_rollover_after_expiry, the three impairments, loss_tax_benefit_rate, refinance_share, refinance_tenor_years, revolver_refinance_share). |

Codex reviewed the engine's conventions on 2026-11-28 (D-039, D-040). Its amendments are built: increment 2c
(METHODOLOGY §16.12), J5 and J9 in 2d (D-042) and J6 with K4 in 2e (D-043), after Guohuan's go-ahead.

### G2 re-review (path step 4, 2026-12-03)

**Verdict: passed** (D-062, Codex BB). Every criterion is met with E1–E4 evidence, linked in the criteria table above and
summarized below; no hard failure was found in what the suites check (VALIDATION §1), and no waiver is recorded. The evidence run: the full
offline suite from the clean commit `bb3f51d` with `AEGIS_LIBREOFFICE=required`, which fails rather than skips
without the pinned LibreOffice (501 passed, 2 live-network tests deselected, in 233 s; the LibreOffice tests 16 passed, 0 failed, 0 skipped, under LibreOffice 26.8.3.1, build 082986e0, mode required; run record `outputs/reconciliation/libreoffice_run.json`, 2026-12-03 18:42:44 UTC). Guohuan's commit of this review records the verdict (BB5).

| # | Criterion | Status | Evidence (level, VALIDATION §1) |
|---|---|---|---|
| 1 | Invariants over at least 1,000 Hypothesis examples per scenario, plus the §2 edge cases | Met locally (BB3) | E3: the Hypothesis suite on Hershey's position, 1,126 (base), 1,165 (bear) and 1,121 (bull) distinct projections, none refused, no invariant broken; each H5 set as a deterministic case under both conventions, and the range test (D-060). E2: the edge cases and one-driver tests. Covenant boundaries at G3 (D-057) |
| 2 | Excel = Python within tolerance, all lines and periods, bear/base/bull | Met locally (BB4) | E4: every group of the workbook for the three sets under the pinned LibreOffice (5.1e-11 $m at most), and under the test-only evaluator (7.3e-12 $m). The three `--reconcile` runs, "passed for reported scope" (452 of 4,411 cells), are supplemental (L66) |
| 3 | Workbook health clean | Met locally | E3 under E4: the structural checks after the pinned LibreOffice recalculates, the three sets included |
| 4 | Input-perturbation test passes | Met locally | E2 under E4: four hand-derived edits, through the evaluator and the pinned LibreOffice |
| 5 | Historical columns in Excel tie to the golden file | Met locally | E1: the 208 printed lines of FY2022–FY2025 through the History sheet, before and after recalculation |
| 6 | Measured tolerances recorded | Met | VALIDATION §3, re-measured on the three sets (D-060); the D-006 differences recorded apart: base −4.851 $m and bull 0.000 pass, bear −27.207 fails on amounts only |
| 7 | Base-case judgments approved (H5) | Met | Guohuan's approval of `configs/assumptions/hsy_base.toml`, set 45040ec5934d (D-059) |

- **The bear set (BB2).** It fails the D-006 benchmark gate on amounts only. Guohuan kept K1 for it (D-061): the
  failure is recorded under criterion 6 with that decision as its disposition, not as a waiver, and the set is never
  reported as validated and never made current. It is not a hard failure: every invariant holds and every timing
  conclusion agrees.
- **"Met locally" (BB1).** Criteria 1–5 rest on this Mac and LibreOffice 26.8.3.1; CI has never run (L64). A Linux CI
  run stays a follow-up (step 3 of the path below); if it fails, the criteria it covers reopen, and this verdict with
  them.
- **Outside the criteria (BB6).** Left for their own milestones: increment 4's two-way grids and J3, the MD&A growth
  split (M2 work after the gate); J10's reconciliation to the printed note (L51); J2's quarterly comparison (M3);
  E5, the native Excel check (G6).
- Agent agreement is not evidence (VALIDATION §1): Codex's answers settled how the evidence is read; the evidence is
  the tests and runs above.

### G2 review (increment 7c, 2026-12-02; superseded by the re-review of 2026-12-03)

**Verdict: not passed.** Criteria 1, 2 and 7 cannot be met without H5: Guohuan's bear, base and bull sets with their
sources, and Guohuan's approval of the base-case judgments. No hard failure was found in what the suites check
(VALIDATION §1): no identity or roll-forward broken in any forecast they ran, no unsupported source claim, no failed
reproduction. No waiver is recorded. Codex could not review this section (its usage limit); the choices in it are
Claude's (decision Z, D-055), for Guohuan to confirm.

| # | Criterion | Status | Strongest evidence (level, VALIDATION §1) | Still needed to pass (to confirm) | Who |
|---|---|---|---|---|---|
| 1 | Invariants over at least 1,000 Hypothesis examples per scenario, plus the §2 edge cases | Partial | E3: the Hypothesis suite over the bear, base and bull templates (1,111 to 1,165 projections per template and company, synthetic and Hershey, engine m2.6); E2: the edge cases and one-driver tests | Each H5 set run over at least 1,000 examples within its own ranges (Codex O1); covenant boundaries are checked at G3 (D-057) | Guohuan (H5), then Claude |
| 2 | Excel = Python within tolerance, all lines and periods, bear/base/bull | Partial | E4: the pinned LibreOffice against the engine, every group of the workbook, for the mechanical set and three synthetic cases (Hershey: 4.5e-11 $m at most); a run's own report compares the statements and the valve (452 of 4,411 cells, D-054) | The three H5 sets reconciled in the test suite and with `aegis workbook --reconcile` (to confirm: a Linux CI run of the LibreOffice tests, W6) | Guohuan (H5), then Claude |
| 3 | Workbook health clean | Met locally | E3 under E4: the structural checks on the workbook after the pinned LibreOffice recalculates it, for the four cases and a published workbook; every `--reconcile` run checks it | Nothing as the criterion is written (to confirm: a Linux CI run, W6) | Guohuan (remote), then Claude, to confirm |
| 4 | Input-perturbation test passes | Met locally | E2 under E4: four hand-derived edits, through the test-only evaluator and the pinned LibreOffice | Nothing as written (to confirm: as 3) | as 3 |
| 5 | Historical columns in Excel tie to the golden file | Met locally | E1: the 208 printed lines of FY2022–FY2025 against the golden files, through the History sheet, before and after recalculation | Nothing as written (to confirm: as 3) | as 3 |
| 6 | Measured tolerances recorded | Met for the cases built | VALIDATION §3: residuals by line class from the evaluator and from LibreOffice; the D-006 benchmark gate | Re-measured on H5's sets | Claude, after H5 |
| 7 | Base-case judgments approved (H5) | **Met** (2026-12-02, D-059) | Guohuan's approval of `hsy_base.toml` (set 45040ec5934d) after a guided walk-through; the bear and bull sets exist (D-059) | None | — |

**Update after step 2 of the path (2026-12-02, D-060; Codex AA1–AA6):** criterion 1 is met locally (each H5 set as a
deterministic case under both conventions, inside its template's ranges, the widened templates rerun); criterion 2 is
met locally (E4 on the three sets in the test suite; the three published runs reconciled, the
bear run kept but never current); criterion 6 is met (re-measured; tolerances unchanged). Still open: the bear set fails the D-006 benchmark,
a hard gate (K1, D-041), on amounts only (27.2 $m against 5.85 $m; L68): whether it stands was Guohuan's decision (decided below); and,
to confirm the "met locally" criteria, a Linux CI run (W6). The verdict stays **not passed** until the review is
redone (step 4).

**Update after K1 for the bear set (2026-12-03, D-061):** Guohuan kept the rule: K1 and D-006 stand for every set,
and the bear set stays as picked, failed on amounts only, never reported as validated and never made current. It no
longer blocks G2. Steps 1 and 2 of the path are complete, so the review can be redone (step 4); the Linux CI run
(step 3) stays "to confirm", not a criterion (W6, D-055).

**Also to weigh, outside the criteria's wording:**

- The D-006 benchmark is a hard gate (K1, D-041), and 2,776 of 3,000 generated stress sets fail it (measured
  under m2.5): a valve-heavy bear set may fail it too. Whether such a set may use average balances changes D-006,
  so it is Guohuan's decision: per set if one fails, or earlier, to save a second pass. For the bear set Guohuan
  kept the opening-balance convention and K1 (D-061).
- Decision O's engine changes are decided by Guohuan and built (engine m2.6, D-056): O8 B refuses opening revolver
  draws above the commitment and flags unbacked paper; O9 B settles a benchmark solve that flips within rounding;
  O10 applies one $1 cutoff. L57, L59 and L60 are resolved, and H5's sets will run on m2.6.
- Not G2 criteria: J3 (the MD&A growth split), J10's reconciliation to the printed note (L51), J2's quarterly
  comparison (M3), and E5, the native Excel check (G6).
- Every "met locally" rests on this Mac and LibreOffice 26.8.3.1; CI has never run (L64). CI is not a G2 criterion
  (VALIDATION asks for it at G6); a CI run that fails would reopen the criteria it covers. A run's own report covers
  the statements and the valve only; the other groups have E4 evidence from the test suite alone (L66).

**Path to G2** (steps 1, 2 and 4 in order; step 3 at any time):

1. Guohuan: H5: the bear, base and bull sets with sources, and the approval of the base-case judgments (the eleven
   placeholders and any others). **Done 2026-12-02 (D-059)**; K1 for the bear set, which fails the D-006 gate
   on amounts only, was left for later (L68) and decided on 2026-12-03: the rule stands, bear stays failed (D-061). Decided already: decision O's engine changes (built, D-056); covenant boundaries
   move to G3 (D-057).
2. Claude: build any approved engine change; run criterion 1 on each set (O1); reconcile each set in the test suite
   and with `--reconcile`; re-measure §3. If a set fails the D-006 gate, Guohuan decides K1 for it. **Done
   2026-12-02 (D-060)**; the bear set's `--reconcile` run followed on 2026-12-03 from 07022b7, kept but never made
   current (Codex AA4). Guohuan kept K1 for the bear set on 2026-12-03 (D-061).
3. In parallel, not a G2 criterion: Guohuan sets up a GitHub remote (pushing is Guohuan's); then, with Guohuan's
   go-ahead, the CI step with LibreOffice pinned by SHA-256 (W6). A failure there reopens the criteria it covers.
4. Review again: G2 passes only with every criterion met and its evidence linked here. **Done 2026-12-03
   (D-062): passed** (the re-review above).
