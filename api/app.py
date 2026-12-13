"""FastAPI backend: REST routes for the dashboard, plus the triggers that start the agents."""
import asyncio
import io
import logging
import os
from contextlib import asynccontextmanager

import pandas as pd
from fastapi import FastAPI, File, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import inspect, select, text

import config  # noqa: F401  (reads .env first, before the agents read their settings)
import agents
import memory
import monitor
import tools
from db import Alert, Base, PurchaseDraft, Sale, SessionLocal, StockItem, engine

log = logging.getLogger("uvicorn.error")
MONITOR_INTERVAL_MINUTES = int(os.getenv("MONITOR_INTERVAL_MINUTES", "60"))   # 0 turns the schedule off


def ensure_schema():
    """Create tables, and add columns that older databases from earlier versions do not have yet."""
    Base.metadata.create_all(bind=engine)
    columns = [c["name"] for c in inspect(engine).get_columns("purchase_drafts")]
    if "created_by" not in columns:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE purchase_drafts ADD COLUMN created_by VARCHAR DEFAULT 'user'"))


def run_monitoring(trigger):
    """Trigger for the Monitoring Agent (schedule, inventory event or manual check). Logged in shared memory."""
    with SessionLocal() as db:
        result = monitor.run_stock_check(db, auto_draft=monitor.AUTO_DRAFT)
        steps = [{"agent": "Monitoring Agent", "action": "checks stock", "detail": f"{result['products_checked']} products"}]
        steps += [{"agent": "Monitoring Agent", "action": "raises alert", "detail": m} for m in result["at_risk"]]
        if result["drafts_prepared"]:
            steps.append({"agent": "Procurement Agent", "action": "prepares drafts", "detail": ", ".join(result["drafts_prepared"])})
        summary = (f"{len(result['at_risk'])} product(s) at risk, {result['new_alerts']} new alert(s)"
                   + (f", drafts waiting for approval: {', '.join(result['drafts_prepared'])}" if result["drafts_prepared"] else ""))
        memory.log_run(db, trigger, "Check stock levels and raise alerts", steps, summary, "monitoring rules")
        return {**result, "summary": summary}


async def monitoring_schedule():
    while True:
        await asyncio.sleep(MONITOR_INTERVAL_MINUTES * 60)
        try:
            await asyncio.to_thread(run_monitoring, "schedule")
        except Exception as exc:
            log.warning("Scheduled stock check failed: %s", exc)


@asynccontextmanager
async def lifespan(app):
    # runs once when the server starts
    ensure_schema()
    if os.getenv("SEED_SAMPLE_DATA", "true").lower() in ("1", "true", "yes"):
        from seed import seed
        seed()   # only adds data when the stock table is empty
    run_monitoring("startup check")
    task = asyncio.create_task(monitoring_schedule()) if MONITOR_INTERVAL_MINUTES > 0 else None
    yield
    if task:
        task.cancel()


app = FastAPI(title="GenAI Inventory Assistant API", version="3.0.0", lifespan=lifespan)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/api/status")
def status():
    """Tells the dashboard whether the LLM agents are switched on."""
    return {"llm_enabled": agents.get_client() is not None, "supervisor_model": agents.MODEL,
            "worker_model": agents.WORKER_MODEL, "monitor_interval_minutes": MONITOR_INTERVAL_MINUTES}


@app.get("/api/stock")
def get_stock():
    with SessionLocal() as db:
        return [tools.item_dict(i) for i in tools.all_items(db)]


@app.get("/api/forecasts")
def get_forecasts(horizon_days: int = 14):
    if not 1 <= horizon_days <= 56:
        raise HTTPException(400, "horizon_days must be between 1 and 56")
    with SessionLocal() as db:
        result = []
        for item in tools.all_items(db):
            qty, method = tools.forecast_for(db, item.sku, horizon_days)
            result.append({**tools.item_dict(item), "horizon_days": horizon_days, "forecast_quantity": qty, "method": method})
        return result


@app.get("/api/sales")
def get_sales(sku: str | None = None, days: int = 60):
    """Daily units sold over the last `days` days (one product, or all products added together)."""
    if not 1 <= days <= 365:
        raise HTTPException(400, "days must be between 1 and 365")
    with SessionLocal() as db:
        return tools.sales_by_day(db, sku, days)


@app.get("/api/drafts")
def get_drafts():
    with SessionLocal() as db:
        rows = db.scalars(select(PurchaseDraft).order_by(PurchaseDraft.created_at.desc())).all()
        return [{"id": d.id, "sku": d.sku, "item_name": d.item_name, "supplier": d.supplier,
                 "quantity": d.quantity, "explanation": d.explanation, "status": d.status,
                 "created_by": d.created_by, "created_at": d.created_at.isoformat()} for d in rows]


