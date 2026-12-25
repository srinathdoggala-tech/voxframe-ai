# Project Audit — VoxFrame AI (Baseline Starter Repository)

**Audit Date:** 2026-12-23  
**Workspace:** `c:\Users\dogga\Desktop\voxframe-ai`  
**Environment:** Windows 10/11 (`Windows-10-10.0.26300-SP0`), Python `3.11.9`, 8 CPU cores, single display `1366×768` (DPI-aware matches logical).

---

## 1. Repository & Git Status

- **Git status:** Not initialized (`fatal: not a git repository (or any of the parent directories): .git`). No `.git` history or remote URL is present in the workspace.
- **Files discovered (27 files total):**
  - Core starter package (`scogo_agent/`): `__init__.py`, `core.py`, `types.py`, `agents.py`, `intent.py`, `screen.py`, `asr.py`, `elements.py`, `model_adapter.py`, `safe_executor.py`, `webrtc_stream.py`, `metrics.py`, `simulation.py`, `scenarios.py`
  - Scripts: `demo.py`, `benchmark.py`
  - Tests (`tests/`): `test_core.py`, `test_real_mode.py`, `test_upgrades.py`, `test_webrtc_cache.py`
  - Docs/Config/Artifacts: `README.md`, `requirements-optional.txt`, `results.json`, `chart.svg`, `sensitivity.svg`
- **Installed Python capabilities relevant to real mode:**
  - Available: `Pillow 12.3.0` (`ImageGrab`), `httpx 0.28.1`, `websockets 16.1.1`, `python-docx 1.2.0`, `matplotlib 3.11.2`, `numpy 2.4.6`, `pytest 9.2.0`, `ruff 0.8.4`, `torch 2.13.0+cpu`, `transformers 5.17.0`
  - Missing optional backends: `mss`, `pyautogui`, `pywinauto`, `pytesseract`, `easyocr`, `cv2`, `faster_whisper`, `vosk`, `speech_recognition`, `sounddevice`, `pyaudio`, `aiortc`, `av`, `tesseract` binary, `soffice` (LibreOffice)
  - Windows native UI Automation (`System.Windows.Automation` / `UIAutomationClient` via PowerShell/.NET): **available** (`rc=0`).
  - API key environment flags (values never inspected or logged): `OPENAI_API_KEY=False`, `ANTHROPIC_API_KEY=False`, `GEMINI_API_KEY=True`, `VOSK_MODEL_PATH=False`.
- **Existing resume:** No resume file found inside `c:\Users\dogga\Desktop\voxframe-ai`.

---

## 2. Licensing & Attribution Findings (CRITICAL)

- `README.md` attributes the starter repository to:
  **Jaswant Prabhas Jupalli (IIIT Bangalore, Integrated M.Tech CSE) · `github.com/minowau`**
- **License status:** **No `LICENSE` file** is present in the workspace, and no license could be verified publicly for `minowau/scogo-computer-use-agent` via web search.
- **Implication:** Public visibility does **not** grant permission to copy, modify, or redistribute code. Therefore:
  1. `scogo_agent/`, `demo.py`, `benchmark.py`, and `tests/` are treated strictly as an **unlicensed upstream technical reference**.
  2. Original author attribution is preserved and documented in `THIRD_PARTY_NOTICES.md`.
  3. **All new VoxFrame AI code is implemented from scratch inside a separate `voxframe/` package** (with `voxframe_demo.py`, `voxframe_benchmark.py`, and `tests_voxframe/`).
  4. `scogo_agent/` and the starter scripts are left untouched on disk and excluded via `.gitignore` so they are **never accidentally published** in the `voxframe-ai` Git repository unless explicit permission/license is obtained from the upstream author.
  5. Before publishing to GitHub, the user should decide whether to remove the local upstream reference files once reviewed.

---

## 3. Baseline Test & Demo Results

Commands executed on Windows PowerShell 5.1:

