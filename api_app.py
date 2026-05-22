"""FastAPI REST API for the portfolio analytics agent."""

from __future__ import annotations

import asyncio
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from db_setup import DEFAULT_DB_PATH, load_database
from evaluate_agent import (
    GROUND_TRUTH_PATH,
    HYBRID_GROUND_TRUTH_PATH,
    evaluate_questions,
    summarize_performance,
)
from portfolio_agent import PortfolioAgent


TABLES = {
    "portfolios",
    "holdings",
    "securities",
    "sectors",
    "benchmarks",
    "transactions",
    "historical_prices",
    "portfolio_performance",
    "risk_metrics",
}


class AskRequest(BaseModel):
    question: str = Field(..., min_length=1, description="Natural-language portfolio question.")
    enable_llm: bool | None = Field(
        default=None,
        description="Override Gemini fallback. Null means enable only when GEMINI_API_KEY is configured.",
    )
    include_debug: bool = Field(
        default=True,
        description="Include generated SQL, parameters, cache stats, and performance metadata when available.",
    )
    include_metadata_context: bool = Field(
        default=False,
        description="Include retrieved schema metadata used for RAG-style text-to-SQL context.",
    )


class AskResponse(BaseModel):
    question: str
    tool_name: str
    answer: str
    data: dict[str, Any]
    sql: str | None = None
    params: list[Any] = Field(default_factory=list)
    sql_source: str | None = None
    cache_hit: bool = False
    cache_stats: dict[str, Any] = Field(default_factory=dict)
    metadata_context: dict[str, Any] | None = None


class BatchAskRequest(BaseModel):
    questions: list[str] = Field(..., min_length=1, max_length=25)
    enable_llm: bool | None = None
    include_debug: bool = True
    include_metadata_context: bool = False
    max_concurrency: int = Field(default=5, ge=1, le=10)


class BatchAskResponse(BaseModel):
    count: int
    results: list[dict[str, Any]]


class EvaluateRequest(BaseModel):
    include_hybrid: bool = False
    performance: bool = True


class EvaluateResponse(BaseModel):
    passed: int
    total: int
    accuracy: float
    performance_totals: dict[str, Any] | None = None
    results: list[dict[str, Any]]


class MetadataContextRequest(BaseModel):
    question: str = Field(..., min_length=1)
    top_k: int = Field(default=6, ge=1, le=12)


class MetadataContextResponse(BaseModel):
    question: str
    documents: list[dict[str, Any]]
    formatted_context: str


class TableResponse(BaseModel):
    table: str
    limit: int
    offset: int
    row_count: int
    rows: list[dict[str, Any]]


class HealthResponse(BaseModel):
    status: Literal["ok"]
    database_path: str
    database_exists: bool


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    if not DEFAULT_DB_PATH.exists():
        await run_in_threadpool(load_database, DEFAULT_DB_PATH)
    yield


app = FastAPI(
    title="Portfolio Analytics Agent API",
    version="1.0.0",
    description="REST API for SQL, exposure, hybrid, evaluation, and portfolio data queries.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(
        status="ok",
        database_path=str(DEFAULT_DB_PATH),
        database_exists=DEFAULT_DB_PATH.exists(),
    )


@app.post("/ask", response_model=AskResponse)
async def ask(request: AskRequest) -> AskResponse:
    response = await _answer_question(
        question=request.question,
        enable_llm=request.enable_llm,
        include_debug=request.include_debug,
        include_metadata_context=request.include_metadata_context,
    )
    return AskResponse(**response)


@app.post("/batch_ask", response_model=BatchAskResponse)
async def batch_ask(request: BatchAskRequest) -> BatchAskResponse:
    semaphore = asyncio.Semaphore(request.max_concurrency)

    async def answer_with_limit(question: str) -> dict[str, Any]:
        async with semaphore:
            try:
                return await _answer_question(
                    question=question,
                    enable_llm=request.enable_llm,
                    include_debug=request.include_debug,
                    include_metadata_context=request.include_metadata_context,
                )
            except HTTPException as exc:
                return {
                    "question": question,
                    "tool_name": "error",
                    "answer": str(exc.detail),
                    "data": {},
                    "error": True,
                }

    results = await asyncio.gather(*(answer_with_limit(question) for question in request.questions))
    return BatchAskResponse(count=len(results), results=results)


