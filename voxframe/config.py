"""Centralized environment-driven configuration for VoxFrame AI.

No API keys or credentials are hardcoded here. All secrets are read from
environment variables at runtime and never written to logs.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from .types import SafetyPolicy


DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
DEFAULT_OPENAI_MODEL = "gpt-4o-mini"
DEFAULT_GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
DEFAULT_ANTHROPIC_BASE_URL = "https://api.anthropic.com/v1"
DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-4-5"

# Optional reference pricing (USD per 1M tokens) when user does not override.
# Values are documented as estimates only and marked None for unknown models.
REFERENCE_PRICING_PER_M: dict[str, tuple[float, float, float]] = {
    # model_prefix: (input_usd_per_m, cached_input_usd_per_m, output_usd_per_m)
    "gpt-4o-mini": (0.15, 0.075, 0.60),
    "gpt-4o": (2.50, 1.25, 10.00),
    "gemini-2.5-flash-lite": (0.10, 0.025, 0.40),
    "gemini-2.5-flash": (0.30, 0.075, 2.50),
    "gemini-3.5-flash-lite": (0.10, 0.025, 0.40),
    "gemini-3.5-flash": (0.30, 0.075, 2.50),
}


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _env_float(name: str) -> float | None:
    raw = os.environ.get(name)
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def estimate_cost_usd(
    model: str,
    prompt_tokens: int,
    cached_tokens: int,
    completion_tokens: int,
    *,
    input_price_per_m: float | None = None,
    cached_price_per_m: float | None = None,
    output_price_per_m: float | None = None,
) -> float | None:
    """Return estimated USD cost for observed token usage, or None if unknown."""
    in_p = input_price_per_m if input_price_per_m is not None else _env_float(
        "VOXFRAME_PRICE_INPUT_PER_M"
    )
    ca_p = cached_price_per_m if cached_price_per_m is not None else _env_float(
        "VOXFRAME_PRICE_CACHED_INPUT_PER_M"
    )
    out_p = output_price_per_m if output_price_per_m is not None else _env_float(
        "VOXFRAME_PRICE_OUTPUT_PER_M"
    )
    if in_p is None or out_p is None:
        lower = (model or "").lower()
        for prefix, prices in REFERENCE_PRICING_PER_M.items():
            if lower.startswith(prefix):
                in_p, ca_p, out_p = prices
                break
    if in_p is None or out_p is None:
        return None
    if ca_p is None:
        ca_p = in_p
    uncached = max(0, prompt_tokens - cached_tokens)
    cached = max(0, min(prompt_tokens, cached_tokens))
    out = max(0, completion_tokens)
    return (uncached * in_p + cached * ca_p + out * out_p) / 1_000_000.0


def _env_int(name: str, default: int, *, fallback_name: str | None = None) -> int:
    raw = os.environ.get(name)
    if (raw is None or not raw.strip()) and fallback_name:
        raw = os.environ.get(fallback_name)
    if raw is None or not raw.strip():
        return default
    return int(raw)


@dataclass(frozen=True)
class VoxFrameConfig:
    """Runtime configuration resolved from environment variables."""

    model_provider: str = "auto"
    api_key: str | None = None
    model: str = DEFAULT_OPENAI_MODEL
    base_url: str = DEFAULT_OPENAI_BASE_URL
    prompt_cache_mode: str = "auto"
    context_delta: bool = False
    http_transport: str = "auto"
    model_timeout_s: float = 10.0
    model_max_retries: int = 2
    base_retry_delay_s: float = 0.5
    max_retry_delay_s: float = 4.0
    cb_threshold: int = 5
    cb_reset_timeout_s: float = 30.0
    max_image_dim: int = 0
    jpeg_quality: int = 0
    max_tokens: int = 0
    output_format: str = "json"
    gemini_native: bool = False
    gemini_media_resolution: str = "MEDIA_RESOLUTION_LOW"
    gemini_thinking_level: str = "MINIMAL"
    capture_fps: float = 15.0
    diff_threshold: float = 0.08
    monitor_index: int = 1
    asr_provider: str = "text"
    execute_real: bool = False
    edge_margin_px: int = 0
    max_reground_dist_px: float = 60.0
    # Pre-inference max frame age (queue staleness) - tight for fresh grounding
    max_pre_inference_frame_age_s: float = 0.5
    # Post-inference max frame age (verification staleness) - allows for slow remote APIs
    max_post_inference_frame_age_s: float = 5.0
    # Legacy field for backward compatibility
    max_frame_age_s: float = 2.0
    require_semantic: bool = False
    allow_destructive: bool = False
    check_occlusion: bool = False
    enable_visual_anchor: bool = False
    prompt_cache_retention: str | None = None
    anthropic_cache_ttl: str | None = None

    @classmethod
    def from_env(cls, provider_override: str | None = None) -> VoxFrameConfig:
        provider = (
            provider_override
            or os.environ.get("VOXFRAME_MODEL_PROVIDER", "auto")
        ).strip().lower()

        api_key = os.environ.get("VOXFRAME_API_KEY")
        base_url = os.environ.get("VOXFRAME_BASE_URL")
        model = os.environ.get("VOXFRAME_MODEL")

        if provider == "auto":
            if api_key:
                provider = "compatible"
            elif os.environ.get("OPENAI_API_KEY"):
                provider = "openai"
            elif os.environ.get("GEMINI_API_KEY"):
                provider = "gemini"
            elif os.environ.get("ANTHROPIC_API_KEY"):
                provider = "anthropic"
            else:
                provider = "mock"

        if provider == "openai":
            api_key = api_key or os.environ.get("OPENAI_API_KEY")
            base_url = base_url or os.environ.get("OPENAI_BASE_URL", DEFAULT_OPENAI_BASE_URL)
            model = model or os.environ.get("OPENAI_MODEL", DEFAULT_OPENAI_MODEL)
        elif provider == "gemini":
            api_key = api_key or os.environ.get("GEMINI_API_KEY")
            base_url = base_url or os.environ.get("GEMINI_BASE_URL", DEFAULT_GEMINI_BASE_URL)
            model = model or os.environ.get("GEMINI_MODEL", DEFAULT_GEMINI_MODEL)
        elif provider == "anthropic":
            api_key = api_key or os.environ.get("ANTHROPIC_API_KEY")
            base_url = base_url or os.environ.get(
                "ANTHROPIC_BASE_URL", DEFAULT_ANTHROPIC_BASE_URL
            )
            model = model or os.environ.get("ANTHROPIC_MODEL", DEFAULT_ANTHROPIC_MODEL)
        else:
            api_key = api_key or os.environ.get("OPENAI_API_KEY") or os.environ.get(
                "GEMINI_API_KEY"
            )
            base_url = base_url or os.environ.get("OPENAI_BASE_URL", DEFAULT_OPENAI_BASE_URL)
            model = model or os.environ.get("OPENAI_MODEL", DEFAULT_OPENAI_MODEL)

        return cls(
            model_provider=provider,
            api_key=api_key,
            model=model,
            base_url=base_url.rstrip("/"),
            prompt_cache_mode=os.environ.get("VOXFRAME_PROMPT_CACHE", "auto").strip().lower(),
            context_delta=_env_bool("VOXFRAME_CONTEXT_DELTA", False),
            http_transport=os.environ.get("VOXFRAME_HTTP_TRANSPORT", "auto").strip().lower(),
            model_timeout_s=float(os.environ.get("VOXFRAME_MODEL_TIMEOUT_S", "10.0")),
            model_max_retries=_env_int(
                "VOXFRAME_MAX_RETRIES", 2, fallback_name="VOXFRAME_MODEL_MAX_RETRIES"
            ),
            base_retry_delay_s=float(os.environ.get("VOXFRAME_BASE_RETRY_DELAY", "0.5")),
            max_retry_delay_s=float(os.environ.get("VOXFRAME_MAX_RETRY_DELAY", "4.0")),
            cb_threshold=_env_int("VOXFRAME_CB_THRESHOLD", 5),
            cb_reset_timeout_s=float(os.environ.get("VOXFRAME_CB_RESET_TIMEOUT", "30.0")),
            max_image_dim=_env_int("VOXFRAME_MAX_IMAGE_DIM", 0),
            jpeg_quality=_env_int("VOXFRAME_JPEG_QUALITY", 0),
            max_tokens=_env_int("VOXFRAME_MAX_TOKENS", 0),
            output_format=os.environ.get("VOXFRAME_OUTPUT_FORMAT", "json").strip().lower(),
            gemini_native=_env_bool("VOXFRAME_GEMINI_NATIVE", False),
            gemini_media_resolution=os.environ.get(
                "VOXFRAME_GEMINI_MEDIA_RESOLUTION", "MEDIA_RESOLUTION_LOW"
            ).strip(),
            gemini_thinking_level=os.environ.get(
                "VOXFRAME_GEMINI_THINKING_LEVEL", "MINIMAL"
            ).strip(),
            capture_fps=float(os.environ.get("VOXFRAME_CAPTURE_FPS", "15.0")),
            diff_threshold=float(os.environ.get("VOXFRAME_DIFF_THRESHOLD", "0.08")),
            monitor_index=int(os.environ.get("VOXFRAME_MONITOR_INDEX", "1")),
            asr_provider=os.environ.get("VOXFRAME_ASR_PROVIDER", "text").strip().lower(),
            execute_real=_env_bool("VOXFRAME_EXECUTE_REAL", False),
            edge_margin_px=int(os.environ.get("VOXFRAME_EDGE_MARGIN_PX", "0")),
            max_reground_dist_px=float(os.environ.get("VOXFRAME_MAX_REGROUND_DIST_PX", "60.0")),
            max_pre_inference_frame_age_s=float(os.environ.get("VOXFRAME_MAX_PRE_INFERENCE_FRAME_AGE_S", "0.5")),
            max_post_inference_frame_age_s=float(os.environ.get("VOXFRAME_MAX_POST_INFERENCE_FRAME_AGE_S", "5.0")),
            max_frame_age_s=float(os.environ.get("VOXFRAME_MAX_FRAME_AGE_S", "2.0")),
            require_semantic=_env_bool("VOXFRAME_REQUIRE_SEMANTIC", False),
            allow_destructive=_env_bool("VOXFRAME_ALLOW_DESTRUCTIVE", False),
            check_occlusion=_env_bool("VOXFRAME_CHECK_OCCLUSION", False),
            enable_visual_anchor=_env_bool("VOXFRAME_VISUAL_ANCHOR", False),
            prompt_cache_retention=os.environ.get("VOXFRAME_PROMPT_CACHE_RETENTION"),
            anthropic_cache_ttl=os.environ.get("VOXFRAME_ANTHROPIC_CACHE_TTL"),
        )

    def to_policy(self, **overrides) -> SafetyPolicy:
        """Build a SafetyPolicy carrying all resolved timing and safety bounds."""
        kwargs = {
            "execute_real": self.execute_real,
            "edge_margin_px": self.edge_margin_px,
            "max_reground_dist_px": self.max_reground_dist_px,
            "max_pre_inference_frame_age_s": self.max_pre_inference_frame_age_s,
            "max_post_inference_frame_age_s": self.max_post_inference_frame_age_s,
            "max_frame_age_s": self.max_frame_age_s,
            "require_semantic": self.require_semantic,
            "allow_destructive": self.allow_destructive,
            "check_occlusion": self.check_occlusion,
            "enable_visual_anchor": self.enable_visual_anchor,
        }
        kwargs.update({k: v for k, v in overrides.items() if v is not None})
        return SafetyPolicy(**kwargs)

    def redacted_summary(self) -> dict[str, object]:
        """Return safe diagnostics with zero credential exposure."""
        return {
            "model_provider": self.model_provider,
            "api_key_configured": bool(self.api_key),
            "model": self.model,
            "base_url": self.base_url,
            "prompt_cache_mode": self.prompt_cache_mode,
            "context_delta": self.context_delta,
            "http_transport": self.http_transport,
            "model_max_retries": self.model_max_retries,
            "max_image_dim": self.max_image_dim,
            "jpeg_quality": self.jpeg_quality,
            "max_tokens": self.max_tokens,
            "output_format": self.output_format,
            "gemini_native": self.gemini_native,
            "max_pre_inference_frame_age_s": self.max_pre_inference_frame_age_s,
            "max_post_inference_frame_age_s": self.max_post_inference_frame_age_s,
            "capture_fps": self.capture_fps,
            "diff_threshold": self.diff_threshold,
            "asr_provider": self.asr_provider,
            "execute_real": self.execute_real,
            "require_semantic": self.require_semantic,
            "allow_destructive": self.allow_destructive,
            "check_occlusion": self.check_occlusion,
            "enable_visual_anchor": self.enable_visual_anchor,
        }
