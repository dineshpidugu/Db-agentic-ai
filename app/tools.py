import json

from langchain_core.tools import tool
from langgraph.types import interrupt
from sqlalchemy import Engine

from app import db, writes
from app.rag import format_hits
from app.sql_guard import SQLValidationError, validate_select


def _json_object(raw: str, label: str) -> dict:
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        raise writes.WriteError(f"{label} must be a valid JSON object.") from None
    if not isinstance(data, dict):
        raise writes.WriteError(f"{label} must be a JSON object.")
    return data


def build_tools(
    engine: Engine,
    allowed_tables: set[str],
    max_rows: int,
    max_length: int = 2000,
    writable_tables: set[str] = frozenset(),
    actor: str = "",
    kb=None,
    role: str = "viewer",
    rag_top_k: int = 4,
):
    """LangChain tools scoped to one caller's permitted tables."""
    allowed_lower = {t.lower() for t in allowed_tables}
    writable_lower = {t.lower() for t in writable_tables}

    @tool
    def list_tables() -> str:
        """List the tables you may query."""
        return json.dumps(sorted(allowed_tables))

    @tool
    def describe_table(table_name: str) -> str:
        """Describe the columns of one table."""
        if table_name.lower() not in allowed_lower:
            return f"Error: table not permitted: {table_name}"
        return json.dumps(db.describe(engine, table_name))

    @tool
    def run_query(sql: str) -> str:
        """Run ONE read-only T-SQL SELECT statement and return the rows as JSON."""
        try:
            safe = validate_select(sql, allowed_tables, max_length, max_rows)
            return json.dumps(db.run_select(engine, safe, max_rows=max_rows))
        except SQLValidationError as e:
            return f"Error: {e}"
        except Exception as e:  # DB errors go back to the agent so it can self-correct
            return f"Database error: {e}"

    @tool
    def ask_user(question: str) -> str:
        """Ask the human a short clarifying question when the request is ambiguous, a value
        is missing, or you cannot find what they mean. Returns their answer."""
        return str(interrupt({"type": "question", "question": question}))

    tools = [list_tables, describe_table, run_query, ask_user]
    if kb is not None:

        @tool
        def search_knowledge(query: str) -> str:
            """Search the knowledge base: business definitions (revenue, active customer...),
            policies, data-entry rules, table descriptions and similar past question->SQL
            examples. Use it before writing SQL for business terms, and for policy questions.
            Only returns what the current user is allowed to see."""
            try:
                return format_hits(kb.search(query, role, allowed_tables, rag_top_k))
            except Exception as e:
                return f"Knowledge search unavailable: {e}"

        tools.append(search_knowledge)
    if not writable_lower:
        return tools

    def _confirm(prepared: dict) -> bool:
        decision = interrupt({"type": "approval", **prepared})
        return bool(decision.get("approve")) if isinstance(decision, dict) else False

    def _guarded(fn) -> tuple[object, str | None]:
        """Run fn, turning failures into text for the agent. Never wrap interrupt() in this:
        LangGraph pauses by raising an exception that must propagate."""
        try:
            return fn(), None
        except writes.WriteError as e:
            return None, f"Error: {e}"
        except Exception as e:
            return None, f"Database error: {e}"

    @tool
    def insert_row(table_name: str, values_json: str) -> str:
        """Insert ONE row. values_json is a JSON object mapping column name to value.
        Never invent values: use ask_user for anything missing. The user must approve first."""
        if table_name.lower() not in writable_lower:
            return f"Error: you may not write to table: {table_name}"
        prepared, err = _guarded(
            lambda: writes.prepare_insert(engine, table_name, _json_object(values_json, "values_json"))
        )
        if err:
            return err
        if not _confirm(prepared):  # pauses here until the user approves/rejects
            return "The user rejected this change. Ask what they want instead."
        result, err = _guarded(lambda: writes.execute_insert(engine, prepared, actor))
        return err or json.dumps(result)

    @tool
    def update_rows(table_name: str, set_json: str, where_json: str) -> str:
        """Update existing rows. set_json: JSON object of column -> new value. where_json: JSON
        object of column -> value that identifies the rows (equality, e.g. the primary key).
        Look the rows up with run_query first. The user must approve first."""
        if table_name.lower() not in writable_lower:
            return f"Error: you may not write to table: {table_name}"
        prepared, err = _guarded(
            lambda: writes.prepare_update(
                engine, table_name, _json_object(set_json, "set_json"), _json_object(where_json, "where_json")
            )
        )
        if err:
            return err
        if not _confirm(prepared):
            return "The user rejected this change. Ask what they want instead."
        result, err = _guarded(lambda: writes.execute_update(engine, prepared, actor))
        return err or json.dumps(result)

    return tools + [insert_row, update_rows]
