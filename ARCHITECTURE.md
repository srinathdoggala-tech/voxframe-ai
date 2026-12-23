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

    OBS -->|"capacity-1\nLatestFrameMailbox\n(drop stale, track age)"| INF["3. infer_loop\n(diff + relevance gating +\nstreaming SSE + early exit)"]
    LIS -->|"atomic generation_id bump\n+ CancellationToken.cancel()"| INF

    INF -->|"bounded action_queue\n(action, EXACT grounded_frame)"| EXE["4. execute_loop\n(SafeExecutor: fresh re-capture,\ngeneration, bounds, policy,\nsemantic re-grounding)"]

    EXE -->|"dry-run default\nor opt-in OS input"| Desktop
    EXE -.->|"abort + wake\n(re-ground on latest)"| INF
```

---

## 3. Component Responsibilities

| Module | Primary Types | Responsibility |
|---|---|---|
| `voxframe/config.py` | `VoxFrameConfig`, `estimate_cost_usd` | Centralized env-only config (`auto`/`openai`/`gemini`/`anthropic`/`compatible`/`mock`), redacted summaries, optional USD cost estimation |
| `voxframe/types.py` | `Frame`, `CapturedFrame`, `Action`, `Instruction`, `Intent`, `SafetyPolicy`, `ExecutionResult`, `CancellationToken`, `LatestFrameMailbox` | Immutable versioned frames, full structured action schema, thread-safe capacity-1 mailbox with age percentiles, callback-assisted cancellation token |
| `voxframe/intent.py` | `parse_intent`, `looks_like_prompt_injection` | Deterministic intent parser handling `click`, `type`, `press_key`, `scroll`, `hotkey`, standalone `stop`/`abort`, corrections (`"no, save"`), negations, ambiguity refusal, partials, and untrusted-text injection detection |
| `voxframe/screen.py` | `RealScreenSource`, `SimulatedWorld`, `compute_hybrid_diff` | Thread-local `mss` / Pillow `ImageGrab` / `pyautogui` capture, Windows DPI awareness, virtual desktop offsets, raw-pixel `32×18` MAE + 64-bit average hash computed *before* PNG encoding, optional PNG cache skip on unchanged frames |
| `voxframe/asr.py` | `TextInputASR`, `VoskASR`, `FasterWhisperASR`, `OpenAIWhisperASR`, `SpeechRecognitionASR` | Normalized `TranscriptEvent` streaming; explicit `is_true_streaming_partial` flag; bounded `ChunkedASR` with RMS silence reset and max-buffer cap; keep-alive Whisper HTTP client |
| `voxframe/elements.py` | `WindowsUIAPowerShellProvider`, `UITreeElementProvider`, `OCRElementProvider`, `TemplateElementProvider`, `StaticElementMapProvider` | Semantic UI element extraction with bounded tree walks and safe label matching (prevents `"save"` colliding with `"do not save"` or `"save and delete"`) |
| `voxframe/model.py` | `MockStreamingModel`, `OpenAICompatibleVisionModel`, `PersistentHTTPTransport` | Byte-stable prompt prefix, untrusted screen framing, string-aware SSE JSON extraction, commit-on-success context delta, capped keep-alive pool with idle TTL, honest `found: false` contract, usage & cost tracking |
| `voxframe/executor.py` | `SafeExecutor`, `validate_coordinates`, `RecordingInput`, `PyAutoGuiInput` | Dry-run default, action allowlist, destructive-keyword guard, virtual-screen bounds & edge margin, generation re-check post-capture, frame-age limit, semantic verification with opt-in safe re-grounding, multi-action dispatch |
| `voxframe/agent.py` | `VoxFrameAgent`, `SequentialBaselineAgent`, `should_infer`, `validate_action_candidate` | Orchestrates the 4 concurrent loops (and configurable fair sequential baseline), atomic generation ownership, repeat-command support, pause/resume/stop lifecycle |
| `voxframe/webrtc.py` | `WebRTCScreenSource`, `WebRTCAudioMic`, signaling channels | Optional WebRTC track integration feeding mailbox + ASR (`aiortc` lazy import; stdlib fake-track verification clearly labeled as non-wire) |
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
2. **Windows UIA subprocess latency:** The zero-dependency `WindowsUIAPowerShellProvider` spawns `powershell.exe` (~1.1 s per query on this host). For sub-100 ms semantic verification on Windows, install `pywinauto` or write an in-process COM UIA extension.
3. **Optional audio/capture/WebRTC dependencies:** `mss`, `pyautogui`, `vosk`, `faster-whisper`, `sounddevice`, `pytesseract`, `opencv-python`, and `aiortc` are optional and not installed in this Python environment.
4. **Early exit vs usage chunks:** SSE usage reports arrive at the end of a stream; exiting immediately upon extracting the action JSON saves latency but may skip observing provider token usage on that call.
5. **Simulated vs real latency:** Simulation metrics use chosen mock timing assumptions (`450 ms` total / `220 ms` action) and must never be conflated with live VLM or desktop benchmarks.
