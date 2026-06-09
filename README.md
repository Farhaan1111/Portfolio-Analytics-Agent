# Portfolio Analytics Agent

AI engineering take-home solution for answering natural-language questions about portfolio data. The project includes a SQLite data loader, safe SQL query tool, sector exposure calculator, command-line agent, evaluator, Streamlit UI, REST API, and local schema metadata retrieval for Gemini text-to-SQL fallback.

## What This Solves

The agent can:

- Answer portfolio questions through SQL.
- Calculate sector exposures for equity holdings only.
- Ignore bond holdings in exposure calculations.
- Route questions to SQL, exposure, or hybrid tool flows.
- Evaluate answers against the supplied ground-truth dataset.
- Expose the same functionality through CLI, Streamlit, and FastAPI.

## Project Structure

```text
.
|-- api_app.py                     # FastAPI REST API
|-- api_smoke_test.py              # API endpoint smoke test
|-- database_schema.sql            # SQLite schema
|-- db_setup.py                    # Database loader
|-- evaluate_agent.py              # Ground-truth evaluator
|-- ground_truth_dataset.json      # Required evaluation questions
|-- hybrid_ground_truth_dataset.json
|-- metadata_retriever.py          # Local schema metadata retriever
|-- portfolio_agent.py             # CLI and agent routing
|-- portfolio_tools.py             # SQL and exposure tools
|-- streamlit_app.py               # Streamlit UI
|-- data/                          # Provided CSV data
`-- tests/                         # Pytest coverage
```

## Requirements Covered

| Requirement | Status |
|---|---:|
| SQL query tool | Done |
| Exposure calculator tool | Done |
| Command-line portfolio agent | Done |
| Ground-truth evaluator | Done |
| Database setup from schema and CSVs | Done |
| Brief documentation | Done |
| Clean code and basic error handling | Done |

## Optional Enhancements Implemented

| Enhancement | Status |
|---|---:|
| Parameterized SQL | Done |
| Read-only SQL validation | Done |
| Database error handling | Done |
| Logging | Done |
| Input validation and user-facing errors | Done |
| In-memory caching | Done |
| Streamlit UI | Done |
| Metadata RAG / GraphRAG-style context retrieval | Done |
| FastAPI REST API | Done |
| Concurrent batch API handling | Done |
| Performance-aware evaluation | Done |
| Hybrid questions using both tools | Done |

## Setup

Install dependencies:

```bash
pip install -r requirements.txt
```

Create the local SQLite database:

```bash
python db_setup.py
```

This creates `portfolio_database.db` from `database_schema.sql` and the CSV files in `data/`.

## Environment Variables

Gemini is optional. The deterministic rules cover the required evaluator, but Gemini fallback can answer additional SQL-style questions.

Create `.env` from the template:

```bash
copy .env.example .env
```

Then fill in:

```text
GEMINI_API_KEY=your_api_key_here
GEMINI_MODEL=gemini-2.5-flash
```

Do not commit `.env`.

## CLI Usage

Ask a required SQL question:

```bash
python portfolio_agent.py "How many portfolios do we have in total?"
```

Ask an exposure question:

```bash
python portfolio_agent.py "What are the sector exposures for the Tech Innovation Fund?"
```

Run in interactive mode:

```bash
python portfolio_agent.py
```

Show generated SQL:

```bash
python portfolio_agent.py --show-sql "Show me the top 5 holdings by cost basis in the Growth Equity Fund"
```

Ask a hybrid question that uses both tools:

```bash
python portfolio_agent.py --show-sql "For the Tech Innovation Fund, show sector exposures and the top 3 holdings by cost basis."
```

Show diagnostics:

```bash
python portfolio_agent.py --show-cache "How many portfolios do we have in total?"
python portfolio_agent.py --show-performance "Show me the top 5 holdings by cost basis in the Growth Equity Fund"
python portfolio_agent.py --show-context "Which portfolios have medium target risk?"
```

## Evaluation

Run required evaluation:

```bash
python evaluate_agent.py
```

Expected:

```text
Accuracy: 10/10 (100.0%)
```

Run required plus optional hybrid evaluation:

```bash
python evaluate_agent.py --include-hybrid
```

Expected:

```text
Combined Accuracy: 12/12 (100.0%)
```

Run performance-aware evaluation:

```bash
python evaluate_agent.py --include-hybrid --performance
```

Export a performance report:

```bash
python evaluate_agent.py --include-hybrid --performance --performance-json performance_report.json
```

## Streamlit UI

Start the UI:

```bash
streamlit run streamlit_app.py
```

Open:

```text
http://localhost:8501
```

The UI includes:

- Dark dashboard layout.
- Question answering.
- SQL result tables.
- Sector exposure tables and charts.
- Required and hybrid evaluation dashboard.
- SQL timing and query-plan metrics.
- Metadata context display.
- Database browser.
- Cache controls.

## REST API

Start the API:

```bash
uvicorn api_app:app --host 127.0.0.1 --port 8000
```

Open API docs:

```text
http://127.0.0.1:8000/docs
```

Endpoints:

- `GET /health`
- `POST /ask`
- `POST /batch_ask`
- `POST /metadata_context`
- `POST /evaluate`
- `GET /portfolios`
- `GET /tables/{table_name}`
- `POST /admin/rebuild_database`

Ask endpoint example in PowerShell:

```powershell
Invoke-RestMethod `
  -Uri "http://127.0.0.1:8000/ask" `
  -Method Post `
  -ContentType "application/json" `
  -Body '{"question":"How many portfolios do we have in total?","enable_llm":false}'
