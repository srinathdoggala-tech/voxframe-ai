# VoxFrame AI

**A low-latency, real-time multimodal computer-use agent that continuously observes the desktop, understands voice commands, and executes verified computer actions.**

Built for the **Scogo AI Internship Challenge**.

---

## Why VoxFrame AI?

A naive `screenshot → vision model → wait → click → repeat` loop fails on real desktops:

1. **Backpressure:** Screen capture (~15–30 FPS) outpaces vision inference (~0.5–2 FPS), creating unbounded frame queues.
2. **UI movement during inference:** Coordinates predicted on an old frame click the wrong spot if layout shifts before execution.
3. **Voice interruptions:** Blocking speech handling behind model calls causes `"click Submit… actually click Save"` or `"stop"` to act too late.
4. **Continuous-awareness cost:** Sending every idle frame wastes tokens, latency, and money.

VoxFrame AI decouples **Observe**, **Listen**, **Infer**, and **Execute** into four concurrent `asyncio` loops backed by bounded, versioned primitives and dry-run-by-default execution safety.

---

## Architecture

```mermaid
flowchart LR
    SCR["Screen Source\n(Real / Sim / WebRTC)"] --> OBS["observe_loop\n(raw-pixel hybrid diff\nbefore PNG encode)"]
    VOX["Voice / Text Stream\n(Vosk / Whisper / Text)"] --> LIS["listen_loop\n(partials, corrections,\nstop/abort cancels)"]
    OBS -->|"capacity-1\nLatestFrameMailbox"| INF["infer_loop\n(gating + SSE stream\n+ early JSON exit)"]
    LIS -->|"atomic generation_id\n+ CancellationToken"| INF
    INF -->|"bounded action_queue\n(action, exact grounded_frame)"| EXE["execute_loop\n(SafeExecutor: fresh capture,\nbounds, policy, semantic check)"]
    EXE -->|"dry-run default\nor --execute opt-in"| SCR
```

