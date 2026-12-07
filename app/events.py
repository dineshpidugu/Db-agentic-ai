"""Shaping of agent events for the chat UI / SSE stream."""
import json

TOOL_RESULT_LIMIT = 20_000  # characters of one tool result sent to the client


def clip_tool_result(text: str, limit: int = TOOL_RESULT_LIMIT) -> str:
    """Fit a tool result into `limit` characters for the event stream.

    The chat UI parses a run_query result as JSON to draw a table, so a long result is shortened by dropping
    rows (and flagged with truncated/shown_rows) instead of cutting the text in the middle of the JSON. The
    agent itself always receives the full result; this only affects what is streamed to the client.
    """
    if len(text) <= limit:
        return text
    try:
        data = json.loads(text)
    except ValueError:
        return text[:limit]
    if not (isinstance(data, dict) and isinstance(data.get("rows"), list)):
        return text[:limit]
    rows = data["rows"]
    while rows:
        rows = rows[: len(rows) // 2]
        clipped = json.dumps({**data, "rows": rows, "truncated": True, "shown_rows": len(rows)})
        if len(clipped) <= limit:
            return clipped
    return text[:limit]
