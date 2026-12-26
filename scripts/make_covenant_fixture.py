"""Write tests/fixtures/hsy_covenant_facts.json: Hershey's facts for the covenant inputs
(data/curated/covenant_inputs.csv) from the FY2025 10-K and the 2025 and 2026 10-Qs, with their filings and EDGAR
acceptance times, read from the local store built from the raw snapshot. Read-only on the store; the raw
snapshot is untouched.

    python scripts/make_covenant_fixture.py --db data/local/aegis_m1.duckdb
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import duckdb

from aegis.credit import quarterly

CIK = 47111
OUT = Path("tests/fixtures/hsy_covenant_facts.json")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--db", required=True)
    args = p.parse_args()
    concepts = sorted({d.concept for defs in quarterly.load_inputs().values() for d in defs})
    con = duckdb.connect(args.db, read_only=True)
    filings = con.execute(
        """SELECT accession, cik, form, CAST(filed_date AS VARCHAR), fy, fp FROM filing
           WHERE cik = ? AND form IN ('10-K', '10-Q') AND filed_date >= '2025-01-01' AND filed_date < '2026-11-25'
           ORDER BY accession""",
        [CIK],
    ).fetchall()
    keep = [f[0] for f in filings]
    marks = ", ".join("?" * len(keep))
    acceptance = con.execute(
        f"""SELECT accession, cik, form, CAST(filing_date AS VARCHAR), CAST(accepted_at AS VARCHAR), snapshot_id
            FROM filing_acceptance WHERE accession IN ({marks}) ORDER BY accession""",
        keep,
    ).fetchall()
    facts = con.execute(
        f"""SELECT fact_id, cik, taxonomy, concept, unit, CAST(value AS VARCHAR), CAST(period_start AS VARCHAR),
                   CAST(period_end AS VARCHAR), accession, form, CAST(filed_date AS VARCHAR), fy, fp, frame, snapshot_id
            FROM fact WHERE cik = ? AND taxonomy = 'us-gaap' AND unit = 'USD' AND period_start IS NOT NULL
              AND accession IN ({marks}) AND concept IN ({", ".join("?" * len(concepts))})
            ORDER BY accession, concept, period_start, period_end""",
        [CIK, *keep, *concepts],
    ).fetchall()
    data = {"filings": filings, "acceptance": acceptance, "facts": facts}
    OUT.write_text(json.dumps(data, separators=(",", ":"), sort_keys=True) + "\n")
    print(f"{OUT}: {len(filings)} filings, {len(facts)} facts")


if __name__ == "__main__":
    main()