See [ARCHITECTURE.md](file:///c:/Users/dogga/Desktop/voxframe-ai/ARCHITECTURE.md) for sequence diagrams, concurrency invariants, and engineering trade-offs.

---

## Verified Highlights (Simulated vs Real Clearly Separated)

- **Automated tests:** **40/40 passing** (`pytest tests_voxframe`), `ruff check` clean — covering backpressure, target movement, irrelevant banners, `stop`/`abort` cancellation, simultaneous move+cancel races with a rogue model ignoring cancellation, repeat commands, transient-error recovery, prompt-injection guards, and Gemini SSE regressions.
- **Simulated benchmark** (`450 ms` mock / `220 ms` action token, isolated runs, ground-truth scoring):
  - p50 **`0.864s → 0.241s`**, p95 **`1.069s → 0.481s`**, stale actions **`3 → 0`**, model calls **`11 → 7`** (`−42.1%` proxy tokens).
  - Multi-seed (17 scenarios, 58 tasks): **`0` vs `33`** stale actions; mean `0.3283s ± 0.0321` vs `0.8494s ± 0.1057`.
  - FIFO backlog ablation drops task completion from `4/4` to **`2/4`** and multiplies proxy tokens **`2.4×`**.
- **Real local Windows capture** (`pillow-imagegrab`, `1366×768`, no media uploaded):
  - Raw-pixel diff + cached PNG skip improves throughput from **`20.3 → 29.1 FPS`** (`49.2 → 34.4 ms` warm mean).
- **Live VLM on privacy-safe synthetic UI PNGs** (`gemini-3.5-flash-lite`, zero private screenshots uploaded):
  - **`5/5` (`100%`)** hit rate, **`0.2 px`** mean error (`p50 = 0.0 px`, `max = 1.0 px`), instant mid-stream cancel in **`0.156s`**, warm action-token p50 **`1.390s`** (`min 1.078s`).

Full numbers, ablations, charts, and honest **Not Run** disclosures: [BENCHMARKS.md](file:///c:/Users/dogga/Desktop/voxframe-ai/BENCHMARKS.md).

---

## Requirements & 5-Minute Windows Setup

Core simulation, tests, and default HTTP streaming require **Python 3.10+ standard library only**.

```powershell
# 1. Verify Python
python --version

# 2. Configure environment (optional; simulation runs with zero API keys)
Copy-Item .env.example .env
# Edit .env or set environment variables:
#   $env:GEMINI_API_KEY = "..."   # or OPENAI_API_KEY

# 3. Install optional packages if running local desktop/charts/docs
# pip install Pillow httpx matplotlib python-docx pytest ruff
# Optional real-mode hardware backends:
# pip install mss pyautogui pywinauto vosk faster-whisper sounddevice aiortc
```

---

## Quick Start Commands (Windows PowerShell)

```powershell
# Simulated 4-loop demo (~3.6s, clearly labeled SIMULATION, dry-run)
python voxframe_demo.py

# Real Windows desktop observation + dry-run (safe default, never clicks)
python voxframe_demo.py --real --duration 3.0 --fps 10 --instruction "click Save"

# Real Windows desktop + live vision model + native Windows UIA (still dry-run)
python voxframe_demo.py --real --real-model --element-provider win-uia --duration 5.0

# Opt-in real OS mouse/keyboard input (requires pyautogui + explicit flag)
# python voxframe_demo.py --real --real-model --execute --require-semantic

# Stdlib fake-track WebRTC backpressure check (not wire WebRTC)
python voxframe_demo.py --webrtc-fake

# Complete test suite & linter
python -m pytest tests_voxframe -v
python -m ruff check voxframe tests_voxframe voxframe_demo.py voxframe_benchmark.py

# Full reproducible benchmark suite (+ live synthetic-UI VLM if API key is set)
python voxframe_benchmark.py --seeds 10 --capture-samples 20 --live-model --live-runs 5
```

---

## Execution Safety & Privacy

- **Dry-run is always the default.** Physical clicks/keystrokes require both `SafetyPolicy(execute_real=True)` and CLI `--execute`.
- **Fail-safe guards:** `pyautogui.FAILSAFE`, finite/bounds/edge-margin/virtual-desktop validation, generation re-checks after capture, max frame age, destructive-keyword blocking (`delete`, `format`, `shutdown`, `pay`, `alt+f4`, etc.), and negation-safe semantic matching (`"save"` cannot match `"do not save"`).
- **Prompt-injection defense:** Screen content is explicitly framed as untrusted data; unknown actions (e.g., shell commands) are rejected.
- **Privacy:** Live VLM benchmarks use generated synthetic UI PNGs (`voxframe/synthetic_ui.py`) rather than capturing or uploading private desktop screenshots. `.env`, audio, recordings, and screenshots are excluded in `.gitignore`.

---

## Submission Deliverables

| File | Description |
|---|---|
| [ARCHITECTURE.md](file:///c:/Users/dogga/Desktop/voxframe-ai/ARCHITECTURE.md) | Deep design, Mermaid diagrams, concurrency invariants, trade-offs |
| [BENCHMARKS.md](file:///c:/Users/dogga/Desktop/voxframe-ai/BENCHMARKS.md) | Reproducible simulated + real measurements, ablations, charts, Not Run list |
| [CHALLENGES_AND_SOLUTIONS.docx](file:///c:/Users/dogga/Desktop/voxframe-ai/CHALLENGES_AND_SOLUTIONS.docx) | Formatted Word report with embedded benchmark figures |
| [DEMO_SCRIPT.md](file:///c:/Users/dogga/Desktop/voxframe-ai/DEMO_SCRIPT.md) | 3–5 minute video walkthrough script with exact commands |
| [RESUME_UPDATE.md](file:///c:/Users/dogga/Desktop/voxframe-ai/RESUME_UPDATE.md) | Verified ATS-ready project bullets (PDF update pending user resume path) |
| [PROJECT_AUDIT.md](file:///c:/Users/dogga/Desktop/voxframe-ai/PROJECT_AUDIT.md) | Initial audit of upstream starter files, bugs found, and plan |
| [IMPLEMENTATION_LOG.md](file:///c:/Users/dogga/Desktop/voxframe-ai/IMPLEMENTATION_LOG.md) | Engineering changelog including bugs caught in QA and live API testing |
| [THIRD_PARTY_NOTICES.md](file:///c:/Users/dogga/Desktop/voxframe-ai/THIRD_PARTY_NOTICES.md) | Attribution and upstream licensing quarantine documentation |

**Demo video link:** *(Placeholder — record following `DEMO_SCRIPT.md` and replace before final submission.)*

---

## Known Limitations

- Deterministic rule-based intent parser (not yet an LLM intent classifier).
- Zero-dependency `win-uia` uses a PowerShell subprocess (~1.1 s per query); install `pywinauto` for fast in-process UI Automation.
- `mss`, `pyautogui`, `vosk`, `faster-whisper`, `sounddevice`, `pytesseract`, `opencv-python`, and `aiortc` were not installed in this environment, so real microphone ASR, live physical click execution, OCR, and wire WebRTC peer connections are untested here.
- Stateless single-turn `/chat/completions` endpoints require resending the screenshot (`VOXFRAME_CONTEXT_DELTA=0`, now the safe default); omitting the image caused a `216 px` miss in live testing.

---

## Attribution & Licensing

The local workspace originally contained starter files from `https://github.com/minowau/scogo-computer-use-agent` (attributed to Jaswant Prabhas Jupalli, IIIT Bangalore), with **no `LICENSE` file** found. Those files were treated strictly as an unlicensed technical reference, quarantined via `.gitignore` (not committed or redistributed), and documented in [THIRD_PARTY_NOTICES.md](file:///c:/Users/dogga/Desktop/voxframe-ai/THIRD_PARTY_NOTICES.md). **`voxframe/`, `voxframe_demo.py`, `voxframe_benchmark.py`, and `tests_voxframe/` are a clean, original implementation.**
