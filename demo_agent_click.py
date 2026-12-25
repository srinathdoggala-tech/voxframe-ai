#!/usr/bin/env python3
"""End-to-end agent-loop physical click demo with receipt verification.

Supports two explicit modes (never confuses mock with live):
  - Default (`--live-model` omitted): MockStreamingModel + StaticElementMapProvider
    (proves agent loop -> SafeExecutor -> pyautogui.click -> click_log.json).
  - `--live-model`: RealScreenSource -> live native Gemini fast DSL -> SafeExecutor
    -> pyautogui.click -> click_log.json + post-click receipt verification.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from voxframe.agent import VoxFrameAgent  # noqa: E402
from voxframe.asr import TextInputASR  # noqa: E402
from voxframe.config import VoxFrameConfig  # noqa: E402
from voxframe.elements import StaticElementMapProvider  # noqa: E402
from voxframe.model import MockStreamingModel, OpenAICompatibleVisionModel  # noqa: E402
from voxframe.screen import RealScreenSource  # noqa: E402
from voxframe.types import SafetyPolicy  # noqa: E402


def start_test_ui():
    proc = subprocess.Popen(
        [sys.executable, "-u", str(ROOT / "test_ui_app.py")],
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        text=True,
    )
    positions: dict[str, tuple[int, int]] = {}
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        assert proc.stdout is not None
        line = proc.stdout.readline()
        if not line:
            break
        m = re.search(r"\s+(\w+): \((\d+), (\d+)\)", line)
        if m:
            positions[m.group(1).lower()] = (int(m.group(2)), int(m.group(3)))
        if "========================================================" in line:
            break
    return proc, positions


def build_model(live_model: bool, model_override: str | None = None):
    if not live_model:
        return MockStreamingModel(latency=0.45, action_at=0.22, seed=7), "SIMULATED_MOCK"
    cfg = VoxFrameConfig.from_env(provider_override="gemini")
    if not cfg.api_key:
        raise RuntimeError("GEMINI_API_KEY not configured for --live-model mode.")
    return (
        OpenAICompatibleVisionModel(
            api_key=cfg.api_key,
            model=model_override or cfg.model,
            base_url=cfg.base_url,
            timeout=cfg.model_timeout_s,
            http_backend=cfg.http_transport,
            max_image_dim=768,
            jpeg_quality=75,
            max_tokens=96,
            output_format="dsl",
            gemini_native=True,
            gemini_media_resolution=cfg.gemini_media_resolution,
            gemini_thinking_level=cfg.gemini_thinking_level,
        ),
        f"LIVE_GEMINI_NATIVE_DSL ({model_override or cfg.model})",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="VoxFrame AI agent-loop physical click demo")
    parser.add_argument("--live-model", action="store_true", help="use live native Gemini fast DSL instead of MockStreamingModel")
    parser.add_argument("--model", default=None, help="override Gemini model name with --live-model")
    parser.add_argument("--target", default="Submit", help="button label to click in test_ui_app.py")
    parser.add_argument("--duration", type=float, default=6.0, help="seconds to run the agent loop")
    args = parser.parse_args(argv)

    log_path = ROOT / "click_log.json"
    if log_path.exists():
        log_path.unlink()
    proc, positions = start_test_ui()
    tgt_low = args.target.strip().lower()
    if tgt_low not in positions:
        print(f"[FAIL] no {args.target!r} position: {positions}")
        proc.terminate()
        return 1
    tx, ty = positions[tgt_low]
    model, mode_label = build_model(args.live_model, args.model)
    print(f"[DEMO] mode={mode_label} | target={args.target} at ({tx}, {ty})")

    async def run() -> int:
        if args.live_model:
            warmed = await asyncio.to_thread(model.warmup)
            print(f"[DEMO] TCP+TLS warmup ok={warmed}")
        source = RealScreenSource(monitor=1)
        source.capture()
        elem_provider = None if args.live_model else StaticElementMapProvider(positions)
        policy = SafetyPolicy(
            execute_real=True,
            max_reground_dist_px=60.0,
            require_semantic=False,
            enable_visual_anchor=args.live_model,
            max_pre_inference_frame_age_s=1.0,
            max_post_inference_frame_age_s=6.0,
        )
        agent = VoxFrameAgent(
            screen_source=source,
            model=model,
            asr_provider=TextInputASR(lines=[f"click {args.target}"]),
            policy=policy,
            element_provider=elem_provider,
            fps=5.0,
            diff_threshold=0.001,
            allow_freeform_labels=True,
            verbose=True,
        )
        try:
            await agent.run_continuous(duration=args.duration)
        except KeyboardInterrupt:
            pass
        finally:
            model.close()
            source.close()
        if log_path.exists():
            clicks = json.loads(log_path.read_text(encoding="utf-8"))
            print(f"[RESULT] mode={mode_label} | clicks recorded by test UI: {clicks}")
            landed = any(c.get("label", "").lower() == tgt_low for c in clicks)
            print("DONE_AGENT_CLICK:", "RECEIPT_OK" if landed else "NO_CLICK")
            return 0 if landed else 1
        print("NO_CLICK_LOG")
        return 1

    try:
        rc = asyncio.run(run())
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
    return rc


if __name__ == "__main__":
    sys.exit(main())
