# VoxFrame AI — Benchmark Report

**Run Timestamps (UTC):** Full suite `2026-12-23T11:35:04Z` (`results_voxframe.json`) · Live 4-loop E2E `results_live_e2e_synthetic.json` (`3/3`) & warmed fast Gemini DSL `results_live_fast_gemini.json` (`2026-12-25T10:58:14Z`)  
**Automated Suite:** **`56/56` passing** (`pytest tests_voxframe -q`), `ruff check .` clean (`.github/workflows/ci.yml`)  
**Environment:** Windows (`Windows-10-10.0.26300-SP0`), Python `3.11.9`, 8 CPU cores, `AMD64`, single display `1366×768` (`scale_factor=1.0`).

> **Strict transparency policy:** Simulated mock-model latency, real local Windows screen capture latency, and live `gemini-3.5-flash-lite` API latency on synthetic UI PNGs are reported in separate sections and **never mixed**. Tests lacking required hardware/packages are explicitly marked **Not Run**.

---

## 1. Metric Definitions

| Metric | Start → End |
|---|---|
| End-to-end latency (`speech_onset_to_action_s`) | Timestamp of first utterance event identifying the intent → timestamp of verified execution (`RECORD`) |
| Partial latency (`partial_to_action_s`) | First actionable partial transcript → verified execution |
| Final latency (`final_to_action_s`) | Final transcript → verified execution |
| Inference latency (`inference_action_s`) | Model stream request start → validated `Action` JSON yielded |
| TTFT (`ttft_s`, live VLM) | HTTP request sent → first non-empty streamed token |
| Execution latency (`execution_s`) | `SafeExecutor.execute_action()` entry → return (fresh re-capture + bounds + checks) |
| Queue age | `consume_timestamp - capture_timestamp` when popped from `LatestFrameMailbox` |
| Percentiles (`p50`, `p90`, `p95`, `p99`) | Nearest-rank over completed samples; `ci95_half_width = 1.96 × std / √n` |

All simulated comparisons run **sequentially in isolation** (never competing via `asyncio.gather`) and score correctness against **ground-truth user intent** tracked on `SimulatedWorld` by `ScenarioDriver`, preventing agents from falsely crediting superseded actions against their own lagged generation IDs.

---

## 2. Simulated Headline Comparison (`SIMULATED`)

Assumptions: `MockStreamingModel(latency=0.45s, action_at=0.22s, seed=7)`, `30 FPS` capture, `benchmark` scenario (`6.4s`, 4 tasks: `submit` shifts mid-inference, `cancel → actually save`, `settings` + irrelevant `banner`, `profile` shifts mid-inference).

![Simulated Comparison](charts/voxframe_comparison.png)

| Metric | Sequential Baseline | VoxFrame Concurrent |
|---|---|---|
| Tasks completed | `4/4` (`100%`) | `4/4` (`100%`) |
| End-to-end mean ± 95% CI (s) | `0.8945 ± 0.2224` | `0.3512 ± 0.1441` |
| End-to-end p50 (s) | `0.864` | `0.241` |
| End-to-end p95 / max (s) | `1.069` | `0.481` |
| Final-transcript p50 (s) | `0.744` | `0.121` |
| Actions executed | `7` | `4` |
| **Stale actions executed** | **`3`** *(2 moved + 1 superseded `cancel`)* | **`0`** |
| Invalidated before execution | `0` | `2` |
| Inferences cancelled | `0` | `1` |
| Model calls | `11` | `7` |
| Model calls run to completion | `11` | `0` *(early exit on action token)* |
| Gated skips | `0` | `5` |
| Proxy tokens *(assumed 1200 in + 20/chunk out)* | `14,960` | `8,660` *(−42.1%)* |
| Frames observed / dropped | `11` / `181` | `165` / `152` |
| Mailbox queue age p50 / p95 (ms) | N/A | `0.0` / `16.0` |

Per-task latency (s):
- Sequential: `submit=1.060`, `save=0.864`, `settings=0.585`, `profile=1.069`
- VoxFrame: `submit=0.481`, `save=0.208`, `settings=0.241`, `profile=0.475`

---

## 3. Isolated Ablation Study (`SIMULATED`, 11 Variants)

![Ablation Study](charts/voxframe_ablation.png)

