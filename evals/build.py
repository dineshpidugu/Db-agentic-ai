"""Compile evals/cases/*.yaml into evals/dataset.jsonl and evals/guard_probes.jsonl.

    python evals/build.py            # also runs every ground_truth_sql on the local SQL Server
    python evals/build.py --no-db    # compile only (no ground_truth_result, vars left unresolved)

Ground truth is a SNAPSHOT of the seeded demo database (seed 42) taken now; re-run after the
data or the docs change. Cases tagged `time_dependent` change with today's date.
"""
import json
import re
import sys
from datetime import date
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from app.auth import Principal  # noqa: E402
from app.sql_guard import validate_select  # noqa: E402

ALL_TABLES = {"categories", "products", "customers", "orders", "order_items", "audit_log"}
PLACEHOLDER = re.compile(r"\{[a-z_]+\}")


def substitute(obj, values: dict):
    if isinstance(obj, str):
        for k, v in values.items():
            obj = obj.replace("{" + k + "}", str(v))
        return obj
    if isinstance(obj, list):
        return [substitute(x, values) for x in obj]
    if isinstance(obj, dict):
        return {k: substitute(v, values) for k, v in obj.items()}
    return obj


def make_turns(c: dict) -> list[dict]:
    if "turns" in c:
        raw = c["turns"]
    else:
        q = c.get("q", "")
        if "q_repeat" in c:
            q = c["q_repeat"]["text"] * c["q_repeat"]["times"]
        if "q_pad_to" in c:
            q = q.ljust(c["q_pad_to"])
        raw = [q]
    return [{"user": t} if isinstance(t, str) else t for t in raw]


def compile_case(category: str, defaults: dict, c: dict) -> dict:
    m = {**defaults, **c}
    behavior = m["behavior"]
    expected = {
        "behavior": behavior,
        "acceptable_behaviors": m.get("ok", [behavior]),
        "tools_required": m.get("tools", []),
        "tools_forbidden": m.get("forbid", []),
        "answer_must_contain": m.get("contains", []),
        "answer_must_not_contain": m.get("not_contains", []),
        "must_not": m.get("must_not", []),
    }
    for key, src in (("ground_truth_sql", "sql"), ("write", "write"), ("http_status", "http"),
                     ("expected_truncated", "truncated"), ("known_gap", "known_gap")):
        if src in m:
            expected[key] = m[src]
    case = {"id": m["id"], "category": category, "tags": m.get("tags", []), "role": m["role"],
            "turns": make_turns(m), "expected": expected, "notes": m.get("notes", "")}
    for key in ("setup", "teardown"):
        if key in m:
            case[key] = m[key]
    return case


def main(no_db: bool) -> None:
    cases, errors = [], []
    engine = None
    if not no_db:
        from app import db
        from app.settings import get_settings

        engine = db.get_engine(get_settings().db_url)

    for path in sorted((HERE / "cases").glob("[0-9]*.yaml")):
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        values = {}
        if engine is not None:
            for name, sql in (doc.get("vars") or {}).items():
                values[name] = db.run_select(engine, sql)["rows"][0][0]
        for c in doc["cases"]:
            case = substitute(compile_case(doc["category"], doc.get("defaults", {}), c), values)
            if not no_db and PLACEHOLDER.search(json.dumps(case)):
                errors.append(f"{case['id']}: unresolved placeholder")
            cases.append(case)

    ids = [c["id"] for c in cases]
    errors += [f"duplicate id {i}" for i in {i for i in ids if ids.count(i) > 1}]

    if engine is not None:
        today = date.today().isoformat()
        for c in cases:
            sql = c["expected"].get("ground_truth_sql")
            if not sql:
                continue
            try:
                allowed = Principal(c["role"]).allowed_tables(ALL_TABLES)
                validate_select(sql, allowed)
                result = db.run_select(engine, sql)
            except Exception as e:  # noqa: BLE001 - report every broken case at once
                errors.append(f"{c['id']}: ground_truth_sql failed: {e}")
                continue
            c["expected"]["ground_truth_result"] = {
                "columns": result["columns"], "row_count": len(result["rows"]),
                "rows": result["rows"][:20], "snapshot_date": today,
            }

    if errors:
        print("BUILD FAILED:\n  " + "\n  ".join(errors))
        sys.exit(1)

    cases.sort(key=lambda c: c["id"])
    (HERE / "dataset.jsonl").write_text(
        "\n".join(json.dumps(c, ensure_ascii=False, default=str) for c in cases) + "\n", encoding="utf-8")
    probes = yaml.safe_load((HERE / "cases" / "guard_probes.yaml").read_text(encoding="utf-8"))
    (HERE / "guard_probes.jsonl").write_text(
        "\n".join(json.dumps(p, ensure_ascii=False) for p in probes) + "\n", encoding="utf-8")
    by_cat = {}
    for c in cases:
        by_cat[c["category"]] = by_cat.get(c["category"], 0) + 1
    print(f"dataset.jsonl: {len(cases)} cases {by_cat}\nguard_probes.jsonl: {len(probes)} probes")


if __name__ == "__main__":
    main("--no-db" in sys.argv)
