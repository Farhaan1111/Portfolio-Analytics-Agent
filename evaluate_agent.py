"""Evaluate the portfolio agent against the supplied ground-truth dataset."""

from __future__ import annotations

import argparse
import json
import sqlite3
import time
from pathlib import Path
from typing import Any

from db_setup import DEFAULT_DB_PATH, PROJECT_ROOT, load_database
from portfolio_agent import PortfolioAgent
from portfolio_tools import SQLQueryTool


GROUND_TRUTH_PATH = PROJECT_ROOT / "ground_truth_dataset.json"
HYBRID_GROUND_TRUTH_PATH = PROJECT_ROOT / "hybrid_ground_truth_dataset.json"


def _normalize_cell(value: Any) -> Any:
    if isinstance(value, float):
        return round(value, 6)
    if isinstance(value, int):
        return value
    if value is None:
        return None

    text = str(value)
    try:
        numeric = float(text)
    except ValueError:
        return text
    return round(numeric, 6)


def _rows_as_lists(result: dict[str, Any]) -> list[list[Any]]:
    columns = result.get("columns", [])
    rows = result.get("rows", [])
    return [[_normalize_cell(row.get(column)) for column in columns] for row in rows]


def _sql_results_match(actual: dict[str, Any], expected: dict[str, Any]) -> bool:
    return (
        actual.get("columns") == expected.get("columns")
        and _rows_as_lists(actual) == _rows_as_lists(expected)
    )


def _expected_exposure(db_path: Path, portfolio_name: str) -> dict[str, float]:
    sql = """
        SELECT sec.sector_name, ROUND(SUM(h.current_weight) * 100, 2) AS percentage
        FROM holdings h
        JOIN portfolios p ON h.portfolio_id = p.portfolio_id
        JOIN securities s ON h.security_id = s.security_id
        JOIN sectors sec ON s.sector_id = sec.sector_id
        WHERE LOWER(p.portfolio_name) = LOWER(?)
          AND s.asset_type = 'Stock'
        GROUP BY sec.sector_name
        ORDER BY percentage DESC, sec.sector_name ASC;
    """
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute(sql, (portfolio_name,)).fetchall()
    return {str(row[0]): round(float(row[1]), 2) for row in rows}


def _actual_exposure(agent_result: dict[str, Any]) -> dict[str, float]:
    data = agent_result.get("data", {})
    if agent_result.get("tool_name") == "hybrid":
        data = data.get("exposure", {})

    exposures = data.get("exposures", [])
    return {str(item["sector"]): round(float(item["percentage"]), 2) for item in exposures}


def _empty_performance(agent_response_time_ms: float = 0.0) -> dict[str, Any]:
    return {
        "agent_response_time_ms": round(agent_response_time_ms, 3),
        "sql_execution_time_ms": 0.0,
        "plan_steps": 0,
        "full_scan_count": 0,
        "index_usage_count": 0,
        "temp_btree_count": 0,
        "efficiency_score": 100,
    }


def _merge_sql_performance(metrics: dict[str, Any], sql_data: dict[str, Any]) -> dict[str, Any]:
    performance = sql_data.get("performance", {})
    plan_summary = performance.get("plan_summary", {})

    metrics["sql_execution_time_ms"] = round(
        metrics["sql_execution_time_ms"] + float(performance.get("execution_time_ms", 0.0)),
        3,
    )
    metrics["plan_steps"] += int(plan_summary.get("plan_steps", 0))
    metrics["full_scan_count"] += int(plan_summary.get("full_scan_count", 0))
    metrics["index_usage_count"] += int(plan_summary.get("index_usage_count", 0))
    metrics["temp_btree_count"] += int(plan_summary.get("temp_btree_count", 0))
    metrics["efficiency_score"] = _efficiency_score(metrics)
    return metrics


def _extract_performance(agent_result: dict[str, Any], agent_response_time_ms: float) -> dict[str, Any]:
    metrics = _empty_performance(agent_response_time_ms)

    if agent_result.get("tool_name") == "sql_query":
        return _merge_sql_performance(metrics, agent_result.get("data", {}))

    if agent_result.get("tool_name") == "hybrid":
        holdings_data = agent_result.get("data", {}).get("holdings", {})
        return _merge_sql_performance(metrics, holdings_data)

    metrics["efficiency_score"] = _efficiency_score(metrics)
    return metrics


