"""M4 slice 1b-ii (D-128): filing zips read from raw snapshots, and the taxonomy files they need fetched to staging."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path

import pytest
import xbrl_fixture as fx

from aegis import cli
from aegis.ingest import taxonomy as tax
from aegis.qa import footing
from aegis.xbrl import archive, filing
from aegis.xbrl import taxonomy as snapshot_tax

EXTRA_NS = "http://example.com/missing"
EXTRA_XSD = (
    '<?xml version="1.0" encoding="UTF-8"?>\n<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" '
    f'targetNamespace="{EXTRA_NS}" elementFormDefault="qualified"/>\n'
).encode()


@pytest.fixture(autouse=True)
def one_year_fixtures(monkeypatch):
    """The synthetic filings carry one fiscal year; the Reg S-X year counts are tested in test_issuer_gate.py."""
    monkeypatch.setattr(footing, "REQUIRED_YEARS", dict.fromkeys(footing.REQUIRED_YEARS, 1))


def snapshot_zip(folder: Path, files: dict[str, bytes], name: str = "0000000001-26-000001-xbrl.zip") -> Path:
    """A zip recorded in a raw-snapshot-style MANIFEST.json beside it."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n, data in files.items():
            z.writestr(n, data)
    body = buf.getvalue()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(body)
    manifest = folder / "MANIFEST.json"
    entries = json.loads(manifest.read_text())["files"] if manifest.exists() else {}
    entries[name] = {"sha256": hashlib.sha256(body).hexdigest(), "bytes": len(body), "url": "https://www.sec.gov/x"}
    manifest.write_text(json.dumps({"files": entries}))
    return folder / name


def filing_zip(root: Path, spec: fx.Spec | None = None, company: str = "abc") -> Path:
    src = fx.write(root / "src" / company, spec)
    return snapshot_zip(root / "raw" / company, {p.name: p.read_bytes() for p in sorted(src.iterdir())})


def test_a_recorded_zip_is_read_and_nothing_extracted_is_kept(tmp_path, capsys):
    cache, manifest = fx.snapshot(tmp_path)
    path = filing_zip(tmp_path)
    with archive.extracted(path) as folder:
        kept = folder
        assert (folder / "fx.xml").is_file()
    assert not kept.exists()
    got = filing.load_zip(path, cache, manifest)
    assert got.folder == path and got.facts
    assert cli.main(["qa", "filing", "--zip", str(path), "--cache", str(cache), "--manifest", str(manifest)]) == 0
    assert "balance_sheet: 1 pass" in capsys.readouterr().out


def test_a_zip_changed_or_not_recorded_is_refused(tmp_path):
    path = snapshot_zip(tmp_path, {"a.xml": b"<a/>"})
    with path.open("ab") as fh:
        fh.write(b"x")
    with pytest.raises(archive.ArchiveRefused, match="do not match"):
        archive.verified_bytes(path)
    other = tmp_path / "other-xbrl.zip"
    other.write_bytes(b"PK")
    with pytest.raises(archive.ArchiveRefused, match="not listed"):
        archive.verified_bytes(other)
    alone = tmp_path / "alone" / "z-xbrl.zip"
    alone.parent.mkdir()
    alone.write_bytes(b"PK")
    with pytest.raises(archive.ArchiveRefused, match="no MANIFEST"):
        archive.verified_bytes(alone)


@pytest.mark.parametrize("name", ["sub/a.xml", "../a.xml", "/etc/a.xml", "a..xml", ".hidden", "C:a.xml", "sub\\a.xml"])
def test_unsafe_entry_names_are_refused_before_anything_is_written(tmp_path, name):
    path = snapshot_zip(tmp_path, {"ok.xml": b"<a/>", name: b"<a/>"})
    with pytest.raises(archive.ArchiveRefused, match="unsafe entry name"), archive.extracted(path):
        pass


def test_duplicate_names_even_by_case_are_refused(tmp_path):
    path = snapshot_zip(tmp_path, {"a.xml": b"<a/>", "A.xml": b"<b/>"})
    with pytest.raises(archive.ArchiveRefused, match="duplicate"), archive.extracted(path):
        pass


