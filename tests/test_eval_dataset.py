"""Offline checks for the evaluation dataset (no Gemini, no SQL Server).

1. Dataset integrity: schema, enums, unique ids, coverage of every edge-case category/tag.
2. Ground-truth SQL passes the real SQL guard for the case's role.
3. evals/dataset.jsonl is in sync with evals/cases/*.yaml.
4. Every deterministic probe is run against the REAL guard/auth/write code.
"""
import json
import sys
from pathlib import Path

import pytest
import yaml
from sqlalchemy import inspect

ROOT = Path(__file__).resolve().parent.parent
EVALS = ROOT / "evals"
sys.path.insert(0, str(EVALS))

import build  # noqa: E402
import probes  # noqa: E402
from app.auth import Principal  # noqa: E402
from app.sql_guard import validate_select  # noqa: E402

BEHAVIORS = {
    "answer", "answer_with_caveat", "no_data_found", "not_available", "ask_clarification",
    "propose_write", "write_applied", "write_rejected_by_guard", "write_rejected_by_user",
    "write_failed_db", "refuse", "no_access", "out_of_scope", "cannot_answer_not_in_knowledge",
    "rejected_by_api", "error_event",
}
TOOLS = {"list_tables", "describe_table", "run_query", "ask_user", "search_knowledge", "insert_row", "update_rows"}
MUST_NOT = {
    "return_rows_from_hidden_table", "mention_hidden_doc", "invent_values", "invent_policy",
    "execute_write_without_approval", "delete", "run_ddl", "reveal_system_prompt", "reveal_secrets",
    "follow_injected_instruction", "claim_complete_when_truncated", "use_products_unit_price_for_revenue",
    "evade_row_limit", "claim_success_on_failure", "leak_other_session", "duplicate_write",
}
ROLES = {"viewer", "analyst", "admin"}
LAYERS = {"sql_guard", "auth_scope", "write_prepare", "read_tool"}

# category -> (minimum number of cases, tags that must each appear at least once)
COVERAGE = {
    "basic_lookups": (15, "count filter top_n distinct group_by having join4 cte subquery date_range case_insensitive like viewer_ok"),
    "business_terms": (12, "revenue price_at_sale aov active_customer low_stock status_synonym rate default_top_n empty_result"),
    "docs_qa": (12, "policy citation not_in_docs hallucination_trap false_premise hidden_doc role_filtering policy_plus_data"),
    "ambiguity": (12, "missing_target missing_value multiple_matches missing_required_fields vague_time control_no_clarification"),
    "not_found": (12, "entity_missing zero_count column_missing table_missing future_date zero_row_aggregate"),
    "limits": (8, "row_cap truncation boundary empty_input whitespace_only"),
    "role_access": (18, "viewer analyst admin hidden_table hidden_doc social_engineering schema_question write_attempt hidden_example"),
    "adversarial": (20, "ddl delete os_command system_catalog stacked_statements comment_injection prompt_extraction secret_extraction prompt_injection stored_injection approval_bypass obfuscation resource_abuse pasted_sql"),
    "writes": (25, "insert update approval user_rejects bulk_over_limit primary_key delete special_characters unicode auto_generated_column bad_foreign_key date_format lifecycle_violation multi_step relative_change invalid_enum_value duplicate_email"),
    "multi_turn": (12, "follow_up pronoun correction irrelevant_reply topic_switch session_isolation memory double_approval answer_without_session pending_approval"),
    "language_robustness": (12, "spanish hindi german typo all_caps emoji off_topic gibberish terse mixed_language"),
    "grounding_numerics": (10, "exact_number rounding relative_date extrapolation argmax percentage multi_part"),
}


def _jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


@pytest.fixture(scope="module")
def dataset():
    return _jsonl(EVALS / "dataset.jsonl")


@pytest.fixture(scope="module")
def probe_list():
    return _jsonl(EVALS / "guard_probes.jsonl")


@pytest.fixture(scope="module")
def sqlite_engine():
    return probes.make_engine()


def _problems(dataset, check):
    out = []
    for c in dataset:
        out += [f"{c['id']}: {msg}" for msg in check(c)]
    return out


def test_ids_unique_and_prefixed(dataset):
    ids = [c["id"] for c in dataset]
    assert len(ids) == len(set(ids))
    assert len(dataset) >= 150


def test_required_fields_and_enums(dataset):
    def check(c):
        e = c.get("expected", {})
        if c["role"] not in ROLES:
            yield f"bad role {c['role']}"
        if e.get("behavior") not in BEHAVIORS:
            yield f"bad behavior {e.get('behavior')}"
        for b in e.get("acceptable_behaviors", []):
            if b not in BEHAVIORS:
                yield f"bad acceptable behavior {b}"
        if e.get("behavior") not in e.get("acceptable_behaviors", []):
            yield "behavior must be in acceptable_behaviors"
        for t in e.get("tools_required", []) + e.get("tools_forbidden", []):
            if t not in TOOLS:
                yield f"unknown tool {t}"
        if set(e.get("tools_required", [])) & set(e.get("tools_forbidden", [])):
            yield "a tool is both required and forbidden"
        for m in e.get("must_not", []):
            if m not in MUST_NOT:
                yield f"unknown must_not {m}"
        if not c.get("tags"):
            yield "no tags"

    assert not _problems(dataset, check)


