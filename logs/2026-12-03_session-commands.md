# Session command log, 2026-12-03

Reconstructed from the working session, in order. The eval runs have raw output in the `.log` files next
to this one (and every future run of `evals/run_live.py` / `evals/deepeval_run.py` writes its own
`logs/<timestamp>_<name>.log` automatically). Everything else below is a summary of what was run and what
came back, not a raw transcript. Passwords/API keys are never written here.

## Ollama / model speed (diagnosis)
| Command | Result |
|---|---|
| `/api/generate` with Qwen3-4B-instruct at `num_ctx` 4096 / 6144 / 8192 (1546-token prompt) | ~13 tok/s generation, ~370 tok/s prompt, 80-82% of the model in VRAM at every size, so context size does not matter. The earlier 7.6 tok/s was RAM pressure. |
| `ollama list` (in the user's shell) | printed `OpenBLAS error: Memory allocation still failed` (machine out of RAM, free ~0.8 GB) |

## Benchmark runs (24-case stratified sample, 2 per category, approvals auto-rejected)
Raw output: `2026-12-03_benchmark-sample_qwen3+phi4-mini+qwen2.5-coder_24-cases.log`

| Model | Pass | Fail | Pass rate | Median latency |
|---|---|---|---|---|
| qwen3:4b-instruct-2507-q4_K_M | 15 | 9 | 62% | 11.5 s |
| phi4-mini | 5 | 19 | 21% | 6.7 s |
| qwen2.5-coder:3b | 5 | 19 | 21% | 1.5 s (it prints tool calls as JSON text instead of calling them) |

phi4-mini and qwen2.5-coder passed only the cases that need no tool. The Gemini baseline was started, crashed at
start-up with an OpenBLAS memory error (two Python processes beside Ollama on 7.6 GB), and was then dropped on the
user's instruction ("use all ollama only").

## Setup and verification
| Command | Result |
|---|---|
| `pip install --no-cache-dir deepeval` (venv) | deepeval 4.3.7 installed; `pip check` reports `huggingface-hub` wants `click>=8.4.2`, deepeval pins `click<8.4` (unused code path, left as is) |
| `python -m pytest -q` after the install | 215 passed, 4 xfailed |
| `DB_URL=...AgenticEval python scripts/create_schema.py` | scratch DB `AgenticEval` created and seeded; same counts as `AgenticDemo` (30 customers, 100 orders, 255 order items, revenue sum 173,826.48) |
| `run_live.py --all` against the demo DB | refused, as designed (DB name must end in `Eval`) |
| smoke `run_live.py --all --db-url AgenticEval` on the 9 formerly skipped cases | ran; both DBs afterwards have 0 leftover test rows and 0 audit rows |
| `python -m pytest -q` after the runner fix | 226 passed, 4 xfailed |
| `node --check` on the dashboard script | OK |
| `pytest tests/test_eval_dashboard_api.py tests/test_runner_resume.py` | 9 passed |
| `pytest tests/test_deepeval_run.py` | 10 passed (helpers + real DeepEval metrics with a fake judge) |
| `pytest tests/test_run_live_scoring.py` | 28 passed |

## Findings along the way
- `bt-001`: Qwen3 answered 173,826.48 (raw sum of all order items). The expected 132,979.36 excludes cancelled orders per `docs/`, and the model skipped `search_knowledge`. A genuine model miss, not a scoring bug.
- `mt-007`: a resume from another user was handed to LangGraph and started the model on an empty chat. Fixed: `LLMAgentRunner.stream` now returns an `error` event when no question/approval is pending (also blocks a repeated approval from replaying a write). Tests in `tests/test_runner_resume.py`.
- A case that hit the 240 s timeout was scored as a pass. Fixed: a run error now fails the case (`no_error` check) unless an error is the expected behavior; `run_live.py --rescore <file>` re-scores saved runs.
- Full run (`--all`, Qwen3) stalled twice for the full 240 s on cases that call a tool (`ac-003`, `ac-006`), while my own pytest/DeepEval processes were running on the same 7.6 GB machine (paging ~3,800 pages/s). Embedding while the chat model is resident works in 2.7 s on a quiet server. The full run was stopped after 27 cases (log: `2026-12-03_full-run_qwen3_partial-stopped-after-27-cases.log`) and the stalled cases are being re-run alone to confirm the stall was contention.
