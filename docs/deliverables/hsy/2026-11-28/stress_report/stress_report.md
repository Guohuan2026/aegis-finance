*Stamp v1: built 2026-12-18 (UTC); filing basis as_of:2026-11-28; as of 2026-11-28; source cutoffs 2026-11-28.*

# Stress report, The Hershey Company

**Fact.** The stress report: the stress demo Guohuan approved (D-122), stamped and with every statement labelled,
every figure read from the run log entry that draft pins and listed under Sources (D-210). Modelled estimates: not a
forecast, not a compliance conclusion, not investment advice, not a credit rating, and not approved by any regulator.

**Fact.** The base is the modelled, quarterly allocation of run 20261202T210421.356488Z-623c2fe45b7c (D-083).

## What is shown

**Fact.** The verified base run beside the downside (D-081) and the four one-factor stresses (revenue, margin, rates,
inventory; sizes in D-084), each run through the same liquidity, covenant, cash-flow and leverage tools (D-083,
D-085). The macro scenario run is not kept (D-086), so it is not shown.

## Two different failures

- **Fact.** Unvalidated: a set whose D-006 validation is "failed" misses the benchmark on amounts. Its run is review
  evidence, never a validated forecast (D-061, Codex YY). This says nothing about cash.
- **Fact.** Shortfall: a funding gap, a negative liquidity or a covenant window below its minimum inside a run is a
  modelled shortfall of that run. The schedule checks say whether the run's own quarterly bridges hold (D-083).

| Scenario | D-006 validation | Schedule checks pass | Kept run |
| --- | --- | --- | --- |
| Base | passed | yes | 20261202T210421.356488Z-623c2fe45b7c |
| Downside | failed | yes | 20261205T000451.857035Z-2d27eb8adf0c |
| Revenue | failed | yes | 20261205T113329.443170Z-e060f21b5374 |
| Margin | failed | yes | 20261205T113332.551882Z-024c196d9115 |
| Rates | failed | yes | 20261205T113335.496072Z-f83d2e20149a |
| Inventory | failed | yes | 20261205T113338.352131Z-453e93a78448 |

## The measures

**Assumption.** Each scenario's measures, modelled on its own assumption set; only the base
is validated (D-006, D-084):

| Measure | Base | Downside | Revenue | Margin | Rates | Inventory |
| --- | --- | --- | --- | --- | --- | --- |
| Minimum liquidity, year ends, $m | 151.3 | -4,128.1 | -115.5 | -1,686.3 | 66.4 | -88.1 |
| Minimum liquidity, quarterly checkpoints, $m | -586.2 | -4,664.6 | -821.1 | -2,295.1 | -727.6 | -826.8 |
| First funding gap, $m | 586.2 | 6.1 | 821.1 | 195.5 | 727.6 | 826.8 |
| Largest funding gap, $m | 586.2 | 4,664.6 | 821.1 | 2,295.1 | 727.6 | 826.8 |
| Peak revolver draw, $m | 1,055.7 | 1,605.9 | 1,279.9 | 1,605.9 | 1,193.4 | 1,295.3 |
| Refinancing need, $m | 1,272.4 | 1,875.0 | 1,507.2 | 1,875.0 | 1,413.7 | 1,513.0 |
| Tightest covenant window | 8.72x | 2.27x | 8.55x | 6.99x | 8.18x | 8.67x |
| Lowest DSCR, gross | 1.59x | 0.41x | 1.36x | 0.62x | 1.50x | 1.35x |
| Highest debt / EBITDA | 1.84x | 4.97x | 1.84x | 2.44x | 1.84x | 1.84x |

## Change from the base

**Fact.** Each scenario less the base. A missing gap or need counts as zero; the first gap is compared by its date instead,
since an earlier, smaller gap is worse (D-083).

