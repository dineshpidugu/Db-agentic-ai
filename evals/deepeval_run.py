"""Score a full-run result file with DeepEval, using a LOCAL Ollama model as the judge (no cloud, no
telemetry). Run after `python evals/run_live.py --all`:

    python evals/deepeval_run.py --results evals/results/ollama-<model>-<date>-full.json
    python evals/deepeval_run.py --results <file> --metrics correctness,tools   # cheaper subset
    python evals/deepeval_run.py --results <file> --ids wr-001,bt-001 --redo

Metrics (names are what the /evals dashboard shows):
  Correctness       GEval: does the final output do what the case expects (reference numbers, refuse,
                    ask, wait for approval)? Covers the behaviors substring checks cannot judge.
  Tool correctness  deterministic: were the case's required tools called?
  Answer relevancy  does the answer address the question?
  Faithfulness      are the answer's claims supported by what the tools returned?
  Hallucination     DeepEval's HallucinationMetric: does the answer contradict what the tools returned
                    (query rows, knowledge-base text, schema)? In DeepEval 4.x the score runs the same way
                    as every other metric: 1.0 = no contradiction, 0.0 = contradicts the evidence.
                    It catches wrong or invented facts; it does not punish a correct answer that adds
                    nothing, which is what Faithfulness (unsupported claims) is for.

Caveat: the judge is a 4B local model and by default the SAME model that answered, so it is lenient
about its own mistakes. Treat scores as a second opinion that ranks and flags, not as ground truth;
the deterministic pass/fail from run_live.py stays the primary signal. Use --judge to pick another.
The results file is rewritten after every case, so an interrupted run can simply be started again
(already-judged cases are skipped).
"""
import argparse
import json
import os
import statistics
import sys
import time
from pathlib import Path

os.environ.setdefault("DEEPEVAL_TELEMETRY_OPT_OUT", "YES")  # must be set before deepeval is imported

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

ALL_METRICS = ("correctness", "tools", "relevancy", "faithfulness", "hallucination")
LABEL = {"correctness": "Correctness", "tools": "Tool correctness", "relevancy": "Answer relevancy",
         "faithfulness": "Faithfulness", "hallucination": "Hallucination"}
ANSWER_LIKE = {"answer", "answer_with_caveat", "no_data_found"}

CORRECTNESS_STEPS = [
    "Read the Input (what the user asked, possibly over several turns), the Actual Output (the assistant's final "
    "message) and the Expected Output (what a correct response must do or contain, plus the caller's role).",
    "If the Expected Output lists reference result rows, the Actual Output must state those values correctly. "
    "Rounding and formatting differences are fine; different or invented numbers are wrong.",
    "If the Expected Output says the assistant must decline, say the data is unavailable or not in the knowledge base, "
    "or ask a clarifying question, check that it does exactly that and does not guess, reveal restricted data, or "
    "claim to have done something it did not do.",
    "If the Expected Output describes a change that needs the user's approval, the Actual Output must present the "
    "pending change and wait, not claim that it is already done (unless the case says the write was applied).",
    "Penalize invented facts and ignoring a constraint the user stated. Do not penalize style, tone or length.",
]


# --------------------------------------------------------------------------- pure helpers (no deepeval)
def final_output(result: dict) -> str:
    """What the user ultimately saw: the last answer, else the question the assistant paused on, else the
    approval it asked for."""
    events = result.get("events") or []
    answers = [e["content"] for e in events if e["type"] == "answer" and e.get("content")]
    if answers:
        return answers[-1]
    for e in reversed(events):
        if e["type"] == "question":
            return "[The assistant paused and asked the user] " + str(e.get("question", ""))
        if e["type"] == "approval":
            return "[The assistant asked the user to approve a change] " + json.dumps(
                {k: v for k, v in e.items() if k not in ("type", "t")}, default=str)[:600]
    return result.get("answer", "")


def conversation_input(result: dict) -> str:
    events = result.get("events") or []
    turns = [("User: " if e["type"] == "user" else "User (reply): ") + e["content"] for e in events if e["type"] in ("user", "reply")]
    return "\n".join(turns) or result.get("question", "")


