# VoxFrame AI — System Architecture

## 1. Design Philosophy

A conventional computer-use agent runs a blocking pipeline:

```
capture → wait for final speech → send full image → wait for full completion → click → repeat
```

That design fails under real-time desktop interaction for four structural reasons:

1. **Backpressure:** Screen capture (~15–30 FPS) vastly outpaces vision-model inference (~0.5–2 FPS). Queuing frames causes monotonically growing staleness.
2. **UI mutation during inference:** Coordinates grounded on frame `v1` become wrong if layout shifts to `v2` before execution.
3. **Mid-sentence intent changes:** If speech processing blocks behind model calls, saying `"click Submit… actually click Save"` or `"stop"` arrives too late to prevent clicking *Submit*.
4. **Continuous-awareness cost:** Sending every frame to a vision model wastes tokens, network round-trips, and money even when the screen is idle or only an irrelevant banner changed.

VoxFrame AI decouples **Observe**, **Listen**, **Infer**, and **Execute** into four independent concurrent `asyncio` loops communicating through bounded, versioned primitives.

---

## 2. Four-Loop Concurrent Architecture

```mermaid
flowchart LR
    subgraph Desktop["Desktop & User"]
        SCR["Screen Source\n(Real / Sim / WebRTC)"]
        MIC["Voice / Transcript Stream\n(Vosk / Whisper / Text)"]
    end

    SCR --> OBS["1. observe_loop\n(thread-offloaded capture +\nhybrid diff BEFORE PNG encode)"]
    MIC --> LIS["2. listen_loop\n(partial/final intents +\nstop/cancel + corrections)"]

    OBS -->|"capacity-1 LatestFrameMailbox (drop stale, track age)"| INF["3. infer_loop (gating, native SSE/DSL or JSON, early exit)"]
    LIS -->|"atomic generation_id bump + CancellationToken.cancel()"| INF

    INF -->|"bounded action_queue (action, EXACT grounded_frame)"| EXE["4. execute_loop (SafeExecutor: fresh re-capture, bounds, semantic, post-click receipt)"]

    EXE -->|"dry-run default\nor opt-in OS input"| Desktop
    EXE -.->|"abort + wake\n(re-ground on latest)"| INF
```

---

## 3. Component Responsibilities

