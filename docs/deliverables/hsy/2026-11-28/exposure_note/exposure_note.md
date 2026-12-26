*Stamp v1: built 2026-12-17 (UTC); filing basis simulated, no filing; as of 2026-11-28; source cutoffs 2026-11-28.*

# Simulated exposure note, The Hershey Company

**Assumption.** SIMULATED: the exposure below is the one the pinned generator draws for this issuer, not a real
position, a rating, a probability of default or a loss estimate; its basis is simulated, seed 20261216, sha256-uniform-v1, not a real position, from the configuration with
SHA-256 45561f89a954b502ec3e5c68e7d7ab7519f263666be4d1d2548d55779cda8f28 (D-165).

**Fact.** It is a standalone hold case for the committee, outside the M4 book, so the book, its watchlist and the
gate's count stay as they were (D-181); the book's own note reads: G4 failed (D-164): fewer than 20 eligible issuers; simulated book, not a gate result.

## The simulated facilities

| Facility | Held | Commitment, $m | Funded, $m | Undrawn, $m | Maturity |
|---|---|---|---|---|---|
| Term loan | no | none | none | none | none |
| Revolver | no | none | none | none | none |
| Bond holding | yes | 15.7 | 15.7 | 0.0 | 1-3y |
| Total | | 15.7 | 15.7 | 0.0 | |

**Fact.** Funded exposure is term principal, revolver drawn and bond face held; a revolver's undrawn commitment is
kept apart, so nothing is counted twice (D-165).

**Fact.** The amounts depend on no filing and no date, so the stamp's basis says so and the cutoff only dates the
case (D-165, D-183).

**Judgment.** Whether to hold this exposure is the committee's decision, recorded in its pack and signed off by
Guohuan (D-181).

## Sources

Every figure above is read from these run log entries (`outputs/run_log.jsonl`); `aegis deliver check` repeats the lookup.

| Command | Cutoff | Run log entry | Code | Result SHA-256 |
|---|---|---|---|---|
| portfolio hold | 2026-11-28 | 7e3e1f71d31b | d994de6 | 7413590d95a8 |