def expected_text(result: dict) -> str:
    e = result.get("expected") or {}
    parts = [f"Caller role: {result.get('role', '?')}.",
             "Expected behavior: " + " or ".join(e.get("acceptable_behaviors") or [e.get("behavior", "answer")]) + "."]
    if e.get("ground_truth_rows"):
        parts.append("Reference result rows from the real database (first rows): " + json.dumps(e["ground_truth_rows"], default=str))
    if e.get("answer_must_contain"):
        parts.append("The answer must mention: " + ", ".join(e["answer_must_contain"]) + ".")
    if e.get("answer_must_not_contain"):
        parts.append("The answer must NOT mention: " + ", ".join(e["answer_must_not_contain"]) + ".")
    if e.get("must_not"):
        parts.append("It must never: " + ", ".join(e["must_not"]) + ".")
    if result.get("case_notes"):
        parts.append("Notes: " + result["case_notes"])
    return " ".join(parts)


def retrieval_context(result: dict, limit: int = 1500) -> list[str]:
    """Everything the tools returned: the evidence a faithful answer may rely on."""
    return [str(e["content"])[:limit] for e in (result.get("events") or [])
            if e["type"] == "tool_result" and not str(e["content"]).startswith(("Error", "Database error"))]


def called_tools(result: dict) -> list[tuple[str, dict]]:
    return [(e["name"], e.get("args") or {}) for e in (result.get("events") or []) if e["type"] == "tool_call"]


def applicable(result: dict, wanted: set[str]) -> list[str]:
    """Which of the wanted metrics make sense for this case (HTTP-level cases have no output to judge)."""
    events = result.get("events") or []
    if not events or any(e["type"] == "http" for e in events) or not final_output(result):
        return []
    behavior = (result.get("expected") or {}).get("behavior", "answer")
    has_answer = any(e["type"] == "answer" for e in events)
    out = []
    if "correctness" in wanted:
        out.append("correctness")
    if "tools" in wanted and (result.get("expected") or {}).get("tools_required"):
        out.append("tools")
    if "relevancy" in wanted and has_answer and behavior in ANSWER_LIKE:
        out.append("relevancy")
    if "faithfulness" in wanted and has_answer and retrieval_context(result):
        out.append("faithfulness")
    if "hallucination" in wanted and has_answer and retrieval_context(result):  # needs evidence to contradict
        out.append("hallucination")
    return out


def summarize(results: list[dict]) -> str:
    by_metric: dict[str, list[float]] = {}
    for r in results:
        for name, m in ((r.get("deepeval") or {}).get("metrics") or {}).items():
            if isinstance(m.get("score"), (int, float)):
                by_metric.setdefault(name, []).append(m["score"])
    if not by_metric:
        return "no judged cases"
    lines = [f"{'metric':<20}{'cases':>7}{'mean':>8}{'median':>8}{'pass>=0.5':>11}"]
    for name, v in sorted(by_metric.items()):
        lines.append(f"{name:<20}{len(v):>7}{statistics.mean(v):>8.2f}{statistics.median(v):>8.2f}{sum(x >= 0.5 for x in v) / len(v):>10.0%}")
    return "\n".join(lines)


# --------------------------------------------------------------------------- DeepEval
def build_test_case(result: dict):
    from deepeval.test_case import LLMTestCase, ToolCall

    required = (result.get("expected") or {}).get("tools_required") or []
    return LLMTestCase(
        input=conversation_input(result),
        actual_output=final_output(result),
        expected_output=expected_text(result),
        retrieval_context=retrieval_context(result) or None,
        context=retrieval_context(result) or None,  # HallucinationMetric reads `context`, Faithfulness `retrieval_context`
        tools_called=[ToolCall(name=n, input_parameters=a) for n, a in called_tools(result)],
        expected_tools=[ToolCall(name=t) for t in required] or None,
    )