| Module | Primary Types | Responsibility |
|---|---|---|
| `voxframe/config.py` | `VoxFrameConfig`, `estimate_cost_usd` | Centralized env-only config (`auto`/`openai`/`gemini`/`anthropic`/`compatible`/`mock`), `to_policy()`, retry/CB/image/DSL knobs, redacted summaries, optional USD cost estimation |
| `voxframe/types.py` | `Frame`, `CapturedFrame`, `Action`, `Instruction`, `Intent`, `SafetyPolicy`, `ExecutionResult`, `CancellationToken`, `LatestFrameMailbox` | Immutable versioned frames, pre/post-inference frame age bounds, `receipt_verified`, thread-safe capacity-1 mailbox with age percentiles, callback-assisted cancellation token |
| `voxframe/intent.py` | `parse_intent`, `looks_like_prompt_injection` | Deterministic intent parser handling `click`, `type`, `press_key`, `scroll`, `hotkey`, standalone `stop`/`abort`, corrections (`"no, save"`), negations, ambiguity refusal, partials, and untrusted-text injection detection |
| `voxframe/screen.py` | `RealScreenSource`, `SimulatedWorld`, `compute_hybrid_diff` | Thread-local `mss` / Pillow `ImageGrab` / `pyautogui` capture, Windows DPI awareness, virtual desktop offsets, raw-pixel `32×18` MAE + 64-bit average hash computed *before* PNG encoding, optional PNG cache skip on unchanged frames |
| `voxframe/asr.py` | `TextInputASR`, `VoskASR`, `FasterWhisperASR`, `OpenAIWhisperASR`, `SpeechRecognitionASR` | Normalized `TranscriptEvent` streaming; explicit `is_true_streaming_partial` flag; bounded `ChunkedASR` with RMS silence reset and max-buffer cap; keep-alive Whisper HTTP client |
| `voxframe/elements.py` | `WindowsUIAPowerShellProvider`, `UITreeElementProvider`, `OCRElementProvider`, `TemplateElementProvider`, `StaticElementMapProvider` | Persistent PowerShell UIA host (`Descendants` of focused window, sentinel framing, auto-restart; `1,015 ms` cold → `110 ms` warm), bounded tree walks, safe negation-aware label matching |
| `voxframe/anchor.py` | `relocate_visual_anchor`, `AnchorMatch` | Pure-NumPy/Pillow 2D FFT normalized cross-correlation (NCC) target follower with integral-image variance normalization and twin-button ambiguity rejection (zero OpenCV required) |
| `voxframe/model.py` | `MockStreamingModel`, `OpenAICompatibleVisionModel`, `PersistentHTTPTransport`, `extract_action_dsl`, `extract_action_json`, `prepare_image_payload` | Native Gemini REST (`x-goog-api-key`, `MEDIA_RESOLUTION_LOW`, `thinkingLevel: MINIMAL` / `thinkingBudget: 0`, 1-line DSL incl. label-optional `click x y`), `warmup()` TCP+TLS preconnect, OpenAI + Anthropic Messages (`/v1/messages`, merged usage), `raw_decode` JSON, optional image resize/JPEG + coord rescaling, commit-on-success delta, `httpx` TCP-reuse tracing, cancellable backoff + `Retry-After`, thread-safe closed/open/half-open CB |
| `voxframe/executor.py` | `SafeExecutor`, `validate_coordinates`, `RecordingInput`, `PyAutoGuiInput` | Dry-run default, action/key allowlist, blocked OS hotkeys (`win+r`, `meta+r`, `alt+f4`, `ctrl+alt+del`, `ctrl+shift+esc`, `shift+del`), `max_type_chars=500`, destructive-keyword guard, virtual-screen bounds & edge margin, post-capture generation re-check, opt-in Win32 `ctypes` foreground occlusion guard, `release_stuck_inputs()`, opt-in FFT NCC `VisualAnchor` re-grounding, post-click receipt verification at `(final_x, final_y)` |
| `voxframe/agent.py` | `VoxFrameAgent`, `SequentialBaselineAgent`, `should_infer`, `validate_action_candidate` | Orchestrates the 4 concurrent loops (and fair sequential baseline), atomic generation ownership, `finished_generations` vanish-button latch, `_need_fresh_frame` anti-stall refresh, repeat-command support, pause/resume/stop lifecycle |
| `voxframe/webrtc.py` | `WebRTCScreenSource`, `WebRTCAudioMic`, signaling channels | Optional WebRTC track integration feeding mailbox + ASR (`aiortc` lazy import, `MediaStreamError` shutdown, planar stereo `(channels, samples)` downmix; stdlib fake-track checks clearly labeled non-wire) |
| `voxframe/synthetic_ui.py` | `render_synthetic_scene` | Privacy-safe synthetic desktop PNG generator with exact ground-truth hit-boxes for live VLM benchmarking without uploading private screenshots |

---

## 4. Concurrency, Generation & Cancellation Sequence

```mermaid
sequenceDiagram
    participant U as User Voice
    participant L as listen_loop
    participant I as infer_loop
    participant M as Streaming VLM
    participant E as execute_loop
    participant S as Screen / SafeExecutor

    U->>L: partial "click Can..."
    L->>L: generation_id = 2
    L->>I: wake.set() (speculative)
    I->>M: stream(frame v2, gen=2, token_2)
    U->>L: "actually click Save"
    L->>L: token_2.cancel(), generation_id = 3
    L->>I: wake.set()
    M-->>I: InferenceCancelled (gen 2 discarded)
    I->>M: stream(frame v2, gen=3, token_3)
    M-->>I: Action JSON {click Save, x, y} (early exit)
    I->>I: check !token_3.cancelled, gen==3, bounds ok
    I->>E: queue (action_3, exact_grounded_frame_v2)
    E->>S: fresh re-capture + gen check + bounds + semantic verify
    S-->>E: valid (gen=3, Save still at coords)
    E-->>U: dry_run / executed (0 stale actions)
```

