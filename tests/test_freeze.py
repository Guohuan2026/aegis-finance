"""Freezing an approved assumption set before valuation (M3 increment 5, slice 5a; D-089)."""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime
from pathlib import Path

import pytest

from aegis import cli
from aegis.model import assumptions
from aegis.model import freeze as fz

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "configs" / "assumptions" / "hsy_base.toml"
BEAR = ROOT / "configs" / "assumptions" / "hsy_bear.toml"
WHEN = datetime(2026, 12, 8, 20, 45, tzinfo=UTC)


@pytest.fixture
def base():
    return assumptions.load_toml(BASE)


def test_freezing_records_the_sets_content_hash(base, tmp_path):
    ledger = tmp_path / "frozen.csv"
    assert fz.frozen_record(base, ledger) is None and fz.read_ledger(ledger) == ()
    row = fz.freeze(base, "configs/assumptions/hsy_base.toml", "Claude", "test", ledger, now=WHEN)
    assert (row.set_id, row.approved_by, row.frozen_at) == (base.set_id, "Guohuan", "2026-12-08T20:45:00+00:00")
    assert fz.read_ledger(ledger) == (row,) and fz.require_frozen(base, ledger) == row
    assert ledger.read_text().splitlines()[0] == ",".join(fz.FIELDS)


def test_an_edited_set_is_no_longer_frozen(base, tmp_path):
    ledger = tmp_path / "frozen.csv"
    fz.freeze(base, "f", "Claude", "test", ledger, now=WHEN)
    first = base.assumptions[0]
    edited = dataclasses.replace(base, assumptions=(dataclasses.replace(first, values=tuple(v * 1.01 for v in
                                 first.values)), *base.assumptions[1:]))  # fmt: skip
    assert edited.set_id != base.set_id and fz.frozen_record(edited, ledger) is None
    with pytest.raises(ValueError, match="is not frozen"):
        fz.require_frozen(edited, ledger)
    # A label or approver change is not content: the hash and the freeze stand (the model never reads them).
    relabelled = dataclasses.replace(base, label="other words")
    assert fz.require_frozen(relabelled, ledger).set_id == base.set_id
    row = fz.freeze(edited, "f", "Claude", "a revised set needs its own freeze", ledger, now=WHEN)
    assert [r.set_id for r in fz.read_ledger(ledger)] == [base.set_id, row.set_id]  # appended, never rewritten


def test_only_an_approved_set_freezes_once(base, tmp_path):
    ledger = tmp_path / "frozen.csv"
    with pytest.raises(ValueError, match="draft, not approved"):
        fz.freeze(assumptions.load_toml(BEAR), "f", "Claude", "test", ledger)
    with pytest.raises(ValueError, match="draft, not approved"):  # a named approver alone is not approval
        fz.freeze(dataclasses.replace(base, status="draft"), "f", "Claude", "test", ledger)
    first = base.assumptions[0]
    pending = dataclasses.replace(base, assumptions=(dataclasses.replace(first, basis=assumptions.PENDING),
                                  *base.assumptions[1:]))  # fmt: skip
    with pytest.raises(ValueError, match="pending judgments"):
        fz.freeze(pending, "f", "Claude", "test", ledger)
    with pytest.raises(ValueError, match="who froze the set and why"):
        fz.freeze(base, "f", "Claude", " ", ledger)
    with pytest.raises(ValueError, match="one line each"):
        fz.freeze(base, "f", "Claude", "two\nlines", ledger)
    assert not ledger.exists()  # nothing written by a refusal
    fz.freeze(base, "f", "Claude", "test", ledger, now=WHEN)
    with pytest.raises(ValueError, match="already frozen at 2026-12-08T20:45:00"):
        fz.freeze(base, "f", "Claude", "again", ledger)
    assert len(fz.read_ledger(ledger)) == 1


def test_a_ledger_row_for_another_company_is_refused(base, tmp_path):
    ledger = tmp_path / "frozen.csv"
    fz.freeze(base, "f", "Claude", "test", ledger, now=WHEN)
    ledger.write_text(ledger.read_text().replace(",47111,base,", ",1,base,"))
    with pytest.raises(ValueError, match="another company, scenario or date"):
        fz.require_frozen(base, ledger)


@pytest.mark.parametrize(("change", "message"), [
    (lambda h, r: [h.replace("reason", "why"), r], "columns must be"),
    (lambda h, r: [h, r, r], "not a new 64-character set hash"),
    (lambda h, r: [h, r[1:]], "not a new 64-character set hash"),
    (lambda h, r: [h, r.replace(",Claude,", ",,")], "empty field"),
    (lambda h, r: [h, r + ",extra"], "wrong number of fields"),
    (lambda h, r: [h, r.replace("2026-12-08T20:45:00+00:00", "yesterday")], "Invalid isoformat"),
])  # fmt: skip
def test_a_malformed_ledger_is_refused(base, tmp_path, change, message):
    ledger = tmp_path / "frozen.csv"
    fz.freeze(base, "f", "Claude", "test", ledger, now=WHEN)
    head, row = ledger.read_text().splitlines()
    ledger.write_text("\n".join(change(head, row)) + "\n")
    with pytest.raises(ValueError, match=message):
        fz.read_ledger(ledger)


def test_the_cli_freezes_reports_and_refuses(tmp_path, capsys):
    ledger = str(tmp_path / "frozen.csv")
    status = ["assumptions", "status", str(BASE), str(BEAR), "--ledger", ledger]
    assert cli.main(status) == 0
    out = capsys.readouterr().out
    assert "base, approved; not frozen" in out and "bear, draft; not frozen" in out
    freeze = ["assumptions", "freeze", "--frozen-by", "Claude", "--reason", "test", "--ledger", ledger]
    assert cli.main([*freeze, "--assumptions", str(BASE)]) == 0
    assert "Frozen 45040ec5934d (base, CIK 47111, as of 2026-11-28)" in capsys.readouterr().out
    assert cli.main([*freeze, "--assumptions", str(BASE)]) == cli.EXIT_QA_FAILED
    assert "not frozen: set 45040ec5934d was already frozen" in capsys.readouterr().err
    assert cli.main([*freeze, "--assumptions", str(BEAR)]) == cli.EXIT_QA_FAILED
    assert cli.main(status) == 0
    assert "base, approved; frozen 2026-" in capsys.readouterr().out
    assert cli.main(["assumptions", "status", str(tmp_path / "missing.toml"), "--ledger", ledger]) == cli.EXIT_QA_FAILED


def test_only_the_base_set_is_frozen_in_the_repo():
    """PP3 A (D-089): a set is frozen when valuation needs it. Slice 6c (D-095) froze the base set, as committed;
    editing hsy_base.toml would unfreeze it and fail this test until it is frozen again."""
    rows = fz.read_ledger(ROOT / fz.LEDGER)
    assert [(r.scenario, r.file, r.approved_by, r.frozen_by) for r in rows] == [
        ("base", "configs/assumptions/hsy_base.toml", "Guohuan", "Claude")
    ]
    base = assumptions.load_toml(ROOT / "configs" / "assumptions" / "hsy_base.toml")
    assert fz.frozen_record(base, ROOT / fz.LEDGER) == rows[0]
    downside = assumptions.load_toml(ROOT / "configs" / "assumptions" / "hsy_downside.toml")
    assert fz.frozen_record(downside, ROOT / fz.LEDGER) is None
