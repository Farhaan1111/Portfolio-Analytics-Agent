"""Reusable tools for the portfolio analytics agent."""

from __future__ import annotations

import re
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from db_setup import DEFAULT_DB_PATH


MUTATING_SQL_PATTERN = re.compile(
    r"\b(ALTER|ATTACH|CREATE|DELETE|DETACH|DROP|INSERT|PRAGMA|REINDEX|REPLACE|UPDATE|VACUUM)\b",
    re.IGNORECASE,
)


class SQLSafetyError(ValueError):
    """Raised when a SQL statement is not safe to execute in this exercise."""


class ToolExecutionError(RuntimeError):
    """Raised when a portfolio tool cannot complete a request."""


@dataclass(frozen=True)
class SQLResult:
    columns: list[str]
    rows: list[dict[str, Any]]
    row_count: int
    performance: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "columns": self.columns,
            "rows": self.rows,
            "row_count": self.row_count,
            "performance": self.performance,
        }


class SQLQueryTool:
    """Execute safe, read-only SQL queries against the portfolio database."""

    def __init__(self, db_path: str | Path = DEFAULT_DB_PATH):
        self.db_path = Path(db_path)

    def execute(self, sql: str, params: Sequence[Any] | None = None) -> dict[str, Any]:
        self._validate_read_only(sql)
        query_params = tuple(params or ())

        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            query_plan = self._explain_query_plan(conn, sql, query_params)
            started_at = time.perf_counter()
            cursor = conn.execute(sql, query_params)
            rows = [dict(row) for row in cursor.fetchall()]
            execution_time_ms = (time.perf_counter() - started_at) * 1000
            columns = [description[0] for description in cursor.description or []]

        performance = {
            "execution_time_ms": round(execution_time_ms, 3),
            "query_plan": query_plan,
            "plan_summary": self._summarize_query_plan(query_plan),
        }

        return SQLResult(
            columns=columns,
            rows=rows,
            row_count=len(rows),
            performance=performance,
        ).as_dict()

    @staticmethod
    def _validate_read_only(sql: str) -> None:
        statement = sql.strip()
        if not statement:
            raise SQLSafetyError("SQL query is empty.")

        without_trailing_semicolon = statement[:-1].strip() if statement.endswith(";") else statement
        if ";" in without_trailing_semicolon:
            raise SQLSafetyError("Only one SQL statement can be executed at a time.")

        first_token = without_trailing_semicolon.split(None, 1)[0].upper()
        if first_token not in {"SELECT", "WITH"}:
            raise SQLSafetyError("Only SELECT queries are allowed.")

        if MUTATING_SQL_PATTERN.search(without_trailing_semicolon):
            raise SQLSafetyError("The SQL query contains a disallowed keyword.")

    @staticmethod
    def _explain_query_plan(
        conn: sqlite3.Connection,
        sql: str,
        params: Sequence[Any],
    ) -> list[dict[str, Any]]:
        statement = _without_trailing_semicolon(sql)
        rows = conn.execute(f"EXPLAIN QUERY PLAN {statement}", tuple(params)).fetchall()
        return [
            {
                "id": row["id"],
                "parent": row["parent"],
                "notused": row["notused"],
                "detail": row["detail"],
            }
            for row in rows
        ]

    @staticmethod
    def _summarize_query_plan(query_plan: list[dict[str, Any]]) -> dict[str, int]:
        full_scan_count = 0
        index_usage_count = 0
        temp_btree_count = 0

        for step in query_plan:
            detail = str(step.get("detail", "")).upper()
            uses_index = "USING INDEX" in detail or "USING COVERING INDEX" in detail
            uses_search = detail.startswith("SEARCH ")
            if detail.startswith("SCAN ") and "USING" not in detail:
                full_scan_count += 1
            if uses_index or uses_search:
                index_usage_count += 1
            if "USE TEMP B-TREE" in detail:
                temp_btree_count += 1

        return {
            "plan_steps": len(query_plan),
            "full_scan_count": full_scan_count,
            "index_usage_count": index_usage_count,
            "temp_btree_count": temp_btree_count,
        }


