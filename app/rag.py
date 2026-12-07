"""Small role-aware knowledge base for RAG.

A pure-Python vector store persisted as JSON (a few hundred chunks do not need a vector
database, and this avoids native dependencies). Access is enforced IN CODE before ranking:
a chunk is only a candidate if the caller's role is in chunk.access AND every table the
chunk concerns is readable by the caller. The LLM never sees filtered-out chunks.
"""
import json
import math
from pathlib import Path
from typing import Protocol

try:  # numpy is optional; fall back to pure Python
    import numpy as np
except ImportError:  # pragma: no cover
    np = None

ALL_ROLES = ["viewer", "analyst", "admin"]
LEGACY_EMBEDDING_ID = "gemini:gemini-embedding-001"  # files created before embedding_id was stored


class Embeddings(Protocol):
    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...
    def embed_query(self, text: str) -> list[float]: ...


def _cosine_rank(query: list[float], vectors: list[list[float]]) -> list[float]:
    if np is not None:
        m = np.asarray(vectors, dtype=float)
        q = np.asarray(query, dtype=float)
        denom = np.linalg.norm(m, axis=1) * np.linalg.norm(q)
        return list((m @ q) / np.where(denom == 0, 1.0, denom))
    qn = math.sqrt(sum(x * x for x in query)) or 1.0
    out = []
    for v in vectors:
        vn = math.sqrt(sum(x * x for x in v)) or 1.0
        out.append(sum(a * b for a, b in zip(query, v)) / (qn * vn))
    return out


class KnowledgeBase:
    """Chunk dict keys: id, text, kind (schema|example|doc), source, tables, access."""

    def __init__(self, path: str | Path, embeddings: Embeddings | None = None, embedding_id: str | None = None):
        """embedding_id names the model that `embeddings` uses (see app.llm.embedding_id). Vectors
        from different models are not comparable, so the id is stored with the data: a mismatch
        makes sync() rebuild everything and search() refuse. Files written before this field
        existed were built with Gemini embeddings."""
        self.path = Path(path)
        self.embeddings = embeddings
        self.records: list[dict] = []
        self.stored_id: str | None = None
        if self.path.exists():
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.records = data.get("records", [])
            self.stored_id = data.get("embedding_id", LEGACY_EMBEDDING_ID)
        self.embedding_id = embedding_id or self.stored_id or "unspecified"

    def __len__(self) -> int:
        return len(self.records)

    @property
    def compatible(self) -> bool:
        """False when the stored vectors were made by a different embedding model."""
        return self.stored_id is None or self.stored_id == self.embedding_id

    def sync(self, chunks: list[dict]) -> dict:
        """Make the store exactly match `chunks`; only new/changed chunk ids are embedded.
        If the embedding model changed, every chunk is re-embedded."""
        rebuilt = not self.compatible
        existing = {} if rebuilt else {r["id"]: r for r in self.records}
        new = [c for c in chunks if c["id"] not in existing]
        vectors = self.embeddings.embed_documents([c["text"] for c in new]) if new else []
        fresh = {c["id"]: {**c, "vector": v} for c, v in zip(new, vectors)}
        removed = len(set(r["id"] for r in self.records) - {c["id"] for c in chunks}) if not rebuilt else 0
        self.records = [existing.get(c["id"]) or fresh[c["id"]] for c in chunks]
        self.stored_id = self.embedding_id
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps({"embedding_id": self.embedding_id, "records": self.records}), encoding="utf-8"
        )
        return {"total": len(self.records), "embedded": len(new), "removed": removed, "rebuilt": rebuilt}

    def visible(self, role: str, allowed_tables: set[str]) -> list[dict]:
        allowed = {t.lower() for t in allowed_tables}
        return [
            r for r in self.records
            if role in r["access"] and all(t.lower() in allowed for t in r.get("tables", []))
        ]

    def search(self, query: str, role: str, allowed_tables: set[str], k: int = 4) -> list[dict]:
        if not self.compatible:
            raise RuntimeError(
                f"knowledge base was built with {self.stored_id} but {self.embedding_id} is configured; "
                "rebuild it with scripts/ingest.py"
            )
        candidates = self.visible(role, allowed_tables)
        if not candidates:
            return []
        scores = _cosine_rank(self.embeddings.embed_query(query), [r["vector"] for r in candidates])
        ranked = sorted(zip(scores, candidates), key=lambda p: p[0], reverse=True)[:k]
        return [{**{key: r[key] for key in ("kind", "source", "text")}, "score": round(float(s), 3)} for s, r in ranked]


def format_hits(hits: list[dict]) -> str:
    if not hits:
        return "No relevant knowledge found."
    return "\n\n".join(f"[{h['kind']}:{h['source']}] {h['text']}" for h in hits)
