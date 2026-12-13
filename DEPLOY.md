# Deploying GenAI Inventory Assistant

Everything is configured with environment variables. You should not need to change any code.

## What gets deployed

| Service | Built from | Port | Needs |
|---|---|---|---|
| Database | `postgres:16-alpine` image | 5432 | a volume or a managed PostgreSQL |
| API (FastAPI + agents) | `api/Dockerfile`, build context = project root | `$PORT` or 8000 | `DATABASE_URL`, `GROQ_API_KEY` |
| Dashboard (Streamlit) | `dashboard/Dockerfile`, build context = project root | `$PORT` or 8501 | `API_URL` (address of the API) |

Both Dockerfiles copy files using paths like `api/...` and `dashboard/...`, so the build context must be the project root, not the sub-folder.

## Option 1: one machine with Docker (VM, college server, laptop)

```bash
git clone <repo> && cd Agentic_AI
nano .env                     # paste GROQ_API_KEY, change POSTGRES_PASSWORD
                              # (no .env? copy it first: cp .env.example .env)
docker compose up -d --build
```

- Dashboard: `http://<server-ip>:8501`, API docs: `http://<server-ip>:8000/docs`
- Data is kept in the Docker volume `inventory_data`. `docker compose down` keeps it; `docker compose down -v` deletes it.
- Start order is automatic: the API waits for the database health check, the dashboard waits for the API health check.
- To update after a code change: `git pull && docker compose up -d --build`.

## Option 2: a hosting platform that runs Dockerfiles (Render, Railway or similar)

1. Create a PostgreSQL database on the platform and copy its connection URL.
   URLs starting with `postgres://` or `postgresql://` are fine; the app adds the driver name itself.
2. Create a web service for the API:
   - Dockerfile path `api/Dockerfile`, build context `.` (project root)
   - Environment: `DATABASE_URL=<database url>`, `GROQ_API_KEY=<key>`
   - Health check path: `/health`
3. Create a web service for the dashboard:
   - Dockerfile path `dashboard/Dockerfile`, build context `.`
   - Environment: `API_URL=<public or internal URL of the API service>` (no trailing slash)
4. Open the dashboard's URL.

Both images listen on the `$PORT` variable that these platforms set, and fall back to 8000 / 8501.

## Environment variables

| Variable | Used by | Default | Meaning |
|---|---|---|---|
| `DATABASE_URL` | API | SQLite file `inventory.db` | Database connection. Compose builds it from the `POSTGRES_*` values. |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | Compose | inventory / inventory / inventory-local | Database created by Compose. Use letters and numbers in the password. |
| `GROQ_API_KEY` | API | empty | Free key from https://console.groq.com/keys. Empty = offline mode. |
| `GROQ_MODEL` | API | `openai/gpt-oss-120b` | Supervisor Agent model |
| `GROQ_WORKER_MODEL` | API | `openai/gpt-oss-20b` | Model for the four specialist agents |
| `MONITOR_INTERVAL_MINUTES` | API | 60 | Minutes between scheduled stock checks. 0 turns the schedule off. |
| `AUTO_DRAFT` | API | true | Monitoring Agent may prepare purchase drafts (they still need approval) |
| `SEED_SAMPLE_DATA` | API | true | Load sample products and sales when the database is empty. Set `false` for a real shop. |
| `API_URL` | Dashboard | `http://localhost:8000` | Where the dashboard finds the API. Compose sets `http://api:8000`. |
| `API_PORT`, `DASHBOARD_PORT` | Compose | 8000 / 8501 | Ports on the host machine |
| `PORT` | both images | not set | Set by hosting platforms; the app listens on it |

## Checks after deploying

```bash
curl http://<api>/health          # {"status":"ok"}
curl http://<api>/api/status      # llm_enabled should be true when the key is set
```

In the dashboard, the Assistant page should answer "What should I reorder?" and the Alerts page should list recent agent activity.

## Things to know

- Groq retires models from time to time. If answers stop coming from the LLM, check https://console.groq.com/docs/models and change `GROQ_MODEL` / `GROQ_WORKER_MODEL`. The app falls back to offline mode in the meantime.
- Groq's free plan allows about 30 requests a minute per model. One question uses 2 to 6 requests.
- The app has no login. Before putting it on the public internet, put it behind a login (for example the platform's access control or a reverse proxy with basic auth) and HTTPS.
- Tables are created automatically on start, and older databases are upgraded (new columns are added).
