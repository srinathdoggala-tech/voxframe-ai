"""Command-line demo for VoxFrame AI (simulation, real-observe, real-model, dry-run/opt-in execute)."""

from __future__ import annotations

import argparse
import asyncio
import json

from .agent import VoxFrameAgent
from .asr import ASRUnavailable, TextInputASR, make_asr
from .config import VoxFrameConfig
from .elements import ElementProviderUnavailable, make_element_provider
from .model import MockStreamingModel, make_model
from .scenarios import demo_scenario
from .screen import ScreenCaptureUnavailable, SimulatedScreenSource, SimulatedWorld, make_screen_source
from .types import SafetyPolicy
from .webrtc import run_fake_webrtc_demo


async def _run_simulation() -> int:
    print("=================================================================")
    print("  VoxFrame AI  |  MODE: SIMULATION (mock model + virtual desktop)")
    print("  Dry-run default | Four concurrent loops: observe/listen/infer/execute")
    print("=================================================================\n")
    world = SimulatedWorld()
    source = SimulatedScreenSource(world)
    model = MockStreamingModel(latency=0.45, action_at=0.22, seed=7)
    agent = VoxFrameAgent(
        screen_source=source,
        model=model,
        world=world,
        policy=SafetyPolicy(execute_real=False),
        verbose=True,
    )
    summary = await agent.run_scenario(demo_scenario())
    print("\n--- Simulation Summary (NOT real model latency) ---")
    print(json.dumps(summary, indent=2))
    return 0