class ExposureCalculator:
    """Calculate sector exposures for the equity holdings in a portfolio."""

    def __init__(self, db_path: str | Path = DEFAULT_DB_PATH):
        self.db_path = Path(db_path)

    def calculate(self, portfolio_name: str) -> dict[str, Any]:
        resolved_name = self.resolve_portfolio_name(portfolio_name)

        sql = """
            SELECT
                p.portfolio_id,
                p.portfolio_name,
                sec.sector_name,
                ROUND(SUM(h.current_weight), 6) AS weight
            FROM holdings h
            JOIN portfolios p ON h.portfolio_id = p.portfolio_id
            JOIN securities s ON h.security_id = s.security_id
            JOIN sectors sec ON s.sector_id = sec.sector_id
            WHERE LOWER(p.portfolio_name) = LOWER(?)
              AND s.asset_type = 'Stock'
            GROUP BY p.portfolio_id, p.portfolio_name, sec.sector_name
            ORDER BY weight DESC, sec.sector_name ASC;
        """

        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = [dict(row) for row in conn.execute(sql, (resolved_name,)).fetchall()]

        if not rows:
            raise ToolExecutionError(f"No equity holdings found for portfolio: {resolved_name}")

        total_equity_weight = round(sum(float(row["weight"] or 0) for row in rows), 6)
        exposures = [
            {
                "sector": row["sector_name"],
                "weight": float(row["weight"]),
                "percentage": round(float(row["weight"]) * 100, 2),
            }
            for row in rows
        ]

        return {
            "portfolio_id": rows[0]["portfolio_id"],
            "portfolio_name": rows[0]["portfolio_name"],
            "total_equity_weight": total_equity_weight,
            "total_equity_percentage": round(total_equity_weight * 100, 2),
            "exposures": exposures,
        }

    def resolve_portfolio_name(self, portfolio_name_or_fragment: str) -> str:
        search_text = portfolio_name_or_fragment.strip().lower()
        if not search_text:
            raise ToolExecutionError("Portfolio name is required.")

        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = [
                dict(row)
                for row in conn.execute(
                    """
                    SELECT portfolio_name
                    FROM portfolios
                    WHERE LOWER(portfolio_name) = ?
                       OR LOWER(portfolio_name) LIKE ?
                    ORDER BY
                        CASE WHEN LOWER(portfolio_name) = ? THEN 0 ELSE 1 END,
                        LENGTH(portfolio_name) ASC;
                    """,
                    (search_text, f"%{search_text}%", search_text),
                ).fetchall()
            ]

        if not rows:
            raise ToolExecutionError(f"Portfolio not found: {portfolio_name_or_fragment}")

        if len(rows) > 1 and rows[0]["portfolio_name"].lower() != search_text:
            matches = ", ".join(row["portfolio_name"] for row in rows[:5])
            raise ToolExecutionError(f"Portfolio reference is ambiguous. Matches: {matches}")

        return str(rows[0]["portfolio_name"])

    def list_portfolio_names(self) -> list[str]:
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute("SELECT portfolio_name FROM portfolios ORDER BY portfolio_name").fetchall()
        return [str(row[0]) for row in rows]


def format_sql_result(result: dict[str, Any]) -> str:
    columns = result.get("columns", [])
    rows = result.get("rows", [])
    if not rows:
        return "No results found."

    if len(columns) == 1 and len(rows) == 1:
        return f"{columns[0]}: {rows[0][columns[0]]}"

    if len(columns) == 1:
        values = [str(row[columns[0]]) for row in rows]
        return "\n".join(values)

    widths = {
        column: max(len(str(column)), *(len(str(row.get(column, ""))) for row in rows))
        for column in columns
    }
    header = " | ".join(column.ljust(widths[column]) for column in columns)
    divider = "-+-".join("-" * widths[column] for column in columns)
    body = [
        " | ".join(str(row.get(column, "")).ljust(widths[column]) for column in columns)
        for row in rows
    ]
    return "\n".join([header, divider, *body])


def format_exposure_result(result: dict[str, Any]) -> str:
    lines = [f"Sector exposures for {result['portfolio_name']}:"]
    for exposure in result["exposures"]:
        lines.append(f"- {exposure['sector']}: {exposure['percentage']:.2f}%")
    lines.append(f"Total equity weight included: {result['total_equity_percentage']:.2f}%")
    return "\n".join(lines)


def _without_trailing_semicolon(sql: str) -> str:
    statement = sql.strip()
    return statement[:-1].strip() if statement.endswith(";") else statement
