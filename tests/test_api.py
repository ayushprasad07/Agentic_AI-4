"""Tests for the GenAI Inventory Assistant (API, agents, memory and monitoring).
Run from the project root:  python -m pytest tests -v
Uses a throw-away SQLite database and a fake LLM client, so no internet or API key is needed."""
import json, os, sys, tempfile
from pathlib import Path
from types import SimpleNamespace as NS

DB_FILE = Path(tempfile.gettempdir()) / "inventory_test.db"
DB_FILE.unlink(missing_ok=True)
os.environ.update({"DATABASE_URL": f"sqlite:///{DB_FILE}", "AUTO_DRAFT": "false", "MONITOR_INTERVAL_MINUTES": "0"})
os.environ["GROQ_API_KEY"] = ""   # tests never use a real key, even if .env has one
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "api"))

import pytest
from fastapi.testclient import TestClient
import agents, db, monitor, tools
import app as inventory


@pytest.fixture(scope="module")
def client():
    with TestClient(inventory.app) as c:  # "with" runs the startup code, which loads sample data
        yield c


def csv(text):
    return {"file": ("data.csv", text.encode(), "text/csv")}


# ---------------------------------------------------------------- basic API
def test_health_and_status(client):
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/api/status").json()["llm_enabled"] is False   # no key set in tests


def test_seed_loads_five_products(client):
    stock = client.get("/api/stock").json()
    assert len(stock) == 5 and {"sku", "name", "on_hand", "supplier"} <= stock[0].keys()


def test_forecast_and_sales_validation(client):
    assert client.get("/api/forecasts?horizon_days=0").status_code == 400
    assert client.get("/api/forecasts?horizon_days=57").status_code == 400
    assert all(r["horizon_days"] == 14 for r in client.get("/api/forecasts?horizon_days=14").json())
    assert len(client.get("/api/sales?sku=SKU-400&days=30").json()) == 30
    assert client.get("/api/sales?days=0").status_code == 400


def test_new_item_without_history_forecasts_zero():
    with db.SessionLocal() as s:
        qty, why = tools.forecast_for(s, "NO-SUCH-SKU")
    assert qty == 0 and "No sales history" in why


