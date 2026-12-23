# Resume Project Entry — VoxFrame AI

> **Note:** No existing resume file was found inside `c:\Users\dogga\Desktop\voxframe-ai`. Once you share the path to your existing resume (`.docx` / `.pdf` / `.tex`), I will produce a separate updated copy and export a verified PDF **without overwriting your original**.

Below is a ready-to-insert, ATS-friendly entry using **only technologies genuinely implemented and metrics reproduced in this repository**.

*(Replace `<SIM_*>` and `<REAL_*>` markers ONLY with the verified numbers printed in `BENCHMARKS.md` / `results_voxframe.json` after the benchmark run finishes.)*

---

## Project Header

**VoxFrame AI — Real-Time Multimodal Computer-Use Agent** | Python 3.11, asyncio, Pillow, httpx, WebSockets, Windows UIA  
*Scogo AI Internship Challenge · GitHub: `voxframe-ai`*

## Resume Bullets (Copy-Ready)

- Architected a four-loop concurrent computer-use agent (`observe`, `listen`, `infer`, `execute`) in Python `asyncio` to decouple real-time desktop capture, streaming voice transcription, vision-language inference, and action verification.
- Eliminated frame-backlog lag under 30 FPS capture vs ~2 FPS inference using a thread-safe capacity-1 `LatestFrameMailbox` with monotonic `frame_id` vs `layout_version` separation and rolling frame-age percentile tracking (`p50`/`p95`/`p99`).
- Engineered stale-action prevention and voice-interruption handling via atomic `generation_id` ownership, callback-assisted `CancellationToken`s, standalone `stop`/`abort` command parsing, correction/negation handling, and exact `grounded_frame` propagation into pre-execution re-capture.
- Built a hardened OpenAI-compatible streaming VLM adapter supporting OpenAI, Gemini OpenAI-compat, and Anthropic prompt-caching modes, string-aware SSE JSON extraction, commit-on-success context-delta omission, capped keep-alive HTTP connection pooling, and prompt-injection framing.
- Implemented hybrid `32×18` MAE + 64-bit perceptual diffing computed on raw pixels prior to PNG encoding, bounded rolling-window `ChunkedASR` with silence reset, dry-run-by-default `SafeExecutor` guardrails (bounds, destructive keywords, safe semantic label matching), and a privacy-safe synthetic UI PNG benchmark harness.
- Validated concurrency, race conditions, and fault recovery with an automated `pytest` suite (`40` tests, `0` stale actions across simultaneous move+cancel, late-action-after-cancel, and transient-error scenarios) and an isolated multi-seed ablation benchmark suite (`BENCHMARKS.md`).
