"""Slice 6a: the simulated exposure generator (D-165, Codex YYY); synthetic issuers only. SIMULATED amounts."""

from __future__ import annotations

import random
from decimal import Decimal
from pathlib import Path

import pytest

from aegis.portfolio import exposures as x

CIKS = [320193, 1018724, 104169, 93410, 1050915, 15615, 52988, 797468, 882184, 105634, 909832, 927653, 1124198,
        1652044, 1045810, 1543151, 354950, 1065280, 860730, 1510295, 1665650]  # fmt: skip


@pytest.fixture(scope="module")
def config() -> x.Config:
    return x.read_config()


def write(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "exposures.toml"
    p.write_text(text)
    return p


BASE = x.CONFIG.read_text()


def test_the_config_is_the_approved_one(config):
    assert x.config_sha256() == x.APPROVED_CONFIG_SHA256 == config.sha256
    assert config.seed == 20261216 and config.algorithm == "sha256-uniform-v1" and config.currency == "USD"
    assert config.basis == "simulated, seed 20261216, sha256-uniform-v1, not a real position"


@pytest.mark.parametrize(
    ("old", "new", "why"),
    [
        ('algorithm = "sha256-uniform-v1"', 'algorithm = "mersenne"', "algorithm must be"),
        ("seed = 20261216", "seed = 1.5", "seed must be a whole number"),
        ("seed = 20261216", "seed = true", "seed must be a whole number"),
        ('currency = "USD"', 'currency = "EUR"', "currency must be USD"),
        ("rounding = 100000", "rounding = 0", "rounding must be positive"),
        ('fallback = "revolver"', 'fallback = "equity"', "fallback must be"),
        ("probability = 0.6", "probability = 1.2", "within \\[0, 1\\]"),
        ("amount_min = 25000000", "amount_min = 300000000", "amount_min <= amount_max"),
        ("amount_min = 25000000", "amount_min = 0", "0 < amount_min"),
        ("utilization_max = 0.6", "utilization_max = 1.5", "utilization"),
        ("utilization_min = 0.0", "utilization_min = 0.7", "utilization"),
        ('buckets = ["0-1y", "1-3y", "3-5y", "5-10y"]', 'buckets = ["0-1y", "0-1y"]', "distinct"),
        ('buckets = ["0-1y", "1-3y", "3-5y", "5-10y"]', "buckets = []", "distinct"),
        ("[facilities.bond]", "[facilities.equity]", "facilities must be exactly"),
        ("amount_min = 10000000", "amount_min = 10000000\nutilization_min = 0.1", "only the revolver"),
    ],
)
def test_the_config_is_checked(tmp_path, old, new, why):
    assert old in BASE
    with pytest.raises(ValueError, match=why):
        x.read_config(write(tmp_path, BASE.replace(old, new, 1)))


def test_the_same_config_gives_the_same_book_and_order_changes_nothing(config):
    first = x.generate(config, CIKS)
    shuffled = CIKS[:]
    random.Random(7).shuffle(shuffled)
    assert x.generate(config, shuffled) == first == x.generate(x.read_config(), CIKS)
    alone = [e for cik in CIKS for e in x.book(config, cik)]
    assert sorted(alone, key=lambda e: (e.cik, x.FACILITIES.index(e.facility))) == first  # one issuer, one book


def test_an_issuers_book_does_not_depend_on_the_others(config):
    full = {e.facility_id: e for e in x.generate(config, CIKS)}
    few = {e.facility_id: e for e in x.generate(config, CIKS[:3])}
    assert all(full[k] == v for k, v in few.items())


def test_another_seed_gives_another_book(tmp_path, config):
    other = x.read_config(write(tmp_path, BASE.replace("seed = 20261216", "seed = 7")))
    assert other.sha256 != config.sha256 and other.basis.startswith("simulated, seed 7,")
    assert x.generate(other, CIKS) != x.generate(config, CIKS)


def test_a_repeated_issuer_is_refused(config):
    with pytest.raises(ValueError, match="once"):
        x.generate(config, [42, 42])


def test_the_draw_is_the_documented_hash(config):
    import hashlib

    digest = hashlib.sha256(b"sha256-uniform-v1|20261216|42|bond|amount").digest()
    assert x.uniform(config, 42, "bond", "amount") == Decimal(int.from_bytes(digest[:8], "big")) / Decimal(2**64)
    assert Decimal(0) <= x.uniform(config, 42, "bond", "amount") < 1


def test_limits_hold_over_many_issuers(config):
    book = x.generate(config, range(1, 3001))
    assert {e.cik for e in book} == set(range(1, 3001))  # every issuer has at least one facility
    seen = set()
    for e in book:
        f = config.facilities[e.facility]
        seen.add(e.facility)
        assert f.amount_min <= e.commitment <= f.amount_max
        assert e.commitment % config.rounding == 0 and e.funded % config.rounding == 0
        assert Decimal(0) <= e.funded <= e.commitment and e.undrawn == e.commitment - e.funded
        if e.facility == "revolver":
            assert e.funded <= e.commitment * f.utilization_max
        else:
            assert e.funded == e.commitment and e.undrawn == 0
        assert e.maturity_bucket in config.buckets
    assert seen == set(x.FACILITIES)
    assert {e.maturity_bucket for e in book} == set(config.buckets)
    rates = {n: sum(e.facility == n for e in book) / 3000 for n in ("term_loan", "bond")}
    assert abs(rates["term_loan"] - 0.6) < 0.05 and abs(rates["bond"] - 0.5) < 0.05


def test_an_issuer_with_nothing_drawn_gets_the_fallback(tmp_path):
    none = BASE.replace("probability = 0.6", "probability = 0").replace("probability = 0.7", "probability = 0")
    none = none.replace("probability = 0.5", "probability = 0")
    c = x.read_config(write(tmp_path, none))
    book = x.generate(c, [1, 2, 3])
    assert [e.facility for e in book] == ["revolver"] * 3


def test_a_full_revolver_and_an_empty_one(tmp_path):
    full = x.read_config(write(tmp_path, BASE.replace("utilization_min = 0.0", "utilization_min = 1.0").replace(
        "utilization_max = 0.6", "utilization_max = 1.0")))  # fmt: skip
    for e in x.generate(full, range(1, 200)):
        if e.facility == "revolver":
            assert e.funded == e.commitment and e.undrawn == 0
    empty = x.read_config(write(tmp_path, BASE.replace("utilization_max = 0.6", "utilization_max = 0.0")))
    for e in x.generate(empty, range(1, 200)):
        if e.facility == "revolver":
            assert e.funded == 0 and e.undrawn == e.commitment


def test_every_row_is_labelled_simulated(config):
    rows = x.csv_rows(config, x.generate(config, CIKS))
    assert rows and all(list(r) == x.CSV_FIELDS for r in rows)
    assert all(r["simulated"] == "true" and r["basis"] == config.basis and r["g4_note"] == x.G4_NOTE
               and r["config_sha256"] == config.sha256 and r["currency"] == "USD" for r in rows)  # fmt: skip
    assert x.BANNER.startswith("SIMULATED EXPOSURES") and x.G4_NOTE in x.BANNER and "D-164" in x.G4_NOTE
    assert x.CSV_FIELDS[0] == "simulated"  # the flag is the first column; the header stays the CSV's first line


def test_the_amounts_are_independent_of_any_filing():
    import ast

    tree = ast.parse(Path("src/aegis/portfolio/exposures.py").read_text())
    imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imported |= {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert imported <= {"__future__", "hashlib", "tomllib", "dataclasses", "decimal", "pathlib"}  # YYY2 B


def test_rounding_down_never_goes_below_the_minimum(tmp_path):
    c = x.read_config(write(tmp_path, BASE.replace("amount_min = 10000000", "amount_min = 10050000").replace(
        "amount_max = 150000000", "amount_max = 10090000")))  # fmt: skip
    bonds = [e for e in x.generate(c, range(1, 400)) if e.facility == "bond"]
    assert bonds and all(e.funded >= Decimal(10050000) for e in bonds)