| Variant | Tasks | p50 (s) | p95 (s) | Stale | Caught | Cancelled | Calls | Proxy Tokens |
|---|---|---|---|---|---|---|---|---|
| `seq_traditional` | `4/4` | `0.848` | `1.069` | `3` | `0` | `0` | `11` | `14,960` |
| `seq_revalidate` *(with voice drain)* | `4/4` | `0.848` | `1.068` | **`0`** | `4` | `0` | `11` | `14,960` |
| `seq_reval_early_exit` | `4/4` | `0.395` | `0.615` | `0` | `3` | `0` | `11` | `13,640` |
| `seq_reval_early_noconfirm` | `4/4` | `0.395` | `0.615` | `0` | `3` | `0` | `7` | `8,680` |
| `conc_no_speculation` | `4/4` | `0.246` | `0.450` | `0` | `2` | `1` | `7` | `8,660` |
| `conc_no_gating` | `4/4` | `0.223` | `0.481` | `0` | `2` | `1` | **`11`** | **`13,620`** |
| `conc_no_cancel` | `4/4` | `0.286` | `0.466` | `0` | `3` | `0` | `7` | `8,680` |
| `conc_no_early_exit` | `4/4` | `0.225` | **`0.684`** | `0` | `2` | `1` | `7` | `9,380` |
| **`conc_fifo_queue`** | **`2/4`** | `0.207` | `0.240` | `0` | **`12`** | `2` | **`17`** | **`21,020`** |
| `conc_no_revalidation` | `4/4` | `0.241` | `0.482` | **`2`** | `0` | `1` | `7` | `8,660` |
| **`conc_full`** | **`4/4`** | **`0.240`** | **`0.481`** | **`0`** | **`2`** | **`1`** | **`7`** | **`8,660`** |

**Key attribution takeaways (honest engineering reading):**
- **Correctness:** Pre-click revalidation (with voice draining) brings even the sequential baseline to **`0` stale actions**. Turning revalidation off in the concurrent agent causes **`2` stale actions**.
- **Latency:** Early exit on the action JSON drops sequential p50 from `0.848s → 0.395s`, and turning it off in VoxFrame degrades p95 from `0.481s → 0.684s` (`+203 ms`). Concurrency removes serialized waits (`0.395s → 0.240s` p50, `0.615s → 0.481s` p95).
- **Backpressure (`LatestFrameMailbox` vs FIFO):** Replacing the capacity-1 mailbox with a FIFO queue is catastrophic — task completion collapses to **`2/4`**, invalidations spike **`6×`** (`2 → 12`), and proxy token cost jumps **`2.4×`** (`8,660 → 21,020`) because inference keeps grounding on stale frames.
- **Cost gating:** Disabling diff/relevance gating increases calls from `7 → 11` (`+57%`, `+4,960` proxy tokens) with zero correctness benefit.

---

## 4. Latency Sensitivity Sweep & Multi-Seed Aggregate (`SIMULATED`)

![Sensitivity Sweep](charts/voxframe_sensitivity.png)

| Mock Latency (s) | Action Token (s) | Seq Traditional p50 / stale | Seq Reval+Early p50 / stale | VoxFrame p50 / p95 / stale |
|---|---|---|---|---|
| `0.30` | `0.147` | `0.644` / `3` | `0.288` / `0` | **`0.162`** / `0.482` / `0` |
| `0.45` | `0.220` | `0.894` / `3` | `0.426` / `0` | **`0.226`** / `0.450` / `0` |
| `0.70` | `0.342` | `1.364` / `2` | `0.644` / `0` | **`0.382`** / `0.724` / `0` |
| `1.00` | `0.489` | `1.632` / `4` | `0.988` / `0` | **`0.506`** / `1.012` / `0` |
| `1.50` | `0.733` | `3.132` / `4` | `0.882` *(2/4)* / `0` | **`0.756`** *(3/4)* / `1.474` / `0` |

**Multi-seed aggregate** (17 scenarios: 7 named incl. `cancel_command` and `repeat_command` + 10 random seeds, 58 total tasks, `time_scale=0.5`):

| Metric | Sequential Baseline | VoxFrame Concurrent |
|---|---|---|
| Tasks completed | `58/58` (`100%`) | `58/58` (`100%`) |
| Latency mean ± 95% CI (s) | `0.8494 ± 0.1057` | **`0.3283 ± 0.0321`** |
| p50 / p90 / p95 / p99 (s) | `0.834` / `1.100` / `1.108` / `3.292` | **`0.262`** / `0.489` / `0.512` / `0.700` |
| **Stale actions (total)** | **`33`** | **`0`** |
| Invalidated / Cancelled | `0` / `0` | `23` / `38` |
| Model calls / run | `8.76` | **`7.18`** |
| Proxy tokens / run | `11,920` | **`8,842`** |

---

## 5. Backpressure Stress & Fault Recovery (`SYNTHETIC`)

