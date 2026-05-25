"""Command-line portfolio analytics agent."""

from __future__ import annotations

import argparse
import copy
import json
import logging
import os
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from db_setup import DEFAULT_DB_PATH, load_database
from metadata_retriever import MetadataRetriever
from portfolio_tools import (
    ExposureCalculator,
    SQLQueryTool,
    ToolExecutionError,
    format_exposure_result,
    format_sql_result,
)


LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class GeneratedSQL:
    sql: str
    params: tuple[Any, ...] = ()
    source: str = "rules"


class PortfolioAgent:
    """Route user questions to SQL querying or sector exposure calculation."""

    def __init__(
        self,
        db_path: str | Path = DEFAULT_DB_PATH,
        ensure_db: bool = True,
        enable_llm: bool | None = None,
        cache_enabled: bool = True,
    ):
        _load_env_file()

        self.db_path = Path(db_path)
        if ensure_db and not self.db_path.exists():
            LOGGER.info("Database not found; building database at %s", self.db_path)
            load_database(self.db_path)

        self.sql_tool = SQLQueryTool(self.db_path)
        self.exposure_tool = ExposureCalculator(self.db_path)
        self.metadata_retriever = MetadataRetriever(self.db_path)
        self.enable_llm = bool(os.getenv("GEMINI_API_KEY")) if enable_llm is None else enable_llm
        self.cache_enabled = cache_enabled
        self._answer_cache: dict[str, dict[str, Any]] = {}
        self._cache_hits = 0
        self._cache_misses = 0
        LOGGER.info(
            "PortfolioAgent initialized db_path=%s llm_enabled=%s cache_enabled=%s",
            self.db_path,
            self.enable_llm,
            self.cache_enabled,
        )

    def answer_question(self, question: str) -> dict[str, Any]:
        question = question.strip()
        if not question:
            raise ToolExecutionError("Please ask a portfolio question.")

        cache_key = _normalize_text(question)
        if self.cache_enabled and cache_key in self._answer_cache:
            self._cache_hits += 1
            LOGGER.info("Cache hit for question: %s", question)
            response = copy.deepcopy(self._answer_cache[cache_key])
            response["cache_hit"] = True
            response["cache_stats"] = self.cache_info()
            return response

        if self.cache_enabled:
            self._cache_misses += 1
            LOGGER.info("Cache miss for question: %s", question)

        response = self._answer_question_uncached(question)

        if self.cache_enabled:
            cached_response = copy.deepcopy(response)
            cached_response["cache_hit"] = False
            self._answer_cache[cache_key] = cached_response

        response["cache_hit"] = False
        response["cache_stats"] = self.cache_info()
        return response

    def cache_info(self) -> dict[str, int | bool]:
        return {
            "enabled": self.cache_enabled,
            "size": len(self._answer_cache),
            "hits": self._cache_hits,
            "misses": self._cache_misses,
        }

    def clear_cache(self) -> None:
        self._answer_cache.clear()
        self.metadata_retriever.clear_cache()
        self._cache_hits = 0
        self._cache_misses = 0
        LOGGER.info("Agent answer cache cleared")

    def retrieve_metadata_context(self, question: str, top_k: int = 6) -> dict[str, Any]:
        return {
            "question": question,
            "documents": self.metadata_retriever.retrieve(question, top_k=top_k),
            "formatted_context": self.metadata_retriever.format_context(question, top_k=top_k),
        }

    def _answer_question_uncached(self, question: str) -> dict[str, Any]:
        if self._should_use_hybrid_tool(question):
            return self._answer_hybrid_question(question)

        if self._should_use_exposure_tool(question):
            portfolio_name = self._find_portfolio_name(question)
            if not portfolio_name:
                raise ToolExecutionError("I could not identify which portfolio to analyze.")
            LOGGER.info("Routing question to exposure calculator for portfolio=%s", portfolio_name)
            data = self.exposure_tool.calculate(portfolio_name)
            LOGGER.info(
                "Exposure calculator completed portfolio=%s sectors=%s",
                data["portfolio_name"],
                len(data["exposures"]),
            )
            return {
                "question": question,
                "tool_name": "exposure_calculator",
                "answer": format_exposure_result(data),
                "data": data,
            }

        generated = self._generate_sql(question)
        if generated is None and self.enable_llm:
            LOGGER.info("No rule matched; attempting Gemini text-to-SQL fallback")
            generated = self._generate_sql_with_gemini(question)

        if generated is None:
            LOGGER.warning("No tool mapping found for question: %s", question)
            raise ToolExecutionError(
                "I could not map that question to a supported portfolio query. "
                "Try asking about portfolios, holdings, securities, prices, risk, or sector exposure."
            )

        LOGGER.info("Routing question to SQL query tool source=%s", generated.source)
        data = self.sql_tool.execute(generated.sql, generated.params)
        LOGGER.info("SQL query completed source=%s row_count=%s", generated.source, data["row_count"])
        response = {
            "question": question,
            "tool_name": "sql_query",
            "answer": format_sql_result(data),
            "data": data,
            "sql": generated.sql,
            "params": list(generated.params),
            "sql_source": generated.source,
        }
        if generated.source.startswith("gemini:"):
            response["metadata_context"] = self.retrieve_metadata_context(question)
        return response

    def _answer_hybrid_question(self, question: str) -> dict[str, Any]:
        portfolio_name = self._find_portfolio_name(question)
        if not portfolio_name:
            raise ToolExecutionError("I could not identify which portfolio to analyze.")

        limit = self._extract_limit(question, default=5)
        order_by = "current_value" if "value" in _normalize_text(question) and "cost basis" not in _normalize_text(question) else "cost_basis"
        LOGGER.info(
            "Routing hybrid question to exposure calculator and SQL holdings query portfolio=%s limit=%s order_by=%s",
            portfolio_name,
            limit,
            order_by,
        )

        exposure_data = self.exposure_tool.calculate(portfolio_name)
        holdings_query = self._generate_top_holdings_sql(portfolio_name, limit, order_by)
        holdings_data = self.sql_tool.execute(holdings_query.sql, holdings_query.params)

        answer = self._format_hybrid_answer(exposure_data, holdings_data, order_by)
        return {
            "question": question,
            "tool_name": "hybrid",
            "tools_used": ["exposure_calculator", "sql_query"],
            "answer": answer,
            "data": {
                "portfolio_name": portfolio_name,
                "exposure": exposure_data,
                "holdings": holdings_data,
                "row_count": holdings_data["row_count"],
            },
            "sql": holdings_query.sql,
            "params": list(holdings_query.params),
            "sql_source": holdings_query.source,
        }

    def _should_use_hybrid_tool(self, question: str) -> bool:
        normalized = _normalize_text(question)
        asks_for_exposure = self._should_use_exposure_tool(question)
        asks_for_holdings = "holding" in normalized or "holdings" in normalized or "top" in normalized
        return asks_for_exposure and asks_for_holdings

    def _should_use_exposure_tool(self, question: str) -> bool:
        normalized = _normalize_text(question)
        return (
            "exposure" in normalized
            and ("sector" in normalized or "breakdown" in normalized)
        )

    def _generate_sql(self, question: str) -> GeneratedSQL | None:
        normalized = _normalize_text(question)

        if "how many portfolios" in normalized or (
            "count" in normalized and "portfolio" in normalized
        ):
            return GeneratedSQL("SELECT COUNT(*) FROM portfolios;")

        if "active portfolios" in normalized and (
            "name" in normalized or "names" in normalized or "all" in normalized
        ):
            return GeneratedSQL("SELECT portfolio_name FROM portfolios WHERE status = 'Active';")

        sector_name = self._find_sector_name(question)
        if "securities" in normalized and sector_name and "sector" in normalized:
            return GeneratedSQL(
                """
                SELECT s.symbol, s.company_name
                FROM securities s
                JOIN sectors sec ON s.sector_id = sec.sector_id
                WHERE sec.sector_name = ?
                """,
                (sector_name,),
            )

        if "total" in normalized and "aum" in normalized and "high" in normalized:
            return GeneratedSQL(
                "SELECT SUM(total_aum) FROM portfolios WHERE target_risk_level = 'High';"
            )

        target_risk_level = self._find_target_risk_level(normalized)
        if (
            target_risk_level
            and "portfolio" in normalized
            and "risk" in normalized
        ):
            if "how many" in normalized or "count" in normalized:
                return GeneratedSQL(
                    "SELECT COUNT(*) FROM portfolios WHERE target_risk_level = ?;",
                    (target_risk_level,),
                    source="rules:target_risk_count",
                )

            return GeneratedSQL(
                """
                SELECT portfolio_name, target_risk_level, status, total_aum
                FROM portfolios
                WHERE target_risk_level = ?
                ORDER BY portfolio_name;
                """,
                (target_risk_level,),
                source="rules:target_risk_portfolios",
            )

        if "top" in normalized and "holdings" in normalized and "cost basis" in normalized:
            portfolio_name = self._find_portfolio_name(question)
            if portfolio_name:
                limit_match = re.search(r"\btop\s+(\d+)\b", normalized)
                limit = int(limit_match.group(1)) if limit_match else 5
                return GeneratedSQL(
                    """
                    SELECT h.holding_id, s.symbol, s.company_name, h.quantity, h.cost_basis
                    FROM holdings h
                    JOIN securities s ON h.security_id = s.security_id
                    JOIN portfolios p ON h.portfolio_id = p.portfolio_id
                    WHERE p.portfolio_name = ?
                    ORDER BY h.cost_basis DESC
                    LIMIT ?
                    """,
                    (portfolio_name, limit),
                )

        if "average" in normalized and "current price" in normalized and "each sector" in normalized:
            return GeneratedSQL(
                """
                SELECT sec.sector_name, AVG(s.current_price) as avg_price
                FROM securities s
                JOIN sectors sec ON s.sector_id = sec.sector_id
                GROUP BY sec.sector_name
                ORDER BY avg_price DESC;
                """
            )

        if (
            "for each portfolio" in normalized
            and "technology" in normalized
            and "percentage" in normalized
            and "total portfolio value" in normalized
        ):
            return GeneratedSQL(
                """
                WITH portfolio_tech_value AS (
                    SELECT p.portfolio_id, p.portfolio_name, SUM(h.quantity * s.current_price) as tech_value
                    FROM portfolios p
                    JOIN holdings h ON p.portfolio_id = h.portfolio_id
                    JOIN securities s ON h.security_id = s.security_id
                    JOIN sectors sec ON s.sector_id = sec.sector_id
                    WHERE sec.sector_name = 'Technology'
                    GROUP BY p.portfolio_id, p.portfolio_name
                ),
                portfolio_total_value AS (
                    SELECT p.portfolio_id, SUM(h.quantity * s.current_price) as total_value
                    FROM portfolios p
                    JOIN holdings h ON p.portfolio_id = h.portfolio_id
                    JOIN securities s ON h.security_id = s.security_id
                    GROUP BY p.portfolio_id
                )
                SELECT
                    ptv.portfolio_name,
                    ptv.tech_value,
                    ptv2.total_value,
                    ROUND((ptv.tech_value / ptv2.total_value) * 100, 2) as tech_percentage
                FROM portfolio_tech_value ptv
                JOIN portfolio_total_value ptv2 ON ptv.portfolio_id = ptv2.portfolio_id
                ORDER BY tech_percentage DESC;
                """
            )

        if (
            "more than 5" in normalized
            and "different sectors" in normalized
            and "diversification" in normalized
        ):
            return GeneratedSQL(
                """
                WITH portfolio_sector_count AS (
                    SELECT
                        p.portfolio_id,
                        p.portfolio_name,
                        COUNT(DISTINCT sec.sector_id) as sector_count
                    FROM portfolios p
                    JOIN holdings h ON p.portfolio_id = h.portfolio_id
                    JOIN securities s ON h.security_id = s.security_id
                    JOIN sectors sec ON s.sector_id = sec.sector_id
                    WHERE s.asset_type = 'Stock'
                    GROUP BY p.portfolio_id, p.portfolio_name
                    HAVING COUNT(DISTINCT sec.sector_id) > 5
                ),
                portfolio_holdings_count AS (
                    SELECT p.portfolio_id, COUNT(h.holding_id) as total_holdings
                    FROM portfolios p
                    JOIN holdings h ON p.portfolio_id = h.portfolio_id
                    GROUP BY p.portfolio_id
                )
                SELECT
                    psc.portfolio_name,
                    psc.sector_count,
                    phc.total_holdings,
                    ROUND(CAST(psc.sector_count AS REAL) / phc.total_holdings, 3) as diversification_ratio
                FROM portfolio_sector_count psc
                JOIN portfolio_holdings_count phc ON psc.portfolio_id = phc.portfolio_id
                ORDER BY diversification_ratio DESC;
                """
            )

        return None

    def _generate_top_holdings_sql(self, portfolio_name: str, limit: int, order_by: str) -> GeneratedSQL:
        order_expression = "current_value" if order_by == "current_value" else "h.cost_basis"
        return GeneratedSQL(
            f"""
            SELECT
                h.holding_id,
                s.symbol,
                s.company_name,
                s.asset_type,
                sec.sector_name,
                h.quantity,
                h.current_weight,
                h.cost_basis,
                ROUND(h.quantity * s.current_price, 2) AS current_value
            FROM holdings h
            JOIN securities s ON h.security_id = s.security_id
            LEFT JOIN sectors sec ON s.sector_id = sec.sector_id
            JOIN portfolios p ON h.portfolio_id = p.portfolio_id
            WHERE p.portfolio_name = ?
            ORDER BY {order_expression} DESC
            LIMIT ?
            """,
            (portfolio_name, limit),
            source="rules:hybrid_top_holdings",
        )

    def _extract_limit(self, question: str, default: int = 5) -> int:
        normalized = _normalize_text(question)
        limit_match = re.search(r"\btop\s+(\d+)\b", normalized)
        if not limit_match:
            return default
        return max(1, min(int(limit_match.group(1)), 25))

    @staticmethod
    def _format_hybrid_answer(
        exposure_data: dict[str, Any],
        holdings_data: dict[str, Any],
        order_by: str,
    ) -> str:
        exposure_lines = [f"Sector exposures for {exposure_data['portfolio_name']}:"]
        for exposure in exposure_data["exposures"]:
            exposure_lines.append(f"- {exposure['sector']}: {exposure['percentage']:.2f}%")

        ranking_label = "current value" if order_by == "current_value" else "cost basis"
        holding_lines = [f"Top holdings by {ranking_label}:"]
        for row in holdings_data["rows"]:
            value = row["current_value"] if order_by == "current_value" else row["cost_basis"]
            holding_lines.append(f"- {row['symbol']} ({row['company_name']}): ${float(value):,.2f}")

        return "\n".join([*exposure_lines, "", *holding_lines])

    def _generate_sql_with_gemini(self, question: str) -> GeneratedSQL | None:
        try:
            from google import genai
        except Exception as exc:
            LOGGER.warning("Gemini SDK is unavailable: %s", exc)
            return None

        model_name = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
        metadata_context = self.metadata_retriever.format_context(question, top_k=6)
        prompt = f"""
You convert portfolio analytics questions into one safe SQLite SELECT query.
Return JSON only with this shape: {{"sql": "...", "params": []}}.
Do not return INSERT, UPDATE, DELETE, DROP, CREATE, PRAGMA, or multiple statements.
Use the retrieved database metadata below to choose the correct tables, columns, and joins.

{metadata_context}

Question: {question}
"""

        try:
            client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
            response = client.models.generate_content(model=model_name, contents=prompt)
            text = getattr(response, "text", "") or ""
            payload = _extract_json_object(text)
            if not payload or "sql" not in payload:
                LOGGER.warning("Gemini fallback did not return a usable SQL payload")
                return None
            return GeneratedSQL(
                sql=str(payload["sql"]),
                params=tuple(payload.get("params") or ()),
                source=f"gemini:{model_name}",
            )
        except Exception as exc:
            LOGGER.warning("Gemini fallback failed: %s", exc)
            return None

    def _find_portfolio_name(self, text: str) -> str | None:
        normalized_text = _normalize_text(text)
        names = self.exposure_tool.list_portfolio_names()

        for name in sorted(names, key=len, reverse=True):
            if _normalize_text(name) in normalized_text:
                return name

        candidates: list[tuple[int, str]] = []
        for name in names:
            tokens = [
                token
                for token in _normalize_text(name).split()
                if token not in {"fund", "portfolio", "index", "total"}
            ]
            if tokens and all(token in normalized_text.split() for token in tokens):
                candidates.append((len(tokens), name))

        if not candidates:
            return None

        candidates.sort(reverse=True)
        return candidates[0][1]

    def _find_sector_name(self, text: str) -> str | None:
        normalized_text = _normalize_text(text)
        for sector_name in self._list_sector_names():
            if _normalize_text(sector_name) in normalized_text:
                return sector_name
        return None

    @staticmethod
    def _find_target_risk_level(normalized_text: str) -> str | None:
        for level in ("Low", "Medium", "High"):
            if level.lower() in normalized_text.split():
                return level
        return None

    def _list_sector_names(self) -> list[str]:
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute("SELECT sector_name FROM sectors ORDER BY sector_name").fetchall()
        return [str(row[0]) for row in rows]


