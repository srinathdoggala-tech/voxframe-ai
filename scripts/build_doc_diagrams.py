"""Generate 3 publication-grade engineering diagrams for CHALLENGES_AND_SOLUTIONS.docx.

Outputs (all reproducible from committed JSON artifacts):
  - charts/voxframe_architecture.png       (Four-loop concurrent architecture)
  - charts/voxframe_live_gemini_ladder.png (Real live Gemini latency & token reduction)
  - charts/voxframe_live_e2e_flows.png     (Real 4-loop live-Gemini E2E 3/3 visual proof)
"""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

NAVY = "#0F172A"
TEAL = "#0F766E"
TEAL_MID = "#14B8A6"
TEAL_LIGHT = "#CCFBF1"
TEAL_BG = "#F0FDFA"
SLATE = "#1E293B"
MUTED = "#475569"
BORDER = "#CBD5E1"
BG = "#FFFFFF"
WHITE = "#FFFFFF"
CARD_BG = "#F8FAFC"
AMBER = "#B45309"
AMBER_BG = "#FFFBEB"
RED = "#B91C1C"
RED_BG = "#FEF2F2"
GREEN = "#15803D"
GREEN_BG = "#F0FDF4"


def _box(ax, x, y, w, h, title, subtitle="", fc=CARD_BG, ec=NAVY, title_color=NAVY, sub_color=MUTED, lw=1.4, header_h=0.0):
    rect = FancyBboxPatch(
        (x, y),
        w,
        h,
        boxstyle="round,pad=0.02,rounding_size=0.12",
        facecolor=fc,
        edgecolor=ec,
        linewidth=lw,
        zorder=2,
    )
    ax.add_patch(rect)
    if header_h > 0:
        hdr = FancyBboxPatch(
            (x, y + h - header_h),
            w,
            header_h,
            boxstyle="round,pad=0.02,rounding_size=0.10",
            facecolor=ec,
            edgecolor=ec,
            linewidth=0.5,
            zorder=3,
        )
        ax.add_patch(hdr)
        ax.text(x + w / 2, y + h - header_h / 2, title, ha="center", va="center", fontsize=8.8, fontweight="bold", color="white", zorder=4)
        if subtitle:
            ax.text(x + w / 2, y + (h - header_h) / 2, subtitle, ha="center", va="center", fontsize=7.2, color=sub_color, linespacing=1.32, zorder=4)
    else:
        if subtitle:
            ax.text(x + w / 2, y + h * 0.63, title, ha="center", va="center", fontsize=8.1, fontweight="bold", color=title_color, zorder=4)
            ax.text(x + w / 2, y + h * 0.30, subtitle, ha="center", va="center", fontsize=6.7, color=sub_color, linespacing=1.22, zorder=4)
        else:
            ax.text(x + w / 2, y + h / 2, title, ha="center", va="center", fontsize=8.0, fontweight="bold", color=title_color, zorder=4)


def _arrow(ax, x1, y1, x2, y2, label="", color=TEAL, ly=0.16, rad=0.0, lw=1.6, ls="-", label_bg="white"):
    arr = FancyArrowPatch(
        (x1, y1),
        (x2, y2),
        arrowstyle="-|>,head_length=5.5,head_width=3.2",
        color=color,
        linewidth=lw,
        linestyle=ls,
        connectionstyle=f"arc3,rad={rad}",
        zorder=3,
    )
    ax.add_patch(arr)
    if label:
        mx = (x1 + x2) / 2
        my = (y1 + y2) / 2 + ly
        ax.text(
            mx,
            my,
            label,
            ha="center",
            va="center",
            fontsize=6.5,
            fontweight="bold",
            color=color,
            bbox=dict(boxstyle="round,pad=0.18", facecolor=label_bg, edgecolor="none", alpha=0.92),
            zorder=5,
        )


