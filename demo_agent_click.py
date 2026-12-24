#!/usr/bin/env python3
"""End-to-end agent-loop physical click with receipt verification.

Starts the safe test UI, then drives the ACTUAL VoxFrame agent loop
(observe -> infer with mock model -> validate -> executor pyautogui click ->
post-click receipt re-capture). Prints the ExecutionResult including
receipt_verified. This is the missing link: the agent loop, not a hardcoded
script, performs the click.
"""

from __future__ import annotations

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
from voxframe.elements import StaticElementMapProvider  # noqa: E402
from voxframe.model import MockStreamingModel  # noqa: E402
from voxframe.screen import RealScreenSource  # noqa: E402
from voxframe.types import SafetyPolicy  # noqa: E402


def start_test_ui():
    proc = subprocess.Popen(
        [sys.executable, "-u", str(ROOT / "test_ui_app.py")],
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        text=True,
    )
    positions = {}
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        line = proc.stdout.readline()
        if not line:
            break
        m = re.search(r"\s+(\w+): \((\d+), (\d+)\)", line)
        if m:
            positions[m.group(1)] = (int(m.group(2)), int(m.group(3)))
        if "========================================================" in line:
            break
    return proc, positions


def main() -> int:
    log_path = ROOT / "click_log.json"
    if log_path.exists():
        log_path.unlink()
    proc, positions = start_test_ui()
    if "submit" not in positions:
        print(f"[FAIL] no submit position: {positions}")
        proc.terminate()
        return 1
    sx, sy = positions["submit"]
    print(f"[DEMO] test app Submit at ({sx}, {sy})")

    async def run() -> int:
        source = RealScreenSource(monitor=1)
        source.capture()  # ensure backend ready
        elem_provider = StaticElementMapProvider({"submit": (sx, sy), "save": (sx - 230, sy)})
        model = MockStreamingModel(latency=0.45, action_at=0.22, seed=7)
        policy = SafetyPolicy(execute_real=True, max_reground_dist_px=60.0, require_semantic=False)
        agent = VoxFrameAgent(
            screen_source=source,
            model=model,
            asr_provider=TextInputASR(lines=["click Submit"]),
            policy=policy,
            element_provider=elem_provider,
            fps=5.0,
            diff_threshold=0.01,
            verbose=False,
        )
        try:
            await agent.run_continuous(duration=4.0)
        except KeyboardInterrupt:
            pass
        finally:
            model.close()
            source.close()
        log_path = ROOT / "click_log.json"
        if log_path.exists():
            clicks = json.loads(log_path.read_text(encoding="utf-8"))
            print(f"[RESULT] clicks recorded by test UI: {clicks}")
            landed = any(c.get("label", "").lower() == "submit" for c in clicks)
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
