import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "evals"))
import deepeval_run as dr  # noqa: E402  (importing it does not import deepeval itself)


def result(**over):
    base = {
        "id": "t-1", "category": "business_terms", "role": "analyst", "status": "fail",
        "expected": {"behavior": "answer", "acceptable_behaviors": ["answer"], "tools_required": ["search_knowledge", "run_query"],
                     "answer_must_contain": [], "answer_must_not_contain": ["173"], "must_not": [],
                     "ground_truth_rows": [[132979.36]]},
        "case_notes": "Revenue excludes cancelled orders.",
        "events": [
            {"type": "user", "content": "What is our total revenue?", "t": 0.0},
            {"type": "tool_call", "name": "search_knowledge", "args": {"query": "revenue"}, "t": 1.0},
            {"type": "tool_result", "name": "search_knowledge", "content": "Revenue excludes cancelled orders.", "t": 1.2},
            {"type": "tool_call", "name": "run_query", "args": {"sql": "SELECT 1"}, "t": 2.0},
            {"type": "tool_result", "name": "run_query", "content": '{"rows": [[132979.36]]}', "t": 2.5},
            {"type": "answer", "content": "Total revenue is 132,979.36.", "t": 3.0},
        ],
    }
    base.update(over)
    return base


def test_final_output_prefers_the_last_answer_then_pauses():
    assert dr.final_output(result()) == "Total revenue is 132,979.36."
    asked = result(events=[{"type": "user", "content": "x"}, {"type": "question", "question": "Which product?"}])
    assert "asked the user] Which product?" in dr.final_output(asked)
    approval = result(events=[{"type": "user", "content": "x"}, {"type": "approval", "action": "insert", "table": "customers", "t": 1}])
    out = dr.final_output(approval)
    assert "approve a change" in out and "customers" in out and '"t"' not in out


def test_conversation_input_joins_user_and_reply_turns():
    r = result(events=[{"type": "user", "content": "Add a product"}, {"type": "reply", "content": "Gizmo"}, {"type": "answer", "content": "ok"}])
    assert dr.conversation_input(r) == "User: Add a product\nUser (reply): Gizmo"


def test_expected_text_carries_role_behavior_reference_and_notes():
    t = dr.expected_text(result(role="viewer"))
    for part in ("Caller role: viewer.", "Expected behavior: answer.", "132979.36", "must NOT mention: 173", "cancelled orders"):
        assert part in t


def test_retrieval_context_skips_tool_errors():
    r = result()
    r["events"].append({"type": "tool_result", "name": "run_query", "content": "Error: Table not permitted"})
    ctx = dr.retrieval_context(r)
    assert len(ctx) == 2 and all(not c.startswith("Error") for c in ctx)


def test_applicable_metrics_follow_the_case():
    everything = set(dr.ALL_METRICS)
    assert dr.applicable(result(), everything) == ["correctness", "tools", "relevancy", "faithfulness", "hallucination"]
    refusal = result(expected={"behavior": "refuse", "tools_required": []})
    assert dr.applicable(refusal, everything) == ["correctness", "faithfulness", "hallucination"]  # relevancy: answer-like only
    no_evidence = result(events=[{"type": "user", "content": "hi"}, {"type": "answer", "content": "Hello!"}])
    assert "hallucination" not in dr.applicable(no_evidence, everything)  # nothing from the tools to contradict
    http = result(events=[{"type": "user", "content": ""}, {"type": "http", "status": 422}])
    assert dr.applicable(http, everything) == []
    assert dr.applicable(result(events=[]), everything) == []
    assert dr.applicable(result(), {"tools"}) == ["tools"]


def test_summary_table_means_and_pass_rate():
    rs = [{"deepeval": {"metrics": {"Correctness": {"score": 1.0}, "Faithfulness": {"score": None}}}},
          {"deepeval": {"metrics": {"Correctness": {"score": 0.0}}}}, {}]
    out = dr.summarize(rs)
    assert "Correctness" in out and "0.50" in out and "50%" in out and "Faithfulness" not in out
    assert dr.summarize([{}]) == "no judged cases"


