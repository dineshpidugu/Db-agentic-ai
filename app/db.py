from functools import lru_cache

from sqlalchemy import Engine, create_engine, inspect, text


@lru_cache
def get_engine(url: str) -> Engine:
    return create_engine(url, pool_pre_ping=True)


def list_table_names(engine: Engine) -> set[str]:
    return set(inspect(engine).get_table_names(schema="dbo"))


def describe(engine: Engine, table: str) -> list[dict]:
    cols = inspect(engine).get_columns(table, schema="dbo")
    return [{"name": c["name"], "type": str(c["type"]), "nullable": c["nullable"]} for c in cols]


def run_select(engine: Engine, sql: str, max_rows: int | None = None) -> dict:
    """Run an already validated SELECT.

    `truncated` is True when the result reached `max_rows`, so rows may be missing. The SQL guard rewrites TOP
    to the role's cap, so the database never returns more than that and reaching it is the only signal (a
    result of exactly max_rows rows is also flagged: it cannot be told apart from a cut one).
    """
    with engine.connect() as conn:
        result = conn.execute(text(sql))
        columns = list(result.keys())
        rows = [[_jsonable(v) for v in r] for r in result.fetchall()]
    return {"columns": columns, "rows": rows, "truncated": max_rows is not None and len(rows) >= max_rows}


def _jsonable(v):
    return v if isinstance(v, (int, float, str, bool, type(None))) else str(v)
