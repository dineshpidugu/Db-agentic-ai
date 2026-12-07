import json
from unittest.mock import patch

from app.auth import Principal
from app.tools import build_tools

ALL = {"products", "categories", "customers", "orders", "order_items", "audit_log"}


def test_role_table_scopes():
    assert Principal("viewer").allowed_tables(ALL) == {"products", "categories"}
    assert "audit_log" not in Principal("analyst").allowed_tables(ALL)
    assert Principal("admin").allowed_tables(ALL) == ALL


def test_tools_enforce_scope():
    tools = {t.name: t for t in build_tools(engine=None, allowed_tables={"products"}, max_rows=10)}
    assert json.loads(tools["list_tables"].invoke({})) == ["products"]
    assert "not permitted" in tools["describe_table"].invoke({"table_name": "orders"})
    assert "not permitted" in tools["run_query"].invoke({"sql": "SELECT * FROM orders"})
    assert "Only a single SELECT" in tools["run_query"].invoke({"sql": "DROP TABLE products"})


def test_run_query_executes_validated_sql():
    with patch("app.tools.db.run_select", return_value={"columns": ["n"], "rows": [[1]]}) as m:
        tools = {t.name: t for t in build_tools(None, {"products"}, 10)}
        out = tools["run_query"].invoke({"sql": "SELECT name FROM products"})
    assert json.loads(out)["rows"] == [[1]]
    assert "TOP 10" in m.call_args[0][1].upper()
    assert m.call_args.kwargs["max_rows"] == 10  # run_select needs the cap to report truncation
