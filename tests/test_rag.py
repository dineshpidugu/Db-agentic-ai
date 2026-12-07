import hashlib
import re
import sys
from pathlib import Path

import pytest

from app.rag import ALL_ROLES, KnowledgeBase, format_hits
from app.tools import build_tools

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import ingest  # noqa: E402


class FakeEmbeddings:
    """Deterministic bag-of-words hashing; counts calls so tests can assert what was embedded."""

    def __init__(self):
        self.embedded = []

    def _vec(self, text):
        v = [0.0] * 64
        for w in re.findall(r"[a-z_]+", text.lower()):
            v[int(hashlib.md5(w.encode()).hexdigest(), 16) % 64] += 1.0
        return v

    def embed_documents(self, texts):
        self.embedded += texts
        return [self._vec(t) for t in texts]

    def embed_query(self, text):
        return self._vec(text)


def chunk(text, tables=(), access=ALL_ROLES, kind="doc", source="s.md"):
    return ingest.make(kind, source, text, list(tables), list(access))


CHUNKS = [
    chunk("revenue is the sum of quantity times unit price of orders", ["orders", "order_items"], ["analyst", "admin"]),
    chunk("audit log records every insert and update by actor", ["audit_log"], ["admin"]),
    chunk("returns are accepted within thirty days of delivery", [], ALL_ROLES),
    chunk("products have a name price and stock", ["products"], ALL_ROLES),
]


@pytest.fixture
def kb(tmp_path):
    emb = FakeEmbeddings()
    k = KnowledgeBase(tmp_path / "kb.json", emb)
    k.sync(CHUNKS)
    k.emb = emb
    return k


def test_sync_is_idempotent_and_incremental(kb, tmp_path):
    assert len(kb.emb.embedded) == 4
    again = KnowledgeBase(tmp_path / "kb.json", kb.emb)  # reloaded from disk
    stats = again.sync(CHUNKS)
    assert stats == {"total": 4, "embedded": 0, "removed": 0, "rebuilt": False}
    stats = again.sync(CHUNKS[:3] + [chunk("brand new text")])
    assert stats == {"total": 4, "embedded": 1, "removed": 1, "rebuilt": False}


def test_ranking_finds_relevant_chunk(kb):
    hits = kb.search("how is revenue calculated", "admin", {"orders", "order_items", "audit_log", "products"}, k=1)
    assert "revenue" in hits[0]["text"]


def test_viewer_never_sees_restricted_chunks(kb):
    allowed = {"products", "categories"}  # viewer's readable tables
    for query in ["revenue orders", "audit log actor", "insert update", "anything"]:
        texts = " ".join(h["text"] for h in kb.search(query, "viewer", allowed, k=10))
        assert "audit log" not in texts and "revenue" not in texts
    visible = {r["text"] for r in kb.visible("viewer", allowed)}
    assert visible == {CHUNKS[2]["text"], CHUNKS[3]["text"]}


def test_role_and_table_must_both_match(kb):
    # analyst may read orders but the audit chunk is admin-only and needs audit_log
    texts = [r["text"] for r in kb.visible("analyst", {"orders", "order_items", "products"})]
    assert any("revenue" in t for t in texts) and not any("audit log" in t for t in texts)
    # right role but missing table -> hidden
    assert not [r for r in kb.visible("admin", {"products"}) if "revenue" in r["text"]]


def test_format_hits():
    assert format_hits([]) == "No relevant knowledge found."
    assert format_hits([{"kind": "doc", "source": "a.md", "text": "hi"}]) == "[doc:a.md] hi"


def test_search_tool_scoped_by_role(kb, engine):
    def tools(role, allowed):
        return {t.name: t for t in build_tools(engine, allowed, 10, kb=kb, role=role)}

    assert "search_knowledge" in tools("viewer", {"products"})
    out = tools("viewer", {"products"})["search_knowledge"].invoke({"query": "audit log revenue"})
    assert "audit log records" not in out and "revenue is" not in out
    out = tools("admin", {"audit_log", "orders", "order_items"})["search_knowledge"].invoke({"query": "audit log"})
    assert "audit log records" in out


def test_tool_absent_without_kb(engine):
    assert "search_knowledge" not in {t.name for t in build_tools(engine, {"products"}, 10)}


def test_tool_survives_embedding_failure(engine, kb):
    kb.embeddings = None  # search will raise
    t = {x.name: x for x in build_tools(engine, {"products"}, 10, kb=kb, role="admin")}
    assert "unavailable" in t["search_knowledge"].invoke({"query": "x"})


def test_example_chunks_skip_invalid_sql(tmp_path, capsys):
    f = tmp_path / "examples.yaml"
    f.write_text(
        "- question: ok\n  tables: [products]\n  sql: SELECT name FROM products\n"
        "- question: writes\n  tables: [products]\n  sql: DELETE FROM products\n"
        "- question: wrong tables\n  tables: [products]\n  sql: SELECT * FROM orders\n"
        "- question: unknown table\n  tables: [ghost]\n  sql: SELECT * FROM ghost\n",
        encoding="utf-8",
    )
    out = ingest.example_chunks(f, {"products", "orders"})
    assert [c["source"] for c in out] == ["examples.yaml#1"]
    assert out[0]["tables"] == ["products"] and "SKIP" in capsys.readouterr().out


def test_doc_chunks_front_matter_and_default_access(tmp_path):
    (tmp_path / "a.md").write_text("---\naccess: admin\ntables: [orders]\n---\n# T\n## One\nhello\n", encoding="utf-8")
    (tmp_path / "b.md").write_text("no front matter here", encoding="utf-8")
    a = ingest.doc_chunks(tmp_path / "a.md", {"orders"})
    assert a and all(c["access"] == ["admin"] and c["tables"] == ["orders"] for c in a)
    b = ingest.doc_chunks(tmp_path / "b.md", {"orders"})
    assert b[0]["access"] == ["analyst", "admin"]  # fail closed: viewers excluded


def test_split_by_table_sets_tables_and_skips_unknown(tmp_path):
    (tmp_path / "n.md").write_text(
        "---\naccess: all\nsplit_by_table: true\n---\n# Notes\n## orders\nabout orders\n## ghost\nnope\n",
        encoding="utf-8",
    )
    out = ingest.doc_chunks(tmp_path / "n.md", {"orders", "products"})
    assert [c["tables"] for c in out] == [["orders"]]


def test_shipped_docs_are_consistent():
    """The real docs/ files parse, and examples reference only known tables and valid SQL."""
    docs = Path(__file__).resolve().parent.parent / "docs"
    known = {"categories", "products", "customers", "orders", "order_items", "audit_log"}
    examples = ingest.example_chunks(docs / "examples.yaml", known)
    import yaml

    assert len(examples) == len(yaml.safe_load((docs / "examples.yaml").read_text(encoding="utf-8")))
    for p in docs.glob("*.md"):
        if p.name != "README.md":
            assert ingest.doc_chunks(p, known), p.name


def test_pure_python_fallback_matches_numpy(monkeypatch):
    from app import rag

    q, vs = [1.0, 0.0, 1.0], [[1.0, 0.0, 1.0], [0.0, 1.0, 0.0], [0.0, 0.0, 0.0]]
    with_np = rag._cosine_rank(q, vs)
    monkeypatch.setattr(rag, "np", None)
    without = rag._cosine_rank(q, vs)
    assert [round(float(x), 6) for x in with_np] == [round(x, 6) for x in without] == [1.0, 0.0, 0.0]
