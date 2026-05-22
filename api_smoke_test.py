"""Smoke tests for the FastAPI portfolio API."""

from __future__ import annotations

import asyncio

import httpx

from api_app import app


async def run_smoke_tests() -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        checks = [
            ("GET", "/health", None),
            (
                "POST",
                "/ask",
                {
                    "question": "How many portfolios do we have in total?",
                    "enable_llm": False,
                    "include_metadata_context": True,
                },
            ),
            (
                "POST",
                "/ask",
                {
                    "question": "For the Tech Innovation Fund, show sector exposures and the top 3 holdings by cost basis.",
                    "enable_llm": False,
                },
            ),
            (
                "POST",
                "/batch_ask",
                {
                    "questions": [
                        "How many portfolios do we have in total?",
                        "What are the sector exposures for the Tech Innovation Fund?",
                    ],
                    "enable_llm": False,
                    "max_concurrency": 2,
                },
            ),
            ("POST", "/evaluate", {"include_hybrid": True, "performance": True}),
            ("POST", "/metadata_context", {"question": "Which portfolios have medium target risk?", "top_k": 4}),
            ("GET", "/portfolios", None),
            ("GET", "/tables/holdings?limit=2", None),
        ]

        for method, path, payload in checks:
            response = await _request(client, method, path, payload)
            if response.status_code != 200:
                raise AssertionError(f"{method} {path} failed: {response.status_code} {response.text}")
            print(f"[PASS] {method} {path}")

        evaluation = (await client.post("/evaluate", json={"include_hybrid": True, "performance": True})).json()
        if evaluation["passed"] != 12 or evaluation["total"] != 12:
            raise AssertionError(f"Expected 12/12 evaluation pass, got {evaluation['passed']}/{evaluation['total']}")
        print("[PASS] API evaluation returned 12/12")


async def _request(
    client: httpx.AsyncClient,
    method: str,
    path: str,
    payload: dict | None,
) -> httpx.Response:
    if method == "GET":
        return await client.get(path)
    return await client.post(path, json=payload)


def main() -> int:
    asyncio.run(run_smoke_tests())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
