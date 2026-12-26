# Golden files

Face financial statements of The Hershey Company's 10-Ks, read from the printed (HTML) documents,
never from the XBRL feed. They are the independent evidence for G1 (D-021).

| File | Filing | Columns |
|---|---|---|
| `hsy_fy2021_10k.csv` | 0000047111-22-000017 (`hsy-20211231.htm`) | income and cash flows FY2021–FY2019; balance sheets 2021–2020 |
| `hsy_fy2022_10k.csv` | 0000047111-23-000012 (`hsy-20221231.htm`) | FY2022–FY2020; 2022–2021 |
| `hsy_fy2023_10k.csv` | 0000047111-24-000009 (`hsy-20231231.htm`) | FY2023–FY2021; 2023–2022 |
| `hsy_fy2024_10k.csv` | 0000047111-25-000014 (`hsy-20241231.htm`) | FY2024–FY2022; 2024–2023 |
| `hsy_fy2025_10k.csv` | 0001628280-26-008586 (`hsy-20251231.htm`) | FY2025–FY2023; 2025–2024 |

- **Values:** thousands of US dollars, as printed; a dash is entered as 0. Signs follow the
  standardized convention in `docs/METHODOLOGY.md` (expenses and cash outflows negative). The label
  column is the printed caption.
- **How they were made:**
  - The FY2025 file was typed by hand.
  - The others were written by `scripts/make_golden.py` from the raw documents.
  - The script reads the statement tables (`scripts/extract_statements.py`) and maps printed
    captions to line items and signs with `label_map.csv`; captions marked `-` were reviewed and
    are not standardized.
  - It stops on an unmapped caption, on a unit other than thousands, or on non-consecutive column
    years.
  - Run on the FY2025 document, it reproduces the hand-typed file exactly (133/133).
- **Scope:** `locked_scope.csv` freezes, for each basis, fiscal year and statement (FY2021–FY2025),
  the filing the standardized statement must come from.
- **Tests:** `tests/test_golden.py` checks that every file foots internally, and that every
  standardized value in scope matches the printed value and comes from the locked filing.
- **Never edit a value** without re-reading the filing; record any correction in `docs/DECISIONS.md`.
- **Review status:** Claude reviewed the caption map and signs; Guohuan's review is pending (H9).
