"""Lightweight schema metadata retrieval for portfolio text-to-SQL context."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from db_setup import DEFAULT_DB_PATH


TABLE_DESCRIPTIONS = {
    "portfolios": "Portfolio master data including names, target risk levels, AUM, strategy, benchmark, and status.",
    "holdings": "Current portfolio positions with security quantities, weights, purchase prices, and cost basis.",
    "securities": "Security master data including ticker symbols, company names, asset types, sectors, prices, and bond details.",
    "sectors": "Sector taxonomy used to classify equity securities.",
    "benchmarks": "Benchmark index metadata for portfolio comparison.",
    "transactions": "Buy and sell activity for portfolios and securities.",
    "historical_prices": "Daily historical prices and volumes for securities.",
    "portfolio_performance": "Portfolio NAV, returns, volatility, Sharpe ratio, and drawdown history.",
    "risk_metrics": "Portfolio VaR, beta, correlation, tracking error, information ratio, and Sortino ratio.",
}

DOMAIN_ALIASES = {
    "aum": {"assets", "asset", "under", "management", "total_aum"},
    "portfolio": {"portfolio", "portfolios", "fund", "funds", "strategy", "risk", "active", "status"},
    "holding": {"holding", "holdings", "position", "positions", "weight", "weights", "cost", "basis"},
    "security": {"security", "securities", "stock", "bond", "ticker", "symbol", "company", "price"},
    "sector": {"sector", "sectors", "industry", "exposure", "breakdown", "technology", "energy", "healthcare"},
    "performance": {"performance", "return", "returns", "nav", "volatility", "sharpe", "drawdown"},
    "risk": {"risk", "var", "cvar", "beta", "correlation", "tracking", "sortino"},
    "transaction": {"transaction", "transactions", "buy", "sell", "purchase", "fees"},
    "benchmark": {"benchmark", "index", "sp500", "qqq", "agg"},
}


@dataclass(frozen=True)
class MetadataDocument:
    doc_id: str
    title: str
    kind: str
    table_name: str | None
    content: str
    keywords: set[str]

    def to_dict(self, score: float) -> dict[str, Any]:
        return {
            "doc_id": self.doc_id,
            "title": self.title,
            "kind": self.kind,
            "table_name": self.table_name,
            "score": round(score, 3),
            "content": self.content,
        }


class MetadataRetriever:
    """Retrieve relevant database metadata for a natural-language question."""

    def __init__(self, db_path: str | Path = DEFAULT_DB_PATH):
        self.db_path = Path(db_path)
        self._documents: list[MetadataDocument] | None = None

    def retrieve(self, question: str, top_k: int = 6) -> list[dict[str, Any]]:
        documents = self._build_documents()
        query_terms = _expand_query_terms(_tokenize(question))

        scored: list[tuple[float, MetadataDocument]] = []
        for document in documents:
            score = self._score_document(question, query_terms, document)
            if score > 0:
                scored.append((score, document))

        scored.sort(key=lambda item: (-item[0], item[1].doc_id))
        return [document.to_dict(score) for score, document in scored[:top_k]]

    def format_context(self, question: str, top_k: int = 6) -> str:
        results = self.retrieve(question, top_k=top_k)
        if not results:
            return "No highly relevant metadata was retrieved."

        lines = ["Retrieved database metadata:"]
        for index, result in enumerate(results, start=1):
            lines.append(f"\n[{index}] {result['title']} ({result['kind']}, score={result['score']})")
            lines.append(result["content"])
        return "\n".join(lines)

    def clear_cache(self) -> None:
        self._documents = None

    def _build_documents(self) -> list[MetadataDocument]:
        if self._documents is not None:
            return self._documents

        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            table_names = [
                str(row["name"])
                for row in conn.execute(
                    """
                    SELECT name
                    FROM sqlite_master
                    WHERE type = 'table'
                      AND name NOT LIKE 'sqlite_%'
                    ORDER BY name;
                    """
                ).fetchall()
            ]

            documents = [self._table_document(conn, table_name) for table_name in table_names]
            documents.append(self._relationship_document(conn, table_names))

        self._documents = documents
        return documents

    def _table_document(self, conn: sqlite3.Connection, table_name: str) -> MetadataDocument:
        columns = [dict(row) for row in conn.execute(f"PRAGMA table_info({_quote_literal(table_name)})").fetchall()]
        foreign_keys = [dict(row) for row in conn.execute(f"PRAGMA foreign_key_list({_quote_literal(table_name)})").fetchall()]
        indexes = [dict(row) for row in conn.execute(f"PRAGMA index_list({_quote_literal(table_name)})").fetchall()]
        sample_values = self._sample_values(conn, table_name, columns)

        column_text = ", ".join(
            f"{column['name']} {column['type']}".strip()
            + (" primary_key" if column.get("pk") else "")
            for column in columns
        )
        fk_text = "; ".join(
            f"{table_name}.{fk['from']} -> {fk['table']}.{fk['to']}"
            for fk in foreign_keys
        ) or "none"
        index_text = ", ".join(str(index["name"]) for index in indexes) or "none"
        sample_text = "; ".join(f"{column}: {', '.join(values)}" for column, values in sample_values.items()) or "none"
        description = TABLE_DESCRIPTIONS.get(table_name, f"Database table named {table_name}.")

        content = (
            f"Table: {table_name}\n"
            f"Description: {description}\n"
            f"Columns: {column_text}\n"
            f"Foreign keys: {fk_text}\n"
            f"Indexes: {index_text}\n"
            f"Sample values: {sample_text}"
        )
        keywords = _expand_query_terms(
            _tokenize(" ".join([table_name, description, column_text, fk_text, sample_text]))
        )
        return MetadataDocument(
            doc_id=f"table:{table_name}",
            title=f"Table {table_name}",
            kind="table",
            table_name=table_name,
            content=content,
            keywords=keywords,
        )

    def _relationship_document(self, conn: sqlite3.Connection, table_names: list[str]) -> MetadataDocument:
        edges: list[str] = []
        for table_name in table_names:
            foreign_keys = [dict(row) for row in conn.execute(f"PRAGMA foreign_key_list({_quote_literal(table_name)})").fetchall()]
            for fk in foreign_keys:
                edges.append(f"{table_name}.{fk['from']} -> {fk['table']}.{fk['to']}")

        content = (
            "Foreign-key graph for joining portfolio tables:\n"
            + ("\n".join(f"- {edge}" for edge in edges) if edges else "No foreign keys found.")
        )
        keywords = _expand_query_terms(_tokenize("relationships graph join joins foreign keys " + " ".join(edges)))
        return MetadataDocument(
            doc_id="graph:relationships",
            title="Table Relationship Graph",
            kind="graph",
            table_name=None,
            content=content,
            keywords=keywords,
        )

    def _sample_values(
        self,
        conn: sqlite3.Connection,
        table_name: str,
        columns: list[dict[str, Any]],
    ) -> dict[str, list[str]]:
        sample_values: dict[str, list[str]] = {}
        for column in columns:
            column_name = str(column["name"])
            column_type = str(column["type"] or "").upper()
            if not _should_sample_column(column_name, column_type):
                continue

            sql = (
                f"SELECT DISTINCT {_quote_identifier(column_name)} AS value "
                f"FROM {_quote_identifier(table_name)} "
                f"WHERE {_quote_identifier(column_name)} IS NOT NULL "
                f"LIMIT 8"
            )
            values = [
                str(row["value"])
                for row in conn.execute(sql).fetchall()
                if row["value"] not in {"", None}
            ]
            if values:
                sample_values[column_name] = values
        return sample_values

    @staticmethod
    def _score_document(question: str, query_terms: set[str], document: MetadataDocument) -> float:
        score = 0.0
        overlap = query_terms.intersection(document.keywords)
        score += len(overlap) * 2.0

        normalized_question = _normalize(question)
        if document.table_name and _normalize(document.table_name) in normalized_question:
            score += 8.0

        for term in query_terms:
            if term and term in _normalize(document.content):
                score += 0.4

        if document.kind == "graph" and {"join", "joins", "relationship", "relationships", "between"}.intersection(query_terms):
            score += 4.0

        return score


def _should_sample_column(column_name: str, column_type: str) -> bool:
    lowered = column_name.lower()
    if any(token in lowered for token in ("name", "symbol", "type", "status", "level", "sector", "country", "exchange")):
        return True
    return "TEXT" in column_type


def _expand_query_terms(tokens: set[str]) -> set[str]:
    expanded = set(tokens)
    for alias, related_terms in DOMAIN_ALIASES.items():
        if alias in expanded or expanded.intersection(related_terms):
            expanded.add(alias)
            expanded.update(related_terms)
    return expanded


def _tokenize(text: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-zA-Z0-9_]+", text.lower())
        if len(token) > 1 and token not in {"the", "and", "for", "with", "that", "this", "show", "what", "are"}
    }


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9_]+", " ", text.lower())).strip()


def _quote_identifier(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _quote_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"
