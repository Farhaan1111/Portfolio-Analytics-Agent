"""Streamlit interface for the portfolio analytics agent."""

from __future__ import annotations

import html
import sqlite3
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

from db_setup import DEFAULT_DB_PATH, load_database
from evaluate_agent import GROUND_TRUTH_PATH, HYBRID_GROUND_TRUTH_PATH, evaluate_questions
from portfolio_agent import PortfolioAgent


EXAMPLE_QUESTIONS = [
    "How many portfolios do we have in total?",
    "What are the names of all active portfolios?",
    "Show me the top 5 holdings by cost basis in the Growth Equity Fund",
    "What are the sector exposures for the Tech Innovation Fund?",
    "Calculate the sector exposure breakdown for international equity",
    "For the Tech Innovation Fund, show sector exposures and the top 3 holdings by cost basis.",
    "Which portfolios have medium target risk?",
]


TABLES = [
    "portfolios",
    "holdings",
    "securities",
    "sectors",
    "benchmarks",
    "transactions",
    "historical_prices",
    "portfolio_performance",
    "risk_metrics",
]


def main() -> None:
    st.set_page_config(page_title="Portfolio Analytics Agent", layout="wide")
    _apply_style()
    _ensure_database()
    _init_session()

    _render_header()

    with st.sidebar:
        _render_sidebar()

    _render_overview_metrics()

    ask_tab, evaluation_tab, data_tab = st.tabs(["Ask", "Evaluation", "Data"])

    with ask_tab:
        _render_ask_tab()

    with evaluation_tab:
        _render_evaluation_tab()

    with data_tab:
        _render_data_tab()


def _apply_style() -> None:
    st.markdown(
        """
        <style>
            :root {
                color-scheme: dark;
            }
            .stApp {
                background:
                    radial-gradient(circle at top left, rgba(56, 189, 248, 0.16), transparent 28rem),
                    radial-gradient(circle at 80% 10%, rgba(20, 184, 166, 0.12), transparent 22rem),
                    linear-gradient(180deg, #0b1120 0%, #111827 100%);
                color: #e5edf6;
            }
            .block-container {
                padding-top: 1.25rem;
                padding-bottom: 2rem;
                max-width: 1240px;
            }
            header[data-testid="stHeader"] {
                background: rgba(11, 17, 32, 0.78);
                backdrop-filter: blur(12px);
            }
            section[data-testid="stSidebar"] {
                background: #0f172a;
                border-right: 1px solid rgba(148, 163, 184, 0.16);
            }
            .app-header {
                display: flex;
                align-items: flex-end;
                justify-content: space-between;
                gap: 1rem;
                padding: 1.25rem 0 1rem;
                border-bottom: 1px solid rgba(148, 163, 184, 0.16);
                margin-bottom: 1rem;
            }
            .app-title {
                margin: 0;
                color: #f8fafc;
                font-size: 2.1rem;
                line-height: 1.1;
                font-weight: 750;
                letter-spacing: 0;
            }
            .status-row {
                display: flex;
                flex-wrap: wrap;
                justify-content: flex-end;
                gap: 0.5rem;
            }
            .status-pill {
                display: inline-flex;
                align-items: center;
                border: 1px solid rgba(148, 163, 184, 0.24);
                border-radius: 999px;
                background: rgba(15, 23, 42, 0.72);
                color: #cbd5e1;
                font-size: 0.82rem;
                font-weight: 650;
                padding: 0.36rem 0.68rem;
                white-space: nowrap;
            }
            .status-pill.good {
                border-color: rgba(34, 197, 94, 0.36);
                background: rgba(22, 101, 52, 0.28);
                color: #bbf7d0;
            }
            .status-pill.warn {
                border-color: rgba(250, 204, 21, 0.36);
                background: rgba(113, 63, 18, 0.34);
                color: #fef08a;
            }
            .section-band {
                border: 1px solid rgba(148, 163, 184, 0.16);
                border-radius: 8px;
                background: rgba(15, 23, 42, 0.76);
                padding: 1rem;
                box-shadow: 0 16px 34px rgba(0, 0, 0, 0.22);
                margin-bottom: 1rem;
            }
            .answer-box {
                border-left: 4px solid #38bdf8;
                border-radius: 6px;
                background: rgba(8, 47, 73, 0.62);
                color: #e0f2fe;
                padding: 0.95rem 1rem;
                white-space: pre-wrap;
                line-height: 1.55;
                margin: 0.25rem 0 1rem;
                border-top: 1px solid rgba(56, 189, 248, 0.18);
                border-right: 1px solid rgba(56, 189, 248, 0.18);
                border-bottom: 1px solid rgba(56, 189, 248, 0.18);
            }
            .answer-box strong,
            .answer-box span {
                color: inherit;
            }
            .sidebar-note {
                border: 1px solid rgba(148, 163, 184, 0.16);
                border-radius: 8px;
                background: rgba(15, 23, 42, 0.72);
                color: #cbd5e1;
                padding: 0.75rem;
                margin-bottom: 0.75rem;
                font-size: 0.9rem;
            }
            div[data-testid="stTabs"] button {
                font-weight: 650;
                color: #cbd5e1;
            }
            div[data-testid="stMetric"] {
                border: 1px solid rgba(148, 163, 184, 0.17);
                border-radius: 6px;
                padding: 0.75rem 0.9rem;
                background: rgba(15, 23, 42, 0.74);
                box-shadow: 0 12px 28px rgba(0, 0, 0, 0.18);
            }
            div[data-testid="stMetric"] label,
            div[data-testid="stMetric"] div {
                color: inherit;
            }
            div[data-testid="stMetric"] label {
                color: #94a3b8;
                font-weight: 650;
            }
            .stDataFrame {
                border: 1px solid rgba(148, 163, 184, 0.18);
                border-radius: 6px;
            }
            div[data-testid="stVerticalBlockBorderWrapper"] {
                border-color: rgba(148, 163, 184, 0.18);
                background: rgba(15, 23, 42, 0.62);
            }
            .stButton button,
            .stFormSubmitButton button {
                border-radius: 6px;
                border: 1px solid rgba(148, 163, 184, 0.22);
                font-weight: 650;
                background: rgba(30, 41, 59, 0.88);
                color: #e5edf6;
            }
            .stFormSubmitButton button {
                background: #0284c7;
                border-color: #0284c7;
                color: #f8fafc;
            }
            .stButton button:hover,
            .stFormSubmitButton button:hover {
                background: #0369a1;
                border-color: #38bdf8;
                color: #f8fafc;
            }
            div[data-testid="stCodeBlock"] {
                border-radius: 8px;
                border: 1px solid rgba(148, 163, 184, 0.18);
            }
            input,
            textarea,
            select {
                color: #e5edf6 !important;
            }
            div[data-baseweb="select"] > div,
            div[data-baseweb="input"] > div,
            div[data-baseweb="textarea"] > div {
                background-color: rgba(15, 23, 42, 0.82);
                border-color: rgba(148, 163, 184, 0.22);
            }
            label,
            p,
            span,
            h1,
            h2,
            h3 {
                color: inherit;
            }
            @media (max-width: 700px) {
                .app-header {
                    align-items: flex-start;
                    flex-direction: column;
                }
                .status-row {
                    justify-content: flex-start;
                }
                .app-title {
                    font-size: 1.7rem;
                }
            }
        </style>
        """,
        unsafe_allow_html=True,
    )


