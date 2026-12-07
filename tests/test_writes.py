import json
from unittest.mock import patch

import pytest
from sqlalchemy import text

from app import writes
from app.tools import build_tools


def _scalar(engine, sql):
    with engine.connect() as c:
        return c.execute(text(sql)).scalar()


def test_insert_flow_and_audit(engine):
    prepared = writes.prepare_insert(engine, "products", {"NAME": "Widget", "unit_price": 9.5})
    assert prepared["values"] == {"name": "Widget", "unit_price": 9.5}
    assert _scalar(engine, "SELECT COUNT(*) FROM dbo.products") == 25  # preview changes nothing
    writes.execute_insert(engine, prepared, "analyst:x")
    assert _scalar(engine, "SELECT COUNT(*) FROM dbo.products WHERE name='Widget'") == 1
    assert _scalar(engine, "SELECT COUNT(*) FROM dbo.audit_log WHERE action='insert'") == 1


@pytest.mark.parametrize(
    "values, msg",
    [
        ({"name": "x"}, "Missing required"),
        ({"name": "x", "unit_price": 1, "product_id": 99}, "auto-generated"),
        ({"name": "x", "unit_price": 1, "bogus": 1}, "Unknown column"),
        ({}, "No values"),
    ],
)
def test_insert_rejected(engine, values, msg):
    with pytest.raises(writes.WriteError, match=msg):
        writes.prepare_insert(engine, "products", values)


def test_reserved_and_unknown_tables(engine):
    with pytest.raises(writes.WriteError, match="not writable"):
        writes.prepare_insert(engine, "audit_log", {"actor": "x"})
    with pytest.raises(writes.WriteError, match="Unknown table"):
        writes.prepare_insert(engine, "nope", {"a": 1})


def test_update_flow(engine):
    p = writes.prepare_update(engine, "products", {"stock": 99}, {"product_id": 3})
    assert p["matched_rows"] == 1 and p["current_rows"][0]["stock"] == 5
    writes.execute_update(engine, p, "admin:y")
    assert _scalar(engine, "SELECT stock FROM dbo.products WHERE product_id=3") == 99
    assert _scalar(engine, "SELECT COUNT(*) FROM dbo.audit_log WHERE action='update'") == 1


@pytest.mark.parametrize(
    "values, where, msg",
    [
        ({"stock": 1}, {}, "non-empty 'where'"),
        ({"product_id": 5}, {"product_id": 3}, "cannot be updated"),
        ({"stock": 1}, {"product_id": 999}, "No rows match"),
        ({"stock": 1}, {"unit_price": 10}, "limit is"),  # 25 rows > MAX_UPDATE_ROWS
    ],
)
def test_update_rejected(engine, values, where, msg):
    with pytest.raises(writes.WriteError, match=msg):
        writes.prepare_update(engine, "products", values, where)


def test_update_aborts_if_rows_changed_since_preview(engine):
    p = writes.prepare_update(engine, "products", {"stock": 1}, {"product_id": 3})
    p["matched_rows"] = 2
    with pytest.raises(writes.WriteError):
        writes.execute_update(engine, p, "a")
    assert _scalar(engine, "SELECT stock FROM dbo.products WHERE product_id=3") == 5


def _tools(engine, writable):
    return {t.name: t for t in build_tools(engine, {"products"}, 10, writable_tables=writable, actor="a")}


def test_viewer_gets_no_write_tools(engine):
    assert {"insert_row", "update_rows"}.isdisjoint(_tools(engine, set()))
    assert "ask_user" in _tools(engine, set())


def test_ask_user_interrupts_with_question(engine):
    with patch("app.tools.interrupt", return_value="the blue one") as m:
        out = _tools(engine, set())["ask_user"].invoke({"question": "Which product?"})
    assert out == "the blue one"
    assert m.call_args[0][0] == {"type": "question", "question": "Which product?"}


def test_insert_tool_requires_approval(engine):
    args = {"table_name": "products", "values_json": json.dumps({"name": "N", "unit_price": 1})}
    with patch("app.tools.interrupt", return_value={"approve": False}) as m:
        out = _tools(engine, {"products"})["insert_row"].invoke(args)
    assert m.call_args[0][0]["type"] == "approval" and "rejected" in out
    assert _scalar(engine, "SELECT COUNT(*) FROM dbo.products WHERE name='N'") == 0
    with patch("app.tools.interrupt", return_value={"approve": True}):
        out = _tools(engine, {"products"})["insert_row"].invoke(args)
    assert json.loads(out) == {"rows_affected": 1}


def test_pause_signal_is_not_swallowed(engine):
    """Regression: LangGraph pauses by raising GraphInterrupt; tools must let it propagate."""
    from langgraph.errors import GraphInterrupt

    args = {"table_name": "products", "values_json": json.dumps({"name": "N", "unit_price": 1})}
    with patch("app.tools.interrupt", side_effect=GraphInterrupt(())), pytest.raises(GraphInterrupt):
        _tools(engine, {"products"})["insert_row"].invoke(args)
    upd = {"table_name": "products", "set_json": '{"stock": 1}', "where_json": '{"product_id": 1}'}
    with patch("app.tools.interrupt", side_effect=GraphInterrupt(())), pytest.raises(GraphInterrupt):
        _tools(engine, {"products"})["update_rows"].invoke(upd)


def test_write_tool_checks_table_and_json(engine):
    t = _tools(engine, {"products"})
    assert "may not write" in t["insert_row"].invoke({"table_name": "orders", "values_json": "{}"})
    assert "valid JSON" in t["insert_row"].invoke({"table_name": "products", "values_json": "nope"})
    assert "Missing required" in t["insert_row"].invoke({"table_name": "products", "values_json": '{"name":"x"}'})
