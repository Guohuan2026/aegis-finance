"""The case study (M5 increment 3, slice 3a-i; D-194, D-195): one issuer at the depth M4 built, Fluor or Apple, read
only from that issuer's rows of the three universe-wide M4 entries: the treasury table, the monitor watchlist and the
simulated book (`portfolio exposures`).

Each figure's path picks the issuer's own rows by CIK (and tool, figure and fiscal year end, signal or facility), or
is one of the entry's few universe-wide fields, which `core.selects` checks (Codex AAR1). The watchlist's exit code
2 is its gate's release (D-164), stated as a Fact (AAR2), and the watchlist quoted must be the one the book pins. The
issuer's simulated totals are summed from its own facilities, because the book logs totals by watch state only
(AAR3). The template is issuer-generic: the issuer's CIK, the fiscal year end of its latest filing in the watchlist
and its facilities fix the paths, and the manifest records them, so `check` rebuilds the same template.

Not M1-M3 depth: no forecast, no covenant test, no valuation and no committee view; a fixed section says so.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from aegis import runlog
from aegis.deliver import core
from aegis.deliver.core import PART, SUM, Fig
from aegis.portfolio.exposures import FACILITIES

KIND, FILE = "case-study", "case_study.md"
TABLE, WATCH, BOOK = "treasury table", "monitor watchlist", "portfolio exposures"
SIGNALS = ("S1", "S2", "S3", "S4", "S5", "S6", "S7")
NAMES = {"term_loan": "Term loan", "revolver": "Revolver", "bond": "Bond holding"}
SHORT = {"term_loan": "tl", "revolver": "rv", "bond": "bd"}
AMOUNTS = ("commitment", "funded", "undrawn")
# the treasury table's figures the signals rest on (Codex AAR3): (key, tool, figure, unit)
TREASURY = (("ratio", "leverage", "ratio", "x"), ("ebitda", "leverage", "ebitda", "$m from $"),
            ("cover", "rates", "cover_base", "x"), ("cover_hi", "rates", "cover_+300bp", "x"),
            ("cash", "funding", "usable_cash", "$m from $"), ("need", "funding", "need_after_dividends", "$m from $"),
            ("revenue", "fx", "revenue", "$m from $"))  # fmt: skip
NA = "not available"
NONE = "none recorded"


@dataclass(frozen=True)
class Spec:
    cik: int
    fiscal_year_end: str
    facilities: tuple[str, ...]


def _figs(s: Spec) -> tuple[Fig, ...]:
    c, fye = s.cik, s.fiscal_year_end
    period = f"fiscal year ending {fye}"
    sig = {k: ("rows", {"cik": c, "signal": k}) for k in SIGNALS}
    figs = [Fig("name", WATCH, (*sig["S1"], "name"), "text", "the issuer"),
            Fig("watch", WATCH, (*sig["S1"], "watch"), "text", period),
            Fig("watch_why", WATCH, (*sig["S1"], "watch_why"), "text", period, missing=NONE),
            Fig("gate_status", WATCH, ("count", "status"), "text", "the M4 gate"),
            Fig("gate_message", WATCH, ("count", "message"), "text", "the M4 gate"),
            Fig("fye", TABLE, ("rows", {"cik": c, "tool": "leverage", "figure": "ratio", "fiscal_year_end": fye},
                               "fiscal_year_end"), "date", period),
            Fig("accession", WATCH, (*sig["S1"], "accession"), "text", period)]  # fmt: skip
    for n, k in enumerate(SIGNALS, 1):
        figs += [Fig(f"s{n}_code", WATCH, (*sig[k], "signal"), "text", period),
                 Fig(f"s{n}_dim", WATCH, (*sig[k], "dimension"), "text", period),
                 Fig(f"s{n}_state", WATCH, (*sig[k], "state"), "text", period),
                 Fig(f"s{n}_why", WATCH, (*sig[k], "why"), "text", period, missing=NONE)]  # fmt: skip
    for key, tool, figure, unit in TREASURY:
        row = ("rows", {"cik": c, "tool": tool, "figure": figure, "fiscal_year_end": fye})
        figs += [Fig(f"{key}_tool", TABLE, (*row, "tool"), "text", period),
                 Fig(f"{key}_fig", TABLE, (*row, "figure"), "text", period),
                 Fig(f"{key}_value", TABLE, (*row, "value"), unit, period, digits=2 if unit == "x" else 1, missing=NA),
                 Fig(f"{key}_avail", TABLE, (*row, "available"), "text", period),
                 Fig(f"{key}_why", TABLE, (*row, "why"), "text", period, missing=NONE)]  # fmt: skip
    figs.append(Fig("revenue_prior", WATCH, (*sig["S7"], "values", {PART: 1}), "$m from $", "the prior fiscal year"))
    first = ("rows", {"cik": c, "facility": s.facilities[0]})
    figs += [Fig("basis", BOOK, (*first, "basis"), "text", "the generator's settings", scenario="simulated"),
             Fig("config", BOOK, ("config_sha256",), "text", "the pinned configuration", scenario="simulated"),
             Fig("g4", BOOK, ("g4_note",), "text", "the M4 gate", scenario="simulated")]  # fmt: skip
    for name in s.facilities:
        row = ("rows", {"cik": c, "facility": name})
        figs += [Fig(f"{SHORT[name]}_{k}", BOOK, (*row, k), "$m from $", "simulated", scenario="simulated")
                 for k in AMOUNTS]  # fmt: skip
        figs.append(Fig(f"{SHORT[name]}_bucket", BOOK, (*row, "maturity_bucket"), "text", "simulated",
                        scenario="simulated"))  # fmt: skip
    figs += [Fig(f"total_{k}", BOOK, ("rows", {SUM: k, "where": {"cik": c}}), "$m from $", "simulated",
                 scenario="simulated") for k in AMOUNTS]  # fmt: skip
    return tuple(figs)


def _template(s: Spec) -> str:
    signals = "\n".join(f"| {{{{s{n}_code}}}} | {{{{s{n}_dim}}}} | {{{{s{n}_state}}}} | {{{{s{n}_why}}}} |"
                        for n in range(1, len(SIGNALS) + 1))  # fmt: skip
    treasury = "\n".join(f"| {{{{{k}_tool}}}} | `{{{{{k}_fig}}}}` | {{{{{k}_value}}}} | {{{{{k}_avail}}}} | "
                         f"{{{{{k}_why}}}} |" for k, *_ in TREASURY)  # fmt: skip
    book = "\n".join(f"| {NAMES[n]} | " + " | ".join(f"{{{{{SHORT[n]}_{k}}}}}" for k in AMOUNTS)
                     + f" | {{{{{SHORT[n]}_bucket}}}} |" for n in s.facilities)  # fmt: skip
    return f"""\
