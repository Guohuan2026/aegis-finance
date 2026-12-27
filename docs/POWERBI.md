# Power BI star schema: data dictionary

Generated from `aegis.export.powerbi` (D-168). SIMULATED exposures: not real positions, not a loss estimate.
The monitor is a rule-based monitor: not a rating, a recommendation or a probability of default.
Two exports follow it: design v1 in `outputs/powerbi` and design v2 in `outputs/powerbi_v2` (D-237).
Each one's `manifest.json` names the run log entries it was built from and where G4 stood for its
design; that G4 note is on every watch and exposure row.
DAX measures are unverified: Power BI cannot run on macOS; each is checked in DuckDB SQL.

## dim_issuer (dimension)

One row per issuer in the watchlist: every admitted issuer and the reference.

Key: issuer_key

| Column | Type | Required | Description |
|---|---|---|---|
| issuer_key | VARCHAR | yes | CIK as text |
| name | VARCHAR | yes | issuer name as ranked |
| position | BIGINT | no | frozen rank position (null for the reference) |
| tier | VARCHAR | no | release tier |
| sic_group | VARCHAR | no | SIC division group used by the one-third cap |
| admitted | BOOLEAN | yes | admitted or cleared by the universe gate |
| monitor_eligible | BOOLEAN | yes | assessed by the monitor (watch state other than not assessed) |
| final_count | BOOLEAN | yes | counted after the monitor's input QA (G4's count applied again) |
| reference | BOOLEAN | yes | Hershey, the reference: never counted, never in the book |

## dim_signal (dimension)

The seven frozen monitor signals (data/curated/monitor_rules.csv).

Key: signal

| Column | Type | Required | Description |
|---|---|---|---|
| signal | VARCHAR | yes | S1 to S7 |
| dimension | VARCHAR | yes | risk dimension |
| anchor | VARCHAR | yes | yes when it anchors eligibility (S2, S4) |
| test | VARCHAR | yes | frozen test |
| threshold | VARCHAR | yes | frozen threshold as written |
| unit | VARCHAR | yes | threshold unit |
| meaning | VARCHAR | yes | what firing means |

## dim_watch_state (dimension)

The four mutually exclusive watch states.

Key: watch_state

| Column | Type | Required | Description |
|---|---|---|---|
| watch_state | VARCHAR | yes | on, indeterminate, off or not assessed |
| sort_order | BIGINT | yes | display order |
| meaning | VARCHAR | yes | what the state means |
| disclaimer | VARCHAR | yes | rule-based monitor: not a rating, a recommendation or a probability of default |

## dim_facility_type (dimension)

The simulated facility types.

Key: facility_type

| Column | Type | Required | Description |
|---|---|---|---|
| facility_type | VARCHAR | yes | term_loan, revolver or bond |
| funded_definition | VARCHAR | yes | how funded and undrawn are defined |
| simulated | BOOLEAN | yes | always true |
| label | VARCHAR | yes | SIMULATED exposures: not real positions, not a loss estimate |

## dim_figure (dimension)

One row per treasury figure; unit and label are the same for every issuer and year.

Key: figure_key

| Column | Type | Required | Description |
|---|---|---|---|
| figure_key | VARCHAR | yes | tool\|figure\|stress\|bucket\|scope |
| tool | VARCHAR | yes | the treasury table's tool |
| figure | VARCHAR | yes | the treasury table's figure |
| stress | VARCHAR | no | the treasury table's stress |
| bucket | VARCHAR | no | the treasury table's bucket |
| scope | VARCHAR | no | the treasury table's scope |
| unit | VARCHAR | yes | the figure's unit; never sum across units |
| label | VARCHAR | no | the treasury table's label |

## fact_treasury (fact)

The treasury table, one row per issuer, figure and fiscal year end.

Key: issuer_key, figure_key, fiscal_year_end

| Column | Type | Required | Description |
|---|---|---|---|
| issuer_key | VARCHAR | yes | CIK |
| figure_key | VARCHAR | yes | dim_figure key |
| fiscal_year_end | DATE | yes | the filing's fiscal year end |
| accession | VARCHAR | yes | the 10-K read |
| value | DOUBLE | no | typed value; null when unavailable, never zero |
| value_text | VARCHAR | no | the exact unrounded source value; null when unavailable |
| available | BOOLEAN | yes | the figure was available |
| proxy | VARCHAR | no | proxy flag as logged |
| overlap | VARCHAR | no | overlap note as logged |
| source | VARCHAR | no | where the figure came from |
| why | VARCHAR | no | why it is unavailable |

