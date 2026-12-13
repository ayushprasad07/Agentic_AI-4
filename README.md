# GenAI Inventory Assistant

An inventory planner for a small shop, built as a team of AI agents. It imports sales and stock data, forecasts demand, watches stock levels on its own, prepares purchase drafts, and waits for a person to approve every order.

## How the agents work

```
User question / inventory event / scheduled check
        |
Supervisor Agent (LLM)  - understands the goal, plans, delegates, combines the answers
        |
Inventory Agent | Forecasting Agent | Procurement Agent | Monitoring Agent
        |
Shared memory   - conversation history, sales history, previous decisions, agent activity
        |
Human approval  - every purchase draft waits for the manager
```

- Each agent is an LLM with its own tools (Python functions in `api/tools.py`). The model decides which tool to call; the tool calculates the numbers from the database, so answers never contain invented figures.
- Supervisor model: `openai/gpt-oss-120b`. Specialist agents: `openai/gpt-oss-20b`. Both run on Groq.
- Without a `GROQ_API_KEY` (or without internet) a rule-based planner runs the same specialists, so the app keeps working.
- The Monitoring Agent runs after every CSV import, every `MONITOR_INTERVAL_MINUTES`, and on demand. It raises alerts and can prepare drafts; it can never approve them.

## Project layout

| Path | What it is |
|---|---|
| `api/app.py` | FastAPI routes and the three triggers (question, import event, schedule) |
| `api/agents.py` | Supervisor Agent and the four specialist agents |
| `api/tools.py` | Forecast, stock, reorder and decision tools the agents call |
| `api/memory.py` | Shared memory: conversations and agent activity |
| `api/monitor.py` | Monitoring Agent's stock check and alerts |
| `api/db.py` | Database connection and tables |
| `api/seed.py` | Sample data (5 products, 90 days of sales) |
| `dashboard/app.py` | Streamlit dashboard (Overview, Alerts, Approvals, Assistant, Import data) |
| `tests/test_api.py` | 22 tests, including the agents with a fake LLM |
| `docker-compose.yml` | Database + API + dashboard in one command |

## Run it

**With Docker** (recommended):

```bash
# open .env and paste your Groq key after GROQ_API_KEY=
docker compose up --build
```

Dashboard: http://localhost:8501 · API docs: http://localhost:8000/docs

**Without Docker** (Python 3.12):

```bash
python3.12 -m venv .venv
source .venv/bin/activate                 # Windows: .venv\Scripts\activate
pip install -r api/requirements.txt -r dashboard/requirements.txt

# terminal 1
cd api
# (the Groq key is read from the .env file automatically)
python -m uvicorn app:app --host 127.0.0.1 --port 8000

# terminal 2
cd dashboard
python -m streamlit run app.py
```

Without Docker the data is kept in `api/inventory.db` (SQLite).

## Tests

```bash
pip install pytest httpx
python -m pytest tests -v
```

## Deploying

See [DEPLOY.md](DEPLOY.md). Every setting comes from environment variables, so no code changes are needed.

## Import your own data

Upload two CSV files on the Import data page (stock first). Stock: `sku,name,on_hand` plus optional `lead_time_days,safety_stock,supplier`. Sales: `date,sku,quantity` plus optional `promotion`. Dates use `YYYY-MM-DD`. Templates can be downloaded from the page.
