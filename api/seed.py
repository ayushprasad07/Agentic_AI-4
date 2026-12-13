from datetime import date, timedelta
import random

from sqlalchemy import select

from db import Base, Sale, StockItem, engine, SessionLocal


def seed():
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        if db.scalar(select(StockItem.sku).limit(1)):
            return
        items = [
            StockItem(sku="SKU-100", name="Kaju 500g", on_hand=120, lead_time_days=5, safety_stock=30, supplier="Sharma Traders"),
            StockItem(sku="SKU-200", name="Ghee 1L", on_hand=65, lead_time_days=4, safety_stock=20, supplier="Anand Foods"),
            StockItem(sku="SKU-300", name="Diya pack", on_hand=400, lead_time_days=7, safety_stock=40, supplier="Seasonal Supplies"),
            StockItem(sku="SKU-400", name="Basmati rice 5kg", on_hand=48, lead_time_days=6, safety_stock=18, supplier="Sharma Traders"),
            StockItem(sku="SKU-500", name="Tea 250g", on_hand=90, lead_time_days=3, safety_stock=25, supplier="Anand Foods"),
        ]
        db.add_all(items)
        db.flush()   # flush stock rows before sales so PostgreSQL foreign-key checks pass on commit
        rng = random.Random(21)
        base = {"SKU-100": 10, "SKU-200": 8, "SKU-300": 4, "SKU-400": 7, "SKU-500": 6}
        today = date.today()
        for days_ago in range(90, 0, -1):
            day = today - timedelta(days=days_ago)
            for sku, avg in base.items():
                weekend = 1.3 if day.weekday() >= 5 else 1
                qty = max(0, round(avg * weekend + rng.uniform(-2, 2)))
                db.add(Sale(sku=sku, day=day, quantity=qty, promotion=False))
        db.commit()


if __name__ == "__main__":
    seed()