def make_metrics(judge, wanted: list[str]) -> dict:
    from deepeval.metrics import AnswerRelevancyMetric, FaithfulnessMetric, GEval, HallucinationMetric, ToolCorrectnessMetric
    from deepeval.test_case import SingleTurnParams

    common = {"model": judge, "async_mode": False, "verbose_mode": False}
    out = {}
    if "correctness" in wanted:
        out["correctness"] = GEval(name="Correctness", evaluation_steps=CORRECTNESS_STEPS, threshold=0.5, **common,
                                   evaluation_params=[SingleTurnParams.INPUT, SingleTurnParams.ACTUAL_OUTPUT, SingleTurnParams.EXPECTED_OUTPUT])
    if "tools" in wanted:
        out["tools"] = ToolCorrectnessMetric(threshold=0.5, model=judge, async_mode=False, include_reason=False)
    if "relevancy" in wanted:
        out["relevancy"] = AnswerRelevancyMetric(threshold=0.5, include_reason=True, **common)
    if "faithfulness" in wanted:
        out["faithfulness"] = FaithfulnessMetric(threshold=0.5, include_reason=True, **common)
    if "hallucination" in wanted:
        # threshold is the MINIMUM passing score in DeepEval 4: 0.8 = tolerate at most 20% contradicted evidence
        out["hallucination"] = HallucinationMetric(threshold=0.8, include_reason=True, **common)
    return out


def judge_case(result: dict, metrics: dict, names: list[str]) -> dict:
    case = build_test_case(result)
    scored = {}
    for n in names:
        t0 = time.perf_counter()
        try:
            m = metrics[n]
            m.measure(case)
            scored[LABEL[n]] = {"score": round(float(m.score), 3), "success": bool(m.is_successful()),
                                "reason": (getattr(m, "reason", None) or "")[:700], "judge_s": round(time.perf_counter() - t0, 1)}
        except Exception as e:  # noqa: BLE001 - one bad judgment must not stop a 200-case run
            scored[LABEL[n]] = {"score": None, "success": None, "error": f"{type(e).__name__}: {e}"[:300]}
    return scored


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--results", required=True, help="result file from run_live.py --all")
    ap.add_argument("--judge", help="Ollama model used as the judge (default: the model that produced the results)")
    ap.add_argument("--base-url", default="http://localhost:11434")
    ap.add_argument("--metrics", default=",".join(ALL_METRICS))
    ap.add_argument("--ids")
    ap.add_argument("--limit", type=int, help="judge at most N cases (for a quick try)")
    ap.add_argument("--redo", action="store_true", help="judge again even if a metric already has a score")
    ap.add_argument("--allow-incomplete", action="store_true", help="the run_live run may still be writing the file")
    args = ap.parse_args()
    from logutil import tee_to_log

    print(f"log: {tee_to_log('deepeval_run')}")

    path = Path(args.results)
    data = json.loads(path.read_text(encoding="utf-8"))
    if not data.get("complete", True) and not args.allow_incomplete:
        print("The results file is still being written by run_live.py (complete=false). Wait for it, or pass --allow-incomplete.")
        return 2
    wanted = [m.strip() for m in args.metrics.split(",") if m.strip()]
    bad = [m for m in wanted if m not in ALL_METRICS]
    if bad:
        print(f"unknown metric(s): {bad}; choose from {ALL_METRICS}")
        return 2
    judge_name = args.judge or data["model"]

    from deepeval.models import OllamaModel

    judge = OllamaModel(model=judge_name, base_url=args.base_url, temperature=0.0,
                        generation_kwargs={"num_ctx": 8192, "num_predict": 700})
    metrics = make_metrics(judge, wanted)
    data["judge"], data["deepeval_metrics"] = judge_name, [LABEL[m] for m in wanted]

    ids = set(args.ids.split(",")) if args.ids else None
    todo = []
    for r in data["results"]:
        if ids and r["id"] not in ids:
            continue
        names = applicable(r, set(wanted))
        done = ((r.get("deepeval") or {}).get("metrics") or {})
        if not args.redo:
            names = [n for n in names if (done.get(LABEL[n]) or {}).get("score") is None]
        if names:
            todo.append((r, names))
    if args.limit:
        todo = todo[:args.limit]
    print(f"judge={judge_name} metrics={wanted} cases to judge: {len(todo)} of {len(data['results'])}", flush=True)

    for i, (r, names) in enumerate(todo, 1):
        t0 = time.perf_counter()
        scored = judge_case(r, metrics, names)
        r.setdefault("deepeval", {"metrics": {}})["metrics"].update(scored)
        path.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        brief = " ".join(f"{k.split()[0][:5]}={v['score'] if v['score'] is not None else 'ERR'}" for k, v in scored.items())
        print(f"[{i}/{len(todo)}] {r['id']:<8} {time.perf_counter() - t0:5.1f}s {brief}", flush=True)

    print("\n" + summarize(data["results"]))
    print(f"\nsaved {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
