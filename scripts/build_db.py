# /// script
# requires-python = ">=3.10"
# dependencies = ["pandas", "openpyxl"]
# ///
"""Build the shared SQLite DB from the AROL Excel workbook.

One table per sheet, same names and columns. Dates stored as ISO text, empty cells as NULL.

Usage (from repo root):
    uv run scripts/build_db.py
    # or: pip install pandas openpyxl && python scripts/build_db.py
"""
import sqlite3
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
XLSX = ROOT / "Project-Q2-DataBase" / "AROL_Q2_synthetic_fleet_dataset.xlsx"
DB = ROOT / "data" / "arol.db"

TABLES = [
    "Companies", "Users", "MachineModels", "Machines", "Quotes", "QuoteRevisions",
    "QuoteLines", "Orders", "OrderLines", "TelemetrySnapshots", "Alarms", "MaintenanceTickets",
]


def main() -> None:
    if not XLSX.exists():
        sys.exit(f"Dataset not found: {XLSX}")
    sheets = pd.read_excel(XLSX, sheet_name=None)
    missing = set(TABLES) - set(sheets)
    if missing:
        sys.exit(f"Missing sheets: {sorted(missing)}")

    DB.parent.mkdir(parents=True, exist_ok=True)
    DB.unlink(missing_ok=True)
    with sqlite3.connect(DB) as con:
        for name in TABLES:
            df = sheets[name]
            for col in df.select_dtypes(include="datetime").columns:
                df[col] = df[col].dt.strftime("%Y-%m-%d").where(df[col].notna())
            df.to_sql(name, con, index=False)
            print(f"{name:20} {len(df):6} rows")

        # sanity checks on documented invariants
        q = lambda sql: con.execute(sql).fetchone()[0]
        assert q("SELECT COUNT(*) FROM Machines") == len(list((XLSX.parent / "manuals").glob("*.pdf"))), \
            "every machine must have exactly one manual"
        assert q("SELECT COUNT(*) FROM Machines m LEFT JOIN Companies c USING(companyId) WHERE c.companyId IS NULL") == 0
    print(f"OK -> {DB}")


if __name__ == "__main__":
    main()
