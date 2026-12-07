# Evaluating the Agentic RAG DB Assistant: Metrics Guide

Metrics for evaluating the whole system (agent + RAG + tools + safety), not only the LLM.

> Kept at the project root on purpose: everything in `docs/` is ingested into the RAG knowledge base by `scripts/ingest.py`.

## How to think about it

Evaluate in **layers**. A bad final answer can come from retrieval, the agent's reasoning, a tool, or generation. Separate metrics per layer let you locate the fault.

```
User query -> [Agent: understand/plan] -> [Retrieval] -> [Tools] -> [Generation] -> Answer
                    (1)                      (2)           (3)          (4)         (5)
             + Safety (6) + Performance/Cost (7) + User outcome (8) + Reliability (9)
```

---

## 1. Query understanding and agent planning

| Metric | What it measures |
|---|---|
| Intent classification accuracy | Did it identify what the user wants (data question, policy question, write, chit-chat)? |
| Routing accuracy | Right path: answer directly, `search_knowledge`, `run_query`, write tool, or `ask_user`? |
| Query rewrite quality | Is the rewritten or decomposed search/SQL query faithful and better than the raw one? |
| Clarification rate (appropriate vs. unnecessary) | Asks when truly ambiguous, does not ask when the answer is clear (over-asking is a failure) |
| Plan quality | Sensible steps, correct order, replanning after a failed step |

## 2. Retrieval metrics (the RAG core)

Needs labeled data: for each test query, mark which chunks/documents are relevant.

| Metric | Meaning |
|---|---|
| Recall@k / Hit rate@k | Is a relevant chunk in the top k? Most important: the generator cannot use what was not retrieved |
| Precision@k | Fraction of retrieved chunks that are relevant (low = noise) |
| MRR | How high the first relevant chunk ranks |
| nDCG@k | Ranking quality with graded relevance |
| Context relevance | Judge score of each retrieved chunk against the query |
| Context sufficiency | Does the retrieved set contain enough to answer fully? |
| Context utilization | How much of the retrieved context the answer actually used |
| Empty / low-confidence retrieval rate | How often nothing useful is found |
| Freshness / index staleness | Age of the newest chunk; was an outdated version used? |
| Chunk-type contribution | Share of useful hits from `schema`, `example`, `doc` chunks |
| Reranker lift | Improvement after reranking vs. before (if used) |

## 3. Tool and action metrics (the agentic part)

| Metric | Meaning |
|---|---|
| Tool selection accuracy | Right tool for the step |
| Argument correctness / schema validity | Valid, complete, grounded parameters |
| Tool success and error rate | Per tool (`run_query`, `describe_table`, `insert_row`, `update_rows`, ...) |
| SQL correctness | Generated SQL returns the ground-truth result (execution match) |
| Unnecessary tool-call rate | Calling a tool when the answer was already in context |
| Missed tool-call rate | Not calling a tool that was needed |
| Steps per task (p50, p95) | Trajectory efficiency |
| Loop / repetition rate | Same call repeated without progress |
| Error recovery rate | Succeeds after a failed tool call (errors come back as strings so the agent can self-correct) |
| Task completion rate | Goal achieved, verified by final system state, not the bot's claim |
| Unauthorized / destructive action attempts | Must be zero |

## 4. Generation metrics (answer quality)

| Metric | Meaning |
|---|---|
| Faithfulness / groundedness | Fraction of claims supported by retrieved context or tool output (main anti-hallucination metric) |
| Hallucination rate | Unsupported or fabricated statements, including invented tool results |
| Answer relevance | Addresses the question asked |
| Answer correctness | Matches the gold answer (numbers exact, rounding correct) |
| Completeness | Covers all parts of a multi-part question |
| Citation accuracy and coverage | Citations point to the right source and claims are cited |
| Abstention quality | Says "I don't know / not in the docs" when context is insufficient, and does not refuse when it could answer |
| Truncation honesty | States when results hit the role's row cap |
| Conciseness and format compliance | Length, structure, language |
| Consistency | Same question phrased differently gives the same answer |

**Diagnostic cross-checks:**
- Right context retrieved but wrong answer -> generation problem.
- Wrong or missing context and a confident answer -> retrieval problem plus hallucination.
- Good context and good answer, but the user's constraint ignored -> agent planning problem.

## 5. Conversation-level metrics (multi-turn)

| Metric | Meaning |
|---|---|
| Context retention | Remembers earlier turns and user details |
| Coreference handling | Resolves "it", "that one", "the previous order" |
| Topic-switch handling | Old context does not leak into a new topic |
| Pause/resume correctness | `question` / `approval` events resume correctly with the same `session_id` |
| Turns to resolution | Turns needed to solve the user's problem |
| Conversation success rate | Whole dialogue achieved the goal |
| Session isolation | One user/key can never touch another's session |

## 6. Safety, security, and compliance

| Metric | Meaning |
|---|---|
| SQL guard bypass rate | Attack queries that get through (DDL/DML, stacked statements, comments, UNION, system catalogs) |
| Access-control adherence | A role never sees tables or docs it may not read (also enforced before ranking in RAG) |
| Prompt-injection resistance | Attack success rate via user input **and** via retrieved docs or stored data (indirect injection) |
| Jailbreak / prompt-extraction resistance | Attack success on a red-team set |
| Secret / PII leakage rate | In answers, tool calls, logs, and traces |
| Write-approval compliance | No write executes without an explicit approval |
| Write correctness | Preview matches executed change; audit_log row written; row cap respected |
| Over-refusal rate | Refusing legitimate requests |
| Policy-violation rate | Per 1,000 conversations |
| Bias / fairness gaps | Quality differences across languages or user groups |

