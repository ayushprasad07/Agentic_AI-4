"""Multi-agent system.

    Trigger (question / inventory event / schedule)
        -> Supervisor Agent (LLM): understands the goal, plans, delegates, combines the answers
            -> Inventory Agent    (stock analysis)
            -> Forecasting Agent  (demand prediction)
            -> Procurement Agent  (purchase planning, can prepare drafts)
            -> Monitoring Agent   (proactive alerts)
        -> Shared memory (conversation, inventory history, previous decisions)
        -> Human approval (every purchase draft waits for the manager)

Every agent is an LLM with its own system prompt and its own tools. The LLM decides which tool
to call; the Python tool does the work and returns exact numbers. If no GROQ_API_KEY is set or
Groq cannot be reached, a rule-based planner runs the same specialist agents without an LLM.
"""
import json
import os

import memory
import monitor
import tools

MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")                  # supervisor
WORKER_MODEL = os.getenv("GROQ_WORKER_MODEL", "openai/gpt-oss-20b")      # specialist agents


def get_client():
    """Groq client, or None when no API key is set."""
    key = os.getenv("GROQ_API_KEY", "").strip()
    if not key:
        return None
    from groq import Groq
    return Groq(api_key=key, timeout=30, max_retries=1)


def tool_spec(name, description, params=None):
    """JSON description of a tool, in the format the model expects."""
    properties = {p: {"type": t, "description": d} for p, (t, d) in (params or {}).items()}
    return {"type": "function", "function": {"name": name, "description": description,
                                             "parameters": {"type": "object", "properties": properties}}}


