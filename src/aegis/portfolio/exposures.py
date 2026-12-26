"""Simulated credit exposures (M4 slice 6a; Codex YYY; D-165). SIMULATED: never a real position.

A simulated lender's book over the admitted issuers: term loans, revolvers (commitment and drawn) and bond holdings,
in USD. Funded exposure is term principal + revolver drawn + bond face held; the revolver's undrawn commitment is
kept apart, with 0 <= drawn <= commitment, so nothing is counted twice (YYY1). There is no grade, no probability of
default and no loss estimate.

Amounts are independent of the filings (YYY2 B): every draw is a uniform number from SHA-256 of the algorithm, the
seed, the CIK, the facility and the field, so an issuer's book depends on nothing else, the order of issuers changes
nothing, and the same configuration always gives the same book. The configuration (`configs/exposures.toml`) is
pinned by SHA-256 here. Every row says it is simulated, names its basis and carries the G4 note of its universe's design
(YYY3, D-164, D-237).
"""

from __future__ import annotations

import hashlib
import tomllib
from dataclasses import dataclass
from decimal import ROUND_FLOOR, Decimal
from pathlib import Path

CONFIG = Path("configs/exposures.toml")
APPROVED_CONFIG_SHA256 = "45561f89a954b502ec3e5c68e7d7ab7519f263666be4d1d2548d55779cda8f28"
ALGORITHMS = ("sha256-uniform-v1",)
FACILITIES = ("term_loan", "revolver", "bond")  # the order rows are written in, per issuer
G4_NOTE = "G4 failed (D-164): fewer than 20 eligible issuers; simulated book, not a gate result"
G4_NOTES = {"v1": G4_NOTE,
            "v2": "G4 passed under amended design v2 (D-231) after failing twice under v1 (D-164, D-217); simulated "
                  "book, not a gate result"}  # fmt: skip


def banner(note: str) -> str:
    said = "SIMULATED EXPOSURES - not real positions, not a rating, a probability of default or a loss estimate."
    return f"{said} {note}"


BANNER = banner(G4_NOTE)
CSV_FIELDS = ["simulated", "basis", "g4_note", "config_sha256", "cik", "facility_id", "facility", "commitment",
              "funded", "undrawn", "maturity_bucket", "currency"]  # fmt: skip


@dataclass(frozen=True)
class Facility:
    probability: Decimal
    amount_min: Decimal
    amount_max: Decimal
    utilization_min: Decimal = Decimal(0)
    utilization_max: Decimal = Decimal(0)


@dataclass(frozen=True)
class Config:
    algorithm: str
    seed: int
    currency: str
    rounding: Decimal
    fallback: str
    facilities: dict[str, Facility]
    buckets: tuple[str, ...]
    sha256: str

    @property
    def basis(self) -> str:
        return f"simulated, seed {self.seed}, {self.algorithm}, not a real position"


@dataclass(frozen=True)
class Exposure:
    cik: int
    facility: str
    commitment: Decimal  # the revolver's commitment; for a term loan or bond, the funded amount
    funded: Decimal
    undrawn: Decimal
    maturity_bucket: str

    @property
    def facility_id(self) -> str:
        return f"{self.cik}-{self.facility}"


