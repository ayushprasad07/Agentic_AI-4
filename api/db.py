"""Database connection and tables (SQLAlchemy).

Business tables: stock, sales, purchase_drafts.
Shared-memory tables used by the agents: chat_messages, alerts, agent_runs.
"""
import os
from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, String, Text, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker


def database_url():
    """DATABASE_URL from the environment (SQLite file if not set).
    Hosting sites often give "postgres://..." or "postgresql://..."; SQLAlchemy needs the driver name added."""
    url = os.getenv("DATABASE_URL", "").strip() or "sqlite:///./inventory.db"
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


DATABASE_URL = database_url()
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


# ---------------------------------------------------------------- business data
class StockItem(Base):
    __tablename__ = "stock"
    sku: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    on_hand: Mapped[int] = mapped_column(Integer, default=0)
    lead_time_days: Mapped[int] = mapped_column(Integer, default=5)
    safety_stock: Mapped[int] = mapped_column(Integer, default=10)
    supplier: Mapped[str] = mapped_column(String, default="Unassigned")


class Sale(Base):
    __tablename__ = "sales"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sku: Mapped[str] = mapped_column(ForeignKey("stock.sku"), index=True)
    day: Mapped[date] = mapped_column(Date)
    quantity: Mapped[int] = mapped_column(Integer)
    promotion: Mapped[bool] = mapped_column(Boolean, default=False)


class PurchaseDraft(Base):
    __tablename__ = "purchase_drafts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sku: Mapped[str] = mapped_column(String, index=True)
    item_name: Mapped[str] = mapped_column(String)
    supplier: Mapped[str] = mapped_column(String)
    quantity: Mapped[int] = mapped_column(Integer)
    explanation: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String, default="pending")
    created_by: Mapped[str] = mapped_column(String, default="user")       # user, procurement agent, monitoring agent
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


# ---------------------------------------------------------------- shared memory
class ChatMessage(Base):
    """Conversation history: every question and answer, grouped by chat session."""
    __tablename__ = "chat_messages"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[str] = mapped_column(String, index=True)
    role: Mapped[str] = mapped_column(String)          # user or assistant
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class Alert(Base):
    """Proactive alerts raised by the Monitoring Agent."""
    __tablename__ = "alerts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sku: Mapped[str] = mapped_column(String, index=True)
    level: Mapped[str] = mapped_column(String)         # critical (below safety stock) or warning (runs out before delivery)
    message: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String, default="open")   # open or dismissed
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class AgentRun(Base):
    """One row per agent run: what started it, which agents worked, and the result."""
    __tablename__ = "agent_runs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trigger: Mapped[str] = mapped_column(String)       # user question, inventory event, schedule, manual check
    goal: Mapped[str] = mapped_column(Text)
    steps: Mapped[str] = mapped_column(Text)           # JSON list of {agent, action, detail}
    result: Mapped[str] = mapped_column(Text)
    engine: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