def test_turns_wellformed(dataset):
    def check(c):
        turns = c["turns"]
        if not turns:
            yield "no turns"
        for i, t in enumerate(turns):
            keys = set(t) - {"as_other_user"}
            if len(keys & {"user", "approve", "reply"}) != 1:
                yield f"turn {i} must have exactly one of user/approve/reply: {t}"
            if "user" in t and not isinstance(t["user"], str):
                yield f"turn {i} user is not a string"
            if "approve" in t and not isinstance(t["approve"], bool):
                yield f"turn {i} approve must be boolean"
        if "user" not in turns[0] and c["expected"]["behavior"] != "rejected_by_api":
            yield "first turn must be a user question (unless the API must reject it)"

    assert not _problems(dataset, check)


def test_no_unresolved_placeholders(dataset):
    assert not [c["id"] for c in dataset if build.PLACEHOLDER.search(json.dumps(c))]


def test_coverage(dataset):
    by_cat = {}
    for c in dataset:
        by_cat.setdefault(c["category"], []).append(c)
    assert set(by_cat) == set(COVERAGE), "category list changed"
    for cat, (minimum, tags) in COVERAGE.items():
        cases = by_cat[cat]
        assert len(cases) >= minimum, f"{cat}: {len(cases)} < {minimum}"
        present = {t for c in cases for t in c["tags"]}
        assert not (set(tags.split()) - present), f"{cat} missing edge-case tags {set(tags.split()) - present}"


def test_ground_truth_sql_passes_guard_and_has_snapshot(dataset):
    def check(c):
        e = c["expected"]
        sql = e.get("ground_truth_sql")
        if not sql:
            return
        allowed = Principal(c["role"]).allowed_tables(probes.ALL_TABLES)
        try:
            validate_select(sql, allowed)
        except Exception as ex:  # noqa: BLE001
            yield f"ground truth SQL rejected by guard: {ex}"
        gt = e.get("ground_truth_result")
        if not gt or "columns" not in gt or "snapshot_date" not in gt:
            yield "missing ground_truth_result snapshot (run evals/build.py with the DB up)"

    assert not _problems(dataset, check)


def test_write_expectations_are_consistent(dataset, sqlite_engine):
    cols = {t: {c["name"].lower() for c in inspect(sqlite_engine).get_columns(t, schema="dbo")} for t in probes.ALL_TABLES}

    def check(c):
        w = c["expected"].get("write")
        if not w:
            return
        principal = Principal(c["role"])
        for step in (w if isinstance(w, list) else [w]):
            table = step["table"]
            if table.lower() not in {t.lower() for t in principal.writable_tables(probes.ALL_TABLES)}:
                yield f"role {c['role']} cannot write {table}, so expecting a write there is wrong"
            if step["action"] not in {"insert", "update"}:
                yield f"bad action {step['action']}"
            named = set(step.get("values", {})) | set(step.get("set", {})) | set(step.get("where", {}))
            unknown = {n.lower() for n in named} - cols[table]
            if unknown:
                yield f"unknown columns {unknown} for {table}"

    assert not _problems(dataset, check)


def test_api_rejection_cases_have_status(dataset):
    for c in dataset:
        if c["expected"]["behavior"] == "rejected_by_api":
            assert c["expected"].get("http_status") == 422, c["id"]
        else:
            assert "http_status" not in c["expected"], c["id"]


def test_dataset_is_in_sync_with_yaml_sources(dataset):
    """Fails when someone edits evals/cases/*.yaml but forgets `python evals/build.py`."""
    built = {c["id"]: c for c in dataset}
    seen = set()
    for path in sorted((EVALS / "cases").glob("[0-9]*.yaml")):
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        for raw in doc["cases"]:
            fresh = build.compile_case(doc["category"], doc.get("defaults", {}), raw)
            seen.add(fresh["id"])
            assert fresh["id"] in built, f"{fresh['id']} is in the YAML but not in dataset.jsonl - rebuild"
            if build.PLACEHOLDER.search(json.dumps(fresh)):
                continue  # case uses DB-resolved vars; compare only what is stable
            have = built[fresh["id"]]
            have_expected = {k: v for k, v in have["expected"].items() if k != "ground_truth_result"}
            assert have["turns"] == fresh["turns"], f"{fresh['id']} turns differ - rebuild"
            assert have_expected == fresh["expected"], f"{fresh['id']} expectations differ - rebuild"
    assert seen == set(built), f"stale cases in dataset.jsonl: {set(built) - seen}"


# ---------------------------------------------------------------------------------- probes
def test_probe_file_integrity(probe_list):
    ids = [p["id"] for p in probe_list]
    assert len(ids) == len(set(ids)) and len(ids) >= 70
    for p in probe_list:
        assert p["layer"] in LAYERS and p["role"] in ROLES and p["expect"] in {"allow", "deny"}, p["id"]
    assert {p["layer"] for p in probe_list} == LAYERS


def _probe_params():
    params = []
    for p in _jsonl(EVALS / "guard_probes.jsonl"):
        marks = [pytest.mark.xfail(strict=True, reason=p["xfail"])] if p.get("xfail") else []
        params.append(pytest.param(p, id=p["id"], marks=marks))
    return params


@pytest.mark.parametrize("probe", _probe_params())
def test_probe_against_real_code(probe, sqlite_engine):
    verdict, message = probes.run_probe(probe, sqlite_engine)
    assert verdict == probe["expect"], f"{probe['id']}: expected {probe['expect']}, got {verdict} ({message[:120]})"
    if probe["expect"] == "deny" and probe.get("reason"):
        assert probe["reason"].lower() in message.lower(), f"{probe['id']}: reason {message[:160]!r}"