def config_sha256(path: Path = CONFIG) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _dec(value, where: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{where} must be a number")
    return Decimal(str(value))


def read_config(path: Path = CONFIG) -> Config:
    """The configuration, checked: a known algorithm, a whole seed, USD, a positive rounding, the three facilities
    with probabilities in [0, 1] and 0 < min <= max, revolver utilization within [0, 1], distinct buckets."""
    raw = tomllib.loads(path.read_text())
    g = raw.get("generator", {})
    if g.get("algorithm") not in ALGORITHMS:
        raise ValueError(f"{path}: generator.algorithm must be one of {', '.join(ALGORITHMS)}")
    if isinstance(g.get("seed"), bool) or not isinstance(g.get("seed"), int) or g["seed"] < 0:
        raise ValueError(f"{path}: generator.seed must be a whole number")
    if g.get("currency") != "USD":
        raise ValueError(f"{path}: generator.currency must be USD")
    rounding = _dec(g.get("rounding"), "generator.rounding")
    if rounding <= 0:
        raise ValueError(f"{path}: generator.rounding must be positive")
    facilities = {}
    given = raw.get("facilities", {})
    if set(given) != set(FACILITIES):
        raise ValueError(f"{path}: facilities must be exactly {', '.join(FACILITIES)}")
    for name in FACILITIES:
        f = given[name]
        where = f"{path}: facilities.{name}"
        p = _dec(f.get("probability"), f"{where}.probability")
        lo, hi = _dec(f.get("amount_min"), f"{where}.amount_min"), _dec(f.get("amount_max"), f"{where}.amount_max")
        if not Decimal(0) <= p <= 1:
            raise ValueError(f"{where}.probability must be within [0, 1]")
        if not Decimal(0) < lo <= hi:
            raise ValueError(f"{where}: amounts need 0 < amount_min <= amount_max")
        ulo = uhi = Decimal(0)
        if name == "revolver":
            ulo = _dec(f.get("utilization_min"), f"{where}.utilization_min")
            uhi = _dec(f.get("utilization_max"), f"{where}.utilization_max")
            if not Decimal(0) <= ulo <= uhi <= 1:
                raise ValueError(f"{where}: utilization needs 0 <= utilization_min <= utilization_max <= 1")
        elif "utilization_min" in f or "utilization_max" in f:
            raise ValueError(f"{where}: only the revolver has a utilization")
        facilities[name] = Facility(p, lo, hi, ulo, uhi)
    if g.get("fallback") not in FACILITIES:
        raise ValueError(f"{path}: generator.fallback must be one of {', '.join(FACILITIES)}")
    buckets = tuple(raw.get("maturity", {}).get("buckets", ()))
    if not buckets or len(set(buckets)) != len(buckets) or not all(isinstance(b, str) and b for b in buckets):
        raise ValueError(f"{path}: maturity.buckets must be distinct, non-empty labels")
    return Config(g["algorithm"], g["seed"], "USD", rounding, g["fallback"], facilities, buckets,
                  config_sha256(path))  # fmt: skip


def uniform(config: Config, cik: int, facility: str, field: str) -> Decimal:
    """A number in [0, 1) that depends only on the algorithm, the seed, the CIK, the facility and the field."""
    key = f"{config.algorithm}|{config.seed}|{cik}|{facility}|{field}".encode()
    return Decimal(int.from_bytes(hashlib.sha256(key).digest()[:8], "big")) / Decimal(2**64)


def _amount(config: Config, f: Facility, u: Decimal) -> Decimal:
    raw = f.amount_min + (f.amount_max - f.amount_min) * u
    out = (raw / config.rounding).to_integral_value(ROUND_FLOOR) * config.rounding
    return max(out, f.amount_min)  # flooring never goes below the minimum


def book(config: Config, cik: int) -> list[Exposure]:
    """One issuer's simulated facilities, in FACILITIES order; at least one (the fallback when none is drawn)."""
    chosen = [n for n in FACILITIES if uniform(config, cik, n, "present") < config.facilities[n].probability]
    if not chosen:
        chosen = [config.fallback]
    out = []
    for name in chosen:
        f = config.facilities[name]
        amount = _amount(config, f, uniform(config, cik, name, "amount"))
        bucket = config.buckets[int(uniform(config, cik, name, "maturity") * len(config.buckets))]
        if name == "revolver":
            share = f.utilization_min + (f.utilization_max - f.utilization_min) * uniform(config, cik, name, "drawn")
            drawn = (amount * share / config.rounding).to_integral_value(ROUND_FLOOR) * config.rounding
            out.append(Exposure(cik, name, amount, drawn, amount - drawn, bucket))
        else:
            out.append(Exposure(cik, name, amount, amount, Decimal(0), bucket))
    return out


def hold(config: Config, cik: int) -> dict:
    """One issuer's simulated facilities as a standalone hold case for the committee (M5 slice 2a-ii; D-181, D-183):
    every facility type in FACILITIES order with a held flag, its amounts in USD and its maturity bucket (null when not
    held), and the totals with funded and undrawn apart. The M4 book is untouched: this reads only `book`."""
    held = {e.facility: e for e in book(config, cik)}
    facilities = [{"facility": name, "held": name in held,
                   **{k: (f"{getattr(held[name], k):f}" if name in held else None)
                      for k in ("commitment", "funded", "undrawn")},
                   "maturity_bucket": held[name].maturity_bucket if name in held else None}
                  for name in FACILITIES]  # fmt: skip
    totals = {k: f"{sum((getattr(e, k) for e in held.values()), Decimal(0)):f}" for k in ("commitment", "funded",
                                                                                           "undrawn")}  # fmt: skip
    return {"simulated": True, "basis": config.basis, "g4_note": G4_NOTE, "config_sha256": config.sha256,
            "currency": config.currency, "facilities": facilities, "totals": totals}  # fmt: skip


def generate(config: Config, ciks) -> list[Exposure]:
    """The simulated book for these issuers, sorted by CIK; refuses a repeated CIK."""
    ciks = [int(c) for c in ciks]
    if len(set(ciks)) != len(ciks):
        raise ValueError("each issuer appears once")
    return [e for cik in sorted(ciks) for e in book(config, cik)]


def csv_rows(config: Config, exposures: list[Exposure], note: str = G4_NOTE) -> list[dict]:
    """Every row flagged simulated, with its basis, the G4 note and the configuration's hash (YYY3)."""
    return [{"simulated": "true", "basis": config.basis, "g4_note": note, "config_sha256": config.sha256,
             "cik": e.cik, "facility_id": e.facility_id, "facility": e.facility, "commitment": f"{e.commitment:f}",
             "funded": f"{e.funded:f}", "undrawn": f"{e.undrawn:f}", "maturity_bucket": e.maturity_bucket,
             "currency": config.currency} for e in exposures]  # fmt: skip
