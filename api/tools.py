"""Inventory tools. Plain Python functions that read or write the database.
The agents call these; they never calculate numbers themselves."""
from datetime import date, timedelta

import pandas as pd
from sqlalchemy import func, select

from db import PurchaseDraft, Sale, StockItem


def item_dict(item):
    return {"sku": item.sku, "name": item.name, "on_hand": item.on_hand,
            "lead_time_days": item.lead_time_days, "safety_stock": item.safety_stock, "supplier": item.supplier}


def all_items(db):
    return db.scalars(select(StockItem).order_by(StockItem.name)).all()


def find_product(db, query):
    """Find one product by SKU or (part of) its name, e.g. 'ghee' -> Ghee 1L."""
    q = (query or "").strip().lower()
    for item in all_items(db):
        if q in (item.sku.lower(), item.name.lower()) or q in item.name.lower():
            return item
    return None


# ---------------------------------------------------------------- forecasting
def forecast_for(db, sku: str, horizon_days: int = 14):
    """Weekday-average forecast: average sales per weekday over the last 56 days, summed over the horizon."""
    rows = db.scalars(select(Sale).where(Sale.sku == sku).order_by(Sale.day)).all()
    if not rows:
        return 0, "No sales history; forecast is zero until data is imported."
    frame = pd.DataFrame([{"day": r.day, "qty": r.quantity} for r in rows])
    frame["weekday"] = pd.to_datetime(frame.day).dt.dayofweek
    recent = frame[frame.day >= (date.today() - timedelta(days=56))]
    by_weekday = recent.groupby("weekday").qty.mean()
    overall = float(recent.qty.mean()) if not recent.empty else float(frame.qty.mean())
    days = [(date.today() + timedelta(days=i)).weekday() for i in range(horizon_days)]
    forecast = round(sum(float(by_weekday.get(d, overall)) for d in days))
    return forecast, f"Based on {len(rows)} recorded sales days, recent daily average {overall:.1f}, adjusted for weekday pattern."


def sales_trend(db, sku, weeks=8):
    """Units sold per week for the last few weeks (oldest first)."""
    start = date.today() - timedelta(weeks=weeks)
    rows = db.execute(select(Sale.day, Sale.quantity).where(Sale.sku == sku, Sale.day >= start)).all()
    if not rows:
        return []
    frame = pd.DataFrame(rows, columns=["day", "qty"])
    frame["week_start"] = pd.to_datetime(frame.day).dt.to_period("W").dt.start_time.dt.date
    weekly = frame.groupby("week_start").qty.sum()
    return [{"week_start": str(k), "units": int(v)} for k, v in weekly.items()]


# ---------------------------------------------------------------- stock
def low_stock_items(db):
    return [i for i in all_items(db) if i.on_hand <= i.safety_stock]


def inventory_history(db, sku, days=28):
    """Short sales history of one product: totals, daily average and the change between the last two weeks."""
    start = date.today() - timedelta(days=days)
    rows = db.execute(select(Sale.day, Sale.quantity, Sale.promotion).where(Sale.sku == sku, Sale.day >= start)).all()
    if not rows:
        return {"sku": sku, "days": days, "units_sold": 0, "note": "no sales recorded in this period"}
    last7 = sum(q for d, q, _ in rows if d >= date.today() - timedelta(days=7))
    prev7 = sum(q for d, q, _ in rows if date.today() - timedelta(days=14) <= d < date.today() - timedelta(days=7))
    return {"sku": sku, "days": days, "units_sold": int(sum(q for _, q, _ in rows)),
            "daily_average": round(sum(q for _, q, _ in rows) / days, 1),
            "last_7_days": int(last7), "previous_7_days": int(prev7),
            "promotion_days": int(sum(1 for *_, p in rows if p))}


# ---------------------------------------------------------------- procurement
def reorder_needs(db):
    """For each product: units to order = lead-time demand + safety stock - on hand (only if more than zero)."""
    needs = []
    for item in all_items(db):
        demand, reason = forecast_for(db, item.sku, item.lead_time_days)
        qty = max(0, demand + item.safety_stock - item.on_hand)
        if qty:
            needs.append({"item": item, "demand": demand, "quantity": qty, "reason": reason})
    return needs


def create_drafts(db, created_by="user"):
    """Save a pending purchase draft for every product that needs one.
    Products that already have a pending draft are skipped, so nothing is duplicated.
    Drafts are only suggestions: a person must approve them."""
    pending = set(db.scalars(select(PurchaseDraft.sku).where(PurchaseDraft.status == "pending")).all())
    created = []
    for need in reorder_needs(db):
        item, demand, qty = need["item"], need["demand"], need["quantity"]
        if item.sku in pending:
            continue
        draft = PurchaseDraft(sku=item.sku, item_name=item.name, supplier=item.supplier, quantity=qty, created_by=created_by,
            explanation=f"Lead-time demand {demand} + safety stock {item.safety_stock} - on hand {item.on_hand} = {qty}. {need['reason']}")
        db.add(draft)
        created.append(draft)
    db.commit()
    return created


def previous_decisions(db, sku=None, limit=10):
    """Past purchase drafts and what the manager decided (shared memory of decisions)."""
    query = select(PurchaseDraft).order_by(PurchaseDraft.created_at.desc()).limit(limit)
    if sku:
        query = query.where(PurchaseDraft.sku == sku)
    return [{"item": d.item_name, "sku": d.sku, "quantity": d.quantity, "status": d.status,
             "created_by": d.created_by, "date": d.created_at.date().isoformat()} for d in db.scalars(query).all()]


def sales_by_day(db, sku=None, days=60):
    query = select(Sale.day, func.sum(Sale.quantity)).where(Sale.day >= date.today() - timedelta(days=days))
    if sku:
        query = query.where(Sale.sku == sku)
    rows = db.execute(query.group_by(Sale.day).order_by(Sale.day)).all()
    return [{"date": d.isoformat(), "quantity": int(q)} for d, q in rows]
