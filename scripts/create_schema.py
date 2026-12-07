"""Create the database (if missing), all tables, and seed sample data. Idempotent."""
import random
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app.settings import get_settings

DDL = [
    """IF OBJECT_ID('dbo.categories') IS NULL CREATE TABLE dbo.categories (
        category_id INT IDENTITY PRIMARY KEY, name NVARCHAR(100) NOT NULL UNIQUE)""",
    """IF OBJECT_ID('dbo.products') IS NULL CREATE TABLE dbo.products (
        product_id INT IDENTITY PRIMARY KEY, name NVARCHAR(200) NOT NULL,
        category_id INT NOT NULL REFERENCES dbo.categories(category_id),
        unit_price DECIMAL(10,2) NOT NULL, stock INT NOT NULL DEFAULT 0)""",
    """IF OBJECT_ID('dbo.customers') IS NULL CREATE TABLE dbo.customers (
        customer_id INT IDENTITY PRIMARY KEY, name NVARCHAR(200) NOT NULL,
        email NVARCHAR(200) NOT NULL, country NVARCHAR(100) NOT NULL,
        created_at DATE NOT NULL)""",
    """IF OBJECT_ID('dbo.orders') IS NULL CREATE TABLE dbo.orders (
        order_id INT IDENTITY PRIMARY KEY,
        customer_id INT NOT NULL REFERENCES dbo.customers(customer_id),
        order_date DATE NOT NULL, status NVARCHAR(20) NOT NULL)""",
    """IF OBJECT_ID('dbo.order_items') IS NULL CREATE TABLE dbo.order_items (
        order_item_id INT IDENTITY PRIMARY KEY,
        order_id INT NOT NULL REFERENCES dbo.orders(order_id),
        product_id INT NOT NULL REFERENCES dbo.products(product_id),
        quantity INT NOT NULL, unit_price DECIMAL(10,2) NOT NULL)""",
    """IF OBJECT_ID('dbo.audit_log') IS NULL CREATE TABLE dbo.audit_log (
        audit_id INT IDENTITY PRIMARY KEY, at DATETIME2 NOT NULL DEFAULT SYSUTCDATETIME(),
        actor NVARCHAR(100) NOT NULL, action NVARCHAR(20) NOT NULL,
        table_name NVARCHAR(100) NOT NULL, detail NVARCHAR(MAX) NULL)""",
]


def ensure_database(admin_url: str, db_name: str) -> None:
    engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    with engine.connect() as conn:
        conn.execute(text(f"IF DB_ID('{db_name}') IS NULL CREATE DATABASE [{db_name}]"))


def seed(conn) -> None:
    if conn.execute(text("SELECT COUNT(*) FROM dbo.categories")).scalar():
        return
    rnd = random.Random(42)
    cats = ["Electronics", "Office", "Home", "Sports"]
    for c in cats:
        conn.execute(text("INSERT INTO dbo.categories(name) VALUES (:n)"), {"n": c})
    for i in range(1, 21):
        conn.execute(
            text("INSERT INTO dbo.products(name,category_id,unit_price,stock) VALUES (:n,:c,:p,:s)"),
            {"n": f"Product {i}", "c": rnd.randint(1, 4), "p": round(rnd.uniform(5, 500), 2), "s": rnd.randint(0, 200)},
        )
    countries = ["India", "USA", "Germany", "Spain", "UK"]
    for i in range(1, 31):
        conn.execute(
            text("INSERT INTO dbo.customers(name,email,country,created_at) VALUES (:n,:e,:c,:d)"),
            {"n": f"Customer {i}", "e": f"c{i}@example.com", "c": rnd.choice(countries),
             "d": date(2025, 1, 1) + timedelta(days=rnd.randint(0, 300))},
        )
    for _ in range(100):
        d = date(2026, 1, 1) + timedelta(days=rnd.randint(0, 300))
        oid = conn.execute(
            text("INSERT INTO dbo.orders(customer_id,order_date,status) OUTPUT INSERTED.order_id VALUES (:c,:d,:s)"),
            {"c": rnd.randint(1, 30), "d": d, "s": rnd.choice(["new", "shipped", "delivered", "cancelled"])},
        ).scalar()
        for _ in range(rnd.randint(1, 4)):
            pid = rnd.randint(1, 20)
            price = conn.execute(text("SELECT unit_price FROM dbo.products WHERE product_id=:p"), {"p": pid}).scalar()
            conn.execute(
                text("INSERT INTO dbo.order_items(order_id,product_id,quantity,unit_price) VALUES (:o,:p,:q,:u)"),
                {"o": oid, "p": pid, "q": rnd.randint(1, 5), "u": price},
            )


def main() -> None:
    s = get_settings()
    ensure_database(s.db_admin_url, make_url(s.db_url).database)
    engine = create_engine(s.db_url)
    with engine.begin() as conn:
        for stmt in DDL:
            conn.execute(text(stmt))
        seed(conn)
    print("Schema ready and seeded.")


if __name__ == "__main__":
    main()
