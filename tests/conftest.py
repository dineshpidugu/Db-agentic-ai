import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.pool import StaticPool


@pytest.fixture
def engine():
    """In-memory SQLite with an attached 'dbo' schema, mimicking the SQL Server layout."""
    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})

    @event.listens_for(eng, "connect")
    def _attach(conn, _):
        conn.execute("ATTACH DATABASE ':memory:' AS dbo")

    with eng.begin() as c:
        c.execute(text("CREATE TABLE dbo.products (product_id INTEGER PRIMARY KEY, name TEXT NOT NULL, "
                       "unit_price NUMERIC NOT NULL, stock INTEGER NOT NULL DEFAULT 0)"))
        c.execute(text("CREATE TABLE dbo.audit_log (audit_id INTEGER PRIMARY KEY, actor TEXT, "
                       "action TEXT, table_name TEXT, detail TEXT)"))
        for i in range(1, 26):
            c.execute(text("INSERT INTO dbo.products(name, unit_price, stock) VALUES (:n, 10, 5)"), {"n": f"P{i}"})
    return eng