def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", text.lower())).strip()


def _load_env_file() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:
        return

    load_dotenv()


def _extract_json_object(text: str) -> dict[str, Any] | None:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?", "", cleaned, flags=re.IGNORECASE).strip()
        cleaned = re.sub(r"```$", "", cleaned).strip()

    match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if not match:
        return None

    try:
        payload = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    return payload if isinstance(payload, dict) else None


def configure_logging(verbose: bool = False, log_file: str | None = None) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    handlers: list[logging.Handler] = []

    if verbose:
        handlers.append(logging.StreamHandler())

    if log_file:
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))

    if not handlers:
        logging.basicConfig(level=logging.CRITICAL)
        return

    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s - %(message)s",
        handlers=handlers,
        force=True,
    )


def _sql_performance_from_response(response: dict[str, Any]) -> dict[str, Any]:
    if response.get("tool_name") == "sql_query":
        return response.get("data", {}).get("performance", {})

    if response.get("tool_name") == "hybrid":
        return response.get("data", {}).get("holdings", {}).get("performance", {})

    return {}


def _format_performance(response: dict[str, Any]) -> str:
    performance = _sql_performance_from_response(response)
    if not performance:
        return "Performance: no SQL query was executed."

    summary = performance.get("plan_summary", {})
    return (
        "Performance: "
        f"sql={float(performance.get('execution_time_ms', 0.0)):.3f}ms, "
        f"plan_steps={summary.get('plan_steps', 0)}, "
        f"full_scans={summary.get('full_scan_count', 0)}, "
        f"index_uses={summary.get('index_usage_count', 0)}, "
        f"temp_btrees={summary.get('temp_btree_count', 0)}"
    )


