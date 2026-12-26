"""Whether these tests run in the public copy, which leaves out the private files (D-245)."""

from __future__ import annotations

from pathlib import Path

import pytest

from aegis import release

PRIVATE = [rule.path for rule in release.read_rules() if rule.decision == release.PRIVATE]


def is_public_copy(root: Path, private: list[str] = PRIVATE) -> bool:
    """The public copy has none of the private files. Where one is there, another that is missing is lost, and the test
    that needs it must fail."""
    return not any((root / name).exists() for name in private)


PUBLIC_COPY = is_public_copy(Path("."))
needs_the_price_reports = pytest.mark.skipif(
    PUBLIC_COPY, reason="the reports that show a share price are not published (H3, D-245)"
)