def test_size_and_count_limits(tmp_path, monkeypatch):
    path = snapshot_zip(tmp_path, {"a.xml": b"x" * 100, "b.xml": b"y" * 100})
    monkeypatch.setattr(archive, "MAX_ENTRY_BYTES", 50)
    with pytest.raises(archive.ArchiveRefused, match="more than 50"), archive.extracted(path):
        pass
    monkeypatch.setattr(archive, "MAX_ENTRY_BYTES", 1000)
    monkeypatch.setattr(archive, "MAX_TOTAL_BYTES", 150)
    with pytest.raises(archive.ArchiveRefused, match="over the limit"), archive.extracted(path):
        pass
    monkeypatch.setattr(archive, "MAX_ENTRIES", 1)
    with pytest.raises(archive.ArchiveRefused, match="entries"), archive.extracted(path):
        pass


def test_not_a_zip_is_refused(tmp_path):
    path = snapshot_zip(tmp_path, {})
    body = b"<html>error page</html>"
    path.write_bytes(body)
    (tmp_path / "MANIFEST.json").write_text(json.dumps({"files": {path.name: {
        "sha256": hashlib.sha256(body).hexdigest(), "bytes": len(body)}}}))  # fmt: skip
    with pytest.raises(archive.ArchiveRefused, match="not a zip"), archive.extracted(path):
        pass


def test_urls_hosts_and_cache_paths():
    assert tax.https_url("http://www.xbrl.org/2003/x.xsd") == "https://www.xbrl.org/2003/x.xsd"
    assert tax.cache_path("http://www.xbrl.org/2003/x.xsd") == Path("http/www.xbrl.org/2003/x.xsd")
    for bad in ("https://evil.example.com/x.xsd", "https://xbrl.fasb.org.evil.com/x.xsd", "ftp://xbrl.fasb.org/x",
                "https://xbrl.fasb.org/a/../b.xsd", "https://xbrl.fasb.org/x.xsd?q=1"):  # fmt: skip
        with pytest.raises(tax.TaxonomyFetchError):
            tax.https_url(bad)


class FakeWeb:
    def __init__(self, body=EXTRA_XSD, final=None):
        self.calls, self.body, self.final = [], body, final

    def __call__(self, url, headers):
        self.calls.append((url, dict(headers)))
        return self.body, self.final or url


def staged_run(tmp_path, url, web, sec=None):
    spec = fx.Spec()
    spec.extra_import = url
    filing_zip(tmp_path, spec)
    cache, manifest = fx.snapshot(tmp_path)
    stage = tmp_path / "stage"
    got = tax.fetch_missing(tmp_path / "raw", cache, stage, sec_headers=sec or {"User-Agent": "SEC-CONTACT"},
                            fetch=web, sleep=lambda s: None, log=lambda s: None)  # fmt: skip
    return got, cache, manifest, stage


def test_missing_taxonomy_files_are_fetched_to_staging_with_a_generic_agent(tmp_path):
    url = "http://www.xbrl.org/extra/extra-2026.xsd"
    web = FakeWeb()
    got, cache, _manifest, stage = staged_run(tmp_path, url, web)
    assert got == [url]
    assert web.calls == [("https://www.xbrl.org/extra/extra-2026.xsd", tax.GENERIC_HEADERS)]
    assert "SEC-CONTACT" not in json.dumps(web.calls)
    assert (stage / "http/www.xbrl.org/extra/extra-2026.xsd").read_bytes() == EXTRA_XSD
    logged = json.loads((stage / tax.LOG).read_text())["files"]["http/www.xbrl.org/extra/extra-2026.xsd"]
    assert logged["sha256"] == hashlib.sha256(EXTRA_XSD).hexdigest() and logged["url"] == url
    assert not (cache / "http").exists()  # the committed cache is untouched until --adopt
    again = tax.fetch_missing(tmp_path / "raw", cache, stage, sec_headers={}, fetch=web, sleep=lambda s: None,
                              log=lambda s: None)  # fmt: skip
    assert again == [] and len(web.calls) == 1


def test_the_sec_contact_goes_only_to_sec_hosts(tmp_path):
    web = FakeWeb()
    staged_run(tmp_path, "https://xbrl.sec.gov/extra/extra-2026.xsd", web)
    assert web.calls == [("https://xbrl.sec.gov/extra/extra-2026.xsd", {"User-Agent": "SEC-CONTACT"})]


