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


def run_select(engine: Engine, sql: str) -> dict:
    with engine.connect() as conn:
        result = conn.execute(text(sql))
        columns = list(result.keys())
        rows = [[_jsonable(v) for v in r] for r in result.fetchall()]
    return {"columns": columns, "rows": rows}


def _jsonable(v):
    return v if isinstance(v, (int, float, str, bool, type(None))) else str(v)
