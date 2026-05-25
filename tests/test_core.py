from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from db_setup import load_database
from evaluate_agent import GROUND_TRUTH_PATH, evaluate_questions
from metadata_retriever import MetadataRetriever
from portfolio_agent import PortfolioAgent
from portfolio_tools import ExposureCalculator, SQLQueryTool, SQLSafetyError


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "portfolio_test.db"
    load_database(path)
    return path


def test_database_loader_populates_expected_tables(db_path: Path) -> None:
    with sqlite3.connect(db_path) as conn:
        portfolio_count = conn.execute("SELECT COUNT(*) FROM portfolios").fetchone()[0]
        security_count = conn.execute("SELECT COUNT(*) FROM securities").fetchone()[0]
        holding_count = conn.execute("SELECT COUNT(*) FROM holdings").fetchone()[0]

    assert portfolio_count == 13
    assert security_count == 30
    assert holding_count == 95


def test_sql_tool_executes_read_only_query_and_blocks_mutation(db_path: Path) -> None:
    tool = SQLQueryTool(db_path)
    result = tool.execute("SELECT COUNT(*) AS portfolio_count FROM portfolios;")

    assert result["rows"] == [{"portfolio_count": 13}]
    assert result["performance"]["execution_time_ms"] >= 0

    with pytest.raises(SQLSafetyError):
        tool.execute("DELETE FROM portfolios;")


def test_exposure_calculator_excludes_bonds(db_path: Path) -> None:
    calculator = ExposureCalculator(db_path)
    result = calculator.calculate("Conservative Income Fund")

    assert result["portfolio_name"] == "Conservative Income Fund"
    assert result["total_equity_percentage"] == 32.0
    assert {item["sector"] for item in result["exposures"]} == {
        "Financials",
        "Healthcare",
        "Consumer Staples",
    }


def test_agent_answers_required_and_hybrid_questions(db_path: Path) -> None:
    agent = PortfolioAgent(db_path=db_path, enable_llm=False)

    count_response = agent.answer_question("How many portfolios do we have in total?")
    assert count_response["tool_name"] == "sql_query"
    assert count_response["data"]["rows"][0]["COUNT(*)"] == 13

    risk_response = agent.answer_question("Which portfolios have medium target risk?")
    assert risk_response["tool_name"] == "sql_query"
    assert risk_response["sql_source"] == "rules:target_risk_portfolios"
    assert {row["target_risk_level"] for row in risk_response["data"]["rows"]} == {"Medium"}

    hybrid_response = agent.answer_question(
        "For the Tech Innovation Fund, show sector exposures and the top 3 holdings by cost basis."
    )
    assert hybrid_response["tool_name"] == "hybrid"
    assert hybrid_response["data"]["exposure"]["total_equity_percentage"] == 100.0
    assert hybrid_response["data"]["holdings"]["row_count"] == 3


def test_required_evaluator_passes_all_ground_truth_questions(db_path: Path) -> None:
    results = evaluate_questions(db_path, GROUND_TRUTH_PATH)

    assert len(results) == 10
    assert all(result["passed"] for result in results)


def test_metadata_retriever_prioritizes_relevant_schema(db_path: Path) -> None:
    retriever = MetadataRetriever(db_path)
    results = retriever.retrieve("Which portfolios have medium target risk?", top_k=4)

    assert results
    assert results[0]["title"] == "Table portfolios"
    assert any("target_risk_level" in result["content"] for result in results)