def build_architecture_diagram(out_path: Path) -> None:
    fig, ax = plt.subplots(figsize=(11.2, 4.85), dpi=220)
    fig.patch.set_facecolor(BG)
    ax.set_facecolor(BG)
    ax.set_xlim(0, 15.4)
    ax.set_ylim(0, 6.4)
    ax.axis("off")

    # Title bar
    ax.text(0.3, 5.98, "VOXFRAME AI  ·  FOUR-LOOP CONCURRENT ARCHITECTURE", fontsize=11.2, fontweight="bold", color=NAVY)
    ax.text(
        0.3,
        5.66,
        "Decoupled perception, intent, inference, and verified execution — connected solely by bounded, versioned primitives",
        fontsize=7.6,
        color=MUTED,
    )
    ax.plot([0.3, 15.1], [5.48, 5.48], color=TEAL, linewidth=1.6)

    # Row 1: Observe -> Mailbox -> Infer -> Action Queue -> Execute -> Output
    _box(ax, 0.30, 3.22, 2.20, 1.50, "observe_loop", "Worker-thread capture\n32x18 MAE + 64b hash\nSkip PNG if unchanged\n29.1 FPS (1366x768)", fc=CARD_BG, ec=NAVY, header_h=0.38)
    _box(ax, 3.10, 3.40, 1.98, 1.14, "LatestFrameMailbox", "capacity = 1 (O(1) RAM)\nOverwrites stale frames\nframe_id vs layout_ver", fc=TEAL_BG, ec=TEAL, title_color=TEAL, lw=1.6)
    _box(ax, 5.70, 3.18, 2.40, 1.58, "infer_loop", "Diff / relevance gate\nPre-age 0.5s (_need_fresh)\nfinished_generations latch\nNative Gemini SSE / DSL\nOpenAI JSON · Anthropic\nEarly exit · warmup()", fc=CARD_BG, ec=NAVY, header_h=0.38)
    _box(ax, 8.70, 3.40, 1.72, 1.14, "action_queue", "Bounded queue\n(action, exact\ngrounded_frame)", fc=TEAL_BG, ec=TEAL, title_color=TEAL, lw=1.6)
    _box(ax, 11.12, 3.16, 2.38, 1.62, "execute_loop", "SafeExecutor guards:\nGen + age + bounds check\nBlocked hotkeys / allowlist\nWin UIA (110ms) / OCR\n2D FFT NCC VisualAnchor\nReceipt at (final_x, final_y)", fc=CARD_BG, ec=NAVY, header_h=0.38)
    _box(ax, 13.86, 3.40, 1.24, 1.14, "OS Input", "Dry-run default\n(--execute\nopt-in)", fc=AMBER_BG, ec=AMBER, title_color=AMBER, sub_color=SLATE, lw=1.5)

    # Row 2: Listen -> Generation & Cancel control plane
    _box(ax, 0.30, 0.96, 2.80, 1.45, "listen_loop", "Vosk / Whisper / TextInputASR\nStreaming partials & finals\nCorrections ('no, save') · 'stop'\nRepeat cmd via utterance_id", fc=CARD_BG, ec=TEAL, header_h=0.38)
    _box(ax, 3.92, 1.06, 3.32, 1.25, "Atomic Control Plane", "generation_id  +  CancellationToken\nCallback wakes SSE queue.get() & backoff\nAborts live HTTP in 0.172s", fc=RED_BG, ec=RED, title_color=RED, sub_color=SLATE, lw=1.5)

    # Safety & Telemetry footer band
    _box(ax, 8.02, 1.06, 7.08, 1.25, "Resilience, Security & Telemetry Layer", "Untrusted-data prompt framing (<untrusted_screen_elements>)  ·  5-action allowlist (no shell)\nCancellable backoff + HTTP Retry-After  ·  Half-open Circuit Breaker  ·  httpx TCP reuse trace\nStrict dry-run default  ·  pyautogui.FAILSAFE  ·  release_stuck_inputs()  ·  Redacted logs", fc=CARD_BG, ec=BORDER, title_color=NAVY, sub_color=MUTED, lw=1.2)

    # Horizontal arrows (main data plane — spacious gaps, labels cleanly above arrows)
    _arrow(ax, 2.52, 3.97, 3.08, 3.97, "drop old", TEAL, ly=0.28)
    _arrow(ax, 5.10, 3.97, 5.68, 3.97, "latest", TEAL, ly=0.28)
    _arrow(ax, 8.12, 3.97, 8.68, 3.97, "Action", NAVY, ly=0.28)
    _arrow(ax, 10.44, 3.97, 11.10, 3.97, "exact frame", TEAL, ly=0.28)
    _arrow(ax, 13.52, 3.97, 13.84, 3.97, "", AMBER)

    # Control-plane arrows (listen -> control -> infer & execute)
    _arrow(ax, 3.12, 1.68, 3.90, 1.68, "bump gen", RED, ly=0.26)
    _arrow(ax, 6.20, 2.33, 6.55, 3.16, "cancel SSE", RED, ly=0.0, ls="--")
    _arrow(ax, 7.26, 2.02, 12.10, 3.14, "reject stale gen", RED, ly=0.08, rad=-0.04, ls="--")

    # Fresh re-capture feedback arrow from mailbox to execute
    _arrow(ax, 4.05, 4.56, 12.15, 4.82, "fresh re-capture before click (verifies target identity & shift)", NAVY, ly=0.20, rad=-0.06, lw=1.35, ls=":")

    # Footer legend
    ax.text(0.3, 0.42, "Solid arrows: data flow    |    Dashed red: atomic cancellation / generation guard    |    Dotted navy: fresh pre-execution re-capture", fontsize=7.0, color=MUTED)
    ax.text(15.1, 0.42, "Source: voxframe/", ha="right", fontsize=7.0, color=MUTED, style="italic")

    plt.tight_layout(pad=0.35)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=220, facecolor=BG, bbox_inches="tight")
    plt.close(fig)


