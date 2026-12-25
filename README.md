# VoxFrame AI

**A low-latency, real-time multimodal computer-use agent built around four concurrent `asyncio` loops — continuously observing the desktop, listening to partial speech, grounding actions with streaming VLMs, and executing only verified actions (dry-run by default).**

![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![Core Deps: stdlib](https://img.shields.io/badge/core%20deps-stdlib%20only-0f766e)
![Tests: 56/56 passing](https://img.shields.io/badge/tests-56%2F56%20passing-16a34a)
![Lint: ruff clean](https://img.shields.io/badge/lint-ruff%20clean-16a34a)
![Live 4-Loop E2E: 3/3](https://img.shields.io/badge/live%204--loop%20E2E-3%2F3%20passed-16a34a)
![Live Gemini DSL p50: 0.953s all-10 | 1.703s warm](https://img.shields.io/badge/Gemini%20DSL%20p50-0.953s%20all--10%20%7C%201.703s%20warm-d97706)
![License: MIT (original code)](https://img.shields.io/badge/license-MIT%20(original%20code)-blue)
![Mode: dry-run default](https://img.shields.io/badge/execution-dry--run%20default-d97706)

Built for the **Scogo AI Internship Challenge** (deadline: **25 December 2026, 6:00 PM IST**). All core simulation, concurrency, testing, and default HTTP streaming run on the **Python 3.10+ standard library** with zero mandatory third-party packages.

**Demo video:** [Watch on Google Drive](https://drive.google.com/file/d/1MTXDrNsFhjm0JFYxbfNMxXlzJ13JLfpz/view?usp=sharing) · [voxframe_demo_final.mp4](voxframe_demo_final.mp4) (`2m 26s`, `1280×720`, `3.38 MB`, narrated walkthrough covering live 4-loop Gemini E2E `3/3`, simulation CLI, benchmarks, and `56/56` tests) · See [DEMO_SCRIPT.md](DEMO_SCRIPT.md).

[Architecture](#architecture) · [Benchmarks](#benchmarks-simulated-vs-real) · [Capability Matrix](#real-vs-simulated-capability-matrix) · [Quick Start](#5-minute-windows-quickstart) · [Safety](#safety-privacy--prompt-injection-defense) · [Limitations](#honest-status--known-limitations)

---

## TL;DR — Challenge Evaluation Card

| Challenge Problem | Engineering Mechanism | Measured Proof | Live Status |
| --- | --- | --- | --- |
| **Backpressure** (~30 FPS capture vs ~2 FPS VLM) | Capacity-1 `LatestFrameMailbox` + raw-pixel hybrid diff before PNG encode | 30 FPS vs 2.2 FPS stress: **`45/50` dropped**, age p50 **`31.0 ms`**, lag p95 **`0` frames** (FIFO: `46` pending, `1,266.0 ms`) | ✅ Local capture `29.1 FPS` (`1366×768`) |
| **UI movement during inference** | Exact `grounded_frame` + fresh re-capture + pure-NumPy **2D FFT NCC `VisualAnchor`** + semantic/bounds/receipt checks | **Live 4-loop Gemini E2E (`3/3`):** `Submit` shifted `(-160, -35)` px mid-flight → re-grounded purely from pixels to `(581, 433)` vs `(582, 433)` (**`1.0 px`** error); `0/58` sim stale | ✅ Persistent Win32 UIA (`110 ms` warm) + NCC `VisualAnchor` |
| **Mid-sentence interruption** (`"Submit… actually Save"`) | Streaming partial intent parser + atomic `generation_id` + `CancellationToken` raced against SSE & retry backoff | **Live 4-loop Gemini E2E:** `"actually click Save"` cancelled in-flight HTTP (**`0.172s`**), blocked `Submit`, clicked `Save` (**`1.0 px`**, `1.063s`) | ⚠️ Live mic ASR (`vosk`/`sounddevice`) has no committed WAV artifact |
| **Inference cost & latency** | Diff gating + native Gemini REST (`MEDIA_RESOLUTION_LOW`, `MINIMAL`, `warmup()`, 1-line DSL) + `httpx` keep-alive | Live `gemini-3.5-flash-lite` (`n=10`): **`10/10` hits**, all-10 p50 **`0.953s`** (min **`0.641s`**, cold **`0.844s`**, `5/10 <1s`), **`401` in / `9.6` out tokens** (`−71.9% / −86.9%`) | ✅ Sub-1s p50 (`0.953s` all-10; `1.703s` warm w/ tail spikes) |

---

## Why Naive Loops Fail

A blocking `screenshot → VLM → wait → click` pipeline breaks on interactive desktops for four structural reasons:

- **Queue buildup:** Fast capture floods slow vision inference with stale frames.
- **Stale coordinates:** Waiting for the full response lets layouts shift before the click fires.
- **Deaf during inference:** Speech corrections (`"stop"`, `"actually click Save"`) sit unparsed until the slow HTTP call returns.
- **Wasted tokens:** Uploading full-res unchanged screenshots and verbose JSON burns latency, tokens, and API budget.

VoxFrame AI isolates **Observe**, **Listen**, **Infer**, and **Execute** into four independent `asyncio` loops connected strictly by bounded, versioned primitives.

---

## Architecture

![VoxFrame AI four-loop concurrent architecture](charts/voxframe_architecture.png)

<details>
<summary>Mermaid source flowchart (searchable)</summary>

```mermaid
flowchart LR
    SCR["Screen Source (Real / Sim / WebRTC)"] --> OBS["observe_loop (hybrid diff before PNG encode)"]
    VOX["Voice / Text Stream (Vosk / Whisper / Text)"] --> LIS["listen_loop (partials, corrections, cancel)"]
    OBS -->|"capacity-1 LatestFrameMailbox"| INF["infer_loop (gating, native SSE/DSL or JSON, early exit)"]
    LIS -->|"atomic generation_id + CancellationToken"| INF
    INF -->|"bounded action_queue (action, grounded_frame)"| EXE["execute_loop (SafeExecutor: fresh capture + receipt)"]
    EXE -->|"dry-run default or --execute opt-in"| OUT["OS Input / RecordingInput"]
```

</details>

### Key Architectural Invariants

- **Capacity-1 `LatestFrameMailbox`:** Overwrites obsolete frames instead of building a FIFO backlog, tracks drop rate and frame age, and computes a hybrid diff (`32×18` cell MAE + 64-bit hash) on raw pixels before paying PNG encoding cost.
- **Pre- vs post-inference frame age separation:** Tight `max_pre_inference_frame_age_s` (`0.5s`) guards against stale queued frames; looser `max_post_inference_frame_age_s` (`5.0s`) tolerates remote API calls. `_need_fresh_frame` prevents static-screen stalls when a stale frame is skipped without burning retry budget.
- **Vanish-button `finished_generations` latch:** Once an action succeeds for a `generation_id`, it is latched complete so closing a dialog (removing the clicked button) never triggers a spurious re-inference and second click.
- **Exact `grounded_frame` & post-click receipt verification:** `action_queue` carries `(action, exact_grounded_frame)` — never `latest_frame` — so `SafeExecutor` re-validates against the exact pixels the model reasoned over, then re-captures after real clicks at **`(final_x, final_y)`** (including re-grounded coordinates) to verify the target region changed.
- **Fast native Gemini DSL + OpenAI/Anthropic adapters:** `--fast-gemini` hits Gemini's native `streamGenerateContent?alt=sse` (key in `x-goog-api-key` header, never in the URL) with `MEDIA_RESOLUTION_LOW`, `thinkingLevel: MINIMAL` (or `thinkingBudget: 0`), `768px` JPEG, and a terse 1-line DSL (`click <label> <x> <y>`), cutting output tokens from **`73 → 9.6`**. Standard OpenAI, Gemini OpenAI-compat (`raw_decode` JSON), and Anthropic Messages (`/v1/messages`, `cache_control`, merged `message_start` + `message_delta` usage) remain supported.
- **Pure-NumPy FFT NCC `VisualAnchor` (`voxframe/anchor.py`):** When UIA/OCR is unavailable (e.g., Tkinter, Canvas, Electron), crops the target from `grounded_frame`, runs exact full-res 2D FFT normalized cross-correlation (zero OpenCV required) inside a bounded window on `fresh`, re-grounds shifted targets, and refuses ambiguous duplicate buttons (`best - second < 0.04`).
- **TCP+TLS preconnect (`warmup()`):** Pre-warms a keep-alive socket with a zero-token `HEAD` request, cutting cold Run 1 from **`3.031s → 0.844s`** (`−72.2%`).
- **Hardened execution guardrails:** Blocks dangerous OS hotkeys (`win+r`, `meta+r`, `alt+f4`, `ctrl+alt+del`, `ctrl+shift+esc`, `shift+del`), enforces a safe key allowlist and `max_type_chars=500`, checks opt-in Win32 foreground occlusion, releases stuck inputs on error, and verifies post-click receipts at **`(final_x, final_y)`**.

Full sequence diagrams, state machines, and trade-offs: [ARCHITECTURE.md](ARCHITECTURE.md).

---

## Benchmarks — Simulated vs Real

> [!IMPORTANT]
> **Simulated latency is NOT real AI latency.** Metrics labeled *Simulated* use `MockStreamingModel` (`450 ms` total stream, `220 ms` action token) for deterministic concurrency and ablation testing. Local Windows capture, persistent UIA, and live remote Gemini synthetic-UI numbers are reported separately below.

### A. Simulated Headline, Multi-Seed & Fair Ablations ([results_voxframe.json](results_voxframe.json), `2026-12-23T11:35:04Z`)

| Experiment (Simulated, Isolated Runs, Ground-Truth Scored) | Tasks | p50 | p95 | Stale Actions | Model Calls | Proxy Tokens |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| **Headline — Sequential baseline** (`benchmark_scenario`) | 4/4 | 0.864s | 1.069s | 3 | 11 | 14,960 |
| **Headline — VoxFrame concurrent** (`conc_full`) | 4/4 | **0.241s** | **0.481s** | **0** | **7** | **8,660** (`−42.1%`) |
| **Ablation — `seq_reval_early_noconfirm`** *(fair sequential disclosure)* | 4/4 | 0.395s | 0.615s | **0** | **7** | 8,680 |
| **Ablation — `conc_fifo_queue`** *(replaces capacity-1 mailbox)* | **2/4** | 0.207s | 0.240s | 0 | 17 | 21,020 (`12` invalidated) |
| **Ablation — `conc_no_revalidation`** *(disables SafeExecutor)* | 4/4 | 0.241s | 0.482s | **2** | 7 | 8,660 |
| **Multi-seed (17 scenarios, 58 tasks) — Sequential** | 58/58 | 0.834s | 1.108s | **33** | 8.76 avg | mean `0.8494s ± 0.1057` |
| **Multi-seed (17 scenarios, 58 tasks) — VoxFrame** | 58/58 | **0.262s** | **0.512s** | **0** | 7.18 avg | mean **`0.3283s ± 0.0321`** (`p99 = 0.700s`) |

*Fairness note:* A strong sequential baseline with pre-click revalidation, early JSON exit, and no redundant confirmation call (`seq_reval_early_noconfirm`) also achieves `0` stale actions and `7` calls (`0.395s` p50). VoxFrame's extra latency advantage comes from speculative partial-transcript overlap and mid-stream cancellation (`0.241s` vs `0.395s`).

### B. Backpressure Stress (Simulated: 30 FPS Producer vs 2.2 FPS Consumer, 2.0s)

| Buffer Strategy | Put / Pending | Dropped | Frame Age p50 | Frame Age Max | Frame-ID Lag p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| **Capacity-1 `LatestFrameMailbox`** | 50 put / 0 pending | **45** (`90%`) | **31.0 ms** | **32.0 ms** | **0 frames** |
| **FIFO queue** | 46 pending at end | 0 | 1,266.0 ms | 2,078.0 ms | 46 frames |

### C. Real Local Windows Measurements (No Screenshots Uploaded)

| Subsystem (Windows 10/11, Python 3.11.9, 8 cores, `1366×768`) | Cold | Warm p50 | Warm Mean | Throughput / Gain |
| --- | ---: | ---: | ---: | ---: |
| Screen capture — `pillow-imagegrab`, always PNG | 94.0 ms | 47.0 ms | 49.2 ms | 20.3 FPS |
| Screen capture — **cached PNG skip** (default path) | 78.0 ms | 31.0 ms | **34.4 ms** | **29.1 FPS** (`+43.3%`) |
| Screen capture — raw pixel diff only | 46.0 ms | 31.0 ms | 32.85 ms | 30.4 FPS |
| Windows UIA — `WindowsUIAPowerShellProvider` (50 elements) | 1,015.4 ms | **110.3 ms** | 109.8–110.7 ms | **~9.2× faster warm** |

### D. Real Live Remote VLM on Privacy-Safe Synthetic UI PNGs (`gemini-3.5-flash-lite`, `1024×640`)

Zero private desktop screenshots were captured or uploaded; all probes used rendered synthetic PNGs from `voxframe/synthetic_ui.py`.

| Run / Config | Artifact | Hits | Error (mean / max) | Warm Action-Token p50 (min–max) | `<1.0s` (warm) | Tokens/call (in / out) | Cancel | Notes |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| **OpenAI-compat PNG JSON (v1)** | [results_voxframe.json](results_voxframe.json) | 5/5 | **0.2** / 1.0 px | 1.390s (`1.078–1.735s`, `n=4`) | 0/4 | 1,426 / 74.2 | **0.156s** | Baseline precision |
| **OpenAI-compat PNG JSON (v2)** | [results_live_probe_v2.json](results_live_probe_v2.json) | 5/5 | **0.2** / 1.0 px | 1.547s (`1.250–4.797s`, `n=4`) | 0/4 | 1,426 / 73.8 | **0.156s** | Repeat showing tail jitter |
| **OpenAI-compat 512px JPEG, `max_tokens=256` (v3)** | [results_live_probe_v3.json](results_live_probe_v3.json) | 4/5 | 4.35 / 12.2 px | 4.531s (`2.844–5.453s`, `n=3`) | 0/3 | 1,425 / 59.4 | **0.156s** | Negative: Run 1 truncated mid-JSON |
| **OpenAI-compat 512px JPEG, `n=20`** | [final_latency.json](final_latency.json) | 19/20 | 3.34 / 13.2 px | 3.719s (`0.828–9.938s`, `n=18`) | 1/18 | 1,425 / 73.1 | 0.172s | Run 17 hit HTTP 429; `1` TCP / `23` reused |
| **Native REST + `MEDIA_RESOLUTION_LOW` + `MINIMAL` + DSL + `warmup()` (`n=10`)** | [results_live_fast_gemini.json](results_live_fast_gemini.json) | **10/10** | 5.26 / 11.4 px | all-10 p50 **`0.953s`** (`0.641s` min, cold **`0.844s`**; warm p50 `1.703s`, max `10.047s`) | **5/10** | **`401` / `9.6`** | 0.172s | **`−71.9%` in / `−86.9%` out; `$0.000439`; `1` TCP / `9` reused; tail spikes disclosed** |
| **Negative local finding: Ollama `gemma4:latest`** | [ollama_latency.json](ollama_latency.json) | 0/5 | N/A | N/A | 0/5 | N/A | CB open | Host OOM/timeout; circuit breaker opened cleanly |

### E. Live 4-Loop `VoxFrameAgent` End-to-End Proof ([results_live_e2e_synthetic.json](results_live_e2e_synthetic.json), `3/3` Passed)

Runs the **full 4-loop `VoxFrameAgent`** with real live `gemini-3.5-flash-lite` native DSL and pixel-only `1024×640` synthetic UI frames (oracle element dicts stripped; dry-run `SafeExecutor` + `VisualAnchor` NCC, `$0.000133` total):

| Trial | Passed | Verified Live Result |
| --- | :---: | --- |
| `basic_click` (`"click Save"`) | ✅ | Clicked `Save` at `(512, 467)` vs GT `(512, 468)` (**`1.0 px`** error) |
| `mid_sentence_correction` (`"click Submit..." → "actually click Save"`) | ✅ | **`cancelled_inferences=1`**, **`stale_submit_blocked=true`**, clicked only `Save` at `(512, 469)` (**`1.0 px`**, `1.063s` E2E) |
| `ui_shift_ncc_reground` (`Submit` shifts `(-160, -35)` px mid-flight) | ✅ | **`regrounded_actions=1`** purely from pixels via 2D FFT NCC → `(581, 433)` vs GT `(582, 433)` (**`1.0 px`** error) |

*Honest trade-off:* `--fast-gemini` achieves **10/10 hit-box accuracy**, **all-10 p50 `0.953s` (`0.641s` best, `0.844s` warmed cold start)**, and **`−71.9%` input / `−86.9%` output tokens**. Small sample size (`n=10`, `n=9` warm) gives a warm 95% CI of **`3.269 ± 2.078s`** because remote Gemini API jitter produced `5.234s`, `5.406s`, and `10.047s` tail spikes (prior un-warmed `n=10` run hit `0.968s` warm p50 / `1.593s` max / `3.031s` cold).

### Live Visual Evidence (Real `gemini-3.5-flash-lite`, Privacy-Safe Synthetic UI)

![Same-model live Gemini latency spread and token reduction](charts/voxframe_live_gemini_ladder.png)

![Real 4-loop live-Gemini E2E 3/3 execution flows](charts/voxframe_live_e2e_flows.png)

### Benchmark Charts (Simulated / Synthetic Stress)

| Headline Comparison | Ablation Study |
| --- | --- |
| ![VoxFrame simulated headline comparison](charts/voxframe_comparison.png) | ![VoxFrame ablation study](charts/voxframe_ablation.png) |
| **Latency Sensitivity Sweep (0.30s–1.50s)** | **Backpressure Lag (30 FPS vs 2.2 FPS)** |
| ![VoxFrame latency sensitivity sweep](charts/voxframe_sensitivity.png) | ![VoxFrame backpressure stress](charts/voxframe_backpressure.png) |

Detailed methodology and historical tables: [BENCHMARKS.md](BENCHMARKS.md).

---

## Real vs Simulated Capability Matrix

| Component | Code Status | Verified Method | Exact Status |
| --- | --- | --- | --- |
| Four-loop concurrent engine + mailbox + gating | Implemented | `pytest` (56/56) + `voxframe_demo.py` + CI | ✅ Verified |
| Live 4-loop Gemini E2E + cancel + NCC re-ground | Implemented | `results_live_e2e_synthetic.json` (`3/3`, `1.0 px` error) | ✅ Verified (dry-run pixels) |
| Pure-NumPy FFT NCC `VisualAnchor` | Implemented | Unit tests (shift + twin-button ambiguity) + live E2E | ✅ Verified |
| Local Windows desktop capture (`pillow-imagegrab`) | Implemented | 20 warm frames on `1366×768` | ✅ Verified (`29.1 FPS`) |
| Persistent Windows UIA (`Descendants` of focused window) | Implemented | Live query on Windows host + unit test | ✅ Verified (`110 ms` warm) |
| Live Gemini native fast DSL + `warmup()` | Implemented | `results_live_fast_gemini.json` (`10/10`, `0.953s` all-10 p50) | ✅ Verified (tail spikes disclosed) |
| `httpx` keep-alive connection reuse + `Retry-After` | Implemented | Local HTTP loopback test + live Gemini (`1` created / `9` & `23` reused) | ✅ Verified |
| Text ASR (`TextInputASR`) with partial/correction flow | Implemented | Unit tests + simulation demo | ✅ Verified |
| Narrated walkthrough video (`voxframe_demo_final.mp4`) | Committed (`3.38 MB`) | `2m 26s` H.264/AAC walkthrough (live 4-loop Gemini E2E `3/3`, simulation CLI, charts, `56/56` tests) | ✅ Verified & committed |
| Physical OS click smoke check (`demo_physical_click.py`) | Implemented | Real `pyautogui.click("Save")` → `click_log.json` | ⚠️ Hardcoded coords (bypasses `VoxFrameAgent`) |
| Agent-loop click demo (`demo_agent_click.py`) | Implemented | Default `--mock` or `--live-model` (native Gemini DSL) | ⚠️ `--live-model` path ready, not yet video-recorded |
| Live microphone ASR (`vosk` / `sounddevice` / `faster-whisper`) | Implemented | Mocked stream unit tests | ⚠️ No committed live-mic WAV/JSON artifact |
| Anthropic Messages API (`/v1/messages`, merged usage) | Implemented | Payload & SSE unit tests | ⚠️ Unit-tested / no live API key |
| Remote WebRTC (`aiortc`, `MediaStreamError`, planar stereo) | Implemented | Stdlib fake-track tests | ⚠️ Unit-tested / no wire WebRTC |
| Local Ollama VLM (`gemma4:latest`) | Tested | `ollama_latency.json` (`0/5` OOM / timeout) | ❌ Host memory insufficient (CB opened) |

---

## 5-Minute Windows Quickstart

All commands target **Windows PowerShell 5.1** (no bash operators).

```powershell
# 1. Clone and check Python (3.10+ required; tested on 3.11.9)
git clone https://github.com/srinathdoggala-tech/voxframe-ai.git
Set-Location voxframe-ai
python --version

# 2. Optional: create .env for live VLM / ASR (simulation needs NO API keys)
Copy-Item .env.example .env
# Or set a session key: $env:GEMINI_API_KEY = "your_key_here"

# 3. Optional extras (matching pyproject.toml; core simulation needs none)
pip install -e ".[http,docs,dev]"
# Real-mode hardware extras (install only what you need):
# pip install -e ".[desktop,uia,ocr,template,voice,whisper,webrtc]"

# 4. Run the simulated 4-loop demo (~3.6s, clearly labeled SIMULATION, dry-run)
python voxframe_demo.py

# 5. Real Windows desktop observation + dry-run (never moves the mouse)
python voxframe_demo.py --real --duration 3.0 --fps 10 --instruction "click Save"

# 6. Real desktop + fast native Gemini DSL + persistent Windows UIA (still dry-run)
python voxframe_demo.py --real --real-model --fast-gemini --element-provider win-uia --duration 5.0

# 7. Opt-in real agent-loop physical click demo against the safe Tkinter target app
#    (requires: pip install pyautogui)
# python demo_agent_click.py --live-model   # real Gemini DSL -> SafeExecutor -> click_log.json
# python demo_agent_click.py                # mock model -> SafeExecutor -> click_log.json

# 8. Stdlib fake-track WebRTC backpressure check (not wire WebRTC)
python voxframe_demo.py --webrtc-fake

# 9. Run tests, linter, and benchmarks
python -m pytest tests_voxframe -v
python -m ruff check .
# Live 4-loop E2E proof (normal click, live cancel, pixel-only NCC re-ground)
python voxframe_benchmark.py --live-e2e --out results_live_e2e_synthetic.json
python voxframe_benchmark.py --live-only --fast-gemini --live-runs 10 --out results_live_fast_gemini.json
python voxframe_benchmark.py --seeds 10 --capture-samples 20 --live-model --live-runs 5
```

---

<details>
<summary><strong>CLI &amp; Environment Reference (click to expand)</strong></summary>

### `voxframe_demo.py` flags

| Flag | Default | Purpose |
| --- | --- | --- |
| `--real` | off | Run continuous desktop observation (dry-run default) |
| `--real-model` | off | Enable live VLM API adapter in `--real` mode |
| `--fast-gemini` | off | Enable native Gemini REST + `MEDIA_RESOLUTION_LOW` + minimal thinking + 1-line DSL |
| `--model` | `None` | Override model name with `--fast-gemini` |
| `--provider` | `None` | `auto\|openai\|gemini\|anthropic\|compatible\|mock` |
| `--execute` | off | **Opt-in:** allow physical OS mouse/keyboard input |
| `--allow-destructive` | off | Disable destructive keyword guard *(not recommended)* |
| `--duration` | `None` | Seconds to run continuous mode |
| `--fps` | `15.0` | Screen capture target FPS |
| `--diff-threshold` | `0.08` | Hybrid diff threshold for waking inference |
| `--monitor` | `1` | Monitor index for `mss` capture |
| `--asr` | `text` | `text\|vosk\|faster-whisper\|openai-whisper\|speechrecognition` |
| `--input-file` | `None` | File of text commands for `--asr text` |
| `--audio-file` | `None` | WAV file for ASR instead of microphone |
| `--instruction` | `None` | Single command seeded into `--real` text mode |
| `--element-provider` | `none` | `none\|win-uia\|ui-tree\|ocr\|template\|auto` |
| `--template-dir` | `None` | Template PNG directory for `--element-provider template` |
| `--margin` | `0` | Reject clicks within N px of screen border |
| `--max-distance` | `60.0` | Max px drift before semantic mismatch |
| `--max-frame-age` | `None` | Legacy max grounded frame age (seconds) |
| `--max-pre-frame-age` | `None` | Max frame age before inference starts (seconds) |
| `--max-post-frame-age` | `None` | Max grounded frame age after inference (seconds) |
| `--check-occlusion` | off | Abort real Win32 clicks if another window covers target |
| `--visual-anchor` | off | Enable pure-NumPy 2D FFT NCC `VisualAnchor` re-grounding |
| `--require-semantic` | off | Abort when semantic identity cannot be verified |
| `--auto-reground` | off | Re-center directly on high-confidence semantic match |
| `--webrtc-fake` | off | Run stdlib fake-track WebRTC backpressure check |

### `voxframe_benchmark.py` flags

| Flag | Default | Purpose |
| --- | --- | --- |
| `--seeds` | `10` | Number of random scenarios in multi-seed aggregate |
| `--capture-samples` | `20` | Warm local screen capture samples |
| `--skip-capture` | off | Skip real local screen capture benchmark |
| `--live-model` | off | Include live VLM benchmark on synthetic UI PNGs |
| `--live-only` | off | Run only the live synthetic-UI VLM probe |
| `--live-runs` | `5` | Number of live VLM calls on synthetic UI |
| `--fast-gemini` | off | Native Gemini REST + `MEDIA_RESOLUTION_LOW` + minimal thinking + 1-line DSL (`768px` JPEG) |
| `--model` | `None` | Override model name for `--fast-gemini` |
| `--thinking-level` | `None` | `MINIMAL` \| `BUDGET_0` for `--fast-gemini` |
| `--provider` | `None` | Provider preset for `--live-model` |
| `--out` | auto | `results_live_probe.json` with `--live-only`, else `results_voxframe.json` |
| `--charts-dir` | `charts` | Output directory for matplotlib PNG charts |

### Key `.env` variables (see `.env.example`)

| Group | Variables & Defaults |
| --- | --- |
| **VLM** | `VOXFRAME_MODEL_PROVIDER=auto`, `VOXFRAME_API_KEY`, `VOXFRAME_MODEL`, `VOXFRAME_BASE_URL`, `OPENAI_API_KEY`, `GEMINI_API_KEY`, `GEMINI_MODEL=gemini-3.5-flash-lite`, `VOXFRAME_PROMPT_CACHE=auto`, `VOXFRAME_CONTEXT_DELTA=0`, `VOXFRAME_HTTP_TRANSPORT=auto`, `VOXFRAME_MODEL_TIMEOUT_S=10.0` |
| **Fast Gemini / Output** | `VOXFRAME_OUTPUT_FORMAT=json`, `VOXFRAME_GEMINI_NATIVE=0`, `VOXFRAME_GEMINI_MEDIA_RESOLUTION=MEDIA_RESOLUTION_LOW`, `VOXFRAME_GEMINI_THINKING_LEVEL=MINIMAL`, `VOXFRAME_MAX_IMAGE_DIM=0`, `VOXFRAME_JPEG_QUALITY=0`, `VOXFRAME_MAX_TOKENS=0` |
| **Resilience** | `VOXFRAME_MAX_RETRIES=2` (fallback: `VOXFRAME_MODEL_MAX_RETRIES`), `VOXFRAME_BASE_RETRY_DELAY=0.5`, `VOXFRAME_MAX_RETRY_DELAY=4.0`, `VOXFRAME_CB_THRESHOLD=5`, `VOXFRAME_CB_RESET_TIMEOUT=30.0` |
| **Capture & ASR** | `VOXFRAME_CAPTURE_FPS=15.0`, `VOXFRAME_DIFF_THRESHOLD=0.08`, `VOXFRAME_MONITOR_INDEX=1`, `VOXFRAME_ASR_PROVIDER=text`, `VOSK_MODEL_PATH`, `WHISPER_MODEL`, `WHISPER_API_MODEL` |
| **Safety** | `VOXFRAME_EXECUTE_REAL=0`, `VOXFRAME_EDGE_MARGIN_PX=0`, `VOXFRAME_MAX_REGROUND_DIST_PX=60.0`, `VOXFRAME_MAX_PRE_INFERENCE_FRAME_AGE_S=0.5`, `VOXFRAME_MAX_POST_INFERENCE_FRAME_AGE_S=5.0`, `VOXFRAME_MAX_FRAME_AGE_S=2.0`, `VOXFRAME_REQUIRE_SEMANTIC=0`, `VOXFRAME_ALLOW_DESTRUCTIVE=0`, `VOXFRAME_CHECK_OCCLUSION=0` |

</details>

---

## Safety, Privacy & Prompt-Injection Defense

- **Dual-gated execution:** Dry-run is always the default; real input requires both `SafetyPolicy(execute_real=True)` and CLI `--execute`. `pyautogui.FAILSAFE` stays enabled.
- **Pre-action guardrails:** Rejects out-of-bounds/non-finite/margin-violating coordinates, stale frames, superseded `generation_id`s, dangerous OS hotkeys (`win+r`, `meta+r`, `alt+f4`, `ctrl+alt+del`, `ctrl+shift+esc`, `shift+del`), non-allowlisted keys, `type` payloads `> 500` chars, destructive keywords (`delete`, `format`, `shutdown`, `pay`, etc.), ambiguous duplicate NCC buttons, and negated label collisions (`"save"` cannot match `"do not save"`).
- **Win32 runtime guards & receipt verification:** Opt-in pure-`ctypes` foreground occlusion check (`--check-occlusion`) aborts clicks covered by another window; `release_stuck_inputs()` releases mouse/modifier keys if dispatch raises; post-click receipt verification checks pixel delta at **`(final_x, final_y)`**.
- **Untrusted screen framing & allowlist:** Screen content is wrapped as untrusted data with explicit system instructions; `parse_structured_action` only permits `click`, `type`, `press_key`, `scroll`, and `hotkey` (rejects arbitrary shell actions).
- **Privacy & secret hygiene:** Live VLM benchmarks generate synthetic UI PNGs (`voxframe/synthetic_ui.py`) and never upload the user's desktop. API keys are sent via HTTP headers (`x-goog-api-key` / `Authorization` / `x-api-key`), never query strings. `.env`, screenshots, audio, and recordings are gitignored; `VoxFrameConfig.redacted_summary()` logs zero credentials.

---

## Testing & Race-Condition Coverage

`python -m pytest tests_voxframe -v` runs **56 automated tests** (`56/56` passing; `ruff check .` clean; GitHub Actions in `.github/workflows/ci.yml`):

| Test Module | Tests | Coverage Highlights |
| --- | ---: | --- |
| [tests_voxframe/test_core_and_intent.py](tests_voxframe/test_core_and_intent.py) | 11 | Thread-safe capacity-1 mailbox, `CancellationToken` callbacks, partials/corrections, negation & prompt-injection guards, ambiguity refusal, stop/cancel commands |
| [tests_voxframe/test_concurrency_and_races.py](tests_voxframe/test_concurrency_and_races.py) | 12 | 30 FPS backpressure, target move vs banner, stop/mind-change, simultaneous move+cancel with cancel-ignoring model, `finished_generations` vanish-button latch, stale pre-inference refresh without stalling, repeat commands, transient recovery, ground-truth scoring |
| [tests_voxframe/test_model_and_executor.py](tests_voxframe/test_model_and_executor.py) | 23 | `raw_decode`, Gemini native SSE DSL (incl. no-label `click x y`) + `warmup()`, Anthropic `/v1/messages`, resize/JPEG rescaling, cancellable backoff, loopback `httpx` reuse + `Retry-After`, CB transitions, FFT NCC `VisualAnchor` + twin ambiguity, blocked hotkeys (`win+r`, `ctrl+alt+del`), key allowlist, `max_type_chars=500`, occlusion + stuck-input release, post-click receipt diff |
| [tests_voxframe/test_asr_screen_webrtc.py](tests_voxframe/test_asr_screen_webrtc.py) | 10 | Bounded chunked ASR, Vosk/Whisper wrappers, hybrid diff & synthetic scenes, local screen capture probe, OCR/UI-tree/template errors, WebRTC signaling/`MediaStreamError`/planar stereo downmix, persistent Windows UIA worker reuse & crash restart |

---

## Repository Map & Submission Deliverables

| Path | Description |
| --- | --- |
| `voxframe/` | Clean-room core package (17 modules: `agent.py`, `anchor.py`, `asr.py`, `bench_cli.py`, `config.py`, `demo_cli.py`, `elements.py`, `executor.py`, `intent.py`, `metrics.py`, `model.py`, `scenarios.py`, `screen.py`, `synthetic_ui.py`, `types.py`, `webrtc.py`, `__init__.py`) |
| `voxframe_demo.py`, `voxframe_benchmark.py`, `test_ui_app.py` | CLI demo launcher, benchmark runner, and Tkinter target app for safe opt-in click testing |
| `voxframe_demo_final.mp4`, `demo_agent_click.py`, `demo_physical_click.py`, `click_log.json` | Narrated `2m 26s` walkthrough video (`3.38 MB`), full agent-loop click demo (`--mock` or `--live-model`), standalone `pyautogui` smoke script, and recorded `"Save"` click log |
| `charts/` | 7 committed PNG figures (`voxframe_architecture.png`, `voxframe_live_gemini_ladder.png`, `voxframe_live_e2e_flows.png`, `voxframe_comparison.png`, `voxframe_ablation.png`, `voxframe_sensitivity.png`, `voxframe_backpressure.png`) |
| `scripts/` | Reproducible generators: `build_doc_diagrams.py` (3 architecture/live PNGs) and `build_challenges_docx.py` (Word report) |
| `results_voxframe.json`, `results_live_e2e_synthetic.json`, `results_live_fast_gemini.json`, `results_live_probe_v2.json`, `results_live_probe_v3.json`, `final_latency.json`, `ollama_latency.json` | Full suite + live 4-loop E2E (`3/3`) + warmed native Gemini DSL (`10/10`) + historical/negative probes |
| [ARCHITECTURE.md](ARCHITECTURE.md) · [BENCHMARKS.md](BENCHMARKS.md) | Deep design, Mermaid diagrams, methodology, ablations, CIs |
| [FINAL_SUBMISSION_REPORT.md](FINAL_SUBMISSION_REPORT.md) · [PROJECT_AUDIT.md](PROJECT_AUDIT.md) · [IMPLEMENTATION_LOG.md](IMPLEMENTATION_LOG.md) | Audit history, engineering changelog, and submission status |
| [DEMO_SCRIPT.md](DEMO_SCRIPT.md) · [CHALLENGES_AND_SOLUTIONS.docx](CHALLENGES_AND_SOLUTIONS.docx) | Walkthrough script and executive Word report (15 challenges, 7 embedded figures) |
| [LICENSE](LICENSE) | MIT license covering all original VoxFrame AI code in this repository |

---

## Honest Status & Known Limitations

1. **Remote API tail latency & sample size:** In the committed [results_live_fast_gemini.json](results_live_fast_gemini.json) (`n=10`, warmed, `max_tokens=96`), `--fast-gemini` hits **`0.953s` all-10 p50** (`0.641s` min, `0.844s` cold, `5/10 < 1.0s`, `10/10` hits), but remote API jitter pushed **warm p50 (`n=9`) to `1.703s`** (`3.269 ± 2.078s` 95% CI, tail spikes `5.234s`, `5.406s`, `10.047s`). A prior un-warmed `n=10` run hit `0.968s` warm p50 / `1.593s` max / `3.031s` cold — proving remote latency variance dominates.
2. **Real-world hardware paths still pending full video/artifact proof:** [voxframe_demo_final.mp4](voxframe_demo_final.mp4) covers the live 4-loop Gemini E2E (`3/3` on synthetic pixels), simulation CLI, benchmarks, and tests. `demo_agent_click.py --live-model` (real desktop Gemini → `SafeExecutor` → OS click → receipt, with `max_tokens=96` and `warmup()`) is implemented and ready to run, while `click_log.json` holds the prior standalone `demo_physical_click.py` `"Save"` click. `sounddevice` and `vosk` are installed locally, but no `VOSK_MODEL_PATH` or committed live-mic WAV/JSON artifact exists yet; Anthropic API, OCR/template backends, and wire `aiortc` WebRTC also lack live-run artifacts.
3. **Local Ollama OOM on this host:** `ollama_latency.json` records `0/5` on `gemma4:latest` (server startup OOM/timeout; circuit breaker opened cleanly as designed).
4. **Rule-based intent parser:** Deterministic grammar handles corrections, negations, stop/cancel, and multi-action commands, not open-ended conversational intent.
5. **Stateless `/chat/completions` endpoints:** `VOXFRAME_CONTEXT_DELTA=0` stays the default because omitting unchanged images caused a `216 px` miss in live Gemini testing.

---

## Licensing & Attribution

- **[LICENSE](LICENSE) (MIT):** `Copyright (c) 2026 Srinath Doggala` — covers all tracked VoxFrame AI code, tests, benchmarks, charts, and documentation in this repository (zero third-party source code is redistributed here).
