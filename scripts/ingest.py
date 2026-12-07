"""Build/refresh the RAG knowledge base from the live schema and docs/. Idempotent.

    python scripts/ingest.py            # embeds only new/changed chunks, drops stale ones

docs/ conventions:
  *.md / *.txt  optional front matter:  ---\\naccess: all|analyst|admin\\ntables: [orders]\\nsplit_by_table: true\\n---
  *.pdf         no front matter, so default access (analyst+admin)
  examples.yaml list of {question, sql, tables}; SQL is validated with sql_guard first
Default access without front matter is 'analyst' (fail closed).
"""
import hashlib
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import yaml
from langchain_text_splitters import RecursiveCharacterTextSplitter
from sqlalchemy import inspect

from app import db
from app.llm import embedding_id, make_embeddings
from app.rag import ALL_ROLES, KnowledgeBase
from app.settings import get_settings
from app.sql_guard import SQLValidationError, validate_select

ACCESS = {"all": ALL_ROLES, "analyst": ["analyst", "admin"], "admin": ["admin"]}
SPLITTER = RecursiveCharacterTextSplitter(chunk_size=900, chunk_overlap=100)
FRONT = re.compile(r"\A---\n(.*?)\n---\n", re.S)


def chunk_id(kind: str, source: str, text: str) -> str:
    return hashlib.sha1(f"{kind}|{source}|{text}".encode()).hexdigest()[:20]


def make(kind, source, text, tables, access):
    return {"id": chunk_id(kind, source, text), "text": text.strip(), "kind": kind,
            "source": source, "tables": sorted({t.lower() for t in tables}), "access": access}


def schema_chunks(engine) -> list[dict]:
    insp, out = inspect(engine), []
    for table in sorted(db.list_table_names(engine)):
        cols = ", ".join(
            f"{c['name']} {c['type']}{'' if c['nullable'] else ' NOT NULL'}"
            for c in insp.get_columns(table, schema="dbo")
        )
        fks = "; ".join(
            f"{','.join(fk['constrained_columns'])} -> {fk['referred_table']}({','.join(fk['referred_columns'])})"
            for fk in insp.get_foreign_keys(table, schema="dbo")
        )
        text = f"Table dbo.{table}: columns: {cols}." + (f" Foreign keys: {fks}." if fks else "")
        out.append(make("schema", f"schema:{table}", text, [table], ALL_ROLES))
    return out


def example_chunks(path: Path, known_tables: set[str]) -> list[dict]:
    out = []
    for i, ex in enumerate(yaml.safe_load(path.read_text(encoding="utf-8")) or []):
        tables = ex.get("tables", [])
        try:
            validate_select(ex["sql"], set(tables) | set())
            if not set(t.lower() for t in tables) <= {t.lower() for t in known_tables}:
                raise SQLValidationError("unknown table in 'tables'")
        except (SQLValidationError, KeyError) as e:
            print(f"  SKIP example #{i + 1} ({ex.get('question', '?')}): {e}")
            continue
        text = f"Question: {ex['question']}\nT-SQL: {ex['sql'].strip()}"
        out.append(make("example", f"examples.yaml#{i + 1}", text, tables, ALL_ROLES))
    return out


def read_doc(path: Path) -> tuple[dict, str]:
    if path.suffix.lower() == ".pdf":
        from pypdf import PdfReader

        return {}, "\n\n".join(p.extract_text() or "" for p in PdfReader(str(path)).pages)
    raw = path.read_text(encoding="utf-8")
    m = FRONT.match(raw)
    return (yaml.safe_load(m.group(1)) or {}, raw[m.end():]) if m else ({}, raw)


def doc_chunks(path: Path, known_tables: set[str]) -> list[dict]:
    meta, body = read_doc(path)
    if "access" not in meta:
        print(f"  note: {path.name} has no 'access' front matter, defaulting to analyst+admin")
    access = ACCESS[meta.get("access", "analyst")]
    base_tables = meta.get("tables", [])
    out = []
    sections = re.split(r"(?m)^## ", body)
    for idx, section in enumerate(sections):
        if not section.strip():
            continue
        if idx == 0 and meta.get("split_by_table"):
            continue  # preamble before the first '## table' heading
        text = section if idx == 0 else "## " + section
        tables = list(base_tables)
        if meta.get("split_by_table") and idx > 0:
            name = section.splitlines()[0].strip().lower()
            if name not in {t.lower() for t in known_tables}:
                print(f"  SKIP section '{name}' of {path.name}: not a known table")
                continue
            tables = [name]
        for part in SPLITTER.split_text(text):
            out.append(make("doc", path.name, f"({path.stem}) {part}", tables, access))
    return out


def main() -> None:
    s = get_settings()
    engine = db.get_engine(s.db_url)
    known = db.list_table_names(engine)
    docs = Path(__file__).resolve().parent.parent / "docs"

    chunks = schema_chunks(engine)
    for path in sorted(docs.glob("**/*")):
        if path.name == "examples.yaml":
            chunks += example_chunks(path, known)
        elif path.suffix.lower() in {".md", ".txt", ".pdf"} and path.name.lower() != "readme.md":
            chunks += doc_chunks(path, known)

    seen, unique = set(), []
    for c in chunks:
        if c["id"] not in seen:
            seen.add(c["id"])
            unique.append(c)

    kb = KnowledgeBase(s.kb_path, make_embeddings(s), embedding_id(s))
    print(kb.sync(unique))


if __name__ == "__main__":
    main()
