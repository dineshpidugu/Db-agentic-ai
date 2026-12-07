# Knowledge base sources

These files feed the chatbot's RAG search (`python scripts/ingest.py`). They are SAMPLE business
rules written for the demo database; edit them to match your real definitions, then re-run ingest.

Front matter (md/txt): `access: all | analyst | admin`, optional `tables: [..]`, `split_by_table: true`.
Files without `access` default to analyst+admin. Drop your own pdf/md/txt files in this folder.