# Case study, {{{{name}}}}

**Fact.** A case study at the depth M4 built: one issuer read from M4's treasury table, its monitor watchlist and its
simulated book, nothing more (D-177, D-194). The plan took the one issuer on the watchlist and the one off it; this
issuer's watch flag is {{{{watch}}}} (D-194).

**Fact.** G4 failed: the gate reads {{{{gate_status}}}}, and its message is: {{{{gate_message}}}} (D-164). Nothing here
is a gate result.

## The watchlist's signals

**Fact.** The signals below read the issuer's latest 10-K in the watchlist, accession {{{{accession}}}}, for the
fiscal year ending {{{{fye}}}}; the watch flag's reason is: {{{{watch_why}}}} (D-164).

| Signal | Dimension | State | Why, when not assessed |
|---|---|---|---|
{signals}

**Fact.** An unavailable signal is one the filing's lines cannot assess under the pinned map; it is neither a pass
nor a fault (L122).

## The treasury figures behind them

| Tool | Figure | Value | Available | Why, when not |
|---|---|---|---|---|
{treasury}

**Fact.** Amounts are in $m and ratios in x, from the 10-K as filed; revenue in the prior fiscal year was
{{{{revenue_prior}}}} $m, as the watchlist reads it (D-164).

## The simulated exposure

**Assumption.** SIMULATED: the exposure below is the one the pinned generator draws for this issuer, not a real
position, a rating, a probability of default or a loss estimate; its basis is {{{{basis}}}}, from the configuration
with hash {{{{config}}}} (D-165).

| Facility | Commitment, $m | Funded, $m | Undrawn, $m | Maturity |
|---|---|---|---|---|
{book}
| Total | {{{{total_commitment}}}} | {{{{total_funded}}}} | {{{{total_undrawn}}}} | |

**Fact.** The totals are the sums of this issuer's facilities, since the book logs totals only by watch state; the
book's own note reads: {{{{g4}}}} (D-195).

## What this case cannot say

**Fact.** It has no M1-M3 depth: no forecast, no covenant test, no liquidity schedule and no valuation, so it rates
nothing and recommends nothing (D-177).