| Command | Result | Key Output |
|---|---|---|
| `python --version` | Exit `0` | `Python 3.11.9` |
| `git status` / `git remote -v` / `git log` | Exit `128` | Not a git repository |
| `python demo.py` | Exit `0` | Simulated 2/2 tasks, p50 `0.207s`, p95 `0.465s`, `0` stale, `1` invalidated, `1` cancelled, `4` model calls, `83` frames observed, `76` dropped |
| `python -m unittest discover -s tests -v` | Exit `0` | **84/84 tests passed** in `26.943s` (`0` failed, `0` skipped on this host) |

*(Note: `python benchmark.py` was not re-run against the starter files because it overwrites `README.md` in place; existing baseline `results.json` was inspected instead.)*

### Existing Baseline `results.json` (Simulated Only)

- **Main scenario (`benchmark`, 6.2 s, mock model latency `0.45s`, action at `0.22s`, seed `7`):**
  - Sequential baseline: 4/4, p50 `0.849s`, p95 `1.054s`, `3` stale executed, `11` model calls, `14,960` proxy tokens.
  - Concurrent agent: 4/4, p50 `0.226s`, p95 `0.441s`, `0` stale executed, `2` invalidated before exec, `1` cancelled, `7` model calls, `8,660` proxy tokens, `183` observed, `170` dropped.
- **Ablations (from `results.json`):**
  - Sequential (traditional): p50 `0.844s`, p95 `1.057s`, `3` stale, `11` calls.
  - Sequential + revalidate: p50 `0.720s`, p95 `1.051s`, `0` stale, `11` calls.
  - Sequential + revalidate + early exit: p50 `0.386s`, p95 `0.600s`, `0` stale, `11` calls.
  - Concurrent (no speculation): p50 `0.349s`, p95 `0.590s`, `0` stale, `7` calls.
  - Concurrent (full): p50 `0.226s`, p95 `0.441s`, `0` stale, `7` calls.
- **Multi-seed (10 scenarios, 35 tasks, `time_scale=0.5`):**
  - Sequential: mean `0.733s`, p50 `0.786s`, p95 `1.057s`, `20` stale, `9.0` calls/run.
  - Concurrent: mean `0.316s`, p50 `0.230s`, p95 `0.464s`, `0` stale, `7.1` calls/run.

> All baseline numbers above are **simulated** using `MockMultimodalModel` — no live desktop, microphone, or real vision-language model latency was measured in the starter repository.

---

## 4. Starter Architecture: Simulation vs Real Mode

| Subsystem | Simulation | Real Mode (in starter repo) |
|---|---|---|
| Screen observation | `World` + `SimulatedScreenSource` | `RealScreenSource` (`mss` → `Pillow ImageGrab` → `pyautogui`); `Pillow ImageGrab` available locally |
| Voice input | `ScenarioDriver` injects `VoiceEvent`s | `TextInputASR` (working); `faster-whisper`, `openai-whisper`, `vosk`, `speechrecognition` (implemented, optional deps missing) |
| Model inference | `MockMultimodalModel` (450 ms / 220 ms) | `OpenAICompatibleVisionModel` (implemented with SSE + `http.client` pool + caching, untested against live API) |
| Semantic grounding | `World.elements` dict | `OCRElementProvider`, `UITreeElementProvider`, `TemplateElementProvider` (optional deps missing) + pixel-hash fallback |
| Action execution | `Executor` scores against `World` | `SafeExecutor` dry-run default; `PyAutoGuiMouse` click-only opt-in (`pyautogui` not installed) |
| WebRTC streaming | `FakeVideoTrack` / `FakeAudioTrack` | `aiortc` peer code (optional dep missing; loopback not wire-tested) |

---

## 5. Technical Limitations & Bugs Identified in Starter Code

These concrete issues inform VoxFrame AI's original architecture:

