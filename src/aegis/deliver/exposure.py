"""The simulated exposure note (M5 slice 2a-ii; D-181, D-183): the one page on the simulated credit exposure the
committee decides whether to hold, read from the "portfolio hold" evidence line (`aegis portfolio hold`).

SIMULATED: the pinned generator draws the amounts (D-165); they are not a real position, a rating, a probability of
default or a loss estimate, and they rest on no filing, so the stamp's basis says so. Every figure is a typed
reference (`core.Fig`); every statement is labelled Fact, Assumption or Judgment with the source its label needs (G5),
which a test checks by the committee's label rules; the exposure itself is labelled a simulation assumption (Codex
AAK3).
"""

from __future__ import annotations

from aegis.deliver.core import Fig
from aegis.portfolio.exposures import FACILITIES

HOLD = "portfolio hold"
NAMES = {"term_loan": "Term loan", "revolver": "Revolver", "bond": "Bond holding"}
SHORT = {"term_loan": "tl", "revolver": "rv", "bond": "bd"}
AMOUNTS = ("commitment", "funded", "undrawn")
CASE = "the hold case"


def _figs() -> tuple[Fig, ...]:
    figs = [Fig("basis", HOLD, ("basis",), "text", "the generator's settings"),
            Fig("config", HOLD, ("config_sha256",), "text", "the pinned configuration"),
            Fig("g4", HOLD, ("g4_note",), "text", "the M4 gate")]  # fmt: skip
    for name in FACILITIES:
        p, pick = SHORT[name], ("facilities", {"facility": name})
        figs.append(Fig(f"{p}_held", HOLD, (*pick, "held"), "flag", CASE))
        figs += [Fig(f"{p}_{k}", HOLD, (*pick, k), "$m from $", CASE, missing="none") for k in AMOUNTS]
        figs.append(Fig(f"{p}_bucket", HOLD, (*pick, "maturity_bucket"), "text", CASE, missing="none"))
    figs += [Fig(f"total_{k}", HOLD, ("totals", k), "$m from $", CASE) for k in AMOUNTS]
    return tuple(figs)


FIGS = _figs()
_ROWS = "\n".join(f"| {NAMES[n]} | {{{{{SHORT[n]}_held}}}} | "
                  + " | ".join(f"{{{{{SHORT[n]}_{k}}}}}" for k in AMOUNTS) + f" | {{{{{SHORT[n]}_bucket}}}} |"
                  for n in FACILITIES)  # fmt: skip

TEMPLATE = (
    """\
# Simulated exposure note, The Hershey Company

**Assumption.** SIMULATED: the exposure below is the one the pinned generator draws for this issuer, not a real
position, a rating, a probability of default or a loss estimate; its basis is {{basis}}, from the configuration with
SHA-256 {{config}} (D-165).

**Fact.** It is a standalone hold case for the committee, outside the M4 book, so the book, its watchlist and the
gate's count stay as they were (D-181); the book's own note reads: {{g4}}.

## The simulated facilities

| Facility | Held | Commitment, $m | Funded, $m | Undrawn, $m | Maturity |
|---|---|---|---|---|---|
"""
    + _ROWS
    + """
| Total | | {{total_commitment}} | {{total_funded}} | {{total_undrawn}} | |

**Fact.** Funded exposure is term principal, revolver drawn and bond face held; a revolver's undrawn commitment is
kept apart, so nothing is counted twice (D-165).

**Fact.** The amounts depend on no filing and no date, so the stamp's basis says so and the cutoff only dates the
case (D-165, D-183).

**Judgment.** Whether to hold this exposure is the committee's decision, recorded in its pack and signed off by
Guohuan (D-181).
"""
)
