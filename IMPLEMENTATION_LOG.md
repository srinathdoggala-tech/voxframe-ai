# Implementation Log — VoxFrame AI

All substantial engineering milestones, rationale, verification commands, and outcomes are logged here.

---

## Entry 1 — Baseline Audit & Licensing Quarantine (2026-12-23)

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

---

## Entry 5 — P0 Bug Remediation, Hardening & Honest Live Re-Measurement (2026-12-23)

- **What changed:**
  - **Data safety:** Preserved overwritten `14:29:25Z` live run to `results_live_probe_v2.json`, restored authoritative 1,275-line `results_voxframe.json` from `HEAD`, and changed `voxframe/bench_cli.py` so `--live-only` defaults `--out` to `results_live_probe.json` instead of clobbering `results_voxframe.json`.
  - **Model adapter (`voxframe/model.py`, `voxframe/config.py`, `.env.example`):**
    - Implemented missing `_build_anthropic_payload` and `_parse_anthropic_sse` (with `/v1/messages` normalization avoiding `/v1/v1/messages`, top-level `system`, `cache_control`, base64 `image` `source`, and merged `message_start` + `message_delta` usage).
    - Implemented real `prepare_image_payload` (aspect-preserving resize + JPEG encode + `image_scale` rescaling for `pixels` coord space) and optional `max_tokens`.
    - Replaced non-existent `self.log(...)` with `logging.getLogger(__name__)`, unified retry config on `VoxFrameConfig`, captured HTTP `Retry-After` headers directly on `ModelAdapterError`, made retry backoff cancellable via `CancellationToken`, registered cancel callback once outside the retry loop, prevented retries after `action_emitted`, prevented double-counting `screenshots_sent`, and implemented a thread-safe closed/open/half-open single-probe circuit breaker.
    - Replaced single-`{` brace scanner with `json.JSONDecoder.raw_decode` skipping preamble braces and non-action JSON objects.
    - Added `httpx` trace hook (`connection.connect_tcp.started`) so `connection_stats()` reports real TCP connections created vs reused.
  - **Agent / CLI / Safety / Media / UIA:**
    - `voxframe/agent.py`: added `finished_generations` latch preventing vanish-button re-inference; fixed pre-inference staleness check to avoid burning retry budget or stalling on static screens (`_need_fresh_frame`).
    - `voxframe/config.py`, `voxframe/demo_cli.py`: added `VoxFrameConfig.to_policy()` and wired `max_pre_inference_frame_age_s`, `max_post_inference_frame_age_s`, and `check_occlusion` into the CLI (plus `elem_provider.close()` cleanup).
    - `voxframe/webrtc.py`: handled `aiortc` `MediaStreamError` stream termination and fixed planar stereo `(channels, samples)` downmix.
    - `voxframe/executor.py`: added Win32 `ctypes` foreground occlusion check (opt-in `check_occlusion`) and best-effort `release_stuck_inputs()` cleanup on dispatch errors.
    - `voxframe/elements.py`: upgraded `WindowsUIAPowerShellProvider` to reuse a persistent PowerShell host over stdin/stdout with sentinel framing and auto-restart.
  - **Docs:** Corrected `FINAL_SUBMISSION_REPORT.md` latency numbers, live optimization results, and git status.
- **Measured verification:**
  - `pytest tests_voxframe -v`: **52/52 passed** (12 new tests added across all 3 test files).
  - `ruff check voxframe tests_voxframe voxframe_demo.py voxframe_benchmark.py scripts`: **Clean**.
  - Persistent Windows UIA (`WindowsUIAPowerShellProvider`, 50 els): **1,015.4 ms cold → 109.8 ms / 110.7 ms warm** (~9.2× faster warm).
  - Live Gemini synthetic UI probe v3 (`results_live_probe_v3.json`, `512px` JPEG q75, `max_tokens=256`): **`4/5` hits** (Run 1 truncated mid-JSON by `max_tokens=256`), mean error **`4.35 px`** (max `12.2 px`, vs `0.2 px` baseline), `prompt_tokens=7,125` (vs `7,130` baseline), warm action-token p50 **`4.531s`**, live `httpx` TCP reuse **`requests=6, connections_created=1, connections_reused=4`**. Reverted defaults to `VOXFRAME_MAX_IMAGE_DIM=0`, `VOXFRAME_JPEG_QUALITY=0`, `VOXFRAME_MAX_TOKENS=0` (Anthropic fallback `512`).
