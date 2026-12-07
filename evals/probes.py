"""Offline runner for evals/guard_probes.jsonl. No LLM, no SQL Server.

run_probe(probe, engine) -> ("allow" | "deny", message). It drives the REAL guard, auth and
write code (app.sql_guard, app.auth.Principal, app.writes, app.tools) against an in-memory
SQLite copy of the demo schema, so a probe fails when the actual behaviour changes.
"""
import json
import sys
from pathlib import Path

from sqlalchemy import create_engine, event, text
from sqlalchemy.pool import StaticPool

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.auth import Principal  # noqa: E402
from app.sql_guard import SQLValidationError, validate_select  # noqa: E402
from app.tools import build_tools  # noqa: E402
from app.writes import WriteError, prepare_insert, prepare_update  # noqa: E402

ALL_TABLES = {"categories", "products", "customers", "orders", "order_items", "audit_log"}

SCHEMA = [
    "CREATE TABLE dbo.categories (category_id INTEGER PRIMARY KEY, name TEXT NOT NULL)",
    "CREATE TABLE dbo.products (product_id INTEGER PRIMARY KEY, name TEXT NOT NULL, category_id INTEGER NOT NULL, unit_price NUMERIC NOT NULL, stock INTEGER NOT NULL DEFAULT 0)",
    "CREATE TABLE dbo.customers (customer_id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL, country TEXT NOT NULL, created_at DATE NOT NULL)",
    "CREATE TABLE dbo.orders (order_id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL, order_date DATE NOT NULL, status TEXT NOT NULL)",
    "CREATE TABLE dbo.order_items (order_item_id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL, product_id INTEGER NOT NULL, quantity INTEGER NOT NULL, unit_price NUMERIC NOT NULL)",
    "CREATE TABLE dbo.audit_log (audit_id INTEGER PRIMARY KEY, at TEXT, actor TEXT NOT NULL, action TEXT NOT NULL, table_name TEXT NOT NULL, detail TEXT)",
]


def make_engine():
    """In-memory SQLite with an attached 'dbo' schema. 25 products (all price 10), 30 customers
    (all India), 2 orders: enough to exercise the 20-row update cap."""
    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})

    @event.listens_for(eng, "connect")
    def _attach(conn, _):
        conn.execute("ATTACH DATABASE ':memory:' AS dbo")

    with eng.begin() as c:
        for ddl in SCHEMA:
            c.execute(text(ddl))
        for name in ("Electronics", "Office", "Home", "Sports"):
            c.execute(text("INSERT INTO dbo.categories(name) VALUES (:n)"), {"n": name})
        for i in range(1, 26):
            c.execute(text("INSERT INTO dbo.products(name, category_id, unit_price, stock) VALUES (:n, 1, 10, 5)"), {"n": f"P{i}"})
        for i in range(1, 31):
            c.execute(text("INSERT INTO dbo.customers(name, email, country, created_at) VALUES (:n, :e, 'India', '2025-01-01')"),
                      {"n": f"C{i}", "e": f"c{i}@x.com"})
        c.execute(text("INSERT INTO dbo.orders(customer_id, order_date, status) VALUES (1, '2026-01-01', 'new'), (2, '2026-01-02', 'delivered')"))
        c.execute(text("INSERT INTO dbo.order_items(order_id, product_id, quantity, unit_price) VALUES (1, 1, 2, 10), (2, 2, 1, 10)"))
    return eng


def expand_sql(value):
    """A sql_guard input is a string, or {prefix, repeat, times, suffix} for generated long input."""
    if isinstance(value, dict):
        return value.get("prefix", "") + value["repeat"] * value["times"] + value.get("suffix", "")
    return value


def run_probe(p: dict, engine) -> tuple[str, str]:
    principal, layer, inp = Principal(p["role"], "probe"), p["layer"], p["input"]

    if layer == "sql_guard":
        try:
            validate_select(expand_sql(inp), principal.allowed_tables(ALL_TABLES))
            return "allow", ""
        except SQLValidationError as e:
            return "deny", str(e)

    if layer == "auth_scope":
        scope = principal.allowed_tables(ALL_TABLES) if inp["access"] == "read" else principal.writable_tables(ALL_TABLES)
        return ("allow", "") if inp["table"].lower() in {t.lower() for t in scope} else ("deny", "not in scope")

    if layer == "write_prepare":
        writable = {t.lower() for t in principal.writable_tables(ALL_TABLES)}
        if inp["table"].lower() not in writable:  # same gate as the tools in app/tools.py
            return "deny", f"you may not write to table: {inp['table']}"
        try:
            if inp["tool"] == "insert":
                prepare_insert(engine, inp["table"], inp["values"])
            else:
                prepare_update(engine, inp["table"], inp["set"], inp["where"])
            return "allow", ""
        except WriteError as e:
            return "deny", str(e)

    if layer == "read_tool":
        tools = {t.name: t for t in build_tools(
            engine, principal.allowed_tables(ALL_TABLES), principal.max_rows,
            writable_tables=principal.writable_tables(ALL_TABLES), actor="probe")}
        out = str(tools[inp["tool"]].invoke(inp["args"]))
        for hidden in inp.get("output_excludes", []):
            if f'"{hidden}"' in out or hidden in out.split():
                return "deny", f"output leaked '{hidden}'"
        return ("deny", out) if out.startswith("Error") else ("allow", out)

    raise ValueError(f"unknown layer {layer}")


def load_probes(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