def _efficiency_score(metrics: dict[str, Any]) -> int:
    score = 100
    score -= int(metrics.get("full_scan_count", 0)) * 10
    score -= int(metrics.get("temp_btree_count", 0)) * 5
    score -= max(0, int(float(metrics.get("sql_execution_time_ms", 0.0)) // 25))
    return max(0, min(100, score))


def evaluate_questions(db_path: Path, ground_truth_path: Path) -> list[dict[str, Any]]:
    if not db_path.exists():
        load_database(db_path)

    dataset = json.loads(ground_truth_path.read_text(encoding="utf-8"))
    agent = PortfolioAgent(db_path=db_path, ensure_db=False, enable_llm=False)
    sql_tool = SQLQueryTool(db_path)

    results: list[dict[str, Any]] = []

    for item in dataset["questions"]:
        question_id = item["id"]
        question = item["question"]
        expected_type = item["type"]
        agent_response_time_ms = 0.0

        try:
            started_at = time.perf_counter()
            actual = agent.answer_question(question)
            agent_response_time_ms = (time.perf_counter() - started_at) * 1000
            if expected_type == "text2sql":
                expected = sql_tool.execute(item["ground_truth"]["sql_query"])
                ok = actual["tool_name"] == "sql_query" and _sql_results_match(actual["data"], expected)
            elif expected_type == "exposure_calculator":
                portfolio_name = item["ground_truth"]["parameters"]["portfolio_name"]
                expected_exposures = _expected_exposure(db_path, portfolio_name)
                ok = (
                    actual["tool_name"] == "exposure_calculator"
                    and _actual_exposure(actual) == expected_exposures
                )
            elif expected_type == "hybrid":
                portfolio_name = item["ground_truth"]["portfolio_name"]
                expected_exposures = _expected_exposure(db_path, portfolio_name)
                expected_holdings = sql_tool.execute(item["ground_truth"]["top_holdings_sql"])
                actual_holdings = actual.get("data", {}).get("holdings", {})
                ok = (
                    actual["tool_name"] == "hybrid"
                    and _actual_exposure(actual) == expected_exposures
                    and _sql_results_match(actual_holdings, expected_holdings)
                )
            else:
                ok = False
        except Exception as exc:
            ok = False
            if agent_response_time_ms == 0.0:
                agent_response_time_ms = (time.perf_counter() - started_at) * 1000
            actual = {"answer": f"ERROR: {exc}"}

        performance = _extract_performance(actual, agent_response_time_ms)
        results.append(
            {
                "id": question_id,
                "question": question,
                "type": expected_type,
                "passed": ok,
                "tool_name": actual.get("tool_name"),
                "answer": actual.get("answer"),
                "performance": performance,
            }
        )

    return results


def evaluate(db_path: Path, ground_truth_path: Path, show_performance: bool = False) -> tuple[int, int, list[dict[str, Any]]]:
    results = evaluate_questions(db_path, ground_truth_path)
    passed = 0
    total = len(results)

    for result in results:
        ok = result["passed"]
        status = "PASS" if ok else "FAIL"
        print(f"[{status}] {result['id']}. {result['question']}")
        if not ok:
            print(f"       Actual: {result.get('answer')}")

        passed += int(ok)

    print(f"\nAccuracy: {passed}/{total} ({(passed / total) * 100:.1f}%)")
    if show_performance:
        _print_performance_summary(results)
    return passed, total, results


def _print_performance_summary(results: list[dict[str, Any]]) -> None:
    print("\nPerformance Summary:")
    print("ID   Tool                 Agent ms   SQL ms   Scans   Index   Temp   Score")
    print("--   ------------------   --------   ------   -----   -----   ----   -----")
    for result in results:
        metrics = result.get("performance", {})
        print(
            f"{str(result['id']).ljust(4)} "
            f"{str(result.get('tool_name') or '-').ljust(20)} "
            f"{float(metrics.get('agent_response_time_ms', 0.0)):>8.3f} "
            f"{float(metrics.get('sql_execution_time_ms', 0.0)):>8.3f} "
            f"{int(metrics.get('full_scan_count', 0)):>7} "
            f"{int(metrics.get('index_usage_count', 0)):>7} "
            f"{int(metrics.get('temp_btree_count', 0)):>6} "
            f"{int(metrics.get('efficiency_score', 0)):>7}"
        )

    totals = _performance_totals(results)
    print(
        "\nTotals: "
        f"agent={totals['agent_response_time_ms']:.3f}ms, "
        f"sql={totals['sql_execution_time_ms']:.3f}ms, "
        f"full_scans={totals['full_scan_count']}, "
        f"temp_btrees={totals['temp_btree_count']}, "
        f"avg_score={totals['average_efficiency_score']:.1f}"
    )


def _performance_totals(results: list[dict[str, Any]]) -> dict[str, Any]:
    if not results:
        return {
            "agent_response_time_ms": 0.0,
            "sql_execution_time_ms": 0.0,
            "full_scan_count": 0,
            "index_usage_count": 0,
            "temp_btree_count": 0,
            "average_efficiency_score": 0.0,
        }

    metrics = [result.get("performance", {}) for result in results]
    return {
        "agent_response_time_ms": round(sum(float(item.get("agent_response_time_ms", 0.0)) for item in metrics), 3),
        "sql_execution_time_ms": round(sum(float(item.get("sql_execution_time_ms", 0.0)) for item in metrics), 3),
        "full_scan_count": sum(int(item.get("full_scan_count", 0)) for item in metrics),
        "index_usage_count": sum(int(item.get("index_usage_count", 0)) for item in metrics),
        "temp_btree_count": sum(int(item.get("temp_btree_count", 0)) for item in metrics),
        "average_efficiency_score": round(
            sum(float(item.get("efficiency_score", 0)) for item in metrics) / len(metrics),
            1,
        ),
    }


def summarize_performance(results: list[dict[str, Any]]) -> dict[str, Any]:
    return _performance_totals(results)


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate the portfolio analytics agent.")
    parser.add_argument("--db-path", default=str(DEFAULT_DB_PATH), help="Path to SQLite database.")
    parser.add_argument(
        "--ground-truth",
        default=str(GROUND_TRUTH_PATH),
        help="Path to ground_truth_dataset.json.",
    )
    parser.add_argument(
        "--include-hybrid",
        action="store_true",
        help="Also evaluate optional hybrid questions that require both tools.",
    )
    parser.add_argument(
        "--hybrid-ground-truth",
        default=str(HYBRID_GROUND_TRUTH_PATH),
        help="Path to hybrid_ground_truth_dataset.json.",
    )
    parser.add_argument(
        "--performance",
        action="store_true",
        help="Print execution-time and query-plan metrics for each evaluated question.",
    )
    parser.add_argument(
        "--performance-json",
        help="Write full evaluation results, including performance metrics, to a JSON file.",
    )
    parser.add_argument("--rebuild-db", action="store_true", help="Rebuild the database before evaluation.")
    args = parser.parse_args()

    db_path = Path(args.db_path)
    if args.rebuild_db or not db_path.exists():
        load_database(db_path)

    passed, total, results = evaluate(db_path, Path(args.ground_truth), show_performance=args.performance)
    if args.include_hybrid:
        hybrid_passed, hybrid_total, hybrid_results = evaluate(
            db_path,
            Path(args.hybrid_ground_truth),
            show_performance=args.performance,
        )
        passed += hybrid_passed
        total += hybrid_total
        results.extend(hybrid_results)
        print(f"\nCombined Accuracy: {passed}/{total} ({(passed / total) * 100:.1f}%)")
        if args.performance:
            print("\nCombined Performance Summary:")
            _print_performance_summary(results)

    if args.performance_json:
        report = {
            "passed": passed,
            "total": total,
            "accuracy": round((passed / total) * 100, 1) if total else 0.0,
            "performance_totals": _performance_totals(results),
            "results": results,
        }
        Path(args.performance_json).write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"\nPerformance report written to {Path(args.performance_json).resolve()}")

    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
