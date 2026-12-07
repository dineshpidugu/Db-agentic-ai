import json

import pytest

from app.agent import LLMAgentRunner
from app.llm import PROVIDERS, chat_model_name, embedding_id, make_chat_model, make_embeddings
from app.rag import LEGACY_EMBEDDING_ID, KnowledgeBase
from app.settings import Settings
from tests.test_rag import CHUNKS, FakeEmbeddings


def test_defaults_keep_gemini():
    s = Settings()
    assert s.llm_provider == "gemini" and s.ollama_num_ctx == 8192 and s.temperature == 0.0


def test_unknown_provider_rejected():
    with pytest.raises(ValueError, match="LLM_PROVIDER"):
        make_chat_model(Settings(llm_provider="openai"))
    assert set(PROVIDERS) == {"gemini", "ollama"}


def test_ollama_factories_use_settings():
    s = Settings(llm_provider="ollama", ollama_model="m:1b", ollama_base_url="http://h:1234",
                 ollama_num_ctx=4096, ollama_embedding_model="emb-x")
    chat = make_chat_model(s)
    assert type(chat).__name__ == "ChatOllama"
    assert (chat.model, chat.base_url, chat.num_ctx, chat.temperature) == ("m:1b", "http://h:1234", 4096, 0.0)
    assert chat.num_predict == 1024  # reply cap: a looping local model must not run until the context is full
    assert chat.client_kwargs == {"timeout": 120.0}  # a wedged Ollama must fail fast, not hang the agent
    assert make_embeddings(s).client_kwargs == {"timeout": 60.0}
    emb = make_embeddings(s)
    assert type(emb).__name__ == "OllamaEmbeddings" and emb.model == "emb-x"
    assert chat_model_name(s) == "m:1b" and embedding_id(s) == "ollama:emb-x"


def test_reasoning_only_sent_when_configured():
    assert make_chat_model(Settings(llm_provider="ollama")).reasoning is None
    assert make_chat_model(Settings(llm_provider="ollama", ollama_reasoning=False)).reasoning is False


def test_gemini_factory_selected():
    s = Settings(llm_provider="gemini", google_api_key="x", gemini_model="g-1")
    assert type(make_chat_model(s)).__name__ == "ChatGoogleGenerativeAI"
    assert embedding_id(s) == "gemini:gemini-embedding-001" and chat_model_name(s) == "g-1"


# ---- embedding model guard: vectors from different models must never be mixed
def test_changing_embedding_model_rebuilds_everything(tmp_path):
    path = tmp_path / "kb.json"
    first = FakeEmbeddings()
    KnowledgeBase(path, first, "ollama:a").sync(CHUNKS)
    assert json.loads(path.read_text())["embedding_id"] == "ollama:a" and len(first.embedded) == 4

    second = FakeEmbeddings()
    kb = KnowledgeBase(path, second, "ollama:b")
    assert not kb.compatible
    stats = kb.sync(CHUNKS)
    assert stats["rebuilt"] is True and stats["embedded"] == 4 and len(second.embedded) == 4
    assert kb.compatible and json.loads(path.read_text())["embedding_id"] == "ollama:b"


def test_search_refuses_on_embedding_mismatch(tmp_path):
    path = tmp_path / "kb.json"
    KnowledgeBase(path, FakeEmbeddings(), "ollama:a").sync(CHUNKS)
    kb = KnowledgeBase(path, FakeEmbeddings(), "ollama:b")
    with pytest.raises(RuntimeError, match="rebuild it with scripts/ingest.py"):
        kb.search("revenue", "admin", {"orders", "order_items"})


def test_legacy_file_is_treated_as_gemini(tmp_path):
    path = tmp_path / "kb.json"
    KnowledgeBase(path, FakeEmbeddings(), "x").sync(CHUNKS)
    data = json.loads(path.read_text())
    del data["embedding_id"]  # file written before the field existed
    path.write_text(json.dumps(data))
    assert KnowledgeBase(path, FakeEmbeddings(), LEGACY_EMBEDDING_ID).compatible
    assert not KnowledgeBase(path, FakeEmbeddings(), "ollama:nomic-embed-text").compatible


def test_same_model_sync_stays_incremental(tmp_path):
    path = tmp_path / "kb.json"
    emb = FakeEmbeddings()
    KnowledgeBase(path, emb, "ollama:a").sync(CHUNKS)
    again = KnowledgeBase(path, emb, "ollama:a").sync(CHUNKS)
    assert again["embedded"] == 0 and again["rebuilt"] is False


def test_runner_disables_rag_on_mismatch_instead_of_failing(tmp_path, caplog):
    path = tmp_path / "kb.json"
    KnowledgeBase(path, FakeEmbeddings(), "gemini:gemini-embedding-001").sync(CHUNKS)
    runner = LLMAgentRunner(Settings(llm_provider="ollama", kb_path=str(path)))
    with caplog.at_level("WARNING"):
        assert runner._knowledge() is None
    assert "RAG disabled" in caplog.text
    ok = LLMAgentRunner(Settings(llm_provider="gemini", google_api_key="x", kb_path=str(path)))
    assert ok._knowledge() is not None
