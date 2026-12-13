"""Monitoring Agent's core check: looks at every product and raises proactive alerts.

It runs on three triggers:
  - schedule:         every MONITOR_INTERVAL_MINUTES (background task started by app.py)
  - inventory event:  right after a stock or sales CSV is imported
  - on request:       when the Supervisor delegates to the Monitoring Agent, or the user clicks "Run check now"
"""
import os

from sqlalchemy import select

from db import Alert
from tools import all_items, create_drafts, forecast_for

AUTO_DRAFT = os.getenv("AUTO_DRAFT", "true").lower() in ("1", "true", "yes")


def assess(db):
    """Find products at risk. critical = at/below safety stock, warning = will run out before a delivery can arrive."""
    findings = []
    for item in all_items(db):
        forecast_14, _ = forecast_for(db, item.sku, 14)
        per_day = forecast_14 / 14
        days_left = round(item.on_hand / per_day, 1) if per_day > 0 else None
        if item.on_hand <= item.safety_stock:
            findings.append((item, "critical", f"{item.name} is at {item.on_hand} units, at or below its safety stock of {item.safety_stock}."))
        elif days_left is not None and days_left <= item.lead_time_days:
            findings.append((item, "warning", f"{item.name} has about {days_left} days of stock left, but delivery takes {item.lead_time_days} days."))
    return findings


def run_stock_check(db, auto_draft=False):
    """Raise new alerts, resolve alerts that are no longer true, and optionally prepare purchase drafts."""
    findings = assess(db)
    open_alerts = db.scalars(select(Alert).where(Alert.status == "open")).all()
    open_keys = {(a.sku, a.level) for a in open_alerts}
    new = []
    for item, level, message in findings:
        if (item.sku, level) not in open_keys:
            alert = Alert(sku=item.sku, level=level, message=message)
            db.add(alert)
            new.append(alert)
    still_true = {(item.sku, level) for item, level, _ in findings}
    resolved = 0
    for alert in open_alerts:
        if (alert.sku, alert.level) not in still_true:
            alert.status = "resolved"
            resolved += 1
    db.commit()
    drafts = create_drafts(db, created_by="monitoring agent") if (auto_draft and findings) else []
    return {"products_checked": len(all_items(db)), "at_risk": [m for _, _, m in findings],
            "new_alerts": len(new), "resolved_alerts": resolved,
            "drafts_prepared": [f"{d.item_name} ({d.quantity})" for d in drafts]}


def open_alerts(db):
    rows = db.scalars(select(Alert).where(Alert.status == "open").order_by(Alert.created_at.desc())).all()
    return [{"id": a.id, "sku": a.sku, "level": a.level, "message": a.message, "created_at": a.created_at.isoformat()} for a in rows]