def test_unapproved_hosts_and_offsite_redirects_are_refused(tmp_path):
    web = FakeWeb()
    with pytest.raises(tax.TaxonomyFetchError, match="not an approved taxonomy host"):
        staged_run(tmp_path / "a", "https://taxonomy.example.com/extra.xsd", web)
    assert web.calls == []
    web = FakeWeb(final="https://evil.example.com/extra.xsd")
    with pytest.raises(ValueError, match="refusing"):
        staged_run(tmp_path / "b", "https://xbrl.fasb.org/extra/extra.xsd", web)
    assert not list((tmp_path / "b" / "stage").rglob("*.xsd"))


def test_adopt_copies_reviewed_files_and_records_them(tmp_path, capsys):
    url = "https://xbrl.fasb.org/extra/extra-2026.xsd"
    _, cache, manifest, stage = staged_run(tmp_path, url, FakeWeb())
    zip_path = next((tmp_path / "raw").glob("*/*-xbrl.zip"))
    with pytest.raises(filing.FilingRefused):
        filing.load_zip(zip_path, cache, manifest)
    base = ["--cache", str(cache), "--manifest", str(manifest)]
    assert cli.main(["qa", "taxonomy", "--adopt", str(stage), *base]) == 0
    assert "added https/xbrl.fasb.org/extra/extra-2026.xsd" in capsys.readouterr().out
    assert snapshot_tax.verify(cache, manifest) == []
    assert filing.load_zip(zip_path, cache, manifest).facts
    assert cli.main(["qa", "taxonomy", "--adopt", str(stage), *base]) == 0  # already there, same bytes: no change


def test_adopt_refuses_changed_staging_or_a_different_cached_file(tmp_path):
    url = "https://xbrl.fasb.org/extra/extra-2026.xsd"
    _, cache, _manifest, stage = staged_run(tmp_path, url, FakeWeb())
    staged = stage / "https/xbrl.fasb.org/extra/extra-2026.xsd"
    good = staged.read_bytes()
    staged.write_bytes(good + b" ")
    with pytest.raises(tax.TaxonomyFetchError, match="changed since"):
        tax.adopt(stage, cache)
    staged.write_bytes(good)
    clash = cache / "https/xbrl.fasb.org/extra/extra-2026.xsd"
    clash.parent.mkdir(parents=True)
    clash.write_bytes(b"other")
    with pytest.raises(tax.TaxonomyFetchError, match="refusing to replace"):
        tax.adopt(stage, cache)
    assert clash.read_bytes() == b"other"


def test_adopt_refuses_when_the_cache_already_disagrees_with_its_manifest(tmp_path, capsys):
    _, cache, manifest, stage = staged_run(tmp_path, "https://xbrl.fasb.org/extra/e.xsd", FakeWeb())
    (cache / "placeholder.txt").write_text("changed\n")
    rc = cli.main(["qa", "taxonomy", "--adopt", str(stage), "--cache", str(cache), "--manifest", str(manifest)])
    assert rc == cli.EXIT_QA_FAILED and not (cache / "https").exists()


def test_cli_taxonomy_dry_run_and_missing_contact(tmp_path, capsys, monkeypatch):
    spec = fx.Spec()
    spec.extra_import = "https://xbrl.sec.gov/extra/extra-2026.xsd"
    filing_zip(tmp_path, spec)
    cache, _ = fx.snapshot(tmp_path)
    base = ["ingest", "--taxonomy-for", str(tmp_path / "raw"), "--cache", str(cache), "--stage", str(tmp_path / "s")]
    assert cli.main([*base, "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "[dry run] https://xbrl.sec.gov/extra/extra-2026.xsd" in out and "1 filings; 1 taxonomy files" in out
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    assert cli.main(base) == cli.EXIT_NOT_FOUND
    assert not (tmp_path / "s").exists()
    assert cli.main([*base[:2], str(tmp_path / "nothing"), *base[3:], "--dry-run"]) == 0


def test_files_fetched_in_the_last_round_are_found_by_a_final_scan(tmp_path, monkeypatch):
    """When the last allowed round fetches the last missing file, a final offline scan finds nothing missing and the
    fetch succeeds instead of reporting failure (Codex BAB4; D-219)."""
    monkeypatch.setattr(tax, "MAX_ROUNDS", 1)
    url = "http://www.xbrl.org/extra/extra-2026.xsd"
    web = FakeWeb()
    got, *_ = staged_run(tmp_path, url, web)
    assert got == [url] and len(web.calls) == 1