| Measure | Downside | Revenue | Margin | Rates | Inventory |
| --- | --- | --- | --- | --- | --- |
| Minimum liquidity, year ends, $m | -4,279.4 | -266.8 | -1,837.6 | -84.9 | -239.4 |
| Minimum liquidity, quarterly checkpoints, $m | -4,078.4 | -234.9 | -1,709.0 | -141.4 | -240.6 |
| First funding gap, $m | by date | by date | by date | by date | by date |
| Largest funding gap, $m | +4,078.4 | +234.9 | +1,709.0 | +141.4 | +240.6 |
| Peak revolver draw, $m | +550.2 | +224.3 | +550.2 | +137.8 | +239.6 |
| Refinancing need, $m | +602.6 | +234.9 | +602.6 | +141.4 | +240.6 |
| Tightest covenant window | -6.45x | -0.17x | -1.73x | -0.54x | -0.04x |
| Lowest DSCR, gross | -1.18x | -0.24x | -0.97x | -0.10x | -0.24x |
| Highest debt / EBITDA | +3.13x | +0.00x | +0.60x | +0.00x | +0.00x |

## Where each falls

**Fact.** Where each measure falls, as logged (D-083):

| Scenario | First funding gap | Largest funding gap | Peak revolver draw | Tightest covenant window |
| --- | --- | --- | --- | --- |
| Base | 2030-10-21 (revolver expires; CP repaid) | 2030-10-21 (revolver expires; CP repaid) | 2030-09-30 (Q3 FY2030 end) | four quarters to 2027-09-30, pass |
| Downside | 2028-02-24 (hsy-note-2028-4550 matures) | 2030-10-21 (revolver expires; CP repaid) | 2027-09-30 (Q3 FY2027 end) | four quarters to 2028-12-31, pass |
| Revenue | 2030-10-21 (revolver expires; CP repaid) | 2030-10-21 (revolver expires; CP repaid) | 2030-09-30 (Q3 FY2030 end) | four quarters to 2027-09-30, pass |
| Margin | 2030-06-01 (hsy-note-2030-1700 matures) | 2030-10-21 (revolver expires; CP repaid) | 2029-03-31 (Q1 FY2029 end) | four quarters to 2027-09-30, pass |
| Rates | 2030-10-21 (revolver expires; CP repaid) | 2030-10-21 (revolver expires; CP repaid) | 2030-09-30 (Q3 FY2030 end) | four quarters to 2027-09-30, pass |
| Inventory | 2030-10-21 (revolver expires; CP repaid) | 2030-10-21 (revolver expires; CP repaid) | 2030-09-30 (Q3 FY2030 end) | four quarters to 2027-09-30, pass |

## Reading it

- **Assumption.** Liquidity is cash plus undrawn committed revolver capacity. Every run, the base included, assumes the revolver is
  not renewed, so a gap at its expiry is a refinancing date to plan for, not a forecast of default (D-083).
- **Judgment.** DSCR is gross, before refinancing. A year in which the revolver expires and is repaid into negative cash shows
  lower debt, so read leverage beside the funding gap.
- **Fact.** Only the base is validated. The other columns show how the tools respond to a shock, on sets that fail D-006 and
  stay unvalidated (D-006, D-084).

## The committee

**Fact.** Three signed opinions of the Hershey committee pack quote the approved stress demo, the source of this
report's figures (D-189, D-191).

**Fact.** The demo pins a later liquidity headroom entry than the memo; the two show the same value for every figure
the memo quotes, and only the demo's entry carries the change-from-base figures (L138, D-210).

**Fact.** Modelled estimates only. Not investment advice and not a credit rating (D-116).

## Sources

Every figure above is read from these run log entries (`outputs/run_log.jsonl`); `aegis deliver check` repeats the lookup.

| Command | Cutoff | Run log entry | Code | Result SHA-256 |
|---|---|---|---|---|
| liquidity headroom | 2026-11-28 | 9eada2f929db | 221cea1 | 33db3e975aaf |