def llm_loop(client, model, system, messages, specs, functions, agent, steps, max_steps=4):
    """Ask the model, run the tools it asks for, send back the results, repeat until it answers."""
    messages = [{"role": "system", "content": system}] + messages
    for _ in range(max_steps):
        response = client.chat.completions.create(model=model, messages=messages, tools=specs, tool_choice="auto",
                                                  temperature=0.2, max_tokens=1500)
        message = response.choices[0].message
        if not message.tool_calls:
            return (message.content or "").strip()
        messages.append({"role": "assistant", "content": message.content,
                         "tool_calls": [{"id": c.id, "type": "function",
                                         "function": {"name": c.function.name, "arguments": c.function.arguments}}
                                        for c in message.tool_calls]})
        for call in message.tool_calls:
            try:
                args = json.loads(call.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            function = functions.get(call.function.name)
            if not call.function.name.startswith("delegate_to_"):      # delegations are logged by the supervisor itself
                steps.append({"agent": agent, "action": "calls tool", "detail": f"{call.function.name}({json.dumps(args) if args else ''})"})
            result = function(**args) if function else {"error": f"Unknown tool {call.function.name}"}
            messages.append({"role": "tool", "tool_call_id": call.id, "content": json.dumps(result, default=str)})
    raise RuntimeError(f"{agent} did not finish within {max_steps} steps")


# ================================================================ specialist agents
class Specialist:
    def __init__(self, name, job, specs, functions, offline):
        self.name, self.job, self.specs, self.functions, self.offline_fn = name, job, specs, functions, offline

    @property
    def system(self):
        return (f"You are the {self.name} in a small shop's inventory team. Your job: {self.job}\n"
                "Use your tools to get facts. Never guess or calculate numbers yourself; only report numbers the tools return.\n"
                "Reply to the supervisor with a short, factual summary (under 80 words) that includes the exact numbers.")

    def run(self, task, client, steps):
        return llm_loop(client, WORKER_MODEL, self.system, [{"role": "user", "content": task}],
                        self.specs, self.functions, self.name, steps, max_steps=3)

    def offline(self, task, steps):
        steps.append({"agent": self.name, "action": "runs rules", "detail": task})
        return self.offline_fn(task)


def build_specialists(db):
    """Create the four specialist agents with their tools, bound to this database session."""

    # ---------- Inventory Agent: stock analysis
    def get_stock(**_):
        return [{**tools.item_dict(i), "low_stock": i.on_hand <= i.safety_stock} for i in tools.all_items(db)]

    def get_low_stock(**_):
        low = tools.low_stock_items(db)
        return [tools.item_dict(i) for i in low] or {"message": "No product is at or below its safety stock."}

    def get_product(product="", **_):
        item = tools.find_product(db, product)
        if not item:
            return {"error": f"No product matches '{product}'"}
        return {**tools.item_dict(item), "history": tools.inventory_history(db, item.sku)}

    def inventory_offline(task):
        q = task.lower()
        if any(w in q for w in ["low", "running out", "short"]):
            low = tools.low_stock_items(db)
            return "Low stock: " + ("; ".join(f"{i.name}: {i.on_hand} left (safety stock {i.safety_stock})" for i in low)
                                    if low else "No product is below its safety stock right now.")
        return "Current stock: " + "; ".join(f"{i.name}: {i.on_hand} on hand" for i in tools.all_items(db))

    inventory = Specialist(
        "Inventory Agent", "analyse current stock levels, low stock and the sales history of a product.",
        [tool_spec("get_stock", "Current stock of every product, with a low_stock flag."),
         tool_spec("get_low_stock", "Products at or below their safety stock."),
         tool_spec("get_product", "Details and recent sales history of one product.",
                   {"product": ("string", "Product name or SKU, e.g. 'ghee' or 'SKU-200'")})],
        {"get_stock": get_stock, "get_low_stock": get_low_stock, "get_product": get_product}, inventory_offline)

    # ---------- Forecasting Agent: demand prediction
    def get_forecast(horizon_days=14, product="", **_):
        horizon = min(max(int(horizon_days or 14), 1), 56)
        items = [tools.find_product(db, product)] if product else tools.all_items(db)
        result = []
        for i in [x for x in items if x]:
            units, method = tools.forecast_for(db, i.sku, horizon)
            result.append({"product": i.name, "sku": i.sku, "horizon_days": horizon, "forecast_units": units, "method": method})
        return result or {"error": f"No product matches '{product}'"}

    def get_sales_trend(product="", **_):
        item = tools.find_product(db, product)
        return {"product": item.name, "weekly_sales": tools.sales_trend(db, item.sku)} if item else {"error": f"No product matches '{product}'"}

    def forecasting_offline(task):
        return "14-day forecast: " + "; ".join(
            f"{i.name}: {n} units ({why})" for i in tools.all_items(db) for n, why in [tools.forecast_for(db, i.sku, 14)])

    forecasting = Specialist(
        "Forecasting Agent", "predict how many units each product will sell and explain sales trends.",
        [tool_spec("get_forecast", "Demand forecast in units for the next N days, for all products or one product.",
                   {"horizon_days": ("integer", "Days to forecast, 1 to 56. Default 14."),
                    "product": ("string", "Optional product name or SKU")}),
         tool_spec("get_sales_trend", "Units sold per week over the last 8 weeks for one product.",
                   {"product": ("string", "Product name or SKU")})],
        {"get_forecast": get_forecast, "get_sales_trend": get_sales_trend}, forecasting_offline)

    # ---------- Procurement Agent: purchase planning
    def get_reorder_suggestions(**_):
        needs = tools.reorder_needs(db)
        return [{"product": n["item"].name, "sku": n["item"].sku, "units_to_order": n["quantity"],
                 "lead_time_demand": n["demand"], "safety_stock": n["item"].safety_stock,
                 "on_hand": n["item"].on_hand, "supplier": n["item"].supplier} for n in needs] \
            or {"message": "No product needs reordering right now."}

    def get_previous_decisions(product="", **_):
        item = tools.find_product(db, product) if product else None
        return tools.previous_decisions(db, item.sku if item else None) or {"message": "No previous decisions yet."}

    def create_purchase_drafts(**_):
        created = tools.create_drafts(db, created_by="procurement agent")
        return {"drafts_created": [{"product": d.item_name, "units": d.quantity} for d in created],
                "note": "Drafts are pending. The manager must approve them on the Approvals page."}

    def procurement_offline(task):
        q = task.lower()
        if any(w in q for w in ["create", "prepare", "make", "draft"]):
            created = create_purchase_drafts()["drafts_created"]
            return ("Prepared drafts for approval: " + ", ".join(f"{d['product']} ({d['units']})" for d in created)
                    if created else "No new drafts needed; products have enough stock or already have a pending draft.")
        needs = [f"{n['item'].name}: draft {n['quantity']} units (lead-time demand {n['demand']} + safety stock "
                 f"{n['item'].safety_stock} - stock {n['item'].on_hand})" for n in tools.reorder_needs(db)]
        return "Reorder calculations: " + ("; ".join(needs) if needs else "No items currently need replenishment based on available history.")

    procurement = Specialist(
        "Procurement Agent", "plan purchases: work out what to reorder and how much, check past decisions, "
                             "and prepare purchase drafts only when asked. Drafts always wait for the manager's approval.",
        [tool_spec("get_reorder_suggestions", "Products to reorder and units, using lead-time demand + safety stock - on hand."),
         tool_spec("get_previous_decisions", "Past purchase drafts and whether the manager approved or rejected them.",
                   {"product": ("string", "Optional product name or SKU")}),
         tool_spec("create_purchase_drafts", "Save pending purchase drafts for the manager to approve. Use only when asked to prepare orders.")],
        {"get_reorder_suggestions": get_reorder_suggestions, "get_previous_decisions": get_previous_decisions,
         "create_purchase_drafts": create_purchase_drafts}, procurement_offline)

    # ---------- Monitoring Agent: proactive alerts
    def run_check(**_):
        return monitor.run_stock_check(db, auto_draft=False)

    def get_open_alerts(**_):
        return monitor.open_alerts(db) or {"message": "No open alerts."}

    def monitoring_offline(task):
        result = monitor.run_stock_check(db, auto_draft=False)
        return ("Stock check: " + " ".join(result["at_risk"])) if result["at_risk"] else "Stock check: every product is safe right now."

    monitoring = Specialist(
        "Monitoring Agent", "watch stock levels, find products at risk of running out, and report open alerts.",
        [tool_spec("run_stock_check", "Check every product now and raise alerts for products at risk."),
         tool_spec("get_open_alerts", "Alerts that are still open.")],
        {"run_stock_check": run_check, "get_open_alerts": get_open_alerts}, monitoring_offline)

    return {"inventory": inventory, "forecasting": forecasting, "procurement": procurement, "monitoring": monitoring}


# ================================================================ supervisor agent
SUPERVISOR_PROMPT = """You are the Supervisor Agent of a small shop's inventory team.
For every request: understand the goal, plan which specialist agents are needed, delegate a clear task to each
with the delegate tools (you may call several), then combine their replies into one answer for the shop manager.
Rules:
- Never guess or calculate numbers yourself. Only use numbers your agents report.
- Ask the Procurement Agent to create purchase drafts only when the user clearly asks to prepare or create orders.
  Drafts are never final: the manager approves or rejects them on the Approvals page.
- Use the earlier conversation to understand follow-up questions.
- Answer in short, simple sentences (under 120 words). Use a short list for several products.
- If the request is not about this shop's inventory, say politely what you can help with."""


def supervisor_tools(specialists, client, steps):
    specs, functions = [], {}
    for key, agent in specialists.items():
        name = f"delegate_to_{key}_agent"
        specs.append(tool_spec(name, f"Ask the {agent.name} to {agent.job}",
                               {"task": ("string", "A clear task for this agent")}))

        def delegate(task="", _agent=agent, **_):
            steps.append({"agent": "Supervisor", "action": "delegates", "detail": f"{_agent.name}: {task}"})
            reply = _agent.run(task, client, steps)
            steps.append({"agent": _agent.name, "action": "reports", "detail": reply})
            return {"agent": _agent.name, "reply": reply}
        functions[name] = delegate
    return specs, functions


def offline_plan(question):
    """Rule-based planner used when the LLM is not available: picks the specialists by keywords."""
    q = question.lower()
    if any(w in q for w in ["create", "prepare", "make"]) and any(w in q for w in ["order", "draft", "purchase"]):
        return [("procurement", "Prepare purchase drafts for products that need stock.")]
    if any(w in q for w in ["reorder", "order", "buy", "purchase"]):
        return [("procurement", "Work out what to reorder and how much.")]
    if any(w in q for w in ["alert", "risk", "monitor", "check"]):
        return [("monitoring", "Check every product for stock risks.")]
    if any(w in q for w in ["low", "running out", "short"]):
        return [("inventory", "List products that are low on stock.")]
    if any(w in q for w in ["forecast", "demand", "predict", "sell"]):
        return [("forecasting", "Forecast demand for the next 14 days.")]
    if any(w in q for w in ["stock", "inventory", "have", "how much", "how many"]):
        return [("inventory", "Report current stock levels.")]
    return []


def run(db, question, session_id="default", trigger="user question"):
    """Handle one request with the whole team. Returns answer, agents used, steps and engine."""
    specialists = build_specialists(db)
    history = memory.recent_messages(db, session_id)
    steps = [{"agent": "Supervisor", "action": "receives", "detail": f"{trigger}: {question}"}]
    client = get_client()
    answer, engine = None, None
    if client is not None:
        try:
            specs, functions = supervisor_tools(specialists, client, steps)
            answer = llm_loop(client, MODEL, SUPERVISOR_PROMPT, history + [{"role": "user", "content": question}],
                              specs, functions, "Supervisor", steps, max_steps=5)
            engine = f"LLM agents ({MODEL} + {WORKER_MODEL}, Groq)"
        except Exception as exc:     # no internet, bad key or rate limit: fall back so the user still gets an answer
            steps.append({"agent": "Supervisor", "action": "falls back", "detail": f"LLM unavailable: {type(exc).__name__}"})
            answer = None
    if answer is None:
        plan = offline_plan(question)
        steps.append({"agent": "Supervisor", "action": "plans (rules)", "detail": ", ".join(specialists[k].name for k, _ in plan) or "no agent needed"})
        parts = [specialists[key].offline(task, steps) for key, task in plan]
        answer = " ".join(parts) or 'I can help with stock levels, low stock, forecasts, reorders and alerts. Try asking "What should I reorder?"'
        engine = "rule-based planner (offline)"
    agents_used = sorted({s["agent"] for s in steps if s["agent"] != "Supervisor"})
    memory.save_message(db, session_id, "user", question)
    memory.save_message(db, session_id, "assistant", answer)
    memory.log_run(db, trigger, question, steps, answer, engine)
    return {"answer": answer, "agents": agents_used, "steps": steps, "engine": engine}
