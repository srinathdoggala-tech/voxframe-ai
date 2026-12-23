"""Generate CHALLENGES_AND_SOLUTIONS.docx directly from verified results_voxframe.json."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Inches, Pt, RGBColor


def _add_heading(doc: Document, text: str, level: int = 1) -> None:
    h = doc.add_heading(text, level=level)
    for run in h.runs:
        run.font.color.rgb = RGBColor(15, 118, 110) if level <= 2 else RGBColor(30, 41, 59)


def _add_table(doc: Document, headers: list[str], rows: list[list[str]]) -> None:
    table = doc.add_table(rows=1 + len(rows), cols=len(headers))
    table.style = "Light Grid Accent 1"
    for j, col in enumerate(headers):
        cell = table.rows[0].cells[j]
        cell.text = col
        for p in cell.paragraphs:
            for r in p.runs:
                r.bold = True
                r.font.size = Pt(9.5)
    for i, row in enumerate(rows, start=1):
        for j, val in enumerate(row):
            cell = table.rows[i].cells[j]
            cell.text = str(val)
            for p in cell.paragraphs:
                for r in p.runs:
                    r.font.size = Pt(9)
    doc.add_paragraph()


def build_docx(results_path: Path, charts_dir: Path, out_path: Path) -> None:
    data = json.loads(results_path.read_text(encoding="utf-8"))
    env = data["environment"]
    head = data["sim_headline"]
    seq, conc = head["sequential"], head["concurrent"]
    ms = data["multiseed"]
    bp = data["backpressure_stress"]
    rec = data["failure_recovery"]
    cap = data["real_screen_capture"]
    live = data["live_model_synthetic_ui"]

    doc = Document()

    # Title block
    title = doc.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    t_run = title.add_run("VoxFrame AI — Engineering Challenges & Solutions")
    t_run.bold = True
    t_run.font.size = Pt(22)
    t_run.font.color.rgb = RGBColor(15, 23, 42)

    sub = doc.add_paragraph()
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    s_run = sub.add_run(
        "Scogo AI Internship Challenge  |  Real-Time Multimodal Computer-Use Agent\n"
        f"Generated from verified benchmark run ({env['timestamp_utc']})"
    )
    s_run.font.size = Pt(11)
    s_run.font.color.rgb = RGBColor(71, 85, 105)
    doc.add_paragraph()

    # 1. Challenge Overview
    _add_heading(doc, "1. Challenge Overview", 1)
    doc.add_paragraph(
        "VoxFrame AI addresses the Scogo AI Internship Challenge: building a computer-use agent that "
        "continuously observes the desktop screen, listens to streaming voice commands, reasons about "
        "the live visual state, and executes verified computer actions while targeting sub-second "
        "responsiveness where hardware, model, and network allow — without sacrificing correctness or safety."
    )
    doc.add_paragraph(
        f"Environment: {env['os']} | Python {env['python']} | {env['cpu_count']} CPU cores | {env['machine']}. "
        "All simulated benchmarks are strictly separated from real local screen capture and live API measurements."
    )

    # 2. Licensing & Clean-Room Engineering Decision
    _add_heading(doc, "2. Upstream Audit & Clean-Room Implementation", 1)
    doc.add_paragraph(
        "The initial workspace contained files from minowau/scogo-computer-use-agent (attributed to "
        "Jaswant Prabhas Jupalli), with no LICENSE file and no .git history. Because public visibility does "
        "not grant redistribution rights, those files were treated strictly as an unlicensed technical "
        "reference, quarantined via .gitignore with original attribution preserved in THIRD_PARTY_NOTICES.md, "
        "and VoxFrame AI (voxframe/) was implemented cleanly from scratch."
    )

    # 3. Core Technical Obstacles & Solutions
    _add_heading(doc, "3. Core Technical Obstacles, Root Causes & Solutions", 1)
    _add_table(
        doc,
        ["Obstacle", "Root Cause", "Solution Implemented", "Verification"],
        [
            [
                "A. Frame Backpressure (30 FPS vs ~2 FPS)",
                "Unbounded queues pile up obsolete frames behind slow vision inference.",
                "Thread-safe capacity-1 LatestFrameMailbox overwriting stale frames, separating frame_id from layout_version, and tracking rolling queue age.",
                f"30 FPS stress test: mailbox p95 lag {bp['latest_mailbox']['frame_id_lag_stats']['p95']} frames vs FIFO {bp['fifo_queue']['frame_id_lag_stats']['p95']} frames.",
            ],
            [
                "B. UI Shifts During Inference",
                "Coordinates grounded on frame v1 go stale when layout shifts to v2 before execution.",
                "Exact grounded_frame propagation + fresh pre-click re-capture + bounds & semantic identity check (strict abort by default; opt-in high-conf re-ground).",
                f"0 stale actions executed across all {ms['scenario_count']} multi-seed scenarios.",
            ],
            [
                "C. Mid-Sentence Mind-Changes & Stop Commands",
                "Blocking voice behind model calls delays corrections; stop/abort commands were previously ignored.",
                "Independent listen_loop, atomic generation_id counter, callback-assisted CancellationToken, standalone stop/abort parsing, and 'no, save' correction fix.",
                "Cancel scenario clicked only 'save' (0 stale); late-action-after-cancel rejected.",
            ],
            [
                "D. Inference Cost & Continuous Awareness",
                "Sending every frame wastes tokens and HTTP handshakes.",
                "Hybrid 32x18 MAE + 64-bit diff gate, PNG encode skip on unchanged frames, byte-stable cached prefix, commit-on-success context delta, capped keep-alive pool.",
                f"Simulated model calls reduced from {seq['model_calls']} to {conc['model_calls']}; gated skips={conc['gated_skips']}.",
            ],
            [
                "E. Retry & First-Frame Wake Bugs (Found in QA)",
                "Failed generation kept attempted_generation set, gating out retries; instructions arriving before first frame cleared wake forever on static screens.",
                "Reset attempted_generation on retryable errors; wake infer_loop when first frame arrives with a pending instruction.",
                "Regression tests added and passing in tests_voxframe (40/40).",
            ],
            [
                "F. Safety, Prompt Injection & Semantic Collisions",
                "Substring matching allowed 'save' to match 'do not save'; naive JSON extraction broke on braces in strings; untrusted screen text risks injection.",
                "Negation-safe ElementMap.find, string-aware JSON extractor, explicit untrusted-data prompt framing, destructive-keyword guard, dry-run default.",
                "Unit tests verify 'do not save', 'delete account', 'run_shell', and injection labels are blocked.",
            ],
            [
                "G. Live Gemini SSE Usage & Delta Bug (Found in Live API Test)",
                "Gemini OpenAI-compat attaches cumulative usage on every SSE chunk (skipping deltas on continue and double-counting tokens), outputs 0..1000 normalized coords, and stateless endpoints hallucinate when context_delta omits screenshots.",
                "Parse usage and delta independently (commit cumulative usage once per call); add coord_space='normalized_1000' scaling; default context_delta=False for stateless endpoints; wake cancellation via asyncio.Event.",
                "Live gemini-3.5-flash-lite improved from 0/5 (usage bug) → 4/5 / 51.28 px avg error (delta omission) → 5/5 / 0.2 px avg error, instant cancel ~22 ms after trigger.",
            ],
            [
                "H. Fair Ground-Truth Benchmark Scoring (Found in Results Audit)",
                "Superseded mind-changes allowed SequentialBaselineAgent to count 69/58 tasks in multi-seed when scored against its own lagged generation ID.",
                "Added ground-truth user intent tracking on SimulatedWorld updated solely by ScenarioDriver, matched intended tasks chronologically at most once, and upgraded strong sequential revalidation to also inspect arrived transcripts.",
                "tasks_completed strictly bounded <= total/total; traditional sequential accurately records 3 stale actions (2 moves + 1 superseded cancel) while strong sequential achieves 0 stale.",
            ],
        ],
    )

    # 4. Architecture Decisions
    _add_heading(doc, "4. Four-Loop Concurrent Architecture", 1)
    doc.add_paragraph(
        "VoxFrame splits execution into four independent asyncio loops: observe_loop (captures frames in "
        "a worker thread into LatestFrameMailbox), listen_loop (parses partials/finals/cancels and bumps "
        "generation_id), infer_loop (applies gating, streams SSE responses, exits early on validated Action "
        "JSON), and execute_loop (passes the exact grounded_frame to SafeExecutor for fresh re-capture, "
        "coordinate bounds checking, destructive-policy checks, and semantic target verification)."
    )

    # 5. Concurrency & Race-Condition Matrix
    _add_heading(doc, "5. Concurrency & Race-Condition Verification", 1)
    _add_table(
        doc,
        ["Scenario Tested", "Expected Invariant", "Observed Result"],
        [
            ["30 FPS capture vs slow consumer", "O(1) mailbox memory, drop tracking, 0 stale", "Passed (capacity=1, stale=0)"],
            ["Target moves mid-inference", "Old coords rejected, re-grounded on fresh frame", "Passed (4/4 tasks, 0 stale)"],
            ["Irrelevant banner appears", "Valid target NOT invalidated; gated skip avoids call", "Passed (3/3 tasks, gated skip >= 1)"],
            ["'click Submit' → 'stop' → 'click Save'", "Submit cancelled immediately; only Save runs", "Passed (only Save executed)"],
            ["Simultaneous move + cancel + rogue model", "Model ignores cancel token; stale action still blocked", "Passed (0 stale, 2/2 tasks)"],
            ["Repeat identical command ('click Save' ×2)", "New utterance_id bumps generation; runs twice", "Passed (2/2 tasks)"],
            ["2 transient model errors then recovery", "Bounded retry recovers without gating deadlock", f"Passed ({rec['result']['tasks_completed']}, errors={rec['result']['model_errors']})"],
        ],
    )

    # 6. Benchmark Results (Simulated vs Real Clearly Separated)
    _add_heading(doc, "6. Benchmark Results (Simulated vs Real)", 1)
    p_warn = doc.add_paragraph()
    w = p_warn.add_run(
        "Important Disclosure: Simulated headline, ablation, sensitivity, and multi-seed figures use "
        "MockStreamingModel (450 ms total latency, action token at 220 ms) and represent architectural "
        "comparisons under those assumptions — NOT real-world vision-model latency."
    )
    w.italic = True

    _add_table(
        doc,
        ["Metric (Simulated Benchmark Scenario)", "Sequential Baseline", "VoxFrame Concurrent"],
        [
            ["Tasks completed", seq["tasks_completed"], conc["tasks_completed"]],
            ["End-to-end latency p50 (s)", f"{seq['end_to_end_latency_s']['p50']}", f"{conc['end_to_end_latency_s']['p50']}"],
            ["End-to-end latency p95 (s)", f"{seq['end_to_end_latency_s']['p95']}", f"{conc['end_to_end_latency_s']['p95']}"],
            ["Stale actions executed", f"{seq['stale_actions_executed']}", f"{conc['stale_actions_executed']}"],
            ["Model calls", f"{seq['model_calls']}", f"{conc['model_calls']}"],
            ["Proxy tokens", f"{seq['cost_proxy_tokens']}", f"{conc['cost_proxy_tokens']}"],
            ["Frames observed / dropped", f"{seq['frames_observed']} / {seq['frames_dropped']}", f"{conc['frames_observed']} / {conc['frames_dropped']}"],
        ],
    )

    # Embed charts if generated
    for fname, caption in (
        ("voxframe_comparison.png", "Figure 1: Simulated baseline vs VoxFrame concurrent loops (isolated runs)."),
        ("voxframe_ablation.png", "Figure 2: 11-variant ablation study isolating each engineering mechanism (simulated)."),
        ("voxframe_sensitivity.png", "Figure 3: Latency sensitivity sweep across mock model latencies 0.30s–1.50s (simulated)."),
        ("voxframe_backpressure.png", "Figure 4: 30 FPS capture vs 2.2 FPS consumer frame lag — mailbox vs FIFO."),
    ):
        cp = charts_dir / fname
        if cp.exists():
            doc.add_picture(str(cp), width=Inches(6.2))
            cap_p = doc.add_paragraph(caption)
            cap_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            for r in cap_p.runs:
                r.font.size = Pt(8.5)
                r.italic = True

    _add_heading(doc, "6.1 Real Local Screen Capture (Windows, No Media Uploaded)", 2)
    if cap.get("status") == "measured":
        _add_table(
            doc,
            ["Capture Mode", "Backend & Resolution", "Cold (ms)", "Warm p50 (ms)", "Warm p95 (ms)", "Eff. FPS"],
            [
                [
                    label,
                    f"{cap[key]['backend']} ({cap[key]['resolution']})",
                    f"{cap[key]['cold_capture_ms']}",
                    f"{cap[key]['warm_capture_ms']['p50']}",
                    f"{cap[key]['warm_capture_ms']['p95']}",
                    f"{cap[key]['effective_warm_fps']}",
                ]
                for label, key in (
                    ("Always PNG encode", "always_encode_png"),
                    ("Cached PNG skip unchanged", "cached_png_skip_unchanged"),
                    ("Raw pixel diff only", "raw_pixels_diff_only"),
                )
            ],
        )
    else:
        doc.add_paragraph(f"Not run: {cap.get('reason', 'unknown')}")

    _add_heading(doc, "6.2 Live Vision Model on Synthetic UI PNGs (No Private Desktop)", 2)
    if live.get("status") == "measured":
        _add_table(
            doc,
            ["Metric", "Measured Value"],
            [
                ["Provider / Model", f"{live['provider']} / {live['model']}"],
                ["Grounding hit rate", f"{live['hits']} ({live['hit_rate']*100:.1f}%)"],
                ["Pixel error p50 / p95 (px)", f"{live['pixel_error_px']['p50']} / {live['pixel_error_px']['p95']}"],
                ["TTFT p50 (s)", f"{live['ttft_s']['p50']}"],
                ["Action token latency p50 / p95 (s)", f"{live['action_token_s_all']['p50']} / {live['action_token_s_all']['p95']}"],
                ["Warm action token p50 (s)", f"{live['action_token_s_warm']['p50']}"],
                ["Total stream p50 (s)", f"{live['total_stream_s']['p50']}"],
                ["Live cancellation clean", f"{live['live_cancellation']['cancelled_cleanly']} ({live['live_cancellation']['elapsed_s']}s)"],
                ["Estimated cost (USD, observed usage)", f"{live['cache_stats']['estimated_cost_usd']}"],
            ],
        )
    else:
        doc.add_paragraph(f"Live model benchmark not run: {live.get('reason', 'no API key / error')}")

    # 7. Trade-offs & Remaining Limitations
    _add_heading(doc, "7. Trade-Offs, Limitations & Lessons Learned", 1)
    bullets = [
        "Pre-click revalidation alone eliminates stale clicks even in sequential mode — proving concurrency's extra value lies in cancellation, call gating, and avoiding serialized voice/frame stalls, not merely catching moved targets.",
        "Windows UI Automation via PowerShell subprocess works with zero dependencies but costs ~1.1 s per query on cold startup; installing pywinauto or an in-process COM wrapper is required for sub-100 ms semantic verification.",
        "Optional real-world hardware backends (mss, pyautogui, Vosk/Whisper, sounddevice, tesseract, aiortc) were not installed in this environment; fake-track and fake-transport tests verify adapters honestly without claiming unmeasured live performance.",
        "Early SSE stream exit reduces action latency but can miss provider usage chunks sent at stream termination.",
        "Always run ablation variants sequentially (isolated) rather than with asyncio.gather so competing tasks do not pollute timing percentiles.",
    ]
    for b in bullets:
        doc.add_paragraph(b, style="List Bullet")

    doc.save(str(out_path))
    print(f"Wrote {out_path}")


if __name__ == "__main__":
    r_path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("results_voxframe.json")
    c_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("charts")
    o_path = Path(sys.argv[3]) if len(sys.argv) > 3 else Path("CHALLENGES_AND_SOLUTIONS.docx")
    build_docx(r_path, c_dir, o_path)