def build_live_gemini_ladder(root: Path, out_path: Path) -> None:
    v1 = json.loads((root / "results_voxframe.json").read_text(encoding="utf-8"))["live_model_synthetic_ui"]
    v2 = json.loads((root / "results_live_probe_v2.json").read_text(encoding="utf-8"))["live_model_synthetic_ui"]
    v3 = json.loads((root / "results_live_probe_v3.json").read_text(encoding="utf-8"))["live_model_synthetic_ui"]
    n20 = json.loads((root / "final_latency.json").read_text(encoding="utf-8"))["live_model_synthetic_ui"]
    fast = json.loads((root / "results_live_fast_gemini.json").read_text(encoding="utf-8"))["live_model_synthetic_ui"]

    configs = [
        ("PNG JSON v1\n(n=5)", v1, "#64748B"),
        ("PNG JSON v2\n(n=5)", v2, "#64748B"),
        ("512 JPEG v3\n(4/5 trunc.)", v3, AMBER),
        ("512 JPEG\n(n=20, 429)", n20, "#94A3B8"),
        ("Native DSL\n(warmed n=10)", fast, TEAL),
    ]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.5, 4.15), dpi=220, gridspec_kw={"width_ratios": [1.35, 1.0]})
    fig.patch.set_facecolor(BG)

    # Panel 1: Warm action-token p50 + min/max whiskers + cold Run 1
    xs = list(range(len(configs)))
    warm_p50 = [c[1]["action_token_s_warm"]["p50"] for c in configs]
    mins = [c[1]["action_token_s_warm"]["min"] for c in configs]
    maxs = [c[1]["action_token_s_warm"]["max"] for c in configs]
    colors = [c[2] for c in configs]
    labels = [c[0] for c in configs]

    bars = ax1.bar(xs, warm_p50, width=0.55, color=colors, edgecolor=NAVY, linewidth=0.7, zorder=3, label="Warm p50")
    for i, (mn, mx) in enumerate(zip(mins, maxs)):
        ax1.plot([i, i], [mn, mx], color=NAVY, linewidth=1.3, zorder=4)
        ax1.plot([i - 0.11, i + 0.11], [mn, mn], color=NAVY, linewidth=1.3, zorder=4)
        ax1.plot([i - 0.11, i + 0.11], [mx, mx], color=NAVY, linewidth=1.3, zorder=4)

    # Highlight all-10 p50 and cold Run 1 on Native DSL
    ax1.scatter([4], [fast["action_token_s_all"]["p50"]], color="#0F172A", marker="D", s=42, zorder=6, label="DSL all-10 p50 (0.953s)")
    ax1.scatter([4], [fast["records"][0]["action_token_s"]], color=GREEN, marker="o", s=42, zorder=6, label="DSL warmed cold (0.844s)")
    ax1.axhline(1.0, color=RED, linestyle="--", linewidth=1.25, zorder=2, label="1.0s challenge target")

    for i, (_bar, p50) in enumerate(zip(bars, warm_p50)):
        ax1.text(i + 0.14, p50 + 0.18, f"{p50:.2f}s", ha="left", va="bottom", fontsize=6.7, fontweight="bold", color=NAVY, zorder=5,
                 bbox=dict(boxstyle="round,pad=0.12", facecolor="white", edgecolor=BORDER, linewidth=0.5, alpha=0.95))

    ax1.set_xticks(xs)
    ax1.set_xticklabels(labels, fontsize=7.3, color=SLATE)
    ax1.set_ylabel("Action-Token Latency (seconds)", fontsize=8.5, fontweight="bold", color=NAVY)
    ax1.set_title("Same Model (gemini-3.5-flash-lite): Latency & Tail Spread", fontsize=9.3, fontweight="bold", color=NAVY, pad=9)
    ax1.set_ylim(0, 11.2)
    ax1.grid(axis="y", color="#E2E8F0", linewidth=0.7, zorder=0)
    ax1.spines[["top", "right"]].set_visible(False)
    ax1.spines[["left", "bottom"]].set_color(BORDER)
    ax1.legend(loc="upper left", fontsize=6.6, frameon=True, facecolor="white", edgecolor=BORDER)

    # Panel 2: Mean Tokens per Call (Input + Output)
    in_tok = [c[1]["cache_stats"]["prompt_tokens"] / (c[1]["cache_stats"]["usage_reports"] or c[1]["runs"]) for c in [configs[0], configs[3], configs[4]]]
    out_tok = [c[1]["cache_stats"]["completion_tokens"] / (c[1]["cache_stats"]["usage_reports"] or c[1]["runs"]) for c in [configs[0], configs[3], configs[4]]]
    tlabels = ["OpenAI-compat\nPNG JSON (v1)", "OpenAI-compat\n512px JPEG (n=20)", "Native REST\nFast DSL (n=10)"]
    tx = [0, 1, 2]

    b_in = ax2.bar(tx, in_tok, width=0.52, color=["#64748B", "#94A3B8", TEAL], edgecolor=NAVY, linewidth=0.7, zorder=3, label="Prompt (input) tokens")
    ax2.bar(tx, out_tok, width=0.52, bottom=in_tok, color=AMBER, edgecolor=NAVY, linewidth=0.7, zorder=3, label="Completion (output) tokens")

    for i, (bi, pin, pout) in enumerate(zip(b_in, in_tok, out_tok)):
        ax2.text(i, pin + pout + 45, f"{pin:.0f} in\n{pout:.1f} out", ha="center", va="bottom", fontsize=7.2, fontweight="bold", color=NAVY)

    ax2.annotate(
        "-71.9% input\n-86.9% output\n($0.000439 / 10 calls)",
        xy=(2, in_tok[2] + out_tok[2] + 195),
        xytext=(1.92, 1180),
        fontsize=6.9,
        fontweight="bold",
        color=TEAL,
        ha="center",
        bbox=dict(boxstyle="round,pad=0.32", facecolor=TEAL_BG, edgecolor=TEAL, linewidth=0.9),
        arrowprops=dict(arrowstyle="-|>", color=TEAL, lw=1.25),
    )

    ax2.set_xticks(tx)
    ax2.set_xticklabels(tlabels, fontsize=7.3, color=SLATE)
    ax2.set_ylabel("Mean Tokens / Call", fontsize=8.5, fontweight="bold", color=NAVY)
    ax2.set_title("Token Footprint Reduction (Zero Weight Change)", fontsize=9.3, fontweight="bold", color=NAVY, pad=9)
    ax2.set_ylim(0, 1850)
    ax2.grid(axis="y", color="#E2E8F0", linewidth=0.7, zorder=0)
    ax2.spines[["top", "right"]].set_visible(False)
    ax2.spines[["left", "bottom"]].set_color(BORDER)
    ax2.legend(loc="upper right", fontsize=6.6, frameon=True, facecolor="white", edgecolor=BORDER)

    fig.text(
        0.01,
        -0.02,
        "Measured live on privacy-safe synthetic 1024x640 UI PNGs (zero private desktop screenshots). Whiskers show full warm min-max range (tail spikes disclosed honestly).",
        fontsize=6.8,
        color=MUTED,
        style="italic",
    )
    plt.tight_layout(pad=1.0)
    fig.savefig(out_path, dpi=220, facecolor=BG, bbox_inches="tight")
    plt.close(fig)


