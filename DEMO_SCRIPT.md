# VoxFrame AI — Demo Walkthrough Script (3–5 Minutes)

> **Integrity rule:** Clearly announce whenever switching between **SIMULATION** mode and **REAL** mode. Never present simulated output as real desktop or real model execution.

---

## Pre-Demo Checklist (Windows PowerShell)

```powershell
cd C:\Users\dogga\Desktop\voxframe-ai
python --version
python -m pytest tests_voxframe -q
```

Expected: Python `3.11.x`, all VoxFrame tests passing. Keep sensitive windows/notifications closed before running `--real`.

---

## Part 1 — Introduction (~30 s)

**Narration:**
> "Hi, I'm presenting **VoxFrame AI**, a real-time multimodal computer-use agent built for the Scogo AI Internship Challenge. A traditional screenshot → model → wait → click pipeline fails on three real-world problems: 30 FPS screen capture creates backlog behind a slow vision model, UI elements move while the model is generating coordinates, and users change their mind mid-sentence. VoxFrame solves these by decoupling observation, listening, inference, and execution into four concurrent loops."

---

## Part 2 — Architecture Walkthrough (~45 s)

Open `ARCHITECTURE.md` (show the Mermaid four-loop diagram).

**Talking points:**
- **Observe loop:** capacity-1 thread-safe `LatestFrameMailbox` drops stale frames intentionally and tracks frame age.
- **Listen loop:** consumes partial/final `TranscriptEvent`s, handles `stop`/`abort`, assigns atomic `generation_id`, cancels superseded tokens.
- **Infer loop:** hybrid diff + relevance gating avoids unnecessary calls; streams SSE and exits early on the structured action JSON.
- **Execute loop:** receives the **exact grounded frame**, re-captures fresh, verifies generation, coordinate bounds, destructive-action policy, and semantic element identity (dry-run by default).

---

## Part 3 — Live Simulated Demo (~60 s)

```powershell
python voxframe_demo.py
```

**Expected visible highlights (point at the terminal lines):**
1. `[0.25s] VOICE partial: 'click Subm'` → speculative inference starts immediately on gen 1 before final transcript.
2. `[0.42s] UI submit moved to (860, 640)` → `[0.48s] INFER invalidated (target_moved); re-grounding on latest frame` → clicks `(860, 640)`, **never** stale `(800, 600)`.
3. `[1.76s] VOICE partial: 'click Can'` → `[1.94s] actually click Sa` → cancels gen 2 mid-stream, starts gen 3, executes **only** `save` (`0` stale actions).
4. Summary JSON: `tasks_completed: "2/2"`, `stale_actions_executed: 0`, `frames_dropped` confirming backpressure handling, `mailbox.age_p50_ms` / `age_max_ms`.

---

## Part 4 — Real Desktop Observation & Safety Guardrails (~60 s)

```powershell
python voxframe_demo.py --real --duration 2.0 --fps 10 --instruction "click Save"
```

**What to point out:**
- Mode banner explicitly reads `REAL OBSERVATION + DRY-RUN (safe default)`.
- Real Windows screen capture via `pillow-imagegrab` (`1366×768`, DPI-aware).
- Without a semantic map or live model, `MockStreamingModel` returns `found: false` and `SafeExecutor` **aborts safely** instead of hallucinating blind coordinates.
- Mention the optional live model & WebRTC fake-track commands:

```powershell
python voxframe_demo.py --webrtc-fake
```

*(Explicitly note: fake tracks exercise frame conversion and mailbox backpressure only, not wire `aiortc` peer negotiation.)*

*(Optional if `GEMINI_API_KEY` / `OPENAI_API_KEY` is active and you want to demonstrate live VLM grounding on synthetic UI PNGs without exposing your desktop:)*

```powershell
python voxframe_benchmark.py --live-model --live-runs 5 --skip-capture --out live_demo.json
```

---

## Part 5 — Hard Problems & Benchmark Evidence (~60 s)

Run or display the generated benchmark artifacts (`results_voxframe.json`, `BENCHMARKS.md`, and `charts/*.png`):

```powershell
python -m pytest tests_voxframe -v
```

Highlight:
1. **Ablation study:** Attribute latency/correctness honestly — pre-click revalidation alone eliminates stale clicks even in sequential mode; early exit cuts wait time; concurrency adds cancellation, gating (fewer calls), and non-blocking voice response.
2. **Backpressure stress:** Capacity-1 mailbox keeps frame lag minimal vs FIFO backlog.
3. **Real vs Simulated transparency:** Separate simulated mock-model numbers (`450 ms / 220 ms` assumptions), real local Windows screen capture numbers, and real live VLM numbers on synthetic UI PNGs.

---

## Part 6 — Conclusion (~30 s)

**Narration:**
> "VoxFrame AI prioritizes verified correctness over chasing raw latency numbers: zero stale executions across race conditions, bounded memory under 30 FPS backpressure, dry-run safety by default, and transparent separation of simulated versus real measurements. Key next steps are installing `mss`/`vosk`/`pywinauto` on a desktop setup for sub-100 ms in-process capture, streaming partials, and UI-tree verification. Thanks for watching."
