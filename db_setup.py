"""Create and populate the local SQLite portfolio database."""

from __future__ import annotations

import argparse
import csv
import sqlite3
from pathlib import Path
from typing import Iterable


PROJECT_ROOT = Path(__file__).resolve().parent
DEFAULT_DB_PATH = PROJECT_ROOT / "portfolio_database.db"
SCHEMA_PATH = PROJECT_ROOT / "database_schema.sql"
DATA_DIR = PROJECT_ROOT / "data"

LOAD_ORDER = (
    "sectors",
    "securities",
    "benchmarks",
    "portfolios",
    "holdings",
    "transactions",
    "historical_prices",
    "portfolio_performance",
    "risk_metrics",
)


def _clean_cell(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value if value != "" else None


def _read_csv_rows(csv_path: Path) -> tuple[list[str], list[tuple[str | None, ...]]]:
    with csv_path.open("r", newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError(f"{csv_path} does not contain a header row")

        columns = [column.strip() for column in reader.fieldnames]
        rows = [
            tuple(_clean_cell(row.get(column)) for column in columns)
            for row in reader
        ]
    return columns, rows


def _quote_identifier(identifier: str) -> str:
    escaped = identifier.replace('"', '""')
    return f'"{escaped}"'


def _insert_rows(conn: sqlite3.Connection, table_name: str, columns: Iterable[str], rows: list[tuple[str | None, ...]]) -> int:
    if not rows:
        return 0

    column_sql = ", ".join(_quote_identifier(column) for column in columns)
    placeholders = ", ".join("?" for _ in columns)
    table_sql = _quote_identifier(table_name)

    conn.executemany(
        f"INSERT OR REPLACE INTO {table_sql} ({column_sql}) VALUES ({placeholders})",
        rows,
    )
    return len(rows)


def load_database(db_path: str | Path = DEFAULT_DB_PATH, reset: bool = True) -> dict[str, int]:
    """Create the SQLite database and load all provided CSV files."""

    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    if reset and db_path.exists():
        db_path.unlink()

    if not SCHEMA_PATH.exists():
        raise FileNotFoundError(f"Schema file not found: {SCHEMA_PATH}")

    loaded_counts: dict[str, int] = {}
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))

        for table_name in LOAD_ORDER:
            csv_path = DATA_DIR / f"{table_name}.csv"
            if not csv_path.exists():
                continue

            columns, rows = _read_csv_rows(csv_path)
            loaded_counts[table_name] = _insert_rows(conn, table_name, columns, rows)

        conn.commit()

    return loaded_counts


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the local portfolio SQLite database.")
    parser.add_argument(
        "--db-path",
        default=str(DEFAULT_DB_PATH),
        help="SQLite database path. Defaults to portfolio_database.db in the project root.",
    )
    parser.add_argument(
        "--no-reset",
        action="store_true",
        help="Keep the existing database file and upsert CSV rows.",
    )
    args = parser.parse_args()

    counts = load_database(args.db_path, reset=not args.no_reset)
    print(f"Database ready: {Path(args.db_path).resolve()}")
    for table_name, row_count in counts.items():
        print(f"  {table_name}: {row_count} rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