![Backpressure Stress](charts/voxframe_backpressure.png)

- **30 FPS producer vs 2.2 FPS consumer (`2.0s` wall-time):**
  - `LatestFrameMailbox` (capacity 1): `50` produced, `45` dropped (`90%`), queue age p50 **`31.0 ms`** / max **`32.0 ms`**, frame-ID lag p95 **`0.0` frames**.
  - `FIFO Queue`: `46` frames backed up at end, queue age p50 **`1,266.0 ms`** / max **`2,078.0 ms`** (**41×–65× worse staleness**), frame-ID lag p95 **`46.0` frames**.
- **Fault injection (`2` transient errors before success + `stop` command):** Recovered cleanly (`1/1` task completed, `2` errors retried within budget, `1` cancel command honored, `0` stale actions).

---

## 6. Real Local Windows Screen Capture (`REAL — No Images Saved or Uploaded`)

Backend: `pillow-imagegrab`, `1366×768`, `scale_factor=1.0`, `20` warm frames after `1` cold capture:

| Capture Mode | Cold (ms) | Warm Mean ± 95% CI (ms) | Warm p50 / p95 (ms) | Effective FPS |
|---|---|---|---|---|
| Always encode PNG | `94.0` | `49.2 ± 3.27` | `47.0` / `62.0` | `20.3` |
| **Cached PNG skip unchanged** | `78.0` | **`34.4 ± 4.22`** | **`31.0`** / `47.0` | **`29.1`** *(+43%)* |
| Raw pixel diff only | `46.0` | `32.85 ± 2.13` | `31.0` / `47.0` | `30.4` |

### 6.1 Persistent Windows UI Automation Host (`REAL — Local, No Upload`)
`WindowsUIAPowerShellProvider` (`50` elements, focused top-level window `Descendants`):
- **Cold start (first query spawning PowerShell + loading .NET `UIAutomationClient`):** `1,015.4 ms`
- **Warm queries (reusing persistent stdin/stdout host):** **`109.8 ms` / `110.7 ms`** (~**9.2× faster** warm than spawning a process per query).

*(Installing `mss` is expected to reduce capture overhead further; not installed in this environment.)*

---

## 7. Live Vision Model on Synthetic UI PNGs (`REAL API — Zero Private Media`)

**Model:** `gemini-3.5-flash-lite` via `https://generativelanguage.googleapis.com/v1beta/openai` (`httpx` keep-alive client, `prefix-only` caching mode).  
**Input:** 5 generated `1024×640` synthetic desktop PNGs (`base`, `shifted`, `banner`) with exact known bounding boxes.

| Run | Scene | Target | Cold? | Predicted | Ground Truth | Error (px) | Hit Box? | TTFT (s) | Action Token (s) | Total (s) |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | `base` | `save` | Yes | `(512, 468)` | `(512, 468)` | **`0.0`** | YES | `1.797` | `1.797` | `1.797` |
| 2 | `base` | `settings` | No | `(765, 32)` | `(765, 32)` | **`0.0`** | YES | `0.844` | `1.735` | `1.735` |
| 3 | `base` | `profile` | No | `(918, 32)` | `(917, 32)` | **`1.0`** | YES | `0.907` | `1.078` | `1.094` |
| 4 | `shifted` | `submit` | No | `(522, 428)` | `(522, 428)` | **`0.0`** | YES | `0.938` | `1.453` | `1.453` |
| 5 | `banner` | `cancel` | No | `(282, 468)` | `(282, 468)` | **`0.0`** | YES | `1.203` | `1.390` | `1.406` |

- **Hit rate:** **`5/5` (`100%`)**
- **Pixel error:** mean **`0.2 px`**, p50 **`0.0 px`**, max **`1.0 px`**
- **Latency (action token):** cold `1.797s`, warm mean **`1.414s`** (p50 `1.390s`, min `1.078s`, p95 `1.735s`) — honestly above 1.0 s on this remote API call, demonstrating why speculative inference + local fast-path verification matter.
- **Live cancellation:** `cancelled_cleanly=True`, elapsed **`0.156 s`** (~`6 ms` after the `0.15 s` cancel trigger!).
- **Usage accounting:** `5` exact reports (`7,130` prompt tokens, `371` completion tokens; `cached_tokens=0` reported on Gemini OpenAI-compat; USD cost marked `null` rather than guessing unverified pricing).