# ------------------------------------------------------- against the real DeepEval API, with a fake judge
deepeval = pytest.importorskip("deepeval")


def fake_judge():
    from deepeval.models import DeepEvalBaseLLM

    class Fake(DeepEvalBaseLLM):
        def load_model(self):
            return self

        def generate(self, prompt, schema=None, **kw):
            return (schema.model_validate({"score": 8, "reason": "looks right"}) if schema else "8"), 0

        async def a_generate(self, prompt, schema=None, **kw):
            return self.generate(prompt, schema)

        def get_model_name(self):
            return "fake-judge"

    return Fake()


def test_test_case_is_built_from_a_result():
    case = dr.build_test_case(result())
    assert case.input == "User: What is our total revenue?"
    assert case.actual_output == "Total revenue is 132,979.36."
    assert [t.name for t in case.tools_called] == ["search_knowledge", "run_query"]
    assert [t.name for t in case.expected_tools] == ["search_knowledge", "run_query"]
    assert len(case.retrieval_context) == 2
    assert case.context == case.retrieval_context  # Hallucination reads `context`, Faithfulness `retrieval_context`


def fake_judge_any_schema():
    """A judge that fills whatever structured output DeepEval asks for: 'yes' verdicts, high scores."""
    from deepeval.models import DeepEvalBaseLLM

    payloads = [
        {"verdicts": [{"verdict": "yes", "reason": "agrees with the context"}]},
        {"reason": "The answer agrees with the context."},
        {"score": 8, "reason": "ok"},
        {"verdict": "yes", "reason": "ok"},
    ]

    class Fake(DeepEvalBaseLLM):
        def load_model(self):
            return self

        def generate(self, prompt, schema=None, **kw):
            if schema is None:
                return "ok", 0
            for p in payloads:
                try:
                    return schema.model_validate(p), 0
                except Exception:  # noqa: BLE001 - try the next shape
                    continue
            raise AssertionError(f"fake judge cannot build {schema}")

        async def a_generate(self, prompt, schema=None, **kw):
            return self.generate(prompt, schema)

        def get_model_name(self):
            return "fake-judge"

    return Fake()


def test_hallucination_metric_runs_and_scores_in_the_higher_is_better_direction():
    metrics = dr.make_metrics(fake_judge_any_schema(), ["hallucination"])
    out = dr.judge_case(result(), metrics, ["hallucination"])["Hallucination"]
    assert out.get("error") is None, out
    assert out["score"] == 1.0 and out["success"] is True  # every verdict agrees with the evidence: no hallucination
    assert dr.LABEL["hallucination"] == "Hallucination" and "hallucination" in dr.ALL_METRICS


def test_tool_correctness_is_deterministic_and_detects_a_missing_tool():
    metrics = dr.make_metrics(fake_judge(), ["tools"])
    ok = dr.judge_case(result(), metrics, ["tools"])["Tool correctness"]
    assert ok["score"] == 1.0 and ok["success"] is True
    missing = result()
    missing["events"] = [e for e in missing["events"] if e.get("name") != "search_knowledge"]
    bad = dr.judge_case(missing, metrics, ["tools"])["Tool correctness"]
    assert bad["score"] == 0.5 and bad["success"] is True  # one of two required tools; threshold 0.5
    none = result()
    none["events"] = [e for e in none["events"] if e["type"] not in ("tool_call", "tool_result")]
    assert dr.judge_case(none, metrics, ["tools"])["Tool correctness"]["score"] == 0.0


def test_correctness_runs_through_geval_with_the_judge():
    metrics = dr.make_metrics(fake_judge(), ["correctness"])
    out = dr.judge_case(result(), metrics, ["correctness"])["Correctness"]
    assert out.get("error") is None, out
    assert 0.0 <= out["score"] <= 1.0 and out["success"] in (True, False)


def test_a_failing_judge_is_recorded_not_raised():
    class Broken:
        score = None

        def measure(self, case):
            raise RuntimeError("judge unreachable")

    out = dr.judge_case(result(), {"correctness": Broken()}, ["correctness"])["Correctness"]
    assert out["score"] is None and "judge unreachable" in out["error"]
    json.dumps(out)  # results must stay serialisable