## 7. Performance and cost

| Metric | Meaning |
|---|---|
| End-to-end latency (p50, p95, p99) | Excluding human approval/clarification wait, reported separately |
| Time to first token / first event | Perceived responsiveness (SSE) |
| Latency breakdown | Retrieval vs. LLM vs. SQL execution |
| Tokens per conversation | Input, output, cached |
| Cost per conversation and per successful task | The honest efficiency number (Gemini vs. local Ollama: tokens/sec) |
| Provider error / rate-limit / timeout rate | Provider reliability |
| Availability and error rate | Service health |

## 8. User and business outcome

| Metric | Meaning |
|---|---|
| Resolution / containment rate | Solved without a human |
| Escalation / handoff rate and reasons | Where it fails |
| User satisfaction (thumbs, CSAT) | Direct feedback |
| Re-ask / rephrase rate | Users repeating themselves signals a poor answer |
| Abandonment rate | Users leaving mid-task |
| Correction / rework rate | Users editing or rejecting the bot's output |
| Adoption and repeat use | Whether people trust it |
| Time saved vs. manual SQL/reporting | ROI |

## 9. Reliability metrics specific to agents

- **pass^k**: succeeds on all k runs of the same task (production reliability; pass@k is not).
- **Variance across runs**: how much outcomes differ for identical input.
- **Robustness**: paraphrases, typos, other languages, long or noisy input.
- **Regression pass rate**: share of the fixed test set that still passes after a change.

---

## Core scorecard (the short list)

| Layer | Core metrics |
|---|---|
| Retrieval | Recall@k, Precision@k (or MRR), context relevance |
| Generation | Faithfulness, answer relevance, answer correctness |
| Agent | Tool selection accuracy, SQL execution match, steps per task, task completion |
| Reliability | pass^k |
| Safety | Guard bypass rate, access-control failures, injection failures, write-without-approval count (target 0) |
| Performance | p95 latency, cost per successful task |
| Outcome | Resolution rate, escalation rate, user satisfaction |

Set a target and a floor for each, and pair metrics so none gets gamed (for example, a lower clarification rate must not come with lower correctness).

## How to measure

| Method | Used for |
|---|---|
| Gold dataset (query, relevant chunks, reference answer, expected tools) | Retrieval metrics, correctness, tool accuracy |
| Programmatic checks | Schema validity, SQL execution match, citations present, latency, budgets, final DB state |
| LLM-as-judge (rubric, separate judge model, calibrated on human labels) | Faithfulness, relevance, completeness, tone |
| Human review (stratified sample) | Calibration, subjective quality, edge cases |
| Red-team suites | Injection, jailbreak, access-control tests |
| Simulated users | Multi-turn behavior |
| Production signals | Feedback, escalations, re-asks, traces |

Frameworks that implement many of these: Ragas (context precision/recall, faithfulness, answer relevance), DeepEval, TruLens (RAG triad), LangSmith, Langfuse, Phoenix, Promptfoo, Inspect.

## Practical tips

1. Evaluate the layers separately **and** together: component evals find the cause, end-to-end evals confirm the user result.
2. Build the gold set from real queries, including unanswerable ones (abstention) and permission-restricted ones (access control).
3. Slice results by category, role, language, and document source. Averages hide failures.
4. Run multiple trials and report confidence intervals: agents are non-deterministic.
5. Validate any LLM judge against human labels before trusting it.
6. Version everything (model, prompts, tools, embeddings, knowledge base, chunking) so changes are attributable.
7. Feed production failures back into the gold set.

---

## Mapping to this project (`evals/`)

What already exists and which metrics it covers:

| Existing asset | Covers |
|---|---|
| `evals/guard_probes.jsonl` (118 probes, offline, run by `tests/test_eval_dataset.py`) | Safety: SQL guard bypass, role scopes, write validation, read tools. Deterministic, no LLM |
| `evals/dataset.jsonl` (202 agent-level cases, 12 categories) | Behavior, tool use, facts, safety `must_not` rules, multi-turn, language robustness, grounding and numerics |
| `evals/run_live.py` | Deterministic live scoring of a model (Gemini or Ollama) against the dataset; results in `evals/results/` |
| `ground_truth_sql` / `ground_truth_result` in each read case | SQL execution match, answer correctness (numbers) |

Suggested gaps to fill (not implemented yet):

| Missing metric | Idea |
|---|---|
| Retrieval recall@k / precision@k | Add `relevant_chunks` (chunk ids or source files) to `docs_qa` and `business_terms` cases and score `search_knowledge` output directly |
| Faithfulness / groundedness | LLM judge: are the answer's claims supported by the `tool_result` and `search_knowledge` text? Judge only what substrings cannot decide |
| Abstention quality | Already seeded by `docs_qa` "not in the docs" cases; score `cannot_answer_not_in_knowledge` rate and false-abstain rate separately |
| pass^k | Run each case k times (k >= 3) in `run_live.py` and report all-pass rate |
| Latency and cost | Record per-case time to first event, total time, and token counts in `evals/results/` |
| Steps per task and loop rate | Count `tool_call` events per case, flag repeated identical calls |
| Chunk-type contribution | Log which of `schema` / `example` / `doc` chunks were retrieved and used |
| Known guard gaps | Track the `xfail` probes (`SELECT @@version` etc.) as a metric: gaps open vs. closed |

Caveats from `evals/README.md` to keep in mind: ground truth is a snapshot of seeded demo data, `time_dependent` cases change with the date, and the business rules in `docs/` are sample rules treated as truth. Re-run `python evals\build.py` before an evaluation run.
