# Implementation Log — VoxFrame AI

All substantial engineering milestones, rationale, verification commands, and outcomes are logged here.

---

## Entry 1 — Baseline Audit & Licensing Quarantine (2026-12-23)

- **What changed:** Created `PROJECT_AUDIT.md`, `THIRD_PARTY_NOTICES.md`, `IMPLEMENTATION_LOG.md`, `.gitignore`, `.env.example`, and `pyproject.toml`.
- **Why:** Verified upstream repository (`minowau/scogo-computer-use-agent`) has no `LICENSE` file and no `.git` directory. Quarantined upstream reference files via `.gitignore` and documented a clean-room `voxframe/` implementation plan addressing 11 real architectural/correctness/benchmarking gaps discovered during the audit.
- **Files affected:** `PROJECT_AUDIT.md`, `THIRD_PARTY_NOTICES.md`, `IMPLEMENTATION_LOG.md`, `.gitignore`, `.env.example`, `pyproject.toml`.
- **Tests performed:** Baseline `python demo.py` (exit 0), `python -m unittest discover -s tests -v` (84/84 passed in 26.943s), Windows DPI/UIA probe (`1366×768`, `UIAutomationClient` rc=0), env key flags (`GEMINI_API_KEY` present, `OPENAI_API_KEY` absent).
- **Remaining limitations:** Local upstream reference files remain on disk pending user decision on deletion/permission; no existing resume file found inside workspace.

---

## Entry 2 — Clean-Room `voxframe/` Package & Core Test Suite (2026-12-23)

- **What changed:** Built original `voxframe/` package (`config.py`, `types.py`, `metrics.py`, `intent.py`, `screen.py`, `asr.py`, `elements.py`, `model.py`, `executor.py`, `agent.py`, `scenarios.py`, `webrtc.py`, `synthetic_ui.py`, `demo_cli.py`, `bench_cli.py`), launchers (`voxframe_demo.py`, `voxframe_benchmark.py`), and `tests_voxframe/`. Initialized local `.git` repo with upstream starter files quarantined in `.gitignore`.
- **Why:** Implement clean-room architecture addressing all 11 findings from `PROJECT_AUDIT.md`.
- **Bugs discovered & fixed via testing:**
  1. `infer_loop` kept `attempted_generation` set on transient model errors, causing `should_infer` to gate out retries on low-diff frames. Fixed by resetting `attempted_generation = 0` before retrying.
  2. An instruction arriving before the first desktop frame cleared `wake` and stalled on strictly static screens. Fixed by waking `infer_loop` when `first_frame` arrives with a pending instruction.
  3. `test_persistent_transport_pool_cap_reuse_discard_and_retry` initially expected `connections_discarded=1` instead of `2` (1 stale idle disconnect + 1 early-exit close). Updated assertion accurately.
- **Verification:** `voxframe_demo.py` (2/2, 0 stale), `voxframe_demo.py --webrtc-fake` (30 recv, 29 dropped), `voxframe_demo.py --real --duration 1.5 --fps 10 --instruction "click Save"` (real `pillow-imagegrab` `1366×768`, safely aborted ungrounded mock click), `WindowsUIAPowerShellProvider` (`1110 ms`, 4 elements on active Windows window), `ruff check` clean.

---

## Entry 3 — Live Gemini VLM Integration & 4 Real-World Bug Fixes (2026-12-23)

- **What changed:** Tested `OpenAICompatibleVisionModel` against live Google AI Studio (`GEMINI_API_KEY`) using **privacy-safe synthetic UI PNGs** (`1024×640`, never capturing/uploading user desktop screenshots).
- **Bugs discovered & fixed live:**
  1. `gemini-2.5-flash` returned HTTP 404 (deprecated for new users) → updated default to `gemini-3.5-flash-lite` in `voxframe/config.py` and `.env.example`.
  2. Gemini OpenAI-compat attaches cumulative `usage` on **every** SSE chunk → `if usage: ... continue` silently dropped all content deltas (`0/5`) and inflated token counts (`usage_reports=27`). Fixed by parsing `usage` and `delta` independently and recording the cumulative `stream_usage` snapshot once per stream.
  3. Gemini emits normalized `[0..1000]` coordinates (`(500, 732)` vs pixel GT `(512, 468)` on `1024×640`). Added explicit `coord_space` schema support (`pixels` | `normalized_1000`) and scaling in `parse_structured_action`.
  4. `context_delta=True` on stateless `/chat/completions` omitted unchanged images on repeat queries to `base`, causing `settings` to miss by `216.0 px` (`4/5` hits, `51.28 px` mean error). Switched default to `context_delta=False` for stateless safety → **`5/5` hits, `0.2 px` mean error (`p50=0.0 px`, `max=1.0 px`)**!
  5. Cancellation waited for first SSE chunk (`TTFT`) before waking `queue.get()`. Raced `queue.get()` against an `asyncio.Event` triggered by `CancellationToken.add_callback` → live cancel completed in **`0.172 s` total** (`~22 ms` after the `0.15 s` cancel trigger!).
- **Files affected:** `voxframe/config.py`, `voxframe/model.py`, `voxframe/bench_cli.py`, `.env.example`, `tests_voxframe/test_model_and_executor.py`, `scripts/build_challenges_docx.py`.
- **Verification:** `pytest tests_voxframe/test_model_and_executor.py` (11/11 passed in 0.24s), `ruff check` clean, live probe `scratch/live_probe_v2.json` (`5/5` hits, `0.2 px` mean error, warm `p50=0.954s`, `usage_reports=5`, `cancelled_cleanly=true`).

---

## Entry 4 — Ground-Truth Scoring Fix, Final Authoritative Benchmark & Deliverables (2026-12-23)

- **What changed:** Fixed benchmark scoring bug where `SequentialBaselineAgent` evaluated `correct` against its own lagged `generation_id` and `summarise_simulation` matched superseded utterances (`69/58` tasks in `multiseed`). Added ground-truth intent tracking on `SimulatedWorld` updated exclusively by `ScenarioDriver`, chronological one-to-one intended-task matching in `AgentMetrics.summarise_simulation`, and voice draining inside strong sequential revalidation. Added regression test `test_ground_truth_scoring_catches_sequential_superseded_cancel`.
- **Authoritative benchmark run (`2026-12-23T11:35:04Z`):** `python voxframe_benchmark.py --seeds 10 --capture-samples 20 --live-model --live-runs 5` (`exit 0`, 4 charts generated).
  - Simulated headline: Sequential p50 `0.864s` / p95 `1.069s` / `3` stale / `11` calls vs VoxFrame p50 `0.241s` / p95 `0.481s` / `0` stale / `7` calls.
  - Multi-seed (17 scenarios, 58 tasks): Sequential `58/58`, `33` stale, mean `0.8494s ± 0.1057` vs VoxFrame `58/58`, `0` stale, mean `0.3283s ± 0.0321`.
  - Real local Windows capture (`1366×768`, `pillow-imagegrab`): `20.3 FPS` always-PNG → `29.1 FPS` cached-PNG-skip (`49.2 → 34.4 ms`).
  - Live `gemini-3.5-flash-lite` on synthetic UI PNGs: `5/5` hits, `0.2 px` mean error, `0.156s` live cancel, warm action-token p50 `1.390s`, exact `5` usage reports.
- **Deliverables generated:** `BENCHMARKS.md`, `README.md`, `CHALLENGES_AND_SOLUTIONS.docx` (35 paragraphs, 5 tables, 4 embedded charts), `charts/*.png`.
- **Verification:** `pytest tests_voxframe` (`40/40` passed in `22.90s`), `ruff check` clean.
