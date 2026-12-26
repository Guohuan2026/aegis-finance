"""`aegis ingest`: plan validation, immutable snapshots and request hygiene, on a fake network (D-029)."""

import hashlib
import json
import time
import urllib.error
import urllib.request
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from aegis import cli
from aegis.ingest import boc, sec, snapshot
from aegis.ingest import plan as ingest_plan
from aegis.store.db import SnapshotIntegrityError

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "configs/ingest.toml"
USED = ROOT / "data/raw/sec/2026-11-25/hsy_filings/MANIFEST.json"
UA = "Test Person test@example.invalid"
NOON = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)


class FakeNet:
    """Stands in for http_get: records each request and returns a fixed body (optionally redirected)."""

    def __init__(self, redirect: dict | None = None):
        self.calls, self.redirect = [], redirect or {}

    def __call__(self, url, headers):
        self.calls.append((url, dict(headers)))
        return f"body of {url}".encode(), self.redirect.get(url, url)


def capture(folder, net, **kw):
    items = sec.plan(47111, "HSY", companyfacts=True, submissions=True, documents=[])
    defaults = {"headers": {"User-Agent": UA}, "hosts": sec.HOSTS, "pace_seconds": 0.5, "fetch": net,
                "sleep": lambda s: None, "now": lambda: NOON, "log": lambda s: None}  # fmt: skip
    return snapshot.capture(items, folder, **(defaults | kw))


def write_plan(path: Path, body: str) -> Path:
    path.write_text(f'raw_root = "{path.parent / "raw"}"\nmanifest_root = "{path.parent / "manifests"}"\n{body}')
    return path


BOC_PLAN = '[boc]\nstart_date = "2019-01-01"\n[[boc.series]]\nid = "V39079"\nrole = "policy_rate"\n'


def test_committed_plan_lists_the_files_already_used():
    plan = ingest_plan.load(CONFIG)
    (hsy,) = plan.companies
    assert (hsy.cik, hsy.ticker, hsy.companyfacts, hsy.submissions, len(hsy.documents)) == (47111, "HSY", True,
                                                                                             True, 35)  # fmt: skip
    assert plan.series_ids == {"V39079", "BD.CDN.2YR.DQ.YLD", "BD.CDN.5YR.DQ.YLD", "BD.CDN.10YR.DQ.YLD", "FXUSDCAD"}
    assert plan.boc_start == date(2019, 1, 1)
    if USED.exists():  # raw snapshots are local only
        used = {v["url"] for v in json.loads(USED.read_text())["files"].values()}
        planned = {i.url for i in plan.items("sec")["hsy"]}
        assert used <= planned and planned - used == {sec.companyfacts_url(47111)}