- **Remaining limitations:** Sub-1s live VLM latency not yet achieved; real mic (`sounddevice`/`vosk`) and physical execution (`pyautogui`) remain untested pending package/model installation; demo video and resume PDF remain pending user input.

---

## Entry 6 — Same-Model Sub-1.0s Native Gemini DSL & Full Submission Sync (2026-12-25)

- **What changed:**
  - **Native Gemini fast DSL (`voxframe/model.py`, `voxframe/config.py`, `voxframe/bench_cli.py`, `voxframe/demo_cli.py`, `.env.example`):** Added `DSL_SYSTEM_PROMPT`, `extract_action_dsl`, native `streamGenerateContent?alt=sse` with `x-goog-api-key` header (never URL query string), `MEDIA_RESOLUTION_LOW`, `thinkingLevel: MINIMAL` / `thinkingBudget: 0`, `768px` JPEG, and `--fast-gemini` / `--model` / `--thinking-level` CLI flags.
  - **Credibility & bug fixes:** Restored `THIRD_PARTY_NOTICES.md` and `minowau` attribution in `LICENSE`, `PROJECT_AUDIT.md`, and `IMPLEMENTATION_LOG.md`; removed unverified `#1 of 18 (9.6/10)` line and broken pipe from `README.md`; reverted `voxframe/elements.py` from depth-1 `Children` back to focused-window `Descendants`; fixed `voxframe/executor.py` post-click receipt diff to inspect `(final_x, final_y)` instead of `(action.x, action.y)`.
  - **Demo & docs sync:** Upgraded `demo_agent_click.py` with `--live-model` (real `RealScreenSource` → live native Gemini DSL → `SafeExecutor` → `pyautogui.click` → `click_log.json`); synced `README.md`, `ARCHITECTURE.md`, `BENCHMARKS.md`, and rebuilt `CHALLENGES_AND_SOLUTIONS.docx`.
- **Measured verification (`results_live_fast_gemini.json`, `n=10`, same `gemini-3.5-flash-lite` model):**
  - Hits **`10/10`**, warm action-token p50 **`0.968s`** (min **`0.719s`**, max **`1.593s`**, **`5/9 < 1.0s`**), `401` in / `9.6` out tokens (`−71.9%` / `−86.9%` vs OpenAI-compat JSON), `$0.000439` total, `1` TCP created / `9` reused, live cancel `0.172s`, pixel error `5.98 px` mean (max `11.7 px`).
  - `pytest tests_voxframe -q`: **`54/54` passed**; `ruff check .`: **clean**.
- **Pending manual deliverables:** Fresh narrated video of `python demo_agent_click.py --live-model` + `voxframe_demo.py`, and updated Resume PDF attached to `prasad.patra@scogo.in`.

---

## Entry 7 — Pure-NumPy FFT NCC VisualAnchor, Safety Hardening, Warmup & Live 4-Loop E2E `3/3` (2026-12-25)

- **What changed:**
  - `voxframe/anchor.py` (new): memory-safe 2D FFT NCC + 2D integral-image variance normalization (`relocate_visual_anchor`), refusing flat regions and ambiguous duplicate buttons (`best - second < 0.04`).
  - `voxframe/types.py`, `voxframe/executor.py`, `voxframe/config.py`, `voxframe/demo_cli.py`, `demo_agent_click.py`: wired opt-in `enable_visual_anchor` (`--visual-anchor`), blocked dangerous OS hotkeys (`win+r`, `meta+r`, `alt+f4`, `ctrl+alt+del`, `ctrl+shift+esc`, `shift+del`), safe key allowlist (`_SAFE_KEYS`), and `max_type_chars=500`.
  - `voxframe/model.py`: added zero-token TCP+TLS `warmup()` and label-optional DSL regex (`click <x> <y>`); raised DSL default `maxOutputTokens` to `96`.
  - `voxframe/bench_cli.py`: added `--live-e2e` running full 4-loop `VoxFrameAgent` against real live Gemini + pixel-only synthetic UI PNGs (`results_live_e2e_synthetic.json`).
  - `DEMO_SCRIPT.md`, `README.md`, `ARCHITECTURE.md`, `BENCHMARKS.md`, `CHALLENGES_AND_SOLUTIONS.docx`: synced all metrics and shot list.