---

## 5. Key Engineering Decisions & Trade-Offs

### 5.1 Capacity-1 `LatestFrameMailbox` vs FIFO Queue
- **Decision:** Overwrite unconsumed older frames behind a `threading.Lock`, recording drop counts and consumption age in a bounded `deque(maxlen=512)`.
- **Why:** In closed-loop desktop control, an old frame waiting behind a slow vision call strictly degrades grounding accuracy and wastes latency. Memory remains `O(1)`.
- **Trade-off:** Transient visual flashes shorter than one inference interval may be missed; this is desirable for UI grounding.

### 5.2 Separating `frame_id` from `layout_version`
- **Decision:** `frame_id` increments on every capture; `layout_version` increments only when hybrid diff (`max(hamming_dist, min(1.0, grid_mae * 2.5))`) crosses the layout threshold.
- **Why:** Lets backpressure metrics measure exact capture rate and lag (`frame_id`) while preventing cursor blinks from bumping layout version.

### 5.3 Action-Level vs Frame-Level Invalidation
- **Decision:** A `layout_version` bump alone does **not** invalidate a grounded action. Only (a) a superseded `generation_id`, (b) a target whose coordinates/semantic identity changed, or (c) stale frame age / policy violation invalidates it.
- **Why:** An unrelated notification banner elsewhere on the desktop should not force redundant re-inference when *Save* stayed put.

### 5.4 Exact `grounded_frame` Propagation
- **Decision:** `infer_loop` enqueues `(action, frame)` where `frame` is the exact snapshot passed to the model — never `self.latest_frame`.
- **Why:** Pixel-region fallback compares the region *as seen by the model* against the fresh pre-click re-capture. Using `latest_frame` hides UI mutations that happened during inference.

### 5.5 Strict Abort vs Opt-In Semantic Re-Grounding
- **Decision:** By default (`auto_reground_from_semantic=False`), a target that moved > `max_reground_dist_px` aborts execution and reports `found_x, found_y` so `infer_loop` re-grounds cleanly. When explicitly opted in with high confidence (`>= 0.85`), `SafeExecutor` re-centers directly on the verified semantic coordinates after bounds checking.
- **Why:** Defaulting to abort prioritizes correctness when semantic providers (OCR/UI tree) can misclassify similar labels.

### 5.6 Commit-on-Success Context Delta & Provider-Aware Caching
- **Decision:** Image signature state commits **only** after the model yields a valid structured action, never before sending the HTTP request. OpenAI-specific `prompt_cache_key` is only sent to OpenAI native endpoints (not blindly to Gemini/Ollama/vLLM), while byte-stable prefixes remain first across all providers.
- **Why:** Prevents losing image context after transient network failures or cancellations, and avoids HTTP 400 rejections on OpenAI-compatible backends.

### 5.7 Raw-Pixel Hybrid Diff Before PNG Encoding
- **Decision:** Compute the 64-bit average hash and `32×18` grayscale MAE grid on the raw RGB frame *before* zlib PNG compression, caching the last encoded PNG when unchanged.
- **Why:** Eliminates redundant PNG encoding + decoding CPU work on idle desktops while catching small localized shifts that 8×8 average hash misses.

### 5.8 Native Gemini Fast DSL & Protocol Separation (`--fast-gemini`)
- **Decision:** Support Gemini's native `streamGenerateContent?alt=sse` endpoint (`x-goog-api-key` header, never URL query string) with `MEDIA_RESOLUTION_LOW`, `thinkingLevel: MINIMAL` (or `thinkingBudget: 0`), `768px` JPEG, and a terse single-line DSL (`click <label> <x> <y>`) alongside full JSON (`json.JSONDecoder.raw_decode`) and Anthropic Messages (`/v1/messages`, merged `message_start` + `message_delta` usage).
- **Why:** On the **exact same `gemini-3.5-flash-lite` model**, dropping the OpenAI-compat shim, image-token overhead, thinking tokens, and verbose JSON cut input tokens **`−71.9%`** and output tokens **`−86.9%`**, reaching **`0.968s` warm p50** on the initial un-warmed `n=10` run (`3.031s` cold) and **`0.844s` cold / `0.953s` all-10 p50 / `0.641s` min** on the committed warmed `n=10` run (`max_tokens=96`, warm p50 `1.703s` due to `5.2–10.0s` remote tail spikes).