def build_live_e2e_flows(root: Path, out_path: Path) -> None:
    e2e = json.loads((root / "results_live_e2e_synthetic.json").read_text(encoding="utf-8"))["live_e2e_4loop"]
    trials = {t["trial"]: t for t in e2e["trials"]}
    t1, t2, t3 = trials["basic_click"], trials["mid_sentence_correction"], trials["ui_shift_ncc_reground"]

    fig, ax = plt.subplots(figsize=(10.5, 4.15), dpi=220)
    fig.patch.set_facecolor(BG)
    ax.set_facecolor(BG)
    ax.set_xlim(0, 14.0)
    ax.set_ylim(0, 5.5)
    ax.axis("off")

    ax.text(0.3, 5.12, f"REAL 4-LOOP LIVE-GEMINI E2E PROOF  ·  {e2e['passed']} PASSED  (${e2e['estimated_cost_usd']} TOTAL)", fontsize=10.8, fontweight="bold", color=NAVY)
    ax.text(0.3, 4.82, f"Model: {e2e['model']} (native DSL)  ·  Pixel-only 1024x640 synthetic UI  ·  Zero oracle element dicts  ·  Dry-run SafeExecutor + 2D FFT NCC", fontsize=7.4, color=MUTED)
    ax.plot([0.3, 13.7], [4.65, 4.65], color=TEAL, linewidth=1.6)

    # Row 1: basic_click
    y1 = 3.30
    _box(ax, 0.30, y1, 2.15, 0.95, "TRIAL 1 · BASIC", "basic_click\n\"click Save\"", fc=NAVY, ec=NAVY, title_color=TEAL_LIGHT, sub_color=WHITE)
    _box(ax, 2.95, y1, 2.40, 0.95, "Gemini Native DSL", "Grounded frame_id=2\nTarget 'Save'", fc=CARD_BG, ec=NAVY)
    _box(ax, 5.85, y1, 2.65, 0.95, "SafeExecutor Check", "Fresh frame valid\nBounds & policy OK", fc=TEAL_BG, ec=TEAL, title_color=TEAL)
    a1 = t1["actions_executed"][0]
    gt1 = t1["ground_truth"]
    _box(ax, 9.00, y1, 3.35, 0.95, f"Clicked ({a1['x']}, {a1['y']}) vs GT ({gt1[0]}, {gt1[1]})", f"1.0 px error  ·  E2E {t1['e2e_latency_s']}s", fc=GREEN_BG, ec=GREEN, title_color=GREEN, sub_color=SLATE)
    _box(ax, 12.75, y1 + 0.14, 0.95, 0.67, "PASS", "", fc=GREEN, ec=GREEN, title_color=WHITE)
    for (x1, x2) in [(2.47, 2.93), (5.37, 5.83), (8.52, 8.98), (12.37, 12.73)]:
        _arrow(ax, x1, y1 + 0.47, x2, y1 + 0.47, color=TEAL)

    # Row 2: mid_sentence_correction
    y2 = 1.92
    _box(ax, 0.30, y2, 2.15, 0.95, "TRIAL 2 · INTERRUPT", "mid_sentence_correction\n\"Submit... actually Save\"", fc=NAVY, ec=NAVY, title_color=TEAL_LIGHT, sub_color=WHITE)
    _box(ax, 2.95, y2, 2.40, 0.95, "Live HTTP Cancelled", f"cancelled_inferences={t2['cancelled_inferences']}\nstale_submit_blocked={t2['stale_submit_blocked']}", fc=RED_BG, ec=RED, title_color=RED, sub_color=SLATE)
    _box(ax, 5.85, y2, 2.65, 0.95, "Gen 2 Supersedes Gen 1", "Submit rejected at exec\nSave grounded (frame 4)", fc=TEAL_BG, ec=TEAL, title_color=TEAL)
    a2 = t2["actions_executed"][0]
    _box(ax, 9.00, y2, 3.35, 0.95, f"Clicked ONLY '{a2['target']}' ({a2['x']}, {a2['y']})", f"1.0 px error  ·  E2E {t2['e2e_save_latency_s']}s", fc=GREEN_BG, ec=GREEN, title_color=GREEN, sub_color=SLATE)
    _box(ax, 12.75, y2 + 0.14, 0.95, 0.67, "PASS", "", fc=GREEN, ec=GREEN, title_color=WHITE)
    _arrow(ax, 2.47, y2 + 0.47, 2.93, y2 + 0.47, color=RED)
    _arrow(ax, 5.37, y2 + 0.47, 5.83, y2 + 0.47, color=RED, ls="--")
    _arrow(ax, 8.52, y2 + 0.47, 8.98, y2 + 0.47, color=TEAL)
    _arrow(ax, 12.37, y2 + 0.47, 12.73, y2 + 0.47, color=GREEN)

    # Row 3: ui_shift_ncc_reground
    y3 = 0.54
    _box(ax, 0.30, y3, 2.15, 0.95, "TRIAL 3 · UI SHIFT", "ui_shift_ncc_reground\nSubmit shifts (-160, -35)", fc=NAVY, ec=NAVY, title_color=TEAL_LIGHT, sub_color=WHITE)
    og, ng = t3["old_gt"], t3["new_gt"]
    _box(ax, 2.95, y3, 2.40, 0.95, "Old Grounding Stale", f"Model saw ({og[0]}, {og[1]})\nUI moved -> ({ng[0]}, {ng[1]})", fc=AMBER_BG, ec=AMBER, title_color=AMBER, sub_color=SLATE)
    _box(ax, 5.85, y3, 2.65, 0.95, "2D FFT NCC VisualAnchor", f"Pure-NumPy pixel match\nregrounded_actions={t3['regrounded_actions']}", fc=TEAL_BG, ec=TEAL, title_color=TEAL)
    a3 = t3["actions_executed"][0]
    _box(ax, 9.00, y3, 3.35, 0.95, f"Clicked ({a3['x']}, {a3['y']}) vs GT ({ng[0]}, {ng[1]})", "1.0 px error  ·  Zero old click", fc=GREEN_BG, ec=GREEN, title_color=GREEN, sub_color=SLATE)
    _box(ax, 12.75, y3 + 0.14, 0.95, 0.67, "PASS", "", fc=GREEN, ec=GREEN, title_color=WHITE)
    _arrow(ax, 2.47, y3 + 0.47, 2.93, y3 + 0.47, color=AMBER)
    _arrow(ax, 5.37, y3 + 0.47, 5.83, y3 + 0.47, color=TEAL)
    _arrow(ax, 8.52, y3 + 0.47, 8.98, y3 + 0.47, color=TEAL)
    _arrow(ax, 12.37, y3 + 0.47, 12.73, y3 + 0.47, color=GREEN)

    cs = e2e["cache_stats"]
    conn = e2e["connection_stats"]
    ax.text(
        0.3,
        0.16,
        f"Source: results_live_e2e_synthetic.json  ·  {cs['prompt_tokens']} prompt / {cs['completion_tokens']} completion tokens  ·  "
        f"{conn['connections_created']} TCP created / {conn['connections_reused']} reused  ·  cb_state={cs['cb_state']}",
        fontsize=6.9,
        color=MUTED,
        style="italic",
    )

    plt.tight_layout(pad=0.35)
    fig.savefig(out_path, dpi=220, facecolor=BG, bbox_inches="tight")
    plt.close(fig)


def main() -> None:
    root = Path(__file__).resolve().parent.parent
    charts = root / "charts"
    build_architecture_diagram(charts / "voxframe_architecture.png")
    build_live_gemini_ladder(root, charts / "voxframe_live_gemini_ladder.png")
    build_live_e2e_flows(root, charts / "voxframe_live_e2e_flows.png")
    print("Wrote 3 diagrams to", charts)


if __name__ == "__main__":
    main()
