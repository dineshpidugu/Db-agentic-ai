"""Controlled row writes. Structured, parameterized insert/update only (no raw SQL, no delete).

prepare_* validate and build a preview (nothing is changed); execute_* apply it in one
transaction and write an audit_log row.
"""
from sqlalchemy import Engine, Integer, MetaData, Table, func, insert, select, text, update
from sqlalchemy.exc import NoSuchTableError

MAX_UPDATE_ROWS = 20
PREVIEW_ROWS = 5
RESERVED_TABLES = {"audit_log"}  # never writable through the chatbot


class WriteError(ValueError):
    pass


def _plain(v):
    return v if isinstance(v, (int, float, str, bool, type(None))) else str(v)


def _reflect(engine: Engine, name: str) -> Table:
    if name.lower() in RESERVED_TABLES:
        raise WriteError(f"Table not writable: {name}")
    try:
        return Table(name, MetaData(), autoload_with=engine, schema="dbo")
    except NoSuchTableError:
        raise WriteError(f"Unknown table: {name}") from None


def _auto_generated(table: Table, col) -> bool:
    if col.computed is not None or col.identity is not None:
        return True
    pk = list(table.primary_key.columns)
    return len(pk) == 1 and col is pk[0] and isinstance(col.type, Integer) and col.server_default is None


def _map_columns(table: Table, data: dict) -> dict:
    cols = {c.name.lower(): c for c in table.columns}
    out = {}
    for key, value in data.items():
        col = cols.get(str(key).lower())
        if col is None:
            raise WriteError(f"Unknown column '{key}' in {table.name}. Columns: {sorted(c.name for c in table.columns)}")
        out[col.name] = value
    return out


def _conditions(table: Table, where: dict):
    if not where:
        raise WriteError("A non-empty 'where' is required for updates.")
    mapped = _map_columns(table, where)
    return [table.c[k].is_(None) if v is None else table.c[k] == v for k, v in mapped.items()], mapped


def prepare_insert(engine: Engine, table_name: str, values: dict) -> dict:
    table = _reflect(engine, table_name)
    vals = _map_columns(table, values)
    if not vals:
        raise WriteError("No values provided.")
    for name in vals:
        if _auto_generated(table, table.c[name]):
            raise WriteError(f"Column '{name}' is auto-generated; do not set it.")
    missing = [
        c.name for c in table.columns
        if not c.nullable and c.name not in vals and not _auto_generated(table, c) and c.server_default is None
    ]
    if missing:
        raise WriteError(f"Missing required values for: {missing}. Ask the user for them.")
    return {"action": "insert", "table": table.name, "values": {k: _plain(v) for k, v in vals.items()}}


def prepare_update(engine: Engine, table_name: str, values: dict, where: dict) -> dict:
    table = _reflect(engine, table_name)
    vals = _map_columns(table, values)
    if not vals:
        raise WriteError("No values to change.")
    for name in vals:
        if name in table.primary_key.columns or _auto_generated(table, table.c[name]):
            raise WriteError(f"Column '{name}' cannot be updated.")
    conds, mapped_where = _conditions(table, where)
    with engine.connect() as conn:
        count = conn.execute(select(func.count()).select_from(table).where(*conds)).scalar_one()
        sample = conn.execute(select(table).where(*conds).limit(PREVIEW_ROWS)).mappings().all()
    if count == 0:
        raise WriteError("No rows match that condition.")
    if count > MAX_UPDATE_ROWS:
        raise WriteError(f"{count} rows match; the limit is {MAX_UPDATE_ROWS}. Use a narrower condition.")
    return {
        "action": "update", "table": table.name,
        "set": {k: _plain(v) for k, v in vals.items()},
        "where": {k: _plain(v) for k, v in mapped_where.items()},
        "matched_rows": count,
        "current_rows": [{k: _plain(v) for k, v in r.items()} for r in sample],
    }


def _audit(conn, actor: str, action: str, table: str, detail: dict) -> None:
    import json

    conn.execute(
        text("INSERT INTO dbo.audit_log(actor, action, table_name, detail) VALUES (:a, :ac, :t, :d)"),
        {"a": actor, "ac": action, "t": table, "d": json.dumps(detail, default=str)},
    )


def execute_insert(engine: Engine, prepared: dict, actor: str) -> dict:
    table = _reflect(engine, prepared["table"])
    with engine.begin() as conn:
        conn.execute(insert(table).values(prepared["values"]))  # single row; driver rowcount can be -1
        _audit(conn, actor, "insert", table.name, prepared["values"])
    return {"rows_affected": 1}


def execute_update(engine: Engine, prepared: dict, actor: str) -> dict:
    table = _reflect(engine, prepared["table"])
    conds, _ = _conditions(table, prepared["where"])
    with engine.begin() as conn:
        res = conn.execute(update(table).where(*conds).values(prepared["set"]))
        if res.rowcount != prepared["matched_rows"]:
            raise WriteError("Matched rows changed since the preview; nothing was updated.")
        _audit(conn, actor, "update", table.name, {"set": prepared["set"], "where": prepared["where"]})
    return {"rows_affected": res.rowcount}