def test_dry_run_makes_no_request_and_needs_no_user_agent(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.setattr(snapshot, "http_get", lambda *a: pytest.fail("dry run made a request"))
    assert cli.main(["ingest", "--config", str(CONFIG), "--dry-run"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2 + 35 + 5 + 1 + 1 and all(line.startswith("[dry run] https://") for line in lines)
    assert not (tmp_path / "data").exists()


def test_capture_writes_files_and_manifests_but_never_the_user_agent(tmp_path):
    net, pauses = FakeNet(), []
    copy = tmp_path / "manifests/sec/2026-11-26/hsy.json"
    snaps = capture(tmp_path / "raw/sec/2026-11-26/hsy", net, sleep=pauses.append, manifest_copy=copy)
    assert [url for url, _ in net.calls] == [sec.companyfacts_url(47111), sec.submissions_url(47111)]
    assert all(h["User-Agent"] == UA for _, h in net.calls) and pauses == [0.5]
    manifest = json.loads((tmp_path / "raw/sec/2026-11-26/hsy/MANIFEST.json").read_text())
    entry = manifest["files"]["submissions__CIK0000047111.json"]
    body = f"body of {sec.submissions_url(47111)}".encode()
    assert entry == {"url": sec.submissions_url(47111), "sha256": hashlib.sha256(body).hexdigest(),
                     "bytes": len(body), "retrieved_at": "2026-11-26T12:00:00+00:00",
                     "source": "sec.submissions", "license_class": "public_filing"}  # fmt: skip
    assert json.loads(copy.read_text()) == manifest and all(s.fetched for s in snaps)
    for path in tmp_path.rglob("*"):
        assert not path.is_file() or UA.encode() not in path.read_bytes()


def test_rerun_verifies_hashes_and_refuses_changed_or_unknown_files(tmp_path):
    folder = tmp_path / "hsy"
    capture(folder, FakeNet())
    net = FakeNet()
    assert [s.fetched for s in capture(folder, net)] == [False, False] and net.calls == []
    target = folder / "submissions__CIK0000047111.json"
    target.write_bytes(b"edited")
    with pytest.raises(SnapshotIntegrityError, match="sha256"):
        capture(folder, net)
    target.unlink()
    with pytest.raises(SnapshotIntegrityError, match="missing"):
        capture(folder, net)
    other = tmp_path / "other"
    other.mkdir()
    (other / "api__xbrl__companyfacts__CIK0000047111.json").write_bytes(b"placed by hand")
    with pytest.raises(SnapshotIntegrityError, match="not in MANIFEST"):
        capture(other, net)
    assert net.calls == []


def test_same_day_refresh_gets_its_own_folder(tmp_path):
    day = date(2026, 11, 26)
    assert snapshot.snapshot_name(tmp_path, day, refresh=True) == "2026-11-26"
    (tmp_path / "2026-11-26").mkdir()
    assert snapshot.snapshot_name(tmp_path, day, refresh=False) == "2026-11-26"
    assert snapshot.snapshot_name(tmp_path, day, refresh=True) == "2026-11-26-2"
    (tmp_path / "2026-11-26-2").mkdir()
    assert snapshot.snapshot_name(tmp_path, day, refresh=True) == "2026-11-26-3"


@pytest.mark.parametrize(
    "url",
    ["http://www.sec.gov/x.htm", "https://www.sec.gov.evil.example/x.htm", "https://example.com/x.htm",
     "https://bankofcanada.ca/valet/observations/V39079/json"],
)  # fmt: skip
def test_only_https_to_allowed_hosts(url):
    with pytest.raises(ValueError, match="refusing"):
        snapshot.check_url(url, sec.HOSTS | boc.HOSTS)


def test_a_redirect_off_the_allowed_hosts_is_refused_and_nothing_is_written(tmp_path):
    net = FakeNet(redirect={sec.companyfacts_url(47111): "https://evil.example/facts.json"})
    with pytest.raises(ValueError, match="refusing"):
        capture(tmp_path / "hsy", net)
    assert not any((tmp_path / "hsy").iterdir())


@pytest.mark.parametrize(
    ("target", "followed"),
    [("https://data.sec.gov/other.json", True), ("https://evil.example/x.json", False),
     ("http://data.sec.gov/x.json", False)],
)  # fmt: skip
def test_the_opener_never_follows_a_redirect_to_another_host(target, followed):
    """The redirect is refused before a request is sent, so the User-Agent never reaches another host."""
    request = urllib.request.Request(sec.submissions_url(47111), headers={"User-Agent": UA})
    handler = snapshot.SameHostRedirects()
    if followed:
        assert handler.redirect_request(request, None, 301, "Moved", {}, target).full_url == target
    else:
        with pytest.raises(urllib.error.HTTPError, match="refusing redirect"):
            handler.redirect_request(request, None, 301, "Moved", {}, target)


def test_live_sec_run_needs_the_user_agent_and_requests_nothing_without_it(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.setattr(snapshot, "http_get", lambda *a: pytest.fail("request made without a User-Agent"))
    body = '[[sec.company]]\ncik = 47111\nticker = "HSY"\nsubmissions = true\n'
    assert cli.main(["ingest", "--config", str(write_plan(tmp_path / "p.toml", body)), "--source", "sec"]) == 1
    assert "SEC_USER_AGENT" in capsys.readouterr().err and not (tmp_path / "raw").exists()


def test_boc_ingest_end_to_end_with_rerun_and_refresh(tmp_path, monkeypatch, capsys):
    net = FakeNet()
    monkeypatch.setattr(snapshot, "http_get", net)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    config = str(write_plan(tmp_path / "p.toml", BOC_PLAN))
    today = datetime.now(UTC).date().isoformat()
    assert cli.main(["ingest", "--config", config]) == 0  # no [sec] companies: only BoC runs
    assert net.calls == [(boc.observations_url("V39079", date(2019, 1, 1)), boc.HEADERS)]
    assert "@" not in boc.HEADERS["User-Agent"]  # generic: no personal data
    assert (tmp_path / f"raw/boc/{today}/valet/V39079.json").exists()
    assert (tmp_path / f"manifests/boc/{today}/valet.json").exists()
    assert cli.main(["ingest", "--config", config]) == 0 and len(net.calls) == 1
    assert cli.main(["ingest", "--config", config, "--refresh"]) == 0 and len(net.calls) == 2
    assert (tmp_path / f"raw/boc/{today}-2/valet/V39079.json").exists()
    out = capsys.readouterr().out
    assert f"boc/{today}/valet: 0 fetched, 1 already present" in out


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("colour = 1\n", "unknown keys"),
        ("[[sec.company]]\ncik = -1\nticker = \"HSY\"\n", "cik"),
        ("[[sec.company]]\ncik = 47111\nticker = \"HSY\"\ndocuments = [\"Archives/edgar/data/1/"
         "000004711125000014/a.htm\"]\n", "documents"),
        (BOC_PLAN + "[[boc.series]]\nid = \"V39079\"\nrole = \"again\"\n", "duplicate boc.series ids"),
        ("[[boc.series]]\nid = \"V39079\"\nrole = \"Policy Rate\"\n", "lower_snake_case"),
        ("[[boc.series]]\nid = \"V39079\"\nrole = \"policy_rate\"\nunits = \"%\"\n", "unknown keys"),
    ],
)  # fmt: skip
def test_invalid_plans_are_rejected_before_any_request(tmp_path, body, message):
    with pytest.raises(ValueError, match=message):
        ingest_plan.load(write_plan(tmp_path / "p.toml", body))


class FailingNet(FakeNet):
    """Serves the first request, then raises `error` for every later one (open issue 6, D-218)."""

    def __init__(self, error):
        super().__init__()
        self.error = error

    def __call__(self, url, headers):
        if self.calls:
            self.calls.append((url, dict(headers)))
            raise self.error(url)
        return super().__call__(url, headers)


TWO_SERIES = BOC_PLAN + '[[boc.series]]\nid = "V39080"\nrole = "overnight_target"\n'


@pytest.mark.parametrize(
    ("error", "shown"),
    [
        (lambda url: urllib.error.HTTPError(url, 403, "Forbidden", {"User-Agent": UA}, None), "HTTP 403 Forbidden"),
        (lambda url: urllib.error.URLError("timed out"), "network error: timed out"),
        (lambda url: SnapshotIntegrityError("V39080.json exists but is not in MANIFEST.json"), "not in MANIFEST.json"),
    ],
)  # fmt: skip
def test_a_failed_download_prints_one_short_line_and_keeps_what_was_fetched(tmp_path, monkeypatch, capsys, error,
                                                                            shown):  # fmt: skip
    """No traceback: the source, snapshot and group, the status and URL, never the request headers; the file
    fetched before the failure stays, and the same command completes today's snapshot afterwards."""
    monkeypatch.setattr(snapshot, "http_get", FailingNet(error))
    monkeypatch.setattr(time, "sleep", lambda s: None)
    config = str(write_plan(tmp_path / "p.toml", TWO_SERIES))
    today = datetime.now(UTC).date().isoformat()
    assert cli.main(["ingest", "--config", config]) == cli.EXIT_NOT_FOUND
    captured = capsys.readouterr()
    lines = captured.err.strip().splitlines()
    assert len(lines) == 1 and lines[0].startswith(f"boc/{today}/valet: refused: ") and shown in lines[0]
    assert "Traceback" not in captured.err and UA not in captured.err and "@" not in captured.err
    assert "files fetched before it are kept" in lines[0]
    kept = tmp_path / f"raw/boc/{today}/valet"
    assert (kept / "V39079.json").exists() and not (kept / "V39080.json").exists()
    assert list(json.loads((kept / "MANIFEST.json").read_text())["files"]) == ["V39079.json"]
    monkeypatch.setattr(snapshot, "http_get", net := FakeNet())
    assert cli.main(["ingest", "--config", config]) == 0 and len(net.calls) == 1
    assert (kept / "V39080.json").exists()