1. **Missing thread-safety & frame-age metrics in mailbox (`types.py`):** `LatestFrameQueue` has no `threading.Lock`, no capture-to-consume age tracking (`p50`/`p95`/`max` queue age), and no separation of monotonically increasing `frame_id` vs UI `layout_version`.
2. **No cancel/stop intent handling (`intent.py`, `real_agent.py`):** Saying `"stop"`, `"cancel that"`, `"abort"`, or `"don't click submit"` returns `None` and **fails to cancel in-flight inference**, allowing the agent to still click.
3. **Correction parsing bug (`intent.py`):** `"no, save"` (without an intervening verb) marks `save` as **negated** rather than a correction. Multi-action support (`type`, `press_key`, `scroll`, `hotkey`) is absent.
4. **Repeat-command bug & unbounded action queue (`agents.py`, `real_agent.py`):** Identical consecutive commands (e.g., clicking `"Save"` twice separated in time) never bump generation when compared by `target != instruction.target`. `action_queue` is unbounded (`asyncio.Queue()`).
5. **Wrong `grounded_frame` passed to `SafeExecutor` (`agents.py`):** `ConcurrentAgent.execute_loop` passes `self.latest_frame` instead of the frame the model actually grounded on, defeating pixel-region comparison before execution.
6. **JSON extraction & context-delta bugs (`model_adapter.py`):**
   - Naive brace counter breaks on braces inside JSON string values (e.g. `{"reason": "button {Save}"}`).
   - `_last_signature` / `_last_elements` mutate **before** the HTTP request succeeds, corrupting subsequent delta state after failures or cancellations.
   - `prompt_cache_key` / `stream_options` are sent unconditionally to OpenAI-compatible endpoints (some reject unknown fields with HTTP 400).
   - System prompt instructs the model to guess coordinates when an element is not visible (unsafe!).
   - No prompt-injection framing for untrusted screen content.
   - Missing structured schema fields (`action_id`, `generation_id`, `action`, `confidence`, `frame_id`, `reason`).
   - No cost estimation (USD) or `GEMINI_API_KEY` OpenAI-compatible support.
   - `loop.call_soon_threadsafe` lacks guard against closed event loops.
   - `PersistentHTTPTransport` has no pool cap or idle TTL, and `_httpx_client` creation lacks a lock.
7. **Semantic matching safety bug (`elements.py`):** `e.normalised in wanted.split()` or `wanted in e.normalised.split()` allows `"save"` to match `"do not save"` or `"save and delete"`. Windows `UITreeElementProvider` enumerates every descendant across every window before slicing `[:max_elements]`.
8. **Execution & Windows desktop gaps (`safe_executor.py`, `screen.py`):**
   - Click-only; lacks `type`, `press_key`, `scroll`, `hotkey` and destructive-action confirmation/allowlist policy.
   - No Windows DPI awareness call or multi-monitor virtual desktop offset support.
   - `RealScreenSource._grab_mss()` recreates `mss.mss()` on every frame and PNG-encodes the entire screen before computing its hash/diff.
   - `8×8` average hash alone misses localized UI changes (e.g., a button moving 60 px or changing color without flipping average brightness).
9. **Unbounded ASR audio buffer (`asr.py`):** `ChunkedASR.stream()` appends PCM chunks indefinitely without window caps or silence resets, causing unbounded latency/memory growth. Does not distinguish true streaming partials vs chunked re-transcriptions.
10. **Benchmark contamination & missing metrics (`benchmark.py`):**
    - Parallel `asyncio.gather` runs inside ablations/sensitivity cause event-loop scheduling interference between compared agents.
    - Missing `p90`, `p99`, standard deviation / 95% CI, speech-onset/partial/final/inference/execution breakdowns, frame-age stats, cold vs warm start, backpressure stress benchmark, real screen-capture benchmark, real vision-model benchmark, and failure/recovery benchmark.
    - Mutates `README.md` automatically on every run.
