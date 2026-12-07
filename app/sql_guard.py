"""Validates LLM-written T-SQL: one read-only SELECT over allowed tables only."""
import sqlglot
from sqlglot import exp

FORBIDDEN_NODES = (
    exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Create, exp.Alter,
    exp.Command, exp.Into, exp.Merge, exp.TruncateTable, exp.Use,
)
FORBIDDEN_FUNCS = {"openrowset", "openquery", "opendatasource", "openjson", "xp_cmdshell"}


class SQLValidationError(ValueError):
    pass


def validate_select(
    sql: str,
    allowed_tables: set[str],
    max_length: int = 2000,
    max_rows: int = 100,
) -> str:
    """Return a safe, row-capped T-SQL string or raise SQLValidationError."""
    if not sql or not sql.strip():
        raise SQLValidationError("Empty query.")
    if len(sql) > max_length:
        raise SQLValidationError(f"Query longer than {max_length} characters.")
    if "--" in sql or "/*" in sql or "*/" in sql:
        raise SQLValidationError("Comments are not allowed.")

    try:
        statements = sqlglot.parse(sql, read="tsql")
    except sqlglot.errors.SqlglotError as e:
        raise SQLValidationError(f"Could not parse SQL: {e}") from e
    statements = [s for s in statements if s is not None]
    if len(statements) != 1:
        raise SQLValidationError("Exactly one statement is allowed.")
    tree = statements[0]
    if not isinstance(tree, exp.Select):
        raise SQLValidationError("Only a single SELECT statement is allowed.")

    for node in tree.walk():
        if isinstance(node, FORBIDDEN_NODES):
            raise SQLValidationError("Only read-only SELECT is allowed.")
        if isinstance(node, (exp.Anonymous, exp.Func)):
            name = (node.name or "").lower()
            if name in FORBIDDEN_FUNCS or name.startswith(("xp_", "sp_")):
                raise SQLValidationError(f"Function not allowed: {name}")

    allowed = {t.lower() for t in allowed_tables}
    cte_names = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    for table in tree.find_all(exp.Table):
        if not isinstance(table.this, exp.Identifier):
            raise SQLValidationError("Table-valued functions are not allowed.")
        if table.args.get("catalog") or (table.db and table.db.lower() != "dbo"):
            raise SQLValidationError("Only dbo tables in the current database are allowed.")
        name = table.name.lower()
        if name in cte_names and not table.db:
            continue
        if name not in allowed:
            raise SQLValidationError(f"Table not permitted: {table.name}")

    limit = tree.args.get("limit")
    if limit is None:
        tree = tree.limit(max_rows)
    else:
        value = limit.expression
        if not (isinstance(value, exp.Literal) and value.is_int and int(value.name) <= max_rows):
            tree = tree.limit(max_rows)
    return tree.sql(dialect="tsql")
