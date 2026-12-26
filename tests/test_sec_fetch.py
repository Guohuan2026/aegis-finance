"""Tests for the SEC download helper's URL allowlist (no network)."""

import importlib.util
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "sec_fetch", Path(__file__).resolve().parents[1] / "scripts" / "sec_fetch.py"
)
sec_fetch = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(sec_fetch)


def test_sec_urls_map_to_flat_file_names():
    url = "https://www.sec.gov/Archives/edgar/data/47111/000162828026008586/hsy-20251231.htm"
    assert sec_fetch._name_for(url) == "Archives__edgar__data__47111__000162828026008586__hsy-20251231.htm"
    assert sec_fetch._name_for("https://data.sec.gov/submissions/CIK0000047111.json") == (
        "submissions__CIK0000047111.json"
    )


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/Archives/x.htm",  # not an SEC host
        "http://www.sec.gov/Archives/x.htm",  # not HTTPS
        "https://www.sec.gov.evil.example/x.htm",  # look-alike host
    ],
)
def test_non_sec_or_insecure_urls_are_refused(url):
    with pytest.raises(ValueError):
        sec_fetch._name_for(url)


def test_missing_user_agent_stops_before_any_request(tmp_path, monkeypatch):
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    with pytest.raises(SystemExit):
        sec_fetch.main(tmp_path, ["https://data.sec.gov/submissions/CIK0000047111.json"])
    assert not any(tmp_path.iterdir())