11. **Missing engineering & submission deliverables:** No `.gitignore`, `.env.example`, `pyproject.toml`, `THIRD_PARTY_NOTICES.md`, `ARCHITECTURE.md`, `BENCHMARKS.md`, `IMPLEMENTATION_LOG.md`, `DEMO_SCRIPT.md`, or `CHALLENGES_AND_SOLUTIONS.docx`.

---

## 6. Prioritized Implementation Plan

### P0 — Core Original Architecture (Must Work)
- Initialize local Git repo (quarantining unlicensed starter code in `.gitignore`).
- Build clean-room `voxframe/` package with all four concurrent loops (`observe`, `listen`, `infer`, `execute`), thread-safe capacity-1 `LatestFrameMailbox` with frame IDs and age tracking, atomic generation management, bounded action queue, and cooperative cancellation.
- Rich structured `Action` schema (`action_id`, `generation_id`, `action`, `target`, `confidence`, `frame_id`, `reason`) supporting `click`, `type`, `press_key`, `scroll`, `hotkey`.
- Hardened `intent.py` with stop/cancel intents, fixed correction/negation rules, multi-action parsing, ambiguity rejection, and repeat-command support.
- Safe `executor.py` with dry-run default, opt-in execution, bounds + edge margin + DPI/virtual-screen validation, exact `grounded_frame` tracking, destructive-action guard, safe semantic matching (blocking negated labels like `"do not save"`), and prompt-injection defense.
- Runnable `voxframe_demo.py` showing live status, simulation, real observation, and dry-run/real modes.
- Comprehensive `tests_voxframe/` covering unit, integration, race conditions, stress tests, and regression tests for every bug listed above.

### P1 — Real-Mode Integrations & Defensible Benchmarks (Must Demonstrate)
- Real Windows screen capture (`RealScreenSource`) optimized with hybrid `32×18` MAE grid + perceptual hash computed *before* PNG encoding, thread-local `mss`, DPI awareness, and monitor bounds.
- Built-in Windows UI Automation element provider fallback (plus optional `pywinauto`, OCR, template matching, and static map).
- Robust `OpenAICompatibleVisionModel` supporting OpenAI, Gemini OpenAI-compatible endpoint (`GEMINI_API_KEY`), Anthropic cache control, string-aware SSE JSON extraction, commit-on-success delta state, pool cap + TTL, strict parameter compatibility, token usage, and USD cost tracking.
- Bounded `ChunkedASR` with silence reset, true-streaming-partial flag, and Windows-friendly diagnostics + typed fallback.
- Privacy-safe synthetic UI PNG generator (`synthetic_ui.py`) for live vision-model accuracy/latency/cancellation/re-grounding benchmarks without uploading private desktop screenshots.
- Isolated `voxframe_benchmark.py` covering deterministic sim, ablations, latency sweep, multi-seed with 95% CI, backpressure stress, failure/recovery, real local screen capture, and optional live vision model bench.

### P2 — Submission Deliverables (Must Submit)
- `README.md` (VoxFrame AI, Windows reproducible setup, attribution & licensing clarity).
- `ARCHITECTURE.md` (deep design, mermaid diagrams, concurrency/cancellation/re-grounding rationale).
- `BENCHMARKS.md` (environment, methodology, sim vs real separation, charts, ablations, limits).
- `CHALLENGES_AND_SOLUTIONS.docx` (formatted Word document via `python-docx` with embedded matplotlib charts and tables).
- `DEMO_SCRIPT.md` (3–5 min video walkthrough script with exact commands & narration).
- `RESUME_UPDATE.md` (ATS-friendly verified bullets; generate updated PDF once user provides existing resume path).
- `IMPLEMENTATION_LOG.md` & final Quality Gate status table.

### P3 — Nice to Have (Only If P0–P2 Verified)
- Clean WebRTC track adapter (`voxframe/webrtc.py`) with backpressure, signaling abstractions, and labeled fake-track verification.
- Optional terminal live dashboard in `voxframe_demo.py`.
- Additional model-provider presets & live UI Automation latency tuning.