async def _run_real(args: argparse.Namespace) -> int:
    cfg = VoxFrameConfig.from_env(provider_override=args.provider)
    exec_real = bool(args.execute)
    policy = cfg.to_policy(
        execute_real=exec_real,
        edge_margin_px=args.margin,
        max_reground_dist_px=args.max_distance,
        max_frame_age_s=args.max_frame_age,
        max_pre_inference_frame_age_s=args.max_pre_frame_age,
        max_post_inference_frame_age_s=args.max_post_frame_age,
        require_semantic=True if args.require_semantic else None,
        allow_destructive=True if args.allow_destructive else None,
        auto_reground_from_semantic=args.auto_reground,
        check_occlusion=True if args.check_occlusion else None,
        enable_visual_anchor=True if args.visual_anchor else None,
    )
    mode_label = "REAL EXECUTION ENABLED" if exec_real else "REAL OBSERVATION + DRY-RUN (safe default)"
    print("=================================================================")
    print(f"  VoxFrame AI  |  MODE: {mode_label}")
    print(f"  Provider config: {json.dumps(cfg.redacted_summary())}")
    print("=================================================================")

    try:
        source = make_screen_source(real=True, monitor=args.monitor)
        probe = source.capture()
        print(f"Capture OK: backend={source.name} size={probe.width}x{probe.height} scale={probe.scale_factor}")
    except ScreenCaptureUnavailable as exc:
        print(f"[ERROR] Screen capture unavailable:\n{exc}")
        return 2

    try:
        elem_provider = make_element_provider(args.element_provider, template_dir=args.template_dir)
    except (ElementProviderUnavailable, ValueError) as exc:
        print(f"[ERROR] Element provider unavailable: {exc}")
        source.close()
        return 2

    if args.instruction and args.asr == "text" and not args.input_file:
        asr = TextInputASR(lines=[args.instruction])
    else:
        try:
            asr = make_asr(args.asr, audio_path=args.audio_file, input_path=args.input_file)
        except ASRUnavailable as exc:
            print(f"[ERROR] ASR provider unavailable: {exc}")
            source.close()
            return 2

    if args.fast_gemini:
        from .model import OpenAICompatibleVisionModel

        model = OpenAICompatibleVisionModel(
            api_key=cfg.api_key,
            model=args.model or cfg.model,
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
            max_tokens=96,
            output_format="dsl",
            gemini_native=True,
            gemini_media_resolution=cfg.gemini_media_resolution,
            gemini_thinking_level=cfg.gemini_thinking_level,
        )
        warmed = await asyncio.to_thread(model.warmup)
        print(f"Warmup TCP+TLS ok={warmed}")
    else:
        model = make_model(real=args.real_model, provider=args.provider)
    print(f"Model: {type(model).__name__} | ASR: {asr.name} (true_partials={asr.supports_true_partials}) | Elements: {args.element_provider}")
    if args.asr == "text" and not args.instruction and not args.input_file:
        print("Type commands (one per line; end with '...' for partial, 'stop' to cancel).")

    agent = VoxFrameAgent(
        screen_source=source,
        model=model,
        asr_provider=asr,
        policy=policy,
        element_provider=elem_provider,
        fps=args.fps,
        diff_threshold=args.diff_threshold,
        allow_freeform_labels=True,
        verbose=True,
    )
    try:
        stats = await agent.run_continuous(duration=args.duration)
    except KeyboardInterrupt:
        agent.stop()
        stats = {"stopped_by": "keyboard_interrupt"}
    finally:
        model.close()
        if hasattr(elem_provider, "close"):
            elem_provider.close()
        source.close()

    print("\n--- Real-Mode Session Stats ---")
    print(json.dumps(stats, indent=2))
    if hasattr(model, "cache_stats"):
        print("Model cache stats:", json.dumps(model.cache_stats(), indent=2))
        print("Connection stats:", json.dumps(model.connection_stats(), indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="VoxFrame AI — real-time multimodal computer-use agent")
    parser.add_argument("--real", action="store_true", help="run continuous desktop observation mode (dry-run default)")
    parser.add_argument("--real-model", action="store_true", help="enable live vision-language API adapter in --real mode")
    parser.add_argument("--fast-gemini", action="store_true", help="enable native Gemini REST + MEDIA_RESOLUTION_LOW + minimal thinking + 1-line DSL")
    parser.add_argument("--model", default=None, help="override model name for --fast-gemini")
    parser.add_argument("--provider", default=None, help="model provider preset: auto|openai|gemini|anthropic|compatible|mock")
    parser.add_argument("--execute", action="store_true", help="OPT-IN: allow physical OS mouse/keyboard input")
    parser.add_argument("--allow-destructive", action="store_true", help="disable destructive keyword block (NOT recommended)")
    parser.add_argument("--duration", type=float, default=None, help="seconds to run continuous mode")
    parser.add_argument("--fps", type=float, default=15.0, help="screen capture target FPS")
    parser.add_argument("--diff-threshold", type=float, default=0.08, help="hybrid diff threshold for waking inference")
    parser.add_argument("--monitor", type=int, default=1, help="monitor index for mss capture")
    parser.add_argument("--asr", default="text", choices=["text", "vosk", "faster-whisper", "openai-whisper", "speechrecognition"])
    parser.add_argument("--input-file", default=None, help="file of text commands for --asr text")
    parser.add_argument("--audio-file", default=None, help="WAV file for ASR instead of microphone")
    parser.add_argument("--instruction", default=None, help="single command to seed into --real text mode")
    parser.add_argument("--element-provider", default="none", choices=["none", "win-uia", "ui-tree", "ocr", "template", "auto"])
    parser.add_argument("--template-dir", default=None, help="template PNG directory for --element-provider template")
    parser.add_argument("--margin", type=int, default=0, help="reject clicks within N px of screen border")
    parser.add_argument("--max-distance", type=float, default=60.0, help="max px drift before mismatch")
    parser.add_argument("--max-frame-age", type=float, default=None, help="legacy max grounded frame age in seconds")
    parser.add_argument("--max-pre-frame-age", type=float, default=None, help="max frame age before inference starts (s)")
    parser.add_argument("--max-post-frame-age", type=float, default=None, help="max grounded frame age after inference (s)")
    parser.add_argument("--check-occlusion", action="store_true", help="abort real Win32 clicks if another window covers target")
    parser.add_argument("--visual-anchor", action="store_true", help="enable pure-NumPy NCC visual anchor re-grounding when UIA/OCR unavailable")
    parser.add_argument("--require-semantic", action="store_true", help="abort when semantic identity cannot be verified")
    parser.add_argument("--auto-reground", action="store_true", help="re-center directly on high-confidence semantic match")
    parser.add_argument("--webrtc-fake", action="store_true", help="run stdlib fake-track WebRTC backpressure check")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.webrtc_fake:
        res = asyncio.run(run_fake_webrtc_demo())
        print(json.dumps(res, indent=2))
        return 0
    if args.real:
        return asyncio.run(_run_real(args))
    return asyncio.run(_run_simulation())
