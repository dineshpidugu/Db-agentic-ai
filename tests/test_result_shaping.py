"""Row-cap truncation flag (db.run_select) and fitting tool results into SSE events (events.clip_tool_result).

Both are about what the chat UI and the agent are told about a query result: the UI parses run_query output as
JSON to draw a table, and the agent must be able to say that a result was cut at the role's row cap.
"""
import json

from app import db
from app.events import TOOL_RESULT_LIMIT, clip_tool_result


# ---- db.run_select: truncated flag. The SQL guard rewrites TOP to the cap, so the database never returns
# more than max_rows; reaching the cap is the only signal that rows may be missing.
def test_reaching_the_cap_is_flagged(engine):
    out = db.run_select(engine, "SELECT name FROM dbo.products LIMIT 10", max_rows=10)
    assert len(out["rows"]) == 10 and out["truncated"] is True


def test_result_below_the_cap_is_not_flagged(engine):
    out = db.run_select(engine, "SELECT name FROM dbo.products LIMIT 5", max_rows=10)
    assert len(out["rows"]) == 5 and out["truncated"] is False


def test_no_cap_means_never_flagged(engine):
    out = db.run_select(engine, "SELECT name FROM dbo.products")
    assert len(out["rows"]) == 25 and out["truncated"] is False


# ---- events.clip_tool_result
def _query_result(n_rows: int) -> str:
    rows = [[i, f"product number {i}", i * 1.5] for i in range(n_rows)]
    return json.dumps({"columns": ["id", "name", "price"], "rows": rows, "truncated": False})


def test_small_results_are_untouched():
    text = _query_result(3)
    assert clip_tool_result(text) == text


def test_large_query_result_stays_valid_json_with_fewer_rows():
    text = _query_result(2000)
    assert len(text) > TOOL_RESULT_LIMIT  # the old fixed 2000-char cut would have broken this JSON
    clipped = clip_tool_result(text)
    data = json.loads(clipped)  # the chat UI does exactly this to draw the table
    assert len(clipped) <= TOOL_RESULT_LIMIT
    assert data["columns"] == ["id", "name", "price"]
    assert data["truncated"] is True
    assert 0 < data["shown_rows"] == len(data["rows"]) < 2000
    assert data["rows"][0] == [0, "product number 0", 0.0]  # the first rows are kept, in order


def test_custom_limit_is_respected():
    clipped = clip_tool_result(_query_result(200), limit=600)
    assert len(clipped) <= 600 and json.loads(clipped)["truncated"] is True


def test_plain_text_is_cut_at_the_limit():
    assert clip_tool_result("x" * 50_000, limit=1000) == "x" * 1000


def test_json_without_rows_is_cut_as_text():
    text = json.dumps(["t" * 40] * 100)
    assert clip_tool_result(text, limit=500) == text[:500]


def test_rows_that_cannot_fit_at_all_fall_back_to_text():
    text = json.dumps({"columns": ["c" * 3000], "rows": [[1]]})
    assert clip_tool_result(text, limit=500) == text[:500]