### 5.9 Pre/Post Frame Age, Vanish-Button Latch & Resilience
- **Pre/post age split:** Tight `max_pre_inference_frame_age_s` (`0.5s`) drops stale queued frames before inference and sets `_need_fresh_frame` so `observe_loop` supplies a fresh frame even on a static screen without burning retry budget; looser `max_post_inference_frame_age_s` (`5.0s`) accommodates remote API RTT.
- **Vanish-button latch:** `finished_generations` latches executed `generation_id`s so closing a modal/dialog after clicking its button never triggers a spurious re-inference.
- **Cancellable backoff + circuit breaker:** Exponential backoff reads HTTP `Retry-After` headers directly on `ModelAdapterError`, wakes immediately on `CancellationToken`, disables retries once `action_emitted` is true, and transitions a thread-safe breaker through `closed → open → half_open` (single probe).

### 5.10 Persistent Windows UIA Host & Post-Click Receipt Check
- **Decision:** Keep one PowerShell `.NET UIAutomationClient` process alive over stdin/stdout (sentinel framing + crash/timeout restart) walking focused-window `Descendants`. After real pointer execution, `SafeExecutor` re-captures and checks local pixel delta at **`(final_x, final_y)`** (including re-grounded coordinates).
- **Why:** Cuts warm UIA queries from **`1,015.4 ms` cold → `109.8–110.7 ms` warm** (~9.2× faster) with zero pip dependencies and records auditable post-click receipts.

---

## 6. Security & Safety Model

- **Untrusted screen content:** `SYSTEM_PROMPT` explicitly isolates screenshot text and `<untrusted_screen_elements>` as untrusted data; `looks_like_prompt_injection` flags suspicious target labels at execution time.
- **No arbitrary shell execution:** Model outputs are constrained to `click`, `type`, `press_key`, `scroll`, `hotkey`. Unknown action strings raise `ModelAdapterError`.
- **Dry-run default:** Real OS input requires `SafetyPolicy.execute_real=True` (via CLI `--execute`). `pyautogui.FAILSAFE` is always enabled.
- **Destructive-action guard:** Labels/reasons/text matching destructive keywords (`delete`, `format`, `shutdown`, `pay`, `transfer`, `alt+f4`, etc.) abort unless explicitly confirmed.
- **Secret hygiene:** No hardcoded keys; redacted config summaries; `.env` and media extensions excluded via `.gitignore`. Live model benchmarks run strictly on generated synthetic UI PNGs, never private desktop screenshots.

---

## 7. Known Limitations

1. **Deterministic intent parser:** `parse_intent` uses explicit rules for negation/correction/ambiguity/commands rather than an LLM intent classifier. Subtle natural phrasing outside supported verbs falls back to `none`.
2. **Windows UIA cold start & custom toolkits:** Persistent `WindowsUIAPowerShellProvider` is fast warm (`110 ms`) after a `1,015 ms` cold start, but apps using custom non-UIA canvases (some Tkinter/game widgets) still rely on vision grounding or OCR.
3. **Optional hardware/media paths:** Live microphone ASR (`sounddevice` + `vosk`), Anthropic API key execution, OCR/template providers, and wire `aiortc` WebRTC have no committed live-run artifacts; `voxframe_demo_final.mp4` demonstrates the live 4-loop Gemini E2E on synthetic pixels, simulation CLI, and benchmarks, while `demo_agent_click.py --live-model` is implemented for real desktop Gemini → OS click verification.
4. **Early exit vs usage chunks:** SSE usage reports arrive at the end of a stream; exiting immediately upon extracting the action saves latency but may skip observing provider token usage on that call.
5. **Simulated vs real latency:** Simulation metrics use chosen mock timing assumptions (`450 ms` total / `220 ms` action) and must never be conflated with live VLM or desktop benchmarks. Local Ollama (`gemma4:latest`) OOM'd on this host (`ollama_latency.json`).