def _format_metadata_context(context: dict[str, Any]) -> str:
    lines = ["Metadata context:"]
    for document in context.get("documents", []):
        lines.append(f"- {document['title']} ({document['kind']}, score={document['score']})")
    return "\n".join(lines)


def _run_interactive(
    agent: PortfolioAgent,
    show_sql: bool = False,
    show_cache: bool = False,
    show_performance: bool = False,
    show_context: bool = False,
) -> None:
    print("Portfolio Analytics Agent. Type 'exit' to quit.")
    while True:
        question = input("\nQuestion> ").strip()
        if question.lower() in {"exit", "quit", "q"}:
            break
        if not question:
            continue
        try:
            if show_context:
                print(f"\n{_format_metadata_context(agent.retrieve_metadata_context(question))}")
            response = agent.answer_question(question)
            if show_sql and response.get("sql"):
                print(f"\nSQL:\n{response['sql'].strip()}")
            if show_cache:
                print(f"\nCache: {response['cache_stats']}")
            if show_performance:
                print(f"\n{_format_performance(response)}")
            print(f"\n{response['answer']}")
        except Exception as exc:
            print(f"\nError: {exc}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Ask questions about portfolio analytics data.")
    parser.add_argument("question", nargs="*", help="Question to answer. Omit for interactive mode.")
    parser.add_argument("--db-path", default=str(DEFAULT_DB_PATH), help="Path to SQLite database.")
    parser.add_argument("--rebuild-db", action="store_true", help="Rebuild the database before answering.")
    parser.add_argument("--show-sql", action="store_true", help="Print generated SQL for SQL answers.")
    parser.add_argument("--show-cache", action="store_true", help="Print cache statistics after each answer.")
    parser.add_argument("--show-performance", action="store_true", help="Print SQL timing and query-plan metrics.")
    parser.add_argument("--show-context", action="store_true", help="Print retrieved schema metadata context.")
    parser.add_argument("--disable-cache", action="store_true", help="Disable in-memory answer caching.")
    parser.add_argument("--verbose", action="store_true", help="Print agent logs to the console.")
    parser.add_argument("--log-file", help="Write agent logs to this file.")
    parser.add_argument(
        "--disable-llm",
        action="store_true",
        help="Use only deterministic local rules, even when GEMINI_API_KEY is set.",
    )
    args = parser.parse_args()
    configure_logging(verbose=args.verbose, log_file=args.log_file)

    db_path = Path(args.db_path)
    if args.rebuild_db or not db_path.exists():
        load_database(db_path)

    agent = PortfolioAgent(
        db_path=db_path,
        ensure_db=False,
        enable_llm=False if args.disable_llm else None,
        cache_enabled=not args.disable_cache,
    )
    if args.question:
        question_text = " ".join(args.question)
        try:
            if args.show_context:
                print(f"{_format_metadata_context(agent.retrieve_metadata_context(question_text))}\n")
            response = agent.answer_question(question_text)
            if args.show_sql and response.get("sql"):
                print(f"SQL:\n{response['sql'].strip()}\n")
            if args.show_cache:
                print(f"Cache: {response['cache_stats']}\n")
            if args.show_performance:
                print(f"{_format_performance(response)}\n")
            print(response["answer"])
            return 0
        except Exception as exc:
            print(f"Error: {exc}")
            return 1

    _run_interactive(
        agent,
        show_sql=args.show_sql,
        show_cache=args.show_cache,
        show_performance=args.show_performance,
        show_context=args.show_context,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