- **Measured verification:**
  - `results_live_e2e_synthetic.json`: **`3/3` passed** (`basic_click` `1.0 px`; `mid_sentence_correction` `cancelled_inferences=1`, `stale_submit_blocked=true`, `1.0 px`, `1.063s`; `ui_shift_ncc_reground` `regrounded_actions=1` `(581, 433)` vs `(582, 433)` `1.0 px`), `$0.000133` total.
  - `results_live_fast_gemini.json` (warmed, `max_tokens=96`, label-optional DSL): **`10/10` hits**, cold Run 1 **`0.844s`** (down from `3.031s`), all-10 p50 **`0.953s`**, min **`0.641s`**, `5/10 < 1.0s`, warm p50 `1.703s` (tail spikes up to `10.047s` disclosed).
  - `pytest tests_voxframe -q`: **`56/56` passed**; `ruff check .`: **clean**.

---

## Entry 8 — Pre-Submission Evaluator Audit Fixes (2026-12-25)

- **What changed:**
  - `demo_agent_click.py`, `voxframe/demo_cli.py`: aligned `--live-model` / `--fast-gemini` `max_tokens` from `64 → 96` (matching `voxframe/model.py` DSL default to prevent truncation) and wired `await asyncio.to_thread(model.warmup)` before launching `VoxFrameAgent`.
  - `README.md`: updated top Gemini DSL badge honestly (`0.953s all-10 | 1.703s warm`, amber), added `3.269 ± 2.078s` 95% CI, replaced stale `0.968s` / `1.2–1.6s` / `3.031s` text in Section "Honest Status & Known Limitations", and noted local `sounddevice`/`vosk`/`pyautogui` availability (`VOSK_MODEL_PATH` unset).
  - `ARCHITECTURE.md`, `BENCHMARKS.md`, `scripts/build_challenges_docx.py`, `CHALLENGES_AND_SOLUTIONS.docx`: cleanly separated prior un-warmed `n=10` (`0.968s` warm p50, `3.031s` cold, `max_tokens=64`) from the committed warmed `results_live_fast_gemini.json` (`0.844s` cold, `0.953s` all-10 p50, `1.703s` warm p50, `3.269 ± 2.078s` 95% CI, `max_tokens=96`).
  - `FINAL_SUBMISSION_REPORT.md`: completely refreshed from stale `22188a1` / `52/52` / `pyautogui missing` snapshot to match `763fc84` + these fixes.
- **Privacy note:** Did not run `demo_agent_click.py --live-model` automatically because `RealScreenSource` captures the entire desktop and uploads it to Gemini; left ready for the user to run after closing personal tabs while recording `DEMO_SCRIPT.md`.

---

## Entry 9 — Final Narrated Walkthrough Video & Dead `demo.webm` Removal (2026-12-25)

- **What changed:**
  - Replaced unrelated committed `demo.webm` with `voxframe_demo_final.mp4` (`1280×720`, H.264/AAC, `145.90s` / `2m 26s`, `3.38 MB`), combining the author's recorded voiceover (trimmed dead pauses, `85 Hz` highpass, `-16 LUFS` loudnorm) with crisp animated live 4-loop Gemini E2E (`3/3`, `$0.000133`, `1.0 px` error each), `python voxframe_demo.py` simulation terminal, benchmark charts, and `56/56` `pytest` / `ruff check .` output.
  - Updated `README.md`, `ARCHITECTURE.md`, `BENCHMARKS.md`, `FINAL_SUBMISSION_REPORT.md`, `scripts/build_challenges_docx.py`, and rebuilt `CHALLENGES_AND_SOLUTIONS.docx` so zero dead `demo.webm` links remain.
- **Verification:** `ffprobe` (`h264`, `yuv420p`, `1280×720`, `aac`, `44.1 kHz` stereo, `145.90s`), visual frame QA across transitions, `README.md` link check clean, `ruff check` clean.
