import pytest

from app.sql_guard import SQLValidationError, validate_select

ALLOWED = {"orders", "customers"}


def test_simple_select_gets_row_cap():
    out = validate_select("SELECT order_id FROM orders", ALLOWED, max_rows=10)
    assert "TOP 10" in out.upper()


def test_larger_limit_is_capped():
    out = validate_select("SELECT TOP 5000 order_id FROM orders", ALLOWED, max_rows=10)
    assert "TOP 10" in out.upper()


def test_cte_and_join_allowed():
    sql = "WITH t AS (SELECT customer_id FROM orders) SELECT c.name FROM customers c JOIN t ON t.customer_id=c.customer_id"
    validate_select(sql, ALLOWED)


@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE orders",
        "DELETE FROM orders",
        "UPDATE orders SET status='x'",
        "SELECT * FROM orders; DROP TABLE orders",
        "SELECT * INTO copy FROM orders",
        "SELECT * FROM orders -- hi",
        "SELECT /* x */ * FROM orders",
        "SELECT * FROM products",
        "SELECT * FROM sys.tables",
        "SELECT * FROM other.dbo.orders",
        "EXEC xp_cmdshell 'dir'",
        "SELECT * FROM OPENROWSET('x','y','z')",
        "",
    ],
)
def test_rejected(sql):
    with pytest.raises(SQLValidationError):
        validate_select(sql, ALLOWED)


def test_oversized_rejected():
    with pytest.raises(SQLValidationError):
        validate_select("SELECT " + "a," * 2000 + "b FROM orders", ALLOWED, max_length=100)