## fact_signal (fact)

The monitor's signals, one row per issuer and signal.

Key: issuer_key, signal

| Column | Type | Required | Description |
|---|---|---|---|
| issuer_key | VARCHAR | yes | CIK |
| signal | VARCHAR | yes | dim_signal key |
| state | VARCHAR | yes | fired, cleared or unavailable (never cleared when unavailable) |
| accession | VARCHAR | no | latest 10-K |
| prior_accession | VARCHAR | no | previous 10-K |
| proxy | VARCHAR | no | proxy flag |
| bound | VARCHAR | no | inputs that are only a bound |
| why | VARCHAR | no | why the state |
| disclaimer | VARCHAR | yes | rule-based monitor: not a rating, a recommendation or a probability of default |

## fact_watch (fact)

One watch state per issuer.

Key: issuer_key

| Column | Type | Required | Description |
|---|---|---|---|
| issuer_key | VARCHAR | yes | CIK |
| watch_state | VARCHAR | yes | dim_watch_state key |
| watch_why | VARCHAR | no | why the state; null when off (nothing fired or could fire) |
| fired_dimensions | BIGINT | yes | distinct risk dimensions with a fired signal |
| disclaimer | VARCHAR | yes | rule-based monitor: not a rating, a recommendation or a probability of default |
| g4_note | VARCHAR | yes | where G4 stood for this universe's design |

## fact_exposure (fact)

The SIMULATED book, one row per facility.

Key: facility_id

| Column | Type | Required | Description |
|---|---|---|---|
| facility_id | VARCHAR | yes | CIK-facility |
| issuer_key | VARCHAR | yes | CIK |
| facility_type | VARCHAR | yes | dim_facility_type key |
| watch_state | VARCHAR | yes | dim_watch_state key: the issuer's state |
| commitment | BIGINT | yes | USD; the revolver's commitment, else the funded amount |
| funded | BIGINT | yes | USD |
| undrawn | BIGINT | yes | USD |
| maturity_bucket | VARCHAR | yes | simulated maturity bucket |
| currency | VARCHAR | yes | USD |
| simulated | BOOLEAN | yes | always true |
| basis | VARCHAR | yes | seed and method |
| g4_note | VARCHAR | yes | where G4 stood for this universe's design |
| disclaimer | VARCHAR | yes | rule-based monitor: not a rating, a recommendation or a probability of default |

## Relationships

Every relationship is many-to-one, filtering from dimension to fact.

| Fact column | Dimension key |
|---|---|
| fact_treasury.issuer_key | dim_issuer.issuer_key |
| fact_treasury.figure_key | dim_figure.figure_key |
| fact_signal.issuer_key | dim_issuer.issuer_key |
| fact_signal.signal | dim_signal.signal |
| fact_watch.issuer_key | dim_issuer.issuer_key |
| fact_watch.watch_state | dim_watch_state.watch_state |
| fact_exposure.issuer_key | dim_issuer.issuer_key |
| fact_exposure.facility_type | dim_facility_type.facility_type |
| fact_exposure.watch_state | dim_watch_state.watch_state |

## Measures (DAX unverified)

| Measure | DAX | Meaning |
|---|---|---|
| Simulated funded exposure (USD) | `SUM(fact_exposure[funded])` | SIMULATED: term principal + revolver drawn + bond face held |
| Simulated undrawn commitment (USD) | `SUM(fact_exposure[undrawn])` | SIMULATED: revolver commitment not drawn |
| Simulated commitment (USD) | `SUM(fact_exposure[commitment])` | SIMULATED: funded + undrawn |
| Issuers on the watchlist | `CALCULATE(DISTINCTCOUNT(fact_watch[issuer_key]), fact_watch[watch_state] = "on", RELATED(dim_issuer[reference]) = FALSE())` | rule-based monitor, not a rating or PD |
| Monitor-eligible issuers | `CALCULATE(COUNTROWS(dim_issuer), dim_issuer[monitor_eligible] = TRUE(), dim_issuer[reference] = FALSE())` | admitted issuers the monitor could assess; G4 needs 20 |
| Unavailable treasury values | `CALCULATE(COUNTROWS(fact_treasury), fact_treasury[available] = FALSE())` | unavailable stays null, never zero |
