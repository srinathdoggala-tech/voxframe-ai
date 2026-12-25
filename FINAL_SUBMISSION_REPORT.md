# VoxFrame AI — Final Submission Report

**Challenge:** Scogo AI Internship Challenge  
**Deadline:** December 25, 2026, 6:00 PM IST  
**Updated:** December 25, 2026 (`origin/master` @ `763fc84` + pre-recording polish)  
**Repository:** `https://github.com/srinathdoggala-tech/voxframe-ai` (`MIT`, `Copyright (c) 2026 Srinath Doggala`)

---

## 1. Implemented & Verified Functionality

| Component | Status | Verified Evidence |
| --- | --- | --- |
| Four concurrent loops (`observe`/`listen`/`infer`/`execute`) | ✅ Complete & verified | `56/56` `pytest`, `ruff check .` clean, CI green |
| Capacity-1 `LatestFrameMailbox` | ✅ Complete & verified | 30 FPS vs 2.2 FPS stress: `45/50` dropped, age p50 `31.0 ms`, lag p95 `0` frames |
| Atomic `generation_id` + `CancellationToken` | ✅ Complete & verified | Live cancel `0.156s` (v1), `0.172s` (fast DSL), `cancelled_inferences=1` in 4-loop E2E |
| Streaming partial ASR + intent parser | ✅ Complete & verified (text mode) | Corrections, negations, `"stop"`, repeat commands tested; `sounddevice`/`vosk` installed (no `VOSK_MODEL_PATH`) |
| Hybrid diff (`32×18` MAE + 64-bit hash) + gating | ✅ Complete & verified | Raw-pixel diff skips PNG encode (`20.3 → 29.1 FPS` on `1366×768`) |
| Live 4-loop Gemini E2E (`results_live_e2e_synthetic.json`) | ✅ Verified (`3/3`, dry-run pixels) | `basic_click` `1.0 px`; `mid_sentence_correction` `1.0 px` (`1.063s`, live HTTP cancel); `ui_shift_ncc_reground` `1.0 px` (`$0.000133`) |
| Pure-NumPy 2D FFT NCC `VisualAnchor` (`voxframe/anchor.py`) | ✅ Complete & verified | Unit tests (odd-px shift + twin-button ambiguity refusal) + live 4-loop E2E |
| Persistent Windows UIA (`WindowsUIAPowerShellProvider`) | ✅ Complete & verified | `1,015.4 ms` cold → `109.8–110.7 ms` warm (~9.2× faster, focused-window `Descendants`) |
| Native Gemini REST fast DSL + `warmup()` | ✅ Complete & verified | `10/10` hits, `0.844s` cold, `0.953s` all-10 p50, `0.641s` min, `401/9.6` tokens (`−71.9% / −86.9%`); warm p50 `1.703s` w/ spikes disclosed |
| OpenAI-compat & Anthropic `/v1/messages` adapters | ✅ OpenAI/Gemini live; Anthropic unit-tested | `raw_decode`, `Retry-After`, cancellable backoff, half-open CB, `httpx` TCP reuse (`1` created / `9` & `23` reused) |
| Hardened `SafeExecutor` (dry-run default) | ✅ Complete & verified | Blocked hotkeys (`win+r`, `meta+r`, `alt+f4`, `ctrl+alt+del`, `ctrl+shift+esc`, `shift+del`), safe key allowlist, `max_type_chars=500`, Win32 occlusion check, `release_stuck_inputs()`, post-click receipt at `(final_x, final_y)` |
| Narrated walkthrough video (`voxframe_demo_final.mp4`) | ✅ Complete & committed (`3.38 MB`) | `2m 26s`, `1280×720` H.264/AAC, author-voiced walkthrough of live 4-loop Gemini E2E `3/3`, simulation CLI, benchmarks, and `56/56` tests |
| Physical OS click path (`pyautogui`) | ⚠️ Installed; smoke log recorded | `pyautogui` installed; `click_log.json` records prior `demo_physical_click.py` `"Save"` click; `demo_agent_click.py --live-model` (`max_tokens=96` + `warmup()`) ready to run |
| WebRTC (`aiortc`) & OCR/template providers | ⚠️ Unit-tested / not wire-run | `aiortc`/OCR optional deps not installed; fake-track adapter, `MediaStreamError`, and planar stereo tested |

---

## 2. Simulated vs Real Measurements (Strictly Separated)

### 2.1 Simulated Suite (`results_voxframe.json`, `MockStreamingModel` `450 ms / 220 ms`)

| Metric | Sequential Baseline | `seq_reval_early_noconfirm` (fair) | VoxFrame Concurrent |
| --- | ---: | ---: | ---: |
| Headline tasks (`benchmark_scenario`) | `4/4` | `4/4` | **`4/4`** |
| End-to-end p50 / p95 | `0.864s` / `1.069s` | `0.395s` / `0.615s` | **`0.241s` / `0.481s`** |
| Stale actions executed | `3` | `0` | **`0`** |
| Model calls / proxy tokens | `11` / `14,960` | `7` / `8,680` | **`7` / `8,660` (`−42.1%`)** |
| Multi-seed (17 scenarios, 58 tasks) | `58/58`, `33` stale, `0.8494s ± 0.1057` | — | **`58/58`, `0` stale, `0.3283s ± 0.0321`** (`p99=0.700s`) |

