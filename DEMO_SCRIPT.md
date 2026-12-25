# VoxFrame AI — 2-Minute Demo Video Recording Script

> **Integrity rule:** Clearly announce **LIVE** vs **SIMULATED** segments. Never present simulated output as real desktop or real model execution.

---

## Before Hitting Record (10 Seconds)

```powershell
cd C:\Users\dogga\Desktop\voxframe-ai
python -m pytest tests_voxframe -q
```

Close personal notifications/tabs. Keep `test_ui_app.py` visible on screen.

---

## Shot 1 — Real Agent-Loop Live Gemini Click (35 s) ⭐ *Strongest Shot*

```powershell
python demo_agent_click.py --live-model
```

**Narrate:** *"This is VoxFrame AI driving a real Windows desktop click end-to-end: `RealScreenSource` captures pixels → native Gemini REST (`MEDIA_RESOLUTION_LOW`, `thinkingLevel=MINIMAL`, 1-line DSL) predicts coordinates → `SafeExecutor` validates bounds and `VisualAnchor` NCC → real `pyautogui.click()` hits Submit → `click_log.json` confirms the receipt."*

---

## Shot 2 — Real 4-Loop Live-Gemini E2E Evidence (25 s)

Open `results_live_e2e_synthetic.json` (or run live):

```powershell
python voxframe_benchmark.py --live-e2e --out results_live_e2e_synthetic.json
```

Point at all **3/3 passed trials** (`$0.000133` total):
1. `basic_click`: `Save` **`1.0 px` error**.
2. `mid_sentence_correction`: real HTTP call cancelled (`cancelled_inferences: 1`), `Submit` blocked, only `Save` clicked (**`1.0 px`**, `1.063s`).
3. `ui_shift_ncc_reground`: `Submit` shifted `(-160, -35)` px mid-flight → pure-NumPy 2D FFT NCC re-grounded to `(581, 433)` vs `(582, 433)` (**`1.0 px` error**).

---

## Shot 3 — Concurrent 4-Loop Demo (25 s, Clearly Label *SIMULATION*)

```powershell
python voxframe_demo.py
```

**Narrate:** *"Now in deterministic simulation mode: target moves mid-inference (re-grounded, 0 stale), and `'click Cancel… actually click Save'` cancels Cancel and clicks only Save."*

---

## Shot 4 — Benchmarks, Safety & Tests (25 s)

Show `README.md` charts + `results_live_fast_gemini.json`:
- Same-model `gemini-3.5-flash-lite`: **`−71.9%` input / `−86.9%` output tokens**, cold start **`3.031s → 0.844s`** with `warmup()`, best **`0.641s`**, all-10 p50 **`0.953s`**, honest tail spikes disclosed.
- Hardened safety: dry-run default, `win+r`/`meta+r`/`ctrl+alt+del`/`ctrl+shift+esc`/`shift+del` blocked, key allowlist, `max_type_chars=500`, twin-button ambiguity refusal.
- **`56/56` tests passing**, `ruff check .` clean, GitHub Actions CI green.

---

## Shot 5 — Wrap-Up (10 s)

> *"Zero stale actions, real 4-loop live-Gemini E2E, pure-NumPy NCC pixel re-grounding, hardened execution safety, and full transparency on both wins and limitations. Thanks for watching!"*
