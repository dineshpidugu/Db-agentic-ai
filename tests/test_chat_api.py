import json

import pytest
from fastapi.testclient import TestClient

from app.auth import Principal
from app.main import app, get_runner
from app.settings import Settings, get_settings


class FakeRunner:
    def __init__(self):
        self.calls = []

    async def stream(self, principal, session_id, *, question=None, resume=None):
        self.calls.append((principal.role, session_id, question, resume))
        if question == "add":
            yield {"type": "approval", "action": "insert", "table": "products", "values": {"name": "x"}}
        elif question == "vague":
            yield {"type": "question", "question": "Which one?"}
        elif resume is not None:
            yield {"type": "answer", "content": f"resumed: {resume}"}
        else:
            yield {"type": "tool_call", "name": "list_tables", "args": {}}
            yield {"type": "answer", "content": f"echo: {question}"}


@pytest.fixture
def client():
    runner = FakeRunner()
    app.dependency_overrides[get_runner] = lambda: runner
    app.dependency_overrides[get_settings] = lambda: Settings(api_keys="viewer:vk,admin:ak")
    c = TestClient(app)
    c.runner = runner
    yield c
    app.dependency_overrides.clear()


H = {"x-api-key": "vk"}


def test_requires_api_key(client):
    assert client.post("/chat", json={"question": "hi"}).status_code == 401
    assert client.post("/chat", json={"question": "hi"}, headers={"x-api-key": "nope"}).status_code == 401


def test_chat_returns_answer_steps_and_session(client):
    r = client.post("/chat", json={"question": "hi"}, headers=H).json()
    assert r["answer"] == "echo: hi" and r["pending"] is None
    assert r["steps"][0]["name"] == "list_tables" and r["session_id"]
    assert client.runner.calls[0][0] == "viewer"


def test_clarifying_question_then_answer_resumes_same_session(client):
    first = client.post("/chat", json={"question": "vague"}, headers=H).json()
    assert first["pending"] == {"type": "question", "question": "Which one?"}
    second = client.post("/chat", json={"session_id": first["session_id"], "answer": "the red one"}, headers=H).json()
    assert second["answer"] == "resumed: the red one"
    assert client.runner.calls[-1][1:] == (first["session_id"], None, "the red one")


def test_approval_flow(client):
    first = client.post("/chat", json={"question": "add"}, headers=H).json()
    assert first["pending"]["type"] == "approval" and first["pending"]["table"] == "products"
    second = client.post("/chat", json={"session_id": first["session_id"], "approve": True}, headers=H).json()
    assert client.runner.calls[-1][3] == {"approve": True}
    assert second["answer"].startswith("resumed")


def test_stream_sse(client):
    r = client.post("/chat/stream", json={"question": "hi"}, headers={"x-api-key": "ak"})
    lines = [l for l in r.text.split("\n\n") if l]
    assert json.loads(lines[0][6:])["type"] == "session"
    assert json.loads(lines[1][6:])["type"] == "tool_call"
    assert lines[-1] == "data: [DONE]"
    assert client.runner.calls[0][0] == "admin"


@pytest.mark.parametrize(
    "body",
    [
        {"question": ""},
        {},
        {"question": "a", "answer": "b"},
        {"answer": "no session"},
        {"approve": True},
    ],
)
def test_invalid_requests_rejected(client, body):
    assert client.post("/chat", json=body, headers=H).status_code == 422


def test_write_scopes():
    tables = {"products", "customers", "orders", "order_items", "categories", "audit_log"}
    assert Principal("viewer").writable_tables(tables) == set()
    assert Principal("analyst").writable_tables(tables) == {"products", "customers", "orders", "order_items"}
    assert Principal("admin").writable_tables(tables) == tables - {"audit_log"}


def test_me_reports_role_and_write_ability(client):
    assert client.get("/me").status_code == 401
    assert client.get("/me", headers=H).json() == {"role": "viewer", "can_write": False}
    assert client.get("/me", headers={"x-api-key": "ak"}).json() == {"role": "admin", "can_write": True}


def test_frontend_is_served(client):
    r = client.get("/")
    assert r.status_code == 200 and "DB Assistant" in r.text