@app.post("/metadata_context", response_model=MetadataContextResponse)
async def metadata_context(request: MetadataContextRequest) -> MetadataContextResponse:
    def retrieve() -> dict[str, Any]:
        agent = PortfolioAgent(db_path=DEFAULT_DB_PATH, ensure_db=True, cache_enabled=False, enable_llm=False)
        return agent.retrieve_metadata_context(request.question, top_k=request.top_k)

    context = await run_in_threadpool(retrieve)
    return MetadataContextResponse(**context)


@app.post("/evaluate", response_model=EvaluateResponse)
async def evaluate(request: EvaluateRequest) -> EvaluateResponse:
    def run_evaluation() -> list[dict[str, Any]]:
        results = evaluate_questions(DEFAULT_DB_PATH, GROUND_TRUTH_PATH)
        if request.include_hybrid:
            results.extend(evaluate_questions(DEFAULT_DB_PATH, HYBRID_GROUND_TRUTH_PATH))
        return results

    results = await run_in_threadpool(run_evaluation)
    passed = sum(1 for result in results if result["passed"])
    total = len(results)
    performance_totals = summarize_performance(results) if request.performance else None

    return EvaluateResponse(
        passed=passed,
        total=total,
        accuracy=round((passed / total) * 100, 1) if total else 0.0,
        performance_totals=performance_totals,
        results=results,
    )


@app.get("/portfolios")
async def portfolios() -> dict[str, Any]:
    rows = await _read_rows(
        """
        SELECT
            portfolio_id,
            portfolio_name,
            target_risk_level,
            total_aum,
            strategy_type,
            status
        FROM portfolios
        ORDER BY portfolio_id;
        """,
        (),
    )
    return {"count": len(rows), "portfolios": rows}


@app.get("/tables/{table_name}", response_model=TableResponse)
async def table_rows(
    table_name: str,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> TableResponse:
    if table_name not in TABLES:
        raise HTTPException(status_code=404, detail=f"Unknown table: {table_name}")

    rows = await _read_rows(
        f"SELECT * FROM {table_name} LIMIT ? OFFSET ?",
        (limit, offset),
    )
    return TableResponse(
        table=table_name,
        limit=limit,
        offset=offset,
        row_count=len(rows),
        rows=rows,
    )


@app.post("/admin/rebuild_database")
async def rebuild_database() -> dict[str, Any]:
    counts = await run_in_threadpool(load_database, DEFAULT_DB_PATH)
    return {"status": "rebuilt", "database_path": str(DEFAULT_DB_PATH), "loaded_counts": counts}


async def _answer_question(
    question: str,
    enable_llm: bool | None,
    include_debug: bool,
    include_metadata_context: bool,
) -> dict[str, Any]:
    def run_agent() -> dict[str, Any]:
        agent = PortfolioAgent(
            db_path=DEFAULT_DB_PATH,
            ensure_db=True,
            enable_llm=enable_llm,
            cache_enabled=False,
        )
        return agent.answer_question(question)

    try:
        response = await run_in_threadpool(run_agent)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if include_debug:
        if include_metadata_context:
            agent = PortfolioAgent(
                db_path=DEFAULT_DB_PATH,
                ensure_db=True,
                enable_llm=False,
                cache_enabled=False,
            )
            response["metadata_context"] = agent.retrieve_metadata_context(question)
        return response

    public_response = {
        "question": response["question"],
        "tool_name": response["tool_name"],
        "answer": response["answer"],
        "data": response["data"],
    }
    if include_metadata_context:
        agent = PortfolioAgent(
            db_path=DEFAULT_DB_PATH,
            ensure_db=True,
            enable_llm=False,
            cache_enabled=False,
        )
        public_response["metadata_context"] = agent.retrieve_metadata_context(question)
    return public_response


async def _read_rows(sql: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
    def read() -> list[dict[str, Any]]:
        if not DEFAULT_DB_PATH.exists():
            load_database(DEFAULT_DB_PATH)
        with sqlite3.connect(DEFAULT_DB_PATH) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(row) for row in conn.execute(sql, params).fetchall()]

    return await run_in_threadpool(read)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("api_app:app", host="127.0.0.1", port=8000, reload=False)