def test_database_url_accepts_hosting_formats(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgres://user:pw@host:5432/shop")
    assert db.database_url() == "postgresql+psycopg://user:pw@host:5432/shop"
    monkeypatch.setenv("DATABASE_URL", "")
    assert db.database_url() == "sqlite:///./inventory.db"


# ---------------------------------------------------------------- procurement + human approval
def test_reorder_quantity_matches_formula(client):
    drafts = client.post("/api/reorders/draft").json()
    stock = {s["sku"]: s for s in client.get("/api/stock").json()}
    with db.SessionLocal() as s:
        for d in drafts:
            item = stock[d["sku"]]
            demand, _ = tools.forecast_for(s, d["sku"], item["lead_time_days"])
            assert d["quantity"] == demand + item["safety_stock"] - item["on_hand"] > 0


def test_no_duplicate_pending_drafts(client):
    assert client.post("/api/reorders/draft").json() == []


def test_human_approval_rules(client):
    draft_id = next(d["id"] for d in client.get("/api/drafts").json() if d["status"] == "pending")
    url = f"/api/drafts/{draft_id}/decision"
    assert client.post(url, json={"decision": "maybe"}).status_code == 400
    assert client.post(url, json={"decision": "approved"}).json()["status"] == "approved"
    assert client.post(url, json={"decision": "rejected"}).status_code == 409   # decision is final
    assert client.post("/api/drafts/9999/decision", json={"decision": "approved"}).status_code == 404


# ---------------------------------------------------------------- imports + monitoring trigger
def test_import_validation(client):
    assert client.post("/api/import/stock", files=csv("sku,name\nX,Y\n")).status_code == 400
    assert client.post("/api/import/sales", files=csv("date,sku,quantity\n2026-12-01,NOPE,3\n")).status_code == 400


def test_stock_import_triggers_monitoring_agent(client):
    body = client.post("/api/import/stock", files=csv("sku,name,on_hand,safety_stock\nSKU-900,Jaggery 1kg,4,10\n")).json()
    assert body["imported"] == 1 and "at risk" in body["monitoring"]
    alerts = client.get("/api/alerts").json()
    assert any(a["sku"] == "SKU-900" and a["level"] == "critical" for a in alerts)
    runs = client.get("/api/agent-runs").json()
    assert runs[0]["trigger"] == "inventory event: stock import"


def test_alert_dismiss_and_resolve(client):
    alert = next(a for a in client.get("/api/alerts").json() if a["sku"] == "SKU-900")
    assert client.post(f"/api/alerts/{alert['id']}/dismiss").json()["status"] == "dismissed"
    client.post("/api/import/stock", files=csv("sku,name,on_hand,safety_stock\nSKU-900,Jaggery 1kg,4,10\n"))
    reopened = next(a for a in client.get("/api/alerts").json() if a["sku"] == "SKU-900")
    client.post("/api/import/stock", files=csv("sku,name,on_hand,safety_stock\nSKU-900,Jaggery 1kg,50,10\n"))
    assert reopened["id"] not in [a["id"] for a in client.get("/api/alerts").json()]   # resolved when stock is fine


def test_monitoring_can_prepare_drafts_for_approval(client, monkeypatch):
    monkeypatch.setattr(monitor, "AUTO_DRAFT", True)
    client.post("/api/import/stock", files=csv("sku,name,on_hand,lead_time_days,safety_stock\nSKU-901,Rock salt 1kg,2,3,10\n"))
    drafts = client.get("/api/drafts").json()
    salt = next(d for d in drafts if d["sku"] == "SKU-901")
    assert salt["status"] == "pending" and salt["created_by"] == "monitoring agent"


# ---------------------------------------------------------------- offline team (no API key)
@pytest.mark.parametrize("question,prefix,agent", [
    ("What should I reorder?", "Reorder calculations", "Procurement Agent"),
    ("Which products are running low?", "Low stock", "Inventory Agent"),
    ("Show the demand forecast", "14-day forecast", "Forecasting Agent"),
    ("How much stock do we have?", "Current stock", "Inventory Agent"),
    ("Any stock alerts?", "Stock check", "Monitoring Agent"),
    ("Tell me a joke", "I can help", None),
])
def test_offline_planner_routes_to_specialists(client, question, prefix, agent):
    body = client.post("/api/assistant", json={"question": question}).json()
    assert body["answer"].startswith(prefix) and body["engine"] == "rule-based planner (offline)"
    assert body["agents"] == ([agent] if agent else [])


def test_empty_question_rejected(client):
    assert client.post("/api/assistant", json={"question": ""}).status_code == 422


# ---------------------------------------------------------------- LLM multi-agent flow (fake Groq)
class FakeGroq:
    """Behaves like the Groq client.
    Supervisor: delegates to the Procurement Agent, then answers with the agent's reply.
    Procurement Agent: calls get_reorder_suggestions, then reports the first product."""
    def __init__(self):
        self.calls = []
        self.chat = NS(completions=NS(create=self.create))

    @staticmethod
    def tool_call(name, args):
        return NS(choices=[NS(message=NS(content=None, tool_calls=[NS(id=f"call_{name}", function=NS(name=name, arguments=json.dumps(args)))]))])

    @staticmethod
    def text(content):
        return NS(choices=[NS(message=NS(content=content, tool_calls=None))])

    def create(self, **kwargs):
        self.calls.append(kwargs)
        system, last = kwargs["messages"][0]["content"], kwargs["messages"][-1]
        if "Supervisor Agent" in system:
            if last["role"] == "user":
                return self.tool_call("delegate_to_procurement_agent", {"task": "What needs reordering?"})
            return self.text("Supervisor: " + json.loads(last["content"])["reply"])
        if last["role"] == "user":
            return self.tool_call("get_reorder_suggestions", {})
        first = json.loads(last["content"])[0]
        return self.text(f"Order {first['units_to_order']} units of {first['product']}.")


def test_supervisor_delegates_to_specialist_agent(client, monkeypatch):
    fake = FakeGroq()
    monkeypatch.setattr(agents, "get_client", lambda: fake)
    body = client.post("/api/assistant", json={"question": "what do i need to buy?", "session_id": "t1"}).json()
    with db.SessionLocal() as s:
        expected = tools.reorder_needs(s)[0]
    assert body["answer"] == f"Supervisor: Order {expected['quantity']} units of {expected['item'].name}."
    assert body["agents"] == ["Procurement Agent"] and "Groq" in body["engine"]
    actions = [(st["agent"], st["action"]) for st in body["steps"]]
    assert ("Supervisor", "delegates") in actions and ("Procurement Agent", "calls tool") in actions
    models = [c["model"] for c in fake.calls]
    assert models == [agents.MODEL, agents.WORKER_MODEL, agents.WORKER_MODEL, agents.MODEL]


def test_shared_memory_keeps_the_conversation(client, monkeypatch):
    fake = FakeGroq()
    monkeypatch.setattr(agents, "get_client", lambda: fake)
    client.post("/api/assistant", json={"question": "and for next week?", "session_id": "t1"})
    sent = fake.calls[0]["messages"]
    assert [m["content"] for m in sent if m["role"] == "user"][0] == "what do i need to buy?"   # earlier turn included
    assert client.get("/api/agent-runs").json()[0]["trigger"] == "user question"


def test_llm_failure_falls_back_to_rule_based_team(client, monkeypatch):
    def broken(**_):
        raise ConnectionError("no internet")
    monkeypatch.setattr(agents, "get_client", lambda: NS(chat=NS(completions=NS(create=broken))))
    body = client.post("/api/assistant", json={"question": "What should I reorder?"}).json()
    assert body["engine"] == "rule-based planner (offline)" and body["answer"].startswith("Reorder calculations")
