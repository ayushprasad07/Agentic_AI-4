"""Shared memory used by all agents.

- Conversation history: chat_messages (per chat session)
- Inventory history:    sales table, summarised by tools.inventory_history()
- Previous decisions:   purchase_drafts (approved / rejected), read by tools.previous_decisions()
- Agent activity:       agent_runs, one row for every run with the steps each agent took
"""
import json

from sqlalchemy import select

from db import AgentRun, ChatMessage


def save_message(db, session_id, role, content):
    db.add(ChatMessage(session_id=session_id, role=role, content=content))
    db.commit()


def recent_messages(db, session_id, limit=6):
    """Last few messages of this chat, oldest first, so the supervisor can understand follow-up questions."""
    rows = db.scalars(select(ChatMessage).where(ChatMessage.session_id == session_id)
                      .order_by(ChatMessage.id.desc()).limit(limit)).all()
    return [{"role": m.role, "content": m.content} for m in reversed(rows)]


def log_run(db, trigger, goal, steps, result, engine):
    run = AgentRun(trigger=trigger, goal=goal, steps=json.dumps(steps), result=result, engine=engine)
    db.add(run)
    db.commit()
    return run


def recent_runs(db, limit=20):
    rows = db.scalars(select(AgentRun).order_by(AgentRun.id.desc()).limit(limit)).all()
    return [{"id": r.id, "trigger": r.trigger, "goal": r.goal, "steps": json.loads(r.steps), "result": r.result,
             "engine": r.engine, "created_at": r.created_at.isoformat()} for r in rows]
