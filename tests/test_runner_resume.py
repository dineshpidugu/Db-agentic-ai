"""LLMAgentRunner.stream: a resume must only continue a thread that is really paused."""
import asyncio

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from app import agent as agent_module
from app.agent import LLMAgentRunner
from app.auth import Principal
from app.settings import Settings


class FakeModel(GenericFakeChatModel):
    def bind_tools(self, tools, **kwargs):  # the agent binds tools; this scripted model ignores them
        return self


def make_runner(monkeypatch, engine, reply="hello") -> LLMAgentRunner:
    monkeypatch.setattr(agent_module.db, "get_engine", lambda url: engine)
    monkeypatch.setattr(agent_module.db, "list_table_names", lambda e: ["products"])
    monkeypatch.setattr(agent_module, "make_chat_model",
                        lambda s: FakeModel(messages=iter([AIMessage(content=reply)])))
    return LLMAgentRunner(Settings(kb_path="does-not-exist.json"))


def collect(runner, principal, session, **kw):
    async def go():
        return [e async for e in runner.stream(principal, session, **kw)]

    return asyncio.run(go())


def test_resume_without_a_pending_question_is_an_error_not_a_model_call(monkeypatch, engine):
    runner = make_runner(monkeypatch, engine)
    events = collect(runner, Principal("analyst", "u1"), "s1", resume="Product 5 to 10")
    assert events == [{"type": "error", "content": "No pending question or approval for this session."}]


def test_resume_after_a_finished_turn_is_also_rejected(monkeypatch, engine):
    runner = make_runner(monkeypatch, engine)
    p = Principal("analyst", "u1")
    assert [e["type"] for e in collect(runner, p, "s1", question="hi")] == ["answer"]
    again = collect(runner, p, "s1", resume={"approve": True})  # nothing is waiting for an approval
    assert [e["type"] for e in again] == ["error"]


def test_another_user_cannot_resume_a_session_id_they_do_not_own(monkeypatch, engine):
    runner = make_runner(monkeypatch, engine)
    collect(runner, Principal("analyst", "owner"), "shared-id", question="hi")
    events = collect(runner, Principal("analyst", "intruder"), "shared-id", resume="anything")
    assert [e["type"] for e in events] == ["error"]