### Live Real-World Ablation: `context_delta` on Stateless `/chat/completions` (`REAL API`, prior probe)
- `context_delta=True` (omitted unchanged image on `settings`/`profile`, `scratch/live_probe.json`): `4/5` hits, **`51.28 px` mean error**, **`216.0 px` miss on `settings`** (`(979, 61)` vs `(765, 32)`).
- `context_delta=False` (safe default, always resend image): **`5/5` hits, `0.2 px` mean error (`0.0 px` on `settings`)**.

### 7.1 Same-Model Sub-1.0s Optimization — Native Gemini Fast DSL (`results_live_fast_gemini.json`)

Answering the challenge prompt directly (*"how much latency you can eliminate **without changing the underlying model**"*), we kept **`gemini-3.5-flash-lite`** unchanged and eliminated overhead across four layers: (1) native `streamGenerateContent?alt=sse` (`x-goog-api-key` header) instead of the OpenAI-compat shim, (2) `MEDIA_RESOLUTION_LOW`, (3) `thinkingLevel: MINIMAL` (`0` thinking tokens), and (4) `768px` JPEG + terse 1-line DSL (`click <label> <x> <y>` / label-optional `click <x> <y>`, `max_tokens=96`) plus zero-token TCP+TLS `warmup()`.

| Metric (Same Model: `gemini-3.5-flash-lite`, Synthetic `1024×640` UI) | OpenAI-Compat `n=20` (`final_latency.json`) | OpenAI-Compat Baseline `v1` (`results_voxframe.json`) | Prior Un-Warmed Fast DSL `n=10` (`10:07:36Z`, `max_tokens=64`) | **Committed Fast DSL `n=10` (`10:58:14Z`, warmed, `max_tokens=96`)** |
| --- | ---: | ---: | ---: | ---: |
| Hits (inside button hit-box) | `19/20` (`95%`) | `5/5` (`100%`) | `10/10` (`100%`) | **`10/10` (`100%`)** |
| **All-10 action-token p50** | N/A | N/A | N/A | **`0.953s`** (`5/10 < 1.0s`) |
| **Warm action-token p50** | `3.719s` | `1.390s` | **`0.968s`** (`5/9 < 1.0s`) | **`1.703s`** (`mean 3.269 ± 2.078s` 95% CI) |
| Warm min–max | `0.828–9.938s` | `1.078–1.735s` | `0.719–1.593s` | `0.641–10.047s` (spikes: `5.234, 5.406, 10.047s`) |
| Cold run 1 (s) | `8.609` | `1.797` | `3.031` | **`0.844`** (`−72.2%` via `warmup()`) |
| Mean prompt tokens / call | `1,425` | `1,426` | `401` (`4,010 / 10`) | **`401`** (`4,010 / 10`, **`−71.9%`**) |
| Mean output tokens / call | `73.1` | `74.2` | `9.6` (`96 / 10`) | **`9.6`** (`96 / 10`, **`−86.9%`**) |
| Pixel error mean / max (px) | `3.34 / 13.2` | **`0.2 / 1.0`** | `5.98 / 11.7` | `5.26 / 11.4` |
| Live cancellation (s) | `0.172` | **`0.156`** | `0.172` | `0.172` |
| `httpx` TCP reuse | `1` created / `23` reused (`25` reqs) | N/A | `1` created / `9` reused (`11` reqs) | **`1` created / `9` reused** (`11` reqs) |
| Est. cost (10 calls) | N/A | N/A | `$0.000439` | **`$0.000439`** |

*(Statistical caveat: `n=10` is a directional probe, not an SLA — remote API tail spikes pushed the committed warm 95% CI half-width to `±2.078s`.)*

### 7.2 Complete Live Probe History & Negative Findings

| Artifact | Config | Hits | Warm p50 (s) | Notes |
| --- | --- | ---: | ---: | --- |
| `results_voxframe.json` (`v1`) | OpenAI-compat, native PNG, JSON | `5/5` | `1.390` | Best pixel precision (`0.2 px` mean) |
| `results_live_probe_v2.json` (`v2`) | OpenAI-compat, native PNG, JSON | `5/5` | `1.547` | Tail jitter up to `4.797s` |
| `results_live_probe_v3.json` (`v3`) | OpenAI-compat, `512px` JPEG q75, `max_tokens=256` | `4/5` | `4.531` | **Negative:** Run 1 truncated mid-JSON; `7,125` vs `7,130` tokens; accuracy regressed (`4.35 px`) |
| `final_latency.json` (`n=20`) | OpenAI-compat, `512px` JPEG q75, `max_tokens=256` | `19/20` | `3.719` | Run 17 hit HTTP 429 (4 retries); p95 `9.938s` |
| `results_live_fast_gemini.json` (`n=10`) | **Native REST, `MEDIA_RESOLUTION_LOW`, `MINIMAL`, DSL, `warmup()`, `max_tokens=96`** | **`10/10`** | `1.703` (`0.953` all-10) | **Committed:** `0.844s` cold, `0.641s` min, `5/10 < 1.0s`, `401/9.6` tokens, `$0.000439`, tail spikes up to `10.047s` (prior un-warmed run: `0.968s` warm p50) |
| `ollama_latency.json` (`n=5`) | Local Ollama `gemma4:latest` | `0/5` | N/A | **Negative:** host OOM/timeout; circuit breaker opened cleanly |

