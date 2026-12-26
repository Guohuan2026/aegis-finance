"""The test suite's side of the LibreOffice recalculator (M2 increments 6b and 7b, D-052, D-054; Codex W1, Y3).

The harness itself is `aegis.export.recalc`, shared with `aegis workbook --reconcile`. Here only the test modes:
absent, the tests that need LibreOffice are skipped, unless AEGIS_LIBREOFFICE=required, which fails instead and
records the run (Codex W1); a version other than the pin always fails.
"""

from __future__ import annotations

import os
from pathlib import Path

from aegis.export.recalc import (  # noqa: F401  (the harness, re-exported for the tests)
    ERRORS,
    FILTER,
    MAC_APP,
    PINNED_BUILD,
    PINNED_VERSION,
    SETTINGS,
    SOFFICE,
    TIMEOUT,
    Cached,
    LibreOffice,
    cached,
    find,
    health,
    seed_profile,
    tokens,
    version,
)

MODE = "AEGIS_LIBREOFFICE"  # "required": a missing LibreOffice fails instead of skipping
RECORD = "AEGIS_LIBREOFFICE_RECORD"  # where the required mode writes its record
DEFAULT_RECORD = Path("outputs/reconciliation/libreoffice_run.json")


def required() -> bool:
    return os.environ.get(MODE, "") == "required"