@app.post("/api/reorders/draft")
def create_drafts():
    with SessionLocal() as db:
        created = tools.create_drafts(db, created_by="user")
        return [{"id": d.id, "sku": d.sku, "item_name": d.item_name, "quantity": d.quantity, "status": d.status} for d in created]


@app.post("/api/drafts/{draft_id}/decision")
def decide_draft(draft_id: int, body: dict):
    """Human approval: the only way a draft becomes approved or rejected."""
    decision = body.get("decision")
    if decision not in ("approved", "rejected"):
        raise HTTPException(400, "decision must be approved or rejected")
    with SessionLocal() as db:
        draft = db.get(PurchaseDraft, draft_id)
        if not draft:
            raise HTTPException(404, "Draft not found")
        if draft.status != "pending":
            raise HTTPException(409, "Draft already has a decision")
        draft.status = decision
        db.commit()
        return {"id": draft.id, "status": draft.status}


@app.post("/api/import/stock")
async def import_stock(file: UploadFile = File(...)):
    try:
        data = pd.read_csv(io.BytesIO(await file.read())).fillna("")
        required = {"sku", "name", "on_hand"}
        if not required.issubset(data.columns):
            raise ValueError("Required columns: sku, name, on_hand")
        with SessionLocal() as db:
            for row in data.to_dict("records"):
                item = db.get(StockItem, str(row["sku"])) or StockItem(sku=str(row["sku"]))
                item.name = str(row["name"])
                item.on_hand = int(row["on_hand"])
                item.lead_time_days = int(row.get("lead_time_days") or 5)
                item.safety_stock = int(row.get("safety_stock") or 10)
                item.supplier = str(row.get("supplier") or "Unassigned")
                db.add(item)
            db.commit()
    except Exception as e:
        raise HTTPException(400, str(e)) from e
    check = run_monitoring("inventory event: stock import")     # new stock levels -> Monitoring Agent checks them
    return {"imported": len(data), "monitoring": check["summary"]}


@app.post("/api/import/sales")
async def import_sales(file: UploadFile = File(...)):
    try:
        data = pd.read_csv(io.BytesIO(await file.read()))
        if not {"date", "sku", "quantity"}.issubset(data.columns):
            raise ValueError("Required columns: date, sku, quantity")
        data["date"] = pd.to_datetime(data["date"], errors="raise").dt.date
        data["quantity"] = pd.to_numeric(data["quantity"], errors="raise").astype(int)
        with SessionLocal() as db:
            known = set(db.scalars(select(StockItem.sku)).all())
            if not set(data.sku.astype(str)).issubset(known):
                raise ValueError("Import stock items before their sales history")

            def promoted(value):
                if pd.isna(value):
                    return False
                return str(value).strip().lower() in {"1", "true", "yes", "y"}
            db.add_all([Sale(sku=str(r.sku), day=r.date, quantity=int(r.quantity), promotion=promoted(getattr(r, "promotion", False))) for r in data.itertuples()])
            db.commit()
    except Exception as e:
        raise HTTPException(400, str(e)) from e
    check = run_monitoring("inventory event: sales import")
    return {"imported": len(data), "monitoring": check["summary"]}


@app.get("/api/alerts")
def get_alerts():
    with SessionLocal() as db:
        return monitor.open_alerts(db)


@app.post("/api/alerts/{alert_id}/dismiss")
def dismiss_alert(alert_id: int):
    with SessionLocal() as db:
        alert = db.get(Alert, alert_id)
        if not alert:
            raise HTTPException(404, "Alert not found")
        alert.status = "dismissed"
        db.commit()
        return {"id": alert.id, "status": alert.status}


@app.post("/api/monitor/run")
def monitor_now():
    return run_monitoring("manual check")


@app.get("/api/agent-runs")
def agent_runs(limit: int = 20):
    with SessionLocal() as db:
        return memory.recent_runs(db, min(max(limit, 1), 100))


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    session_id: str = Field(default="default", max_length=64)


@app.post("/api/assistant")
def assistant(body: Question):
    """User trigger: the Supervisor Agent plans, delegates to the specialists and answers."""
    with SessionLocal() as db:
        if not tools.all_items(db):
            return {"answer": "No inventory data is loaded yet. Import a stock CSV to get started.",
                    "agents": [], "steps": [], "engine": "none"}
        return agents.run(db, body.question, body.session_id)
