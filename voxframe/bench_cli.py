"""Isolated, reproducible benchmark suite for VoxFrame AI.

Strictly separates:
  - Simulated experiments (MockStreamingModel, deterministic seeds, isolated runs)
  - Real local screen capture benchmark (Windows desktop capture, no media uploaded)
  - Optional live vision model benchmark (synthetic UI PNGs ONLY, never private desktop)

Outputs `results_voxframe.json` and matplotlib charts under `charts/`.
Never modifies README.md silently.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import statistics
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

from .agent import SequentialBaselineAgent, VoxFrameAgent
from .config import VoxFrameConfig
from .metrics import compute_percentiles
from .model import MockStreamingModel, OpenAICompatibleVisionModel, make_model
from .scenarios import (
    all_named_scenarios,
    benchmark_scenario,
    cancel_command_scenario,
    random_scenario,
)
from .screen import RealScreenSource, ScreenCaptureUnavailable, SimulatedScreenSource, SimulatedWorld
from .synthetic_ui import render_synthetic_scene
from .types import CancellationToken, InferenceCancelled, Instruction, LatestFrameMailbox, SafetyPolicy


def environment_metadata() -> dict[str, Any]:
    return {
        "os": platform.platform(),
        "python": sys.version.split()[0],
        "cpu_count": os.cpu_count(),
        "machine": platform.machine(),
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


async def _run_sim_agent(
    kind: str,
    scenario,
    *,
    seed: int = 7,
    latency: float = 0.45,
    action_at: float = 0.22,
    time_scale: float = 1.0,
    **kwargs,
) -> dict[str, Any]:
    world = SimulatedWorld()
    model = MockStreamingModel(
        latency=latency * time_scale,
        action_at=action_at * time_scale,
        seed=seed,
    )
    if kind == "sequential":
        agent = SequentialBaselineAgent(world, model, time_scale=time_scale, **kwargs)
    else:
        source = SimulatedScreenSource(world)
        agent = VoxFrameAgent(
            screen_source=source,
            model=model,
            world=world,
            policy=SafetyPolicy(execute_real=False),
            time_scale=time_scale,
            **kwargs,
        )
    return await agent.run_scenario(scenario)


async def exp_sim_headline(scenario) -> dict[str, Any]:
    # Isolated sequential execution eliminates event-loop interference.
    seq = await _run_sim_agent("sequential", scenario, seed=7)
    conc = await _run_sim_agent("concurrent", scenario, seed=7)
    return {"label": "SIMULATED", "sequential": seq, "concurrent": conc}


async def exp_ablations(scenario) -> dict[str, Any]:
    specs = [
        ("seq_traditional", "sequential", {"revalidate": False, "early_exit": False, "confirm_call": True}),
        ("seq_revalidate", "sequential", {"revalidate": True, "early_exit": False, "confirm_call": True}),
        ("seq_reval_early_exit", "sequential", {"revalidate": True, "early_exit": True, "confirm_call": True}),
        ("seq_reval_early_noconfirm", "sequential", {"revalidate": True, "early_exit": True, "confirm_call": False}),
        ("conc_no_speculation", "concurrent", {"speculative": False}),
        ("conc_no_gating", "concurrent", {"enable_gating": False}),
        ("conc_no_cancel", "concurrent", {"enable_cancellation": False}),
        ("conc_no_early_exit", "concurrent", {"enable_early_exit": False}),
        ("conc_fifo_queue", "concurrent", {"use_latest_mailbox": False}),
        ("conc_no_revalidation", "concurrent", {"enable_revalidation": False}),
        ("conc_full", "concurrent", {}),
    ]
    out: dict[str, Any] = {}
    for name, kind, kwargs in specs:
        res = await _run_sim_agent(kind, scenario, seed=7, **kwargs)
        out[name] = {
            "tasks_completed": res["tasks_completed"],
            "p50_s": res["end_to_end_latency_s"]["p50"],
            "p90_s": res["end_to_end_latency_s"]["p90"],
            "p95_s": res["end_to_end_latency_s"]["p95"],
            "p99_s": res["end_to_end_latency_s"]["p99"],
            "stale_executed": res["stale_actions_executed"],
            "invalidated_before_exec": res["invalidated_before_execution"],
            "cancelled_inferences": res["cancelled_inferences"],
            "model_calls": res["model_calls"],
            "gated_skips": res["gated_skips"],
            "cost_proxy_tokens": res["cost_proxy_tokens"],
            "frames_dropped": res["frames_dropped"],
        }
    return out


async def exp_sensitivity() -> list[dict[str, Any]]:
    rows = []
    for latency in (0.30, 0.45, 0.70, 1.00, 1.50):
        action_at = round(latency * (0.22 / 0.45), 3)
        dur = round(6.4 + 6.0 * max(0.0, latency - 0.45), 2)
        scen = replace(benchmark_scenario(), duration=dur)
        seq = await _run_sim_agent("sequential", scen, seed=7, latency=latency, action_at=action_at, time_scale=0.5)
        seq_strong = await _run_sim_agent(
            "sequential", scen, seed=7, latency=latency, action_at=action_at, time_scale=0.5,
            revalidate=True, early_exit=True,
        )
        conc = await _run_sim_agent("concurrent", scen, seed=7, latency=latency, action_at=action_at, time_scale=0.5)
        rows.append({
            "model_latency_s": latency,
            "action_token_at_s": action_at,
            "sequential_traditional": {
                "p50_s": seq["end_to_end_latency_s"]["p50"],
                "p95_s": seq["end_to_end_latency_s"]["p95"],
                "stale": seq["stale_actions_executed"],
                "tasks": seq["tasks_completed"],
            },
            "sequential_reval_early": {
                "p50_s": seq_strong["end_to_end_latency_s"]["p50"],
                "p95_s": seq_strong["end_to_end_latency_s"]["p95"],
                "stale": seq_strong["stale_actions_executed"],
                "tasks": seq_strong["tasks_completed"],
            },
            "concurrent_full": {
                "p50_s": conc["end_to_end_latency_s"]["p50"],
                "p95_s": conc["end_to_end_latency_s"]["p95"],
                "stale": conc["stale_actions_executed"],
                "tasks": conc["tasks_completed"],
            },
        })
    return rows


async def exp_multiseed(random_seeds: int = 10) -> dict[str, Any]:
    scenarios = list(all_named_scenarios().values()) + [
        random_scenario(s) for s in range(1, random_seeds + 1)
    ]
    seq_runs, conc_runs = [], []
    per_scenario: dict[str, Any] = {}
    for i, scen in enumerate(scenarios):
        s_res = await _run_sim_agent("sequential", scen, seed=200 + i, time_scale=0.5)
        c_res = await _run_sim_agent("concurrent", scen, seed=200 + i, time_scale=0.5)
        seq_runs.append(s_res)
        conc_runs.append(c_res)
        per_scenario[scen.name] = {
            "sequential": {
                "tasks": s_res["tasks_completed"],
                "p50_s": s_res["end_to_end_latency_s"]["p50"],
                "stale": s_res["stale_actions_executed"],
                "calls": s_res["model_calls"],
            },
            "concurrent": {
                "tasks": c_res["tasks_completed"],
                "p50_s": c_res["end_to_end_latency_s"]["p50"],
                "stale": c_res["stale_actions_executed"],
                "calls": c_res["model_calls"],
            },
        }

    def _agg(runs: list[dict[str, Any]]) -> dict[str, Any]:
        lats = [v for r in runs for v in r["latency_s_by_task"].values()]
        done = sum(int(r["tasks_completed"].split("/")[0]) for r in runs)
        tot = sum(int(r["tasks_completed"].split("/")[1]) for r in runs)
        return {
            "runs": len(runs),
            "tasks_completed": f"{done}/{tot}",
            "success_rate": round(done / tot, 4) if tot else 0.0,
            "latency_stats_s": compute_percentiles(lats),
            "stale_total": sum(r["stale_actions_executed"] for r in runs),
            "invalidated_total": sum(r["invalidated_before_execution"] for r in runs),
            "cancelled_total": sum(r["cancelled_inferences"] for r in runs),
            "model_calls_mean": round(statistics.fmean(r["model_calls"] for r in runs), 2),
            "cost_proxy_mean": round(statistics.fmean(r["cost_proxy_tokens"] for r in runs)),
        }

    return {
        "label": "SIMULATED",
        "scenario_count": len(scenarios),
        "random_seeds": random_seeds,
        "time_scale": 0.5,
        "sequential": _agg(seq_runs),
        "concurrent": _agg(conc_runs),
        "per_scenario": per_scenario,
    }


async def exp_backpressure_stress(duration_s: float = 2.0) -> dict[str, Any]:
    """30 FPS producer vs 2 FPS consumer stress test comparing mailbox vs FIFO."""
    world = SimulatedWorld()
    mailbox = LatestFrameMailbox()
    stop = False

    async def producer() -> None:
        while not stop:
            mailbox.put(world.snapshot(diff_score=0.5).to_frame())
            await asyncio.sleep(1.0 / 30.0)

    p_task = asyncio.create_task(producer())
    consumed_mailbox = 0
    lags_mailbox: list[int] = []
    start = time.monotonic()
    while time.monotonic() - start < duration_s:
        await asyncio.sleep(0.45)  # ~2.2 FPS slow vision consumer
        frame = mailbox.take()
        if frame is not None:
            consumed_mailbox += 1
            lags_mailbox.append(world._frame_seq - frame.frame_id)
    stop = True
    await p_task

    # Also test unbounded-style FIFO backlog (capped at 256 for safety)
    fifo: asyncio.Queue = asyncio.Queue(maxsize=256)
    world2 = SimulatedWorld()
    stop2 = False

    async def producer2() -> None:
        while not stop2:
            f = world2.snapshot(diff_score=0.5).to_frame()
            if not fifo.full():
                fifo.put_nowait(f)
            await asyncio.sleep(1.0 / 30.0)

    p2 = asyncio.create_task(producer2())
    fifo_ages_ms: list[float] = []
    fifo_lags: list[int] = []
    start2 = time.monotonic()
    while time.monotonic() - start2 < duration_s:
        await asyncio.sleep(0.45)
        if not fifo.empty():
            f = fifo.get_nowait()
            fifo_ages_ms.append((time.monotonic() - f.captured_at) * 1000.0)
            fifo_lags.append(world2._frame_seq - f.frame_id)
    stop2 = True
    await p2
    fifo_depth = fifo.qsize()

    return {
        "label": "SYNTHETIC_REALTIME_STRESS",
        "duration_s": duration_s,
        "producer_fps": 30,
        "consumer_interval_s": 0.45,
        "latest_mailbox": {
            "stats": mailbox.stats(),
            "consumed": consumed_mailbox,
            "frame_id_lag_stats": compute_percentiles([float(x) for x in lags_mailbox]),
        },
        "fifo_queue": {
            "pending_backlog_at_end": fifo_depth,
            "age_ms_stats": compute_percentiles(fifo_ages_ms),
            "frame_id_lag_stats": compute_percentiles([float(x) for x in fifo_lags]),
        },
    }


async def exp_failure_recovery() -> dict[str, Any]:
    """Verify agent recovers cleanly from transient model errors and stop commands."""
    world = SimulatedWorld()
    source = SimulatedScreenSource(world)
    model = MockStreamingModel(latency=0.18, action_at=0.09, fail_first_n=2, seed=11)
    agent = VoxFrameAgent(
        screen_source=source,
        model=model,
        world=world,
        max_attempts_per_generation=3,
    )
    res_retry = await agent.run_scenario(cancel_command_scenario())
    return {
        "label": "SIMULATED_FAULT_INJECTION",
        "injected_transient_failures": 2,
        "result": {
            "tasks_completed": res_retry["tasks_completed"],
            "model_calls": res_retry["model_calls"],
            "model_errors": res_retry["model_errors"],
            "cancel_commands": res_retry["cancel_commands"],
            "stale_actions_executed": res_retry["stale_actions_executed"],
        },
    }


def exp_real_screen_capture(samples: int = 25) -> dict[str, Any]:
    """Benchmark REAL Windows screen capture locally (NO images saved or uploaded)."""
    try:
        src_no_cache = RealScreenSource(cache_last_png=False, encode_png=True)
        src_raw_only = RealScreenSource(cache_last_png=True, encode_png=False)
        src_cached = RealScreenSource(cache_last_png=True, encode_png=True)
    except ScreenCaptureUnavailable as exc:
        return {"status": "not_run", "reason": str(exc)}

    def _measure(src: RealScreenSource, n: int) -> dict[str, Any]:
        # 1 cold + n warm
        cold = src.capture()
        times_ms = []
        changed_count = 0
        for _ in range(n):
            c = src.capture()
            times_ms.append(c.capture_ms)
            if c.diff_score >= 0.08:
                changed_count += 1
        src.close()
        return {
            "backend": src.name,
            "resolution": f"{cold.width}x{cold.height}",
            "scale_factor": cold.scale_factor,
            "cold_capture_ms": cold.capture_ms,
            "warm_capture_ms": compute_percentiles(times_ms),
            "frames_marked_changed": changed_count,
            "effective_warm_fps": round(1000.0 / statistics.fmean(times_ms), 1) if times_ms else None,
        }

    try:
        return {
            "label": "REAL_LOCAL_CAPTURE_NO_UPLOAD",
            "status": "measured",
            "samples": samples,
            "always_encode_png": _measure(src_no_cache, samples),
            "cached_png_skip_unchanged": _measure(src_cached, samples),
            "raw_pixels_diff_only": _measure(src_raw_only, samples),
        }
    except ScreenCaptureUnavailable as exc:
        return {"status": "not_run", "reason": str(exc)}


async def exp_live_model_synthetic(
    provider: str | None = None,
    runs: int = 5,
    *,
    fast_gemini: bool = False,
    model_name: str | None = None,
    thinking_level: str | None = None,
) -> dict[str, Any]:
    """Benchmark a REAL vision model API on synthetic UI PNGs (zero private media)."""
    cfg = VoxFrameConfig.from_env(provider_override=provider)
    if not cfg.api_key or cfg.model_provider == "mock":
        return {"status": "not_run", "reason": "No live model API key configured."}

    if fast_gemini:
        model = OpenAICompatibleVisionModel(
            api_key=cfg.api_key,
            model=model_name or cfg.model,
            base_url=cfg.base_url,
            timeout=cfg.model_timeout_s,
            http_backend=cfg.http_transport,
            prompt_cache=cfg.prompt_cache_mode,
            context_delta=False,
            max_retries=cfg.model_max_retries,
            base_retry_delay_s=cfg.base_retry_delay_s,
            max_retry_delay_s=cfg.max_retry_delay_s,
            cb_threshold=cfg.cb_threshold,
            cb_reset_timeout_s=cfg.cb_reset_timeout_s,
            max_image_dim=768,
            jpeg_quality=75,
            max_tokens=64,
            output_format="dsl",
            gemini_native=True,
            gemini_media_resolution=cfg.gemini_media_resolution,
            gemini_thinking_level=thinking_level or cfg.gemini_thinking_level,
        )
        # Pre-warm TCP+TLS keep-alive socket (zero token cost, removes cold handshake spike).
        model.warmup()
    else:
        model = make_model(real=True, provider=provider)
    if not isinstance(model, OpenAICompatibleVisionModel):
        return {"status": "not_run", "reason": "Resolved to mock model."}

    scene_base = render_synthetic_scene("base")
    scene_shift = render_synthetic_scene("shifted", shift_submit=(-220, -40))
    scene_banner = render_synthetic_scene("banner", show_banner=True)

    tasks = [
        (scene_base, "save", "click Save"),
        (scene_base, "settings", "open Settings"),
        (scene_base, "profile", "click Profile"),
        (scene_shift, "submit", "click Submit"),
        (scene_banner, "cancel", "click Cancel"),
    ]
    records: list[dict[str, Any]] = []
    hits = 0
    pixel_errors: list[float] = []
    tt_action_s: list[float] = []
    tt_full_s: list[float] = []
    ttft_s: list[float] = []

    try:
        for i in range(runs):
            scene, target, text = tasks[i % len(tasks)]
            frame = scene.to_captured_frame(frame_id=i + 1, layout_version=i + 1).to_frame()
            instr = Instruction(
                generation_id=i + 1,
                action="click",
                target=target,
                text=text,
                speech_onset_at=0.0,
                is_final=True,
            )
            t0 = time.monotonic()
            first_tok: float | None = None
            action_t: float | None = None
            action = None
            err: str | None = None
            try:
                async for chunk in model.stream(frame, instr, CancellationToken(i + 1)):
                    now = time.monotonic() - t0
                    if chunk["type"] in ("text", "action") and first_tok is None:
                        first_tok = now
                    if chunk["type"] == "action" and action_t is None:
                        action_t = now
                        action = chunk["action"]
            except Exception as exc:
                err = str(exc)
            total_t = time.monotonic() - t0

            if action is not None and err is None:
                gt_x, gt_y = scene.elements[target]
                err_px = (
                    ((action.x - gt_x) ** 2 + (action.y - gt_y) ** 2) ** 0.5
                    if action.x is not None and action.y is not None
                    else None
                )
                hit = scene.is_hit(target, action.x, action.y)
                if hit:
                    hits += 1
                if err_px is not None:
                    pixel_errors.append(round(err_px, 1))
                if first_tok is not None:
                    ttft_s.append(first_tok)
                if action_t is not None:
                    tt_action_s.append(action_t)
                tt_full_s.append(total_t)
                records.append({
                    "run": i + 1,
                    "scene": scene.name,
                    "target": target,
                    "is_cold": i == 0,
                    "predicted": [action.x, action.y],
                    "ground_truth": [gt_x, gt_y],
                    "pixel_error": round(err_px, 1) if err_px is not None else None,
                    "hit_box": hit,
                    "ttft_s": round(first_tok, 4) if first_tok is not None else None,
                    "action_token_s": round(action_t, 4) if action_t is not None else None,
                    "total_s": round(total_t, 4),
                    "confidence": action.confidence,
                    "estimated_cost_usd": model.estimated_cost_usd,
                })
            else:
                records.append({
                    "run": i + 1,
                    "scene": scene.name,
                    "target": target,
                    "error": err or "no_action",
                })

        # Mid-stream live cancellation check
        cancel_ok = False
        cancel_elapsed_s = None
        cancel_err = None
        t_c = time.monotonic()
        tok = CancellationToken(999)
        c_frame = scene_base.to_captured_frame(frame_id=99, layout_version=99).to_frame()
        c_instr = Instruction(
            generation_id=999,
            action="click",
            target="submit",
            text="click Submit",
            speech_onset_at=0.0,
            is_final=True,
        )
        try:
            async def _consume():
                async for _ in model.stream(c_frame, c_instr, tok):
                    pass

            task = asyncio.create_task(_consume())
            await asyncio.sleep(0.15)
            tok.cancel()
            try:
                await task
            except InferenceCancelled:
                cancel_ok = True
                cancel_elapsed_s = round(time.monotonic() - t_c, 4)
        except Exception as exc:
            cancel_err = str(exc)

        warm_action = tt_action_s[1:] if len(tt_action_s) > 1 else []
        return {
            "label": "REAL_LIVE_MODEL_SYNTHETIC_UI",
            "status": "measured",
            "provider": cfg.model_provider,
            "model": model.model,
            "base_url": model.base_url,
            "runs": runs,
            "hits": f"{hits}/{runs}",
            "hit_rate": round(hits / runs, 4) if runs else 0.0,
            "pixel_error_px": compute_percentiles(pixel_errors),
            "ttft_s": compute_percentiles(ttft_s),
            "action_token_s_all": compute_percentiles(tt_action_s),
            "action_token_s_warm": compute_percentiles(warm_action),
            "total_stream_s": compute_percentiles(tt_full_s),
            "live_cancellation": {"cancelled_cleanly": cancel_ok, "elapsed_s": cancel_elapsed_s, "error": cancel_err},
            "cache_stats": model.cache_stats(),
            "connection_stats": model.connection_stats(),
            "estimated_cost_usd": model.estimated_cost_usd,
            "records": records,
        }
    finally:
        model.close()


async def exp_live_e2e_4loop(
    provider: str | None = None,
    *,
    model_name: str | None = None,
    thinking_level: str | None = None,
) -> dict[str, Any]:
    """Run the FULL 4-loop VoxFrameAgent with REAL live Gemini + REAL rendered PNGs.

    Zero private desktop screenshots uploaded and zero physical cursor movement
    (dry-run SafeExecutor with VisualAnchor NCC enabled, no element dict leaked).
    Tests: (1) normal click, (2) mid-sentence correction cancelling live HTTP,
    (3) mid-inference UI shift re-grounded purely from pixels via NCC.
    """
    from .asr import TextInputASR
    from .screen import ScreenSource
    from .types import TranscriptEvent

    cfg = VoxFrameConfig.from_env(provider_override=provider)
    if not cfg.api_key or cfg.model_provider == "mock":
        return {"status": "not_run", "reason": "No live model API key configured."}

    class DynamicSceneSource(ScreenSource):
        name = "synthetic-pixels-live"

        def __init__(self, scene) -> None:
            self.scene = scene
            self._seq = 0
            self._ver = 1

        def set_scene(self, scene) -> None:
            self.scene = scene
            self._ver += 1

        def capture(self):
            self._seq += 1
            cap = self.scene.to_captured_frame(frame_id=self._seq, layout_version=self._ver)
            # Strip oracle element dict so grounding AND re-grounding use pixels only!
            from .types import CapturedFrame

            return CapturedFrame(
                frame_id=cap.frame_id,
                layout_version=cap.layout_version,
                captured_at=time.monotonic(),
                image_png=cap.image_png,
                width=cap.width,
                height=cap.height,
                frame_hash=cap.frame_hash,
                diff_score=0.5 if self._seq == 1 else 0.01,
                source="synthetic-live-e2e",
                elements={},
            )

    def _make_fast_model() -> OpenAICompatibleVisionModel:
        m = OpenAICompatibleVisionModel(
            api_key=cfg.api_key,
            model=model_name or cfg.model,
            base_url=cfg.base_url,
            timeout=cfg.model_timeout_s,
            http_backend=cfg.http_transport,
            context_delta=False,
            max_retries=cfg.model_max_retries,
            base_retry_delay_s=cfg.base_retry_delay_s,
            max_retry_delay_s=cfg.max_retry_delay_s,
            cb_threshold=cfg.cb_threshold,
            cb_reset_timeout_s=cfg.cb_reset_timeout_s,
            max_image_dim=768,
            jpeg_quality=75,
            max_tokens=64,
            output_format="dsl",
            gemini_native=True,
            gemini_media_resolution=cfg.gemini_media_resolution,
            gemini_thinking_level=thinking_level or cfg.gemini_thinking_level,
        )
        m.warmup()
        return m

    scene_base = render_synthetic_scene("base")
    scene_shift = render_synthetic_scene("shifted", shift_submit=(-160, -35))
    model = _make_fast_model()
    trials: list[dict[str, Any]] = []

    try:
        # Trial 1: basic click through full 4-loop agent
        src1 = DynamicSceneSource(scene_base)
        q1: asyncio.Queue = asyncio.Queue()
        ag1 = VoxFrameAgent(
            screen_source=src1,
            model=model,
            asr_provider=TextInputASR(queue=q1),
            policy=SafetyPolicy(execute_real=False, enable_visual_anchor=True, max_pre_inference_frame_age_s=1.0, max_post_inference_frame_age_s=6.0),
            fps=15.0,
            diff_threshold=0.05,
        )

        async def _run_t1():
            t0 = time.monotonic()
            await q1.put(TranscriptEvent("click Save", True, 0.99, "text", 0.0, "u1"))
            await asyncio.sleep(3.5)
            await q1.put(None)
            return t0

        feeder1 = asyncio.create_task(_run_t1())
        await ag1.run_continuous(duration=3.6)
        await feeder1
        acts1 = ag1.metrics.actions_executed
        hit1 = bool(acts1 and scene_base.is_hit("save", acts1[-1]["x"], acts1[-1]["y"]))
        lat1 = ag1.metrics.latencies.speech_onset_to_action_s.get(1)
        trials.append({
            "trial": "basic_click",
            "target": "save",
            "passed": hit1 and len(acts1) == 1,
            "actions_executed": acts1,
            "e2e_latency_s": round(lat1, 4) if lat1 is not None else None,
            "ground_truth": list(scene_base.elements["save"]),
        })

        # Trial 2: mid-sentence correction while real Gemini HTTP is in flight
        src2 = DynamicSceneSource(scene_base)
        q2: asyncio.Queue = asyncio.Queue()
        ag2 = VoxFrameAgent(
            screen_source=src2,
            model=model,
            asr_provider=TextInputASR(queue=q2),
            policy=SafetyPolicy(execute_real=False, enable_visual_anchor=True, max_pre_inference_frame_age_s=1.0, max_post_inference_frame_age_s=6.0),
            fps=15.0,
            diff_threshold=0.05,
        )

        async def _feed_t2():
            await asyncio.sleep(0.15)
            await q2.put(TranscriptEvent("click Submit", False, 0.9, "text", 0.0, "u2", True))
            await asyncio.sleep(0.15)
            await q2.put(TranscriptEvent("actually click Save", True, 0.99, "text", 0.15, "u2", False))
            await asyncio.sleep(3.5)
            await q2.put(None)

        f2 = asyncio.create_task(_feed_t2())
        await ag2.run_continuous(duration=4.0)
        await f2
        acts2 = ag2.metrics.actions_executed
        only_save = len(acts2) == 1 and acts2[0]["target"].lower() == "save" and scene_base.is_hit("save", acts2[0]["x"], acts2[0]["y"])
        trials.append({
            "trial": "mid_sentence_correction",
            "passed": only_save and ag2.metrics.cancelled_inferences >= 1,
            "cancelled_inferences": ag2.metrics.cancelled_inferences,
            "actions_executed": acts2,
            "stale_submit_blocked": all(a["target"].lower() != "submit" for a in acts2),
            "e2e_save_latency_s": round(next(iter(ag2.metrics.latencies.speech_onset_to_action_s.values()), 0.0), 4) or None,
        })

        # Trial 3: UI shifts mid-inference — pixel-only NCC VisualAnchor re-grounds!
        src3 = DynamicSceneSource(scene_base)
        q3: asyncio.Queue = asyncio.Queue()
        ag3 = VoxFrameAgent(
            screen_source=src3,
            model=model,
            asr_provider=TextInputASR(queue=q3),
            policy=SafetyPolicy(execute_real=False, enable_visual_anchor=True, max_pre_inference_frame_age_s=1.0, max_post_inference_frame_age_s=6.0),
            fps=15.0,
            diff_threshold=0.05,
        )

        async def _feed_t3():
            await asyncio.sleep(0.15)
            await q3.put(TranscriptEvent("click Submit", True, 0.99, "text", 0.0, "u3"))
            await asyncio.sleep(0.25)
            # Shift Submit button (-160, -35) px while live Gemini request is in flight!
            src3.set_scene(scene_shift)
            await asyncio.sleep(3.8)
            await q3.put(None)

        f3 = asyncio.create_task(_feed_t3())
        await ag3.run_continuous(duration=4.5)
        await f3
        acts3 = ag3.metrics.actions_executed
        hit_new = bool(acts3 and scene_shift.is_hit("submit", acts3[-1]["x"], acts3[-1]["y"]))
        trials.append({
            "trial": "ui_shift_ncc_reground",
            "passed": hit_new,
            "regrounded_actions": ag3.executor.regrounded_count,
            "actions_executed": acts3,
            "old_gt": list(scene_base.elements["submit"]),
            "new_gt": list(scene_shift.elements["submit"]),
        })

        passed_n = sum(1 for t in trials if t["passed"])
        return {
            "label": "REAL_4LOOP_LIVE_GEMINI_SYNTHETIC_E2E",
            "status": "measured",
            "provider": cfg.model_provider,
            "model": model.model,
            "passed": f"{passed_n}/{len(trials)}",
            "trials": trials,
            "cache_stats": model.cache_stats(),
            "connection_stats": model.connection_stats(),
            "estimated_cost_usd": model.estimated_cost_usd,
        }
    finally:
        model.close()


def generate_charts(results: dict[str, Any], out_dir: Path) -> list[str]:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return []

    out_dir.mkdir(parents=True, exist_ok=True)
    saved: list[str] = []

    # 1. Main comparison chart
    head = results.get("sim_headline")
    if head:
        seq, conc = head["sequential"], head["concurrent"]
        fig, axes = plt.subplots(1, 3, figsize=(11, 3.8))
        fig.suptitle("VoxFrame AI — Simulated Baseline vs Concurrent Loops (450ms mock / 220ms action)", fontsize=11, fontweight="bold")
        colors = ["#b91c1c", "#0f766e"]

        labels = ["p50 (s)", "p95 (s)"]
        x = [0, 1]
        axes[0].bar([i - 0.18 for i in x], [seq["end_to_end_latency_s"]["p50"], seq["end_to_end_latency_s"]["p95"]], 0.34, color=colors[0], label="Sequential")
        axes[0].bar([i + 0.18 for i in x], [conc["end_to_end_latency_s"]["p50"], conc["end_to_end_latency_s"]["p95"]], 0.34, color=colors[1], label="VoxFrame")
        axes[0].axhline(1.0, color="#64748b", linestyle="--", linewidth=1, label="1.0s budget")
        axes[0].set_xticks(x)
        axes[0].set_xticklabels(labels)
        axes[0].set_ylabel("Seconds (lower is better)")
        axes[0].set_title("End-to-End Latency")
        axes[0].set_ylim(0, max(seq["end_to_end_latency_s"]["p95"], conc["end_to_end_latency_s"]["p95"], 1.0) * 1.28)
        axes[0].legend(fontsize=8, loc="upper left")

        axes[1].bar(["Sequential", "VoxFrame"], [seq["stale_actions_executed"], conc["stale_actions_executed"]], color=colors, width=0.55)
        axes[1].set_ylabel("Count")
        axes[1].set_title("Stale Actions Executed")

        axes[2].bar(["Sequential", "VoxFrame"], [seq["model_calls"], conc["model_calls"]], color=colors, width=0.55)
        axes[2].set_ylabel("Calls")
        axes[2].set_title("Model Calls")

        plt.tight_layout()
        p = out_dir / "voxframe_comparison.png"
        fig.savefig(p, dpi=150)
        plt.close(fig)
        saved.append(str(p))

    # 2. Ablation chart
    abl = results.get("ablations")
    if abl:
        names = list(abl.keys())
        p50s = [abl[n]["p50_s"] or 0 for n in names]
        calls = [abl[n]["model_calls"] for n in names]
        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12, 4.6))
        fig.suptitle("VoxFrame AI — Ablation Study (SIMULATED, Isolated Runs)", fontsize=11, fontweight="bold")
        y = list(range(len(names)))
        ax1.barh(y, p50s, color=["#64748b" if n.startswith("seq") else "#0284c7" for n in names])
        ax1.set_yticks(y)
        ax1.set_yticklabels(names, fontsize=8)
        ax1.invert_yaxis()
        ax1.set_xlabel("p50 Latency (s)")
        ax1.set_title("Latency Attribution")

        ax2.barh(y, calls, color=["#64748b" if n.startswith("seq") else "#0f766e" for n in names])
        ax2.set_yticks(y)
        ax2.set_yticklabels(["" for _ in names])
        ax2.invert_yaxis()
        ax2.set_xlabel("Model Calls")
        ax2.set_title("Model Call Cost")

        plt.tight_layout()
        p = out_dir / "voxframe_ablation.png"
        fig.savefig(p, dpi=150)
        plt.close(fig)
        saved.append(str(p))

    # 3. Sensitivity sweep chart
    sens = results.get("sensitivity_sweep")
    if sens:
        xs = [r["model_latency_s"] for r in sens]
        y_seq = [r["sequential_traditional"]["p50_s"] for r in sens]
        y_strong = [r["sequential_reval_early"]["p50_s"] for r in sens]
        y_conc = [r["concurrent_full"]["p50_s"] for r in sens]
        fig, ax = plt.subplots(figsize=(7.5, 4.2))
        ax.plot(xs, y_seq, marker="o", color="#b91c1c", label="Sequential (traditional)")
        ax.plot(xs, y_strong, marker="s", color="#d97706", label="Sequential + revalidate + early exit")
        ax.plot(xs, y_conc, marker="^", color="#0f766e", label="VoxFrame (concurrent full)")
        ax.axhline(1.0, color="#64748b", linestyle="--", linewidth=1, label="1.0s target")
        ax.set_xlabel("Mock Model Total Latency (s)")
        ax.set_ylabel("p50 End-to-End Latency (s)")
        ax.set_title("Sensitivity Sweep — Simulated Model Latency 0.30s–1.50s")
        ax.grid(alpha=0.25)
        ax.legend(fontsize=8)
        plt.tight_layout()
        p = out_dir / "voxframe_sensitivity.png"
        fig.savefig(p, dpi=150)
        plt.close(fig)
        saved.append(str(p))

    # 4. Backpressure comparison chart
    bp = results.get("backpressure_stress")
    if bp:
        fig, ax = plt.subplots(figsize=(6.8, 3.8))
        mb_lag = bp["latest_mailbox"]["frame_id_lag_stats"]["p95"] or 0
        fifo_lag = bp["fifo_queue"]["frame_id_lag_stats"]["p95"] or 0
        bars = ax.bar(["Capacity-1 Mailbox", "FIFO Queue (unbounded-style)"], [mb_lag, fifo_lag], color=["#0f766e", "#b91c1c"], width=0.5)
        ax.bar_label(bars, fmt="%.0f frames", padding=3)
        ax.set_ylim(0, max(mb_lag, fifo_lag, 1.0) * 1.20)
        ax.set_ylabel("p95 Frame-ID Lag (frames behind live)")
        ax.set_title("Backpressure Stress (30 FPS capture vs 2.2 FPS consumer)")
        plt.tight_layout()
        p = out_dir / "voxframe_backpressure.png"
        fig.savefig(p, dpi=150)
        plt.close(fig)
        saved.append(str(p))

    return saved


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="VoxFrame AI benchmark suite")
    parser.add_argument("--seeds", type=int, default=10, help="number of random scenarios in multi-seed")
    parser.add_argument("--capture-samples", type=int, default=20, help="warm local screen capture samples")
    parser.add_argument("--skip-capture", action="store_true", help="skip real local screen capture benchmark")
    parser.add_argument("--live-model", action="store_true", help="run live VLM benchmark on synthetic UI PNGs")
    parser.add_argument("--live-only", action="store_true", help="run ONLY the live VLM benchmark on synthetic UI PNGs")
    parser.add_argument("--live-e2e", action="store_true", help="run full 4-loop VoxFrameAgent with real live Gemini + NCC re-grounding on synthetic PNGs (dry-run)")
    parser.add_argument("--live-runs", type=int, default=5, help="number of live VLM calls on synthetic UI")
    parser.add_argument("--provider", default=None, help="provider preset for --live-model")
    parser.add_argument("--fast-gemini", action="store_true", help="use native Gemini REST + MEDIA_RESOLUTION_LOW + minimal thinking + 1-line DSL (768px JPEG)")
    parser.add_argument("--model", default=None, help="override model name for --fast-gemini")
    parser.add_argument("--thinking-level", default=None, help="MINIMAL | BUDGET_0 for --fast-gemini")
    parser.add_argument("--out", default=None, help="output JSON path (defaults to results_live_probe.json with --live-only, else results_voxframe.json)")
    parser.add_argument("--charts-dir", default="charts", help="directory for generated charts")
    args = parser.parse_args(argv)
    if args.out is None:
        if args.live_e2e:
            args.out = "results_live_e2e_synthetic.json"
        elif args.live_only:
            args.out = "results_live_probe.json"
        else:
            args.out = "results_voxframe.json"

    async def _run_all() -> dict[str, Any]:
        scen = benchmark_scenario()
        print("[1/7] Running simulated headline comparison (isolated)...", flush=True)
        headline = await exp_sim_headline(scen)
        print("[2/7] Running isolated ablation suite (11 variants)...", flush=True)
        ablations = await exp_ablations(scen)
        print("[3/7] Running latency sensitivity sweep (0.30s–1.50s)...", flush=True)
        sensitivity = await exp_sensitivity()
        print(f"[4/7] Running multi-seed aggregate (7 named + {args.seeds} random)...", flush=True)
        multiseed = await exp_multiseed(args.seeds)
        print("[5/7] Running 30 FPS vs 2.2 FPS backpressure stress benchmark...", flush=True)
        bp = await exp_backpressure_stress()
        print("[6/7] Running fault-injection recovery benchmark...", flush=True)
        recovery = await exp_failure_recovery()

        capture_res: dict[str, Any] = {"status": "not_run", "reason": "skipped via --skip-capture"}
        if not args.skip_capture:
            print(f"[7/7] Running real local screen capture benchmark ({args.capture_samples} warm frames)...", flush=True)
            capture_res = exp_real_screen_capture(args.capture_samples)

        live_res: dict[str, Any] = {"status": "not_run", "reason": "pass --live-model to execute"}
        if args.live_model:
            print(f"[LIVE] Running live VLM benchmark on synthetic UI ({args.live_runs} runs)...", flush=True)
            live_res = await exp_live_model_synthetic(
                provider=args.provider,
                runs=args.live_runs,
                fast_gemini=args.fast_gemini,
                model_name=args.model,
                thinking_level=args.thinking_level,
            )

        return {
            "project": "VoxFrame AI",
            "environment": environment_metadata(),
            "simulation_assumptions": {
                "mock_model_latency_s": 0.45,
                "mock_action_token_at_s": 0.22,
                "screen_fps": 30,
                "note": "All sim_* / ablations / sensitivity / multiseed numbers are SIMULATED, not real model measurements.",
            },
            "sim_headline": headline,
            "ablations": ablations,
            "sensitivity_sweep": sensitivity,
            "multiseed": multiseed,
            "backpressure_stress": bp,
            "failure_recovery": recovery,
            "real_screen_capture": capture_res,
            "live_model_synthetic_ui": live_res,
        }

    # Also add optional safe live-model-only mode so users can benchmark live API quickly.
    if args.live_e2e:
        e2e_res = asyncio.run(
            exp_live_e2e_4loop(
                provider=args.provider,
                model_name=args.model,
                thinking_level=args.thinking_level,
            )
        )
        out_path = Path(args.out)
        out_path.write_text(json.dumps({"environment": environment_metadata(), "live_e2e_4loop": e2e_res}, indent=2), encoding="utf-8")
        print(json.dumps(e2e_res, indent=2))
        return 0

    if args.live_only:
        live_res = asyncio.run(
            exp_live_model_synthetic(
                provider=args.provider,
                runs=args.live_runs,
                fast_gemini=args.fast_gemini,
                model_name=args.model,
                thinking_level=args.thinking_level,
            )
        )
        out_path = Path(args.out)
        out_path.write_text(json.dumps({"environment": environment_metadata(), "live_model_synthetic_ui": live_res}, indent=2), encoding="utf-8")
        print(json.dumps(live_res, indent=2))
        return 0

    results = asyncio.run(_run_all())
    out_path = Path(args.out)
    out_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
    charts = generate_charts(results, Path(args.charts_dir))
    results["charts_generated"] = charts
    out_path.write_text(json.dumps(results, indent=2), encoding="utf-8")

    head = results["sim_headline"]
    print("\n=== SIMULATED HEADLINE ===")
    print(f"  Sequential p50={head['sequential']['end_to_end_latency_s']['p50']}s  p95={head['sequential']['end_to_end_latency_s']['p95']}s  stale={head['sequential']['stale_actions_executed']}  calls={head['sequential']['model_calls']}")
    print(f"  VoxFrame   p50={head['concurrent']['end_to_end_latency_s']['p50']}s  p95={head['concurrent']['end_to_end_latency_s']['p95']}s  stale={head['concurrent']['stale_actions_executed']}  calls={head['concurrent']['model_calls']}")
    print(f"Wrote {out_path} and {len(charts)} charts.")
    return 0