def _ensure_database() -> None:
    if not DEFAULT_DB_PATH.exists():
        load_database(DEFAULT_DB_PATH)


def _init_session() -> None:
    if "agent" not in st.session_state:
        st.session_state.agent = PortfolioAgent(DEFAULT_DB_PATH, ensure_db=True)
    if "question" not in st.session_state:
        st.session_state.question = EXAMPLE_QUESTIONS[0]
    if "last_selected_question" not in st.session_state:
        st.session_state.last_selected_question = st.session_state.question
    if "history" not in st.session_state:
        st.session_state.history = []
    if "show_metadata_context" not in st.session_state:
        st.session_state.show_metadata_context = False


def _render_header() -> None:
    agent: PortfolioAgent = st.session_state.agent
    db_status = "ready" if DEFAULT_DB_PATH.exists() else "missing"
    gemini_class = "good" if agent.enable_llm else "warn"
    gemini_status = "Gemini on" if agent.enable_llm else "Gemini off"

    st.markdown(
        f"""
        <div class="app-header">
            <h1 class="app-title">Portfolio Analytics Agent</h1>
            <div class="status-row">
                <span class="status-pill good">Database {db_status}</span>
                <span class="status-pill {gemini_class}">{gemini_status}</span>
                <span class="status-pill">SQLite</span>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _render_overview_metrics() -> None:
    overview = _database_overview(DEFAULT_DB_PATH)
    cols = st.columns(5)
    cols[0].metric("Portfolios", overview["portfolio_count"])
    cols[1].metric("Active", overview["active_portfolio_count"])
    cols[2].metric("Holdings", overview["holding_count"])
    cols[3].metric("Securities", overview["security_count"])
    cols[4].metric("AUM", _format_currency_compact(overview["total_aum"]))


def _render_sidebar() -> None:
    agent: PortfolioAgent = st.session_state.agent
    cache_stats = agent.cache_info()

    st.subheader("Workspace")
    st.markdown(
        f"""
        <div class="sidebar-note">
            <strong>{DEFAULT_DB_PATH.name}</strong><br>
            Gemini: {'on' if agent.enable_llm else 'off'}
        </div>
        """,
        unsafe_allow_html=True,
    )

    metric_cols = st.columns(3)
    metric_cols[0].metric("Cache", cache_stats["size"])
    metric_cols[1].metric("Hits", cache_stats["hits"])
    metric_cols[2].metric("Misses", cache_stats["misses"])

    st.divider()
    st.checkbox("Show metadata context", key="show_metadata_context")

    if st.button("Clear cache", width="stretch"):
        agent.clear_cache()
        st.rerun()

    if st.button("Rebuild database", width="stretch"):
        load_database(DEFAULT_DB_PATH)
        st.cache_data.clear()
        st.session_state.agent = PortfolioAgent(DEFAULT_DB_PATH, ensure_db=False)
        st.session_state.history = []
        st.rerun()


def _render_ask_tab() -> None:
    question_col, history_col = st.columns([0.68, 0.32], gap="large")

    with question_col:
        with st.container(border=True):
            st.subheader("Ask")
            selected_question = st.selectbox(
                "Examples",
                EXAMPLE_QUESTIONS,
                index=EXAMPLE_QUESTIONS.index(st.session_state.question)
                if st.session_state.question in EXAMPLE_QUESTIONS
                else 0,
            )
            if selected_question != st.session_state.last_selected_question:
                st.session_state.question = selected_question
                st.session_state.last_selected_question = selected_question

            with st.form("question_form", clear_on_submit=False):
                question = st.text_area("Question", key="question", height=92)
                submitted = st.form_submit_button("Run", width="stretch")

    with history_col:
        with st.container(border=True):
            st.subheader("Session")
            cache_stats = st.session_state.agent.cache_info()
            session_cols = st.columns(2)
            session_cols[0].metric("Asked", len(st.session_state.history))
            session_cols[1].metric("Cache hits", cache_stats["hits"])
            if st.session_state.history:
                recent = pd.DataFrame(
                    [
                        {
                            "Tool": item.get("tool_name", "-"),
                            "Question": item.get("question", ""),
                        }
                        for item in reversed(st.session_state.history[-5:])
                    ]
                )
                st.dataframe(recent, width="stretch", hide_index=True)

    if submitted:
        _ask_agent(question)

    if st.session_state.history:
        latest = st.session_state.history[-1]
        _render_agent_response(latest)

        with st.expander("Session history", expanded=False):
            for item in reversed(st.session_state.history[:-1]):
                st.markdown(f"**{item['question']}**")
                st.write(item["answer"])


def _ask_agent(question: str) -> None:
    if not question.strip():
        st.error("Please enter a question or choose an example.")
        return

    try:
        response = st.session_state.agent.answer_question(question)
        st.session_state.history.append(response)
    except Exception as exc:
        st.error(str(exc))


def _render_agent_response(response: dict[str, Any]) -> None:
    stats = response.get("cache_stats", {})
    sql_performance = _sql_performance_from_response(response)
    st.subheader("Latest Answer")
    top_cols = st.columns(5)
    top_cols[0].metric("Tool", response.get("tool_name", "unknown"))
    top_cols[1].metric("Cache", "hit" if response.get("cache_hit") else "miss")
    top_cols[2].metric("Cache size", stats.get("size", 0))
    top_cols[3].metric("Rows", response.get("data", {}).get("row_count", "-"))
    top_cols[4].metric("SQL ms", _format_ms(sql_performance.get("execution_time_ms")))

    st.markdown(
        f'<div class="answer-box">{html.escape(response["answer"])}</div>',
        unsafe_allow_html=True,
    )

    if response.get("tool_name") == "sql_query":
        _render_sql_response(response)
    elif response.get("tool_name") == "exposure_calculator":
        _render_exposure_response(response)
    elif response.get("tool_name") == "hybrid":
        _render_hybrid_response(response)

    if st.session_state.get("show_metadata_context"):
        _render_metadata_context(response["question"])


def _render_sql_response(response: dict[str, Any]) -> None:
    data = response.get("data", {})
    rows = data.get("rows", [])
    columns = data.get("columns", [])

    if response.get("sql"):
        st.subheader("SQL")
        st.code(response["sql"].strip(), language="sql")

    if rows:
        st.subheader("Results")
        st.dataframe(pd.DataFrame(rows, columns=columns), width="stretch", hide_index=True)

    _render_sql_performance(data.get("performance", {}))


def _render_exposure_response(response: dict[str, Any]) -> None:
    exposures = response.get("data", {}).get("exposures", [])
    _render_exposure_table(exposures)


def _render_exposure_table(exposures: list[dict[str, Any]]) -> None:
    if not exposures:
        return

    exposure_df = pd.DataFrame(exposures)
    display_df = exposure_df.rename(
        columns={
            "sector": "Sector",
            "weight": "Weight",
            "percentage": "Percentage",
        }
    )

    st.subheader("Exposure Breakdown")
    table_col, chart_col = st.columns([0.42, 0.58], gap="large")
    table_col.dataframe(display_df, width="stretch", hide_index=True)
    chart_col.bar_chart(display_df.set_index("Sector")["Percentage"], height=320)


def _render_hybrid_response(response: dict[str, Any]) -> None:
    data = response.get("data", {})
    exposure_data = data.get("exposure", {})
    holdings_data = data.get("holdings", {})

    _render_exposure_table(exposure_data.get("exposures", []))

    if response.get("sql"):
        st.subheader("Holdings SQL")
        st.code(response["sql"].strip(), language="sql")

    rows = holdings_data.get("rows", [])
    columns = holdings_data.get("columns", [])
    if rows:
        st.subheader("Top Holdings")
        st.dataframe(pd.DataFrame(rows, columns=columns), width="stretch", hide_index=True)

    _render_sql_performance(holdings_data.get("performance", {}))


def _render_evaluation_tab() -> None:
    st.subheader("Ground Truth Evaluation")

    eval_cols = st.columns(2)
    if eval_cols[0].button("Run required evaluation", width="stretch"):
        results = evaluate_questions(DEFAULT_DB_PATH, GROUND_TRUTH_PATH)
        st.session_state.evaluation_results = results

    if eval_cols[1].button("Run required + hybrid evaluation", width="stretch"):
        results = [
            *evaluate_questions(DEFAULT_DB_PATH, GROUND_TRUTH_PATH),
            *evaluate_questions(DEFAULT_DB_PATH, HYBRID_GROUND_TRUTH_PATH),
        ]
        st.session_state.evaluation_results = results

    results = st.session_state.get("evaluation_results")
    if not results:
        return

    passed = sum(1 for item in results if item["passed"])
    total = len(results)
    performance_totals = _evaluation_performance_totals(results)
    eval_cols = st.columns(5)
    eval_cols[0].metric("Passed", passed)
    eval_cols[1].metric("Total", total)
    eval_cols[2].metric("Accuracy", f"{(passed / total) * 100:.1f}%" if total else "0.0%")
    eval_cols[3].metric("SQL ms", _format_ms(performance_totals["sql_execution_time_ms"]))
    eval_cols[4].metric("Avg score", f"{performance_totals['average_efficiency_score']:.1f}")

    table = _evaluation_table(results)
    st.dataframe(
        table[
            [
                "id",
                "status",
                "type",
                "tool_name",
                "agent_ms",
                "sql_ms",
                "full_scans",
                "index_uses",
                "temp_btrees",
                "score",
                "question",
                "answer",
            ]
        ],
        width="stretch",
        hide_index=True,
    )


def _render_data_tab() -> None:
    st.subheader("Database")

    control_cols = st.columns([0.45, 0.25, 0.30])
    table_name = control_cols[0].selectbox("Table", TABLES)
    limit = control_cols[1].slider("Rows", min_value=10, max_value=500, value=100, step=10)
    filter_text = control_cols[2].text_input("Filter")

    data = _read_table(DEFAULT_DB_PATH, table_name, limit)
    if filter_text.strip():
        data = _filter_dataframe(data, filter_text.strip())

    data_cols = st.columns(3)
    data_cols[0].metric("Table", table_name)
    data_cols[1].metric("Rows", len(data))
    data_cols[2].metric("Columns", len(data.columns))

    st.dataframe(data, width="stretch", hide_index=True)


def _sql_performance_from_response(response: dict[str, Any]) -> dict[str, Any]:
    if response.get("tool_name") == "sql_query":
        return response.get("data", {}).get("performance", {})

    if response.get("tool_name") == "hybrid":
        return response.get("data", {}).get("holdings", {}).get("performance", {})

    return {}


def _render_sql_performance(performance: dict[str, Any]) -> None:
    if not performance:
        return

    summary = performance.get("plan_summary", {})
    st.subheader("Query Performance")
    cols = st.columns(5)
    cols[0].metric("SQL ms", _format_ms(performance.get("execution_time_ms")))
    cols[1].metric("Plan steps", summary.get("plan_steps", 0))
    cols[2].metric("Full scans", summary.get("full_scan_count", 0))
    cols[3].metric("Index uses", summary.get("index_usage_count", 0))
    cols[4].metric("Temp B-trees", summary.get("temp_btree_count", 0))

    query_plan = performance.get("query_plan", [])
    if query_plan:
        with st.expander("Query plan", expanded=False):
            st.dataframe(pd.DataFrame(query_plan), width="stretch", hide_index=True)


def _render_metadata_context(question: str) -> None:
    context = st.session_state.agent.retrieve_metadata_context(question)
    with st.expander("Retrieved metadata context", expanded=False):
        docs = context.get("documents", [])
        if docs:
            metadata_table = pd.DataFrame(
                [
                    {
                        "Title": document["title"],
                        "Kind": document["kind"],
                        "Table": document.get("table_name"),
                        "Score": document["score"],
                    }
                    for document in docs
                ]
            )
            st.dataframe(metadata_table, width="stretch", hide_index=True)
        st.code(context.get("formatted_context", ""), language="text")


def _evaluation_table(results: list[dict[str, Any]]) -> pd.DataFrame:
    rows = []
    for result in results:
        performance = result.get("performance", {})
        rows.append(
            {
                "id": result["id"],
                "status": "PASS" if result["passed"] else "FAIL",
                "type": result["type"],
                "tool_name": result.get("tool_name"),
                "agent_ms": performance.get("agent_response_time_ms", 0.0),
                "sql_ms": performance.get("sql_execution_time_ms", 0.0),
                "full_scans": performance.get("full_scan_count", 0),
                "index_uses": performance.get("index_usage_count", 0),
                "temp_btrees": performance.get("temp_btree_count", 0),
                "score": performance.get("efficiency_score", 0),
                "question": result["question"],
                "answer": result.get("answer"),
            }
        )
    return pd.DataFrame(rows)


def _evaluation_performance_totals(results: list[dict[str, Any]]) -> dict[str, float]:
    if not results:
        return {
            "sql_execution_time_ms": 0.0,
            "average_efficiency_score": 0.0,
        }

    performance = [result.get("performance", {}) for result in results]
    return {
        "sql_execution_time_ms": round(
            sum(float(item.get("sql_execution_time_ms", 0.0)) for item in performance),
            3,
        ),
        "average_efficiency_score": round(
            sum(float(item.get("efficiency_score", 0.0)) for item in performance) / len(performance),
            1,
        ),
    }


def _format_ms(value: Any) -> str:
    if value in {None, ""}:
        return "-"
    return f"{float(value):.3f}"


def _format_currency_compact(value: float) -> str:
    if abs(value) >= 1_000_000:
        return f"${value / 1_000_000:.1f}M"
    if abs(value) >= 1_000:
        return f"${value / 1_000:.1f}K"
    return f"${value:.0f}"


def _filter_dataframe(data: pd.DataFrame, filter_text: str) -> pd.DataFrame:
    if data.empty:
        return data

    text = filter_text.lower()
    mask = data.astype(str).apply(lambda column: column.str.lower().str.contains(text, na=False)).any(axis=1)
    return data[mask]


@st.cache_data(show_spinner=False)
def _database_overview(db_path: Path) -> dict[str, float | int]:
    with sqlite3.connect(db_path) as conn:
        portfolio_count = conn.execute("SELECT COUNT(*) FROM portfolios").fetchone()[0]
        active_portfolio_count = conn.execute("SELECT COUNT(*) FROM portfolios WHERE status = 'Active'").fetchone()[0]
        holding_count = conn.execute("SELECT COUNT(*) FROM holdings").fetchone()[0]
        security_count = conn.execute("SELECT COUNT(*) FROM securities").fetchone()[0]
        total_aum = conn.execute("SELECT COALESCE(SUM(total_aum), 0) FROM portfolios").fetchone()[0]

    return {
        "portfolio_count": int(portfolio_count),
        "active_portfolio_count": int(active_portfolio_count),
        "holding_count": int(holding_count),
        "security_count": int(security_count),
        "total_aum": float(total_aum),
    }


@st.cache_data(show_spinner=False)
def _read_table(db_path: Path, table_name: str, limit: int) -> pd.DataFrame:
    if table_name not in TABLES:
        raise ValueError("Unsupported table")

    with sqlite3.connect(db_path) as conn:
        return pd.read_sql_query(f"SELECT * FROM {table_name} LIMIT ?", conn, params=(limit,))


if __name__ == "__main__":
    main()