**Judgment.** Whether to hold this simulated exposure is the committee's decision, which may withhold a view the data
cannot support (D-194).
"""


def spec(log: str | Path, cik: int, as_of: str, allow_dirty: bool = False) -> Spec:
    """The issuer's fiscal year end (that of its latest filing in the watchlist) and its facilities in the book, from
    the latest usable entries."""
    srcs = core.sources(log, cik, as_of, allow_dirty)
    missing = [c for c in (TABLE, WATCH, BOOK) if c not in srcs]
    if missing:
        raise ValueError(f"no usable run log entry for {', '.join(missing)} at {as_of} with rows for CIK {cik}")
    s1 = core.walk(srcs[WATCH].result, ("rows", {"cik": cik, "signal": "S1"}))
    fyes = {r["fiscal_year_end"] for r in srcs[TABLE].result["rows"]
            if core.same_cik(r.get("cik"), cik) and r.get("accession") == s1["accession"]}  # fmt: skip
    if len(fyes) != 1:
        raise ValueError(f"the treasury table gives {len(fyes)} fiscal year ends for accession {s1['accession']}")
    held = {r["facility"] for r in srcs[BOOK].result["rows"] if core.same_cik(r.get("cik"), cik)}
    return Spec(cik, fyes.pop(), tuple(f for f in FACILITIES if f in held))


def chain(manifest: dict, log: str | Path) -> list[str]:
    """The case study's own links: the watchlist it quotes is the one its book pins (Codex AAR2), and the recorded
    fiscal year end and facilities are the ones its entries give."""
    pins = {x["command"]: x for x in manifest.get("entries", [])}
    if set(pins) != {TABLE, WATCH, BOOK}:
        return [f"the case study quotes {sorted(pins)}, not the three M4 entries"]
    book = runlog.result_of(pins[BOOK]["entry_id"], log)["result"]
    problems = []
    if (book.get("watchlist_entry"), book.get("watchlist_result_sha256")) != (
            pins[WATCH]["entry_id"], pins[WATCH]["result_sha256"]):  # fmt: skip
        problems.append(f"the watchlist quoted ({pins[WATCH]['entry_id'][:12]}) is not the one the book pins "
                        f"({str(book.get('watchlist_entry'))[:12]})")  # fmt: skip
    cik = manifest.get("cik")
    held = tuple(f for f in FACILITIES if any(core.same_cik(r.get("cik"), cik) and r.get("facility") == f
                                              for r in book.get("rows", [])))  # fmt: skip
    if tuple(manifest.get("facilities", ())) != held:
        problems.append(f"the manifest lists facilities {manifest.get('facilities')}, the book {list(held)}")
    watch = runlog.result_of(pins[WATCH]["entry_id"], log)["result"]
    table = runlog.result_of(pins[TABLE]["entry_id"], log)["result"]
    try:
        s1 = core.walk(watch, ("rows", {"cik": cik, "signal": "S1"}))
    except ValueError as exc:
        return [*problems, f"the watchlist: {exc}"]
    fyes = {r["fiscal_year_end"] for r in table.get("rows", [])
            if core.same_cik(r.get("cik"), cik) and r.get("accession") == s1.get("accession")}  # fmt: skip
    if fyes != {manifest.get("fiscal_year_end")}:
        problems.append(f"the manifest's fiscal year end is {manifest.get('fiscal_year_end')}, the latest filing's "
                        f"{sorted(fyes)}")  # fmt: skip
    return problems


def template_and_figs(s: Spec) -> tuple[str, tuple[Fig, ...]]:
    return _template(s), _figs(s)


def build(log: str | Path, cik: int, as_of: str, allow_dirty: bool = False, built: str | None = None) -> core.Built:
    s = spec(log, cik, as_of, allow_dirty)
    template, figs = template_and_figs(s)
    b = core.build(template, figs, log, cik, as_of, allow_dirty, built)
    manifest = {**b.manifest, "fiscal_year_end": s.fiscal_year_end, "facilities": list(s.facilities)}
    problems = chain(manifest, log)
    if problems:
        raise ValueError("; ".join(problems))
    return core.Built(b.text, manifest)


def check(manifest: dict, text: str, log: str | Path, today: str | None = None) -> list[str]:
    try:
        s = Spec(manifest["cik"], manifest["fiscal_year_end"], tuple(manifest["facilities"]))
        template, figs = template_and_figs(s)
    except (KeyError, TypeError, IndexError) as exc:
        return [f"the manifest cannot fix the case study's template: {exc!r}"]
    return core.check(manifest, text, template, figs, log, today) + chain(manifest, log)