```

Concurrent batch example:

```powershell
Invoke-RestMethod `
  -Uri "http://127.0.0.1:8000/batch_ask" `
  -Method Post `
  -ContentType "application/json" `
  -Body '{"questions":["How many portfolios do we have in total?","What are the sector exposures for the Tech Innovation Fund?"],"enable_llm":false,"max_concurrency":2}'
```

Metadata context example:

```powershell
Invoke-RestMethod `
  -Uri "http://127.0.0.1:8000/metadata_context" `
  -Method Post `
  -ContentType "application/json" `
  -Body '{"question":"Which portfolios have medium target risk?","top_k":4}'
```

Run API smoke tests:

```bash
python api_smoke_test.py
```

## Tests

Run focused unit tests:

```bash
python -m pytest
```

Run the full verification set:

```bash
python evaluate_agent.py --include-hybrid --performance
python api_smoke_test.py
python -c "from streamlit.testing.v1 import AppTest; at = AppTest.from_file('streamlit_app.py').run(timeout=20); print('APP_ERRORS=' + str(len(at.exception)))"
```

## AWS Deployment

For AWS EC2 deployment steps, systemd service files, and Nginx reverse-proxy setup, see:

```text
deployment/aws_ec2_deployment.md
```

The included EC2 templates deploy:

- Streamlit UI at `/`
- FastAPI under `/api/`
- Gemini secrets through `/etc/portfolio-agent.env`
- Private local app ports behind public Nginx

## Design Notes

- The required evaluator is deterministic and does not depend on Gemini.
- Gemini fallback is used only when local rules cannot map a SQL-style question.
- Gemini receives retrieved metadata context from `metadata_retriever.py`, not the entire project.
- SQL execution is read-only and rejects mutating statements.
- Sector exposure uses `holdings.current_weight` and excludes `securities.asset_type = 'Bond'`.
- The REST API creates an agent per request with cache disabled for concurrency safety.

## Submission Notes

Do not submit secrets or generated runtime artifacts:

- `.env`
- `portfolio_database.db`
- `__pycache__/`
- `.pytest_cache/`
- `*.log`
- `performance_report*.json`

If an API key was ever shared, regenerate it in Google AI Studio before final use.