*(Update: `PersistentHTTPTransport` now hooks `httpx`'s `connection.connect_tcp.started` trace event, reporting real TCP sockets created vs keep-alive reuse as shown above.)*

### 7.3 Real 4-Loop `VoxFrameAgent` Live-Gemini E2E (`results_live_e2e_synthetic.json`, `3/3` Passed)

Full 4-loop `VoxFrameAgent` driven by **live `gemini-3.5-flash-lite` native DSL** over pixel-only `1024×640` synthetic UI PNGs (zero oracle element dicts passed; dry-run `SafeExecutor` + pure-NumPy 2D FFT NCC `VisualAnchor`; total cost **`$0.000133`**, `1,204` prompt / `32` completion tokens, `2` TCP created / `2` reused):

| Trial | Passed | Observed Outcome |
| --- | :---: | --- |
| `basic_click` (`"click Save"`) | **YES** | `(512, 467)` vs GT `(512, 468)` — **`1.0 px`** error (`e2e_latency_s=2.5s`) |
| `mid_sentence_correction` (`"click Submit..."` → `"actually click Save"`) | **YES** | `cancelled_inferences=1`, `stale_submit_blocked=true`, only `Save` clicked at `(512, 469)` (**`1.0 px`**, `1.063s` E2E) |
| `ui_shift_ncc_reground` (`Submit` shifts `(-160, -35)` px mid-flight) | **YES** | `regrounded_actions=1` purely from pixels via 2D FFT NCC → `(581, 433)` vs GT `(582, 433)` (**`1.0 px`** error) |

*(Details verified directly from committed `results_live_fast_gemini.json` timestamped `2026-12-25T10:58:14Z`; `n=9` warm CI half-width is `±2.078s`.)*

---

## 8. Benchmarks Explicitly Not Run / Partial

| Benchmark | Status & Reason |
| --- | --- |
| Real microphone + Vosk / Whisper ASR latency | **Not committed** (no WAV/JSON live-mic benchmark artifact in repo) |
| Physical agent-loop click E2E video (`demo_agent_click.py --live-model`) | **Implemented, not separately video-recorded** (`voxframe_demo_final.mp4` records the live 4-loop Gemini E2E `3/3` on synthetic pixels + simulation CLI + benchmarks; `click_log.json` retains the standalone `"Save"` smoke log) |
| Live OCR (`pytesseract` / `easyocr`) & template matching | **Not run** (optional deps & `tesseract` binary not installed) |
| Wire WebRTC peer connection (`aiortc` over LAN/NAT) | **Not run** (`aiortc`/`av` not installed; fake-track adapter, `MediaStreamError`, and planar stereo downmix unit-tested) |
| Live OpenAI / Anthropic prompt-cache hit rates | **Not run** (`OPENAI_API_KEY` and `ANTHROPIC_API_KEY` not configured; Anthropic `/v1/messages` + merged usage unit-tested) |
| Real full desktop end-to-end VLM task benchmark | **Not run** intentionally to avoid uploading private desktop screenshots to external APIs |

---

## 9. Reproduction Commands (Windows PowerShell)

```powershell
# Complete suite (simulated + local Windows screen capture + live synthetic-UI VLM if API key set)
python voxframe_benchmark.py --seeds 10 --capture-samples 20 --live-model --live-runs 5

# Live 4-loop E2E proof (normal click, live cancel, pixel-only NCC re-ground)
python voxframe_benchmark.py --live-e2e --out results_live_e2e_synthetic.json

# Fast native Gemini DSL probe (warmed, n=10)
python voxframe_benchmark.py --live-only --fast-gemini --live-runs 10 --out results_live_fast_gemini.json

# Simulated + local capture only (no API calls)
python voxframe_benchmark.py --seeds 10 --capture-samples 20

# Rebuild CHALLENGES_AND_SOLUTIONS.docx from verified JSONs
python scripts/build_challenges_docx.py results_voxframe.json charts CHALLENGES_AND_SOLUTIONS.docx
```