### 2.2 Live Remote VLM on Privacy-Safe Synthetic UI PNGs (`gemini-3.5-flash-lite`, `1024×640`)

Zero private desktop screenshots were captured or uploaded during automated benchmarks.

| Config / Artifact | Hits | Error (mean / max) | Cold Run 1 | All-10 / Warm Action-Token p50 | Tokens (in / out) | Notes |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| OpenAI-compat PNG JSON (`results_voxframe.json`) | `5/5` | `0.2 / 1.0 px` | `1.797s` | — / `1.390s` (`1.078–1.735s`) | `1,426 / 74.2` | Best pixel precision |
| OpenAI-compat PNG JSON (`results_live_probe_v2.json`) | `5/5` | `0.2 / 1.0 px` | `2.094s` | — / `1.547s` (`1.250–4.797s`) | `1,426 / 73.8` | Tail jitter repeat |
| OpenAI-compat `512px` JPEG `max_tokens=256` (`results_live_probe_v3.json`) | `4/5` | `4.35 / 12.2 px` | truncated | — / `4.531s` | `1,425 / 59.4` | Negative: Run 1 truncated |
| OpenAI-compat `512px` JPEG `n=20` (`final_latency.json`) | `19/20` | `3.34 / 13.2 px` | `8.609s` | — / `3.719s` (`0.828–9.938s`) | `1,425 / 73.1` | Run 17 HTTP 429 |
| Prior un-warmed fast DSL `n=10` (`10:07:36Z`, `max_tokens=64`) | `10/10` | `5.98 / 11.7 px` | `3.031s` | — / **`0.968s`** (`5/9 < 1.0s`) | `401 / 9.6` | Same model, pre-warmup |
| **Committed fast DSL `n=10` (`results_live_fast_gemini.json`, warmed, `max_tokens=96`)** | **`10/10`** | `5.26 / 11.4 px` | **`0.844s`** | **`0.953s`** / **`1.703s`** (`0.641–10.047s`) | **`401 / 9.6`** (`−71.9% / −86.9%`) | Warm 95% CI: `3.269 ± 2.078s`; `$0.000439`; `1` TCP / `9` reused |
| Local Ollama `gemma4:latest` (`ollama_latency.json`) | `0/5` | N/A | N/A | N/A | N/A | Negative: host OOM/timeout; CB opened |

### 2.3 Local Windows Capture & UIA
- Screen capture (`pillow-imagegrab`, `1366×768`): always-PNG `20.3 FPS` (`49.2 ms`) → cached-PNG-skip **`29.1 FPS` (`34.4 ms`, `+43.3%`)** → raw-diff-only `30.4 FPS` (`32.85 ms`).
- Persistent Windows UIA (`50` elements): **`1,015.4 ms` cold → `109.8–110.7 ms` warm** (~9.2× faster).

---

## 3. Security, Privacy & Licensing

- **Clean MIT licensing:** `LICENSE` (`Copyright (c) 2026 Srinath Doggala`) covers all tracked original VoxFrame AI code. Unlicensed local starter reference files (`scogo_agent/`, `demo.py`, etc.) are quarantined via `.gitignore` and never committed.
- **No secrets in repo:** `.env` gitignored; API keys sent via HTTP headers (`x-goog-api-key` / `Authorization` / `x-api-key`), never URL query strings.
- **Untrusted screen defense:** `<untrusted_screen_elements>` framing, `looks_like_prompt_injection()`, strict 5-action allowlist, dry-run default (`SafetyPolicy.execute_real=False`), `pyautogui.FAILSAFE` always enabled.

---

## 4. Known Gaps & Remaining Manual Steps Before 6:00 PM IST

1. **Final submission email & video link:** `voxframe_demo_final.mp4` (`2m 26s`, `3.38 MB`) is committed in the repo and ready to attach directly to `prasad.patra@scogo.in` (and/or upload to Drive/YouTube).
2. **Remote API variance & small `n`:** `results_live_fast_gemini.json` (`n=10`) achieves `0.953s` all-10 p50 (`0.641s` min, `5/10 < 1.0s`), but remote jitter pushed warm p50 to `1.703s` (`±2.078s` 95% CI, spikes to `10.047s`).
3. **Live microphone artifact:** `sounddevice` and `vosk` are installed locally, but no `VOSK_MODEL_PATH` or committed live-mic WAV/JSON artifact exists yet.
4. **Updated Resume PDF:** Attach your updated resume PDF (with the email to `prasad.patra@scogo.in`, subject `Scogo AI Internship Challenge – [Your Full Name]`).
5. **Commit & push polish changes:** Verify tests/lint pass and push updates to `demo_agent_click.py`, `voxframe/demo_cli.py`, `README.md`, `ARCHITECTURE.md`, `BENCHMARKS.md`, `FINAL_SUBMISSION_REPORT.md`, and rebuilt `CHALLENGES_AND_SOLUTIONS.docx`.
