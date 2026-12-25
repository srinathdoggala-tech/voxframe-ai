"""Core data structures, cancellation primitive, and thread-safe mailbox."""

from __future__ import annotations

import math
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Literal

ActionType = Literal["click", "type", "press_key", "scroll", "hotkey"]
ALLOWED_ACTIONS: frozenset[str] = frozenset({"click", "type", "press_key", "scroll", "hotkey"})

DEFAULT_DIFF_THRESHOLD = 0.08
DEFAULT_SCREEN_FPS = 30.0


def new_action_id() -> str:
    return f"act-{uuid.uuid4().hex[:12]}"


@dataclass(frozen=True)
class CapturedFrame:
    """Raw capture emitted by any ScreenSource implementation."""

    frame_id: int
    layout_version: int
    captured_at: float               # monotonic seconds when captured
    image_png: bytes | None
    width: int
    height: int
    frame_hash: str                  # 64-bit average perceptual hash (hex)
    diff_score: float                # 0..1 hybrid change metric vs previous frame
    source: str
    elements: dict[str, tuple[int, int]] = field(default_factory=dict)
    grid_sig: tuple[int, ...] = ()   # compact grayscale grid for fast local diff
    origin_x: int = 0                # virtual desktop left offset (multi-monitor)
    origin_y: int = 0                # virtual desktop top offset
    scale_factor: float = 1.0        # DPI scale ratio
    capture_ms: float = 0.0
    active_window: str = ""

    def to_frame(self, scenario_time: float | None = None) -> Frame:
        return Frame(
            frame_id=self.frame_id,
            layout_version=self.layout_version,
            captured_at=self.captured_at if scenario_time is None else scenario_time,
            width=self.width,
            height=self.height,
            frame_hash=self.frame_hash,
            diff_score=self.diff_score,
            source=self.source,
            elements=dict(self.elements),
            image_png=self.image_png,
            grid_sig=self.grid_sig,
            origin_x=self.origin_x,
            origin_y=self.origin_y,
            scale_factor=self.scale_factor,
            capture_ms=self.capture_ms,
            active_window=self.active_window,
        )


@dataclass(frozen=True)
class Frame:
    """Immutable screen observation passed between loops."""

    frame_id: int
    layout_version: int
    captured_at: float
    elements: dict[str, tuple[int, int]]
    diff_score: float
    image_png: bytes | None = None
    width: int = 1280
    height: int = 800
    frame_hash: str = ""
    source: str = "simulated"
    grid_sig: tuple[int, ...] = ()
    origin_x: int = 0
    origin_y: int = 0
    scale_factor: float = 1.0
    capture_ms: float = 0.0
    active_window: str = ""

    def age_seconds(self, now: float | None = None) -> float:
        ref = time.monotonic() if now is None else now
        return max(0.0, ref - self.captured_at)

    def region_signature(self, x: int, y: int, radius: int = 28) -> bytes | None:
        """Compact 16x16 grayscale crop around (x, y) for fallback change checks.

        Preserves local intensity differences better than a global average hash,
        though it is still NOT proof of semantic element identity.
        """
        if not self.image_png:
            return None
        try:
            import io
            from PIL import Image
        except ImportError:
            return None
        lx = int(x) - self.origin_x
        ly = int(y) - self.origin_y
        img = Image.open(io.BytesIO(self.image_png)).convert("L")
        left = max(0, lx - radius)
        top = max(0, ly - radius)
        right = min(img.width, lx + radius)
        bottom = min(img.height, ly + radius)
        if right <= left or bottom <= top:
            return None
        crop = img.crop((left, top, right, bottom)).resize((16, 16))
        return crop.tobytes()


@dataclass(frozen=True)
class TranscriptEvent:
    """Normalized partial or final speech/text transcript event."""

    text: str
    is_final: bool
    confidence: float = 0.0
    provider: str = "text"
    timestamp: float = field(default_factory=time.monotonic)
    utterance_id: str = ""
    is_true_streaming_partial: bool = False


@dataclass(frozen=True)
class Intent:
    """Structured interpretation of a voice/text instruction."""

    action: ActionType | Literal["cancel", "none"] = "none"
    target: str | None = None
    verb: str | None = None
    text_input: str | None = None
    key: str | None = None
    keys: tuple[str, ...] = ()
    scroll_dx: int = 0
    scroll_dy: int = 0
    negated_targets: tuple[str, ...] = ()
    confidence: float = 0.0
    ambiguous: bool = False
    alternatives: tuple[str, ...] = ()
    is_correction: bool = False
    is_partial: bool = False
    is_cancel: bool = False
    reason: str = ""
    raw_text: str = ""


@dataclass
class Instruction:
    """Active versioned user instruction managed by the agent."""

    generation_id: int
    action: ActionType
    target: str | None
    text: str
    speech_onset_at: float          # first utterance time (speech onset / first partial)
    actionable_partial_at: float | None = None
    final_transcript_at: float | None = None
    is_final: bool = False
    text_input: str | None = None
    key: str | None = None
    keys: tuple[str, ...] = ()
    scroll_dx: int = 0
    scroll_dy: int = 0
    negated_targets: tuple[str, ...] = ()
    confidence: float = 1.0


@dataclass(frozen=True)
class Action:
    """Validated structured action emitted by a model or planner."""

    action_id: str
    generation_id: int
    action: ActionType
    target: str = ""
    x: int | None = None
    y: int | None = None
    text: str | None = None
    key: str | None = None
    keys: tuple[str, ...] = ()
    scroll_dx: int = 0
    scroll_dy: int = 0
    confidence: float = 1.0
    frame_id: int = 0
    frame_version: int = 0
    reason: str = ""
    found: bool = True

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "action_id": self.action_id,
            "generation_id": self.generation_id,
            "action": self.action,
            "target": {
                "label": self.target,
                "x": self.x,
                "y": self.y,
            },
            "confidence": round(self.confidence, 4),
            "frame_id": self.frame_id,
            "frame_version": self.frame_version,
            "reason": self.reason,
            "found": self.found,
        }
        if self.text is not None:
            payload["text"] = self.text
        if self.key is not None:
            payload["key"] = self.key
        if self.keys:
            payload["keys"] = list(self.keys)
        if self.scroll_dx or self.scroll_dy:
            payload["scroll"] = {"dx": self.scroll_dx, "dy": self.scroll_dy}
        return payload


@dataclass(frozen=True)
class Element:
    """Semantic UI element extracted from accessibility tree, OCR, or template."""

    label: str
    x: int
    y: int
    width: int = 0
    height: int = 0
    confidence: float = 1.0
    source: str = "unknown"
    control_type: str = ""


@dataclass
class ElementMap:
    """Collection of UI elements mapped from a specific screen frame."""

    elements: list[Element] = field(default_factory=list)
    source: str = "unknown"
    frame_version: int | None = None
    frame_id: int | None = None

    def find(self, label: str) -> Element | None:
        """Safe semantic label lookup.

        Exact normalized match always wins. Containment matches strictly avoid
        negated labels (e.g., searching "save" must NEVER match "do not save" or
        "don't save") and multi-action dangerous labels ("save and delete").
        """
        from .intent import normalize_label

        wanted = normalize_label(label)
        if not wanted:
            return None
        exact = [e for e in self.elements if normalize_label(e.label) == wanted]
        if exact:
            return max(exact, key=lambda e: e.confidence)

        wanted_tokens = set(wanted.split())
        neg_words = {"not", "dont", "don't", "never", "no", "cancel", "delete", "remove"}
        candidates: list[Element] = []
        for elem in self.elements:
            norm = normalize_label(elem.label)
            elem_tokens = norm.split()
            if not elem_tokens:
                continue
            elem_token_set = set(elem_tokens)
            # Refuse dangerous negated or destructive partial-token collisions.
            if (elem_token_set & neg_words) and not (wanted_tokens & neg_words):
                continue
            if wanted_tokens.issubset(elem_token_set):
                candidates.append(elem)
        if candidates:
            # Prefer shortest label (closest match), then highest confidence.
            return max(candidates, key=lambda e: (e.confidence, -len(e.label)))
        return None

    def as_coord_dict(self) -> dict[str, tuple[int, int]]:
        from .intent import normalize_label

        return {normalize_label(e.label): (e.x, e.y) for e in self.elements if normalize_label(e.label)}


@dataclass(frozen=True)
class SemanticResult:
    status: Literal["verified", "mismatch", "unavailable"]
    method: str
    confidence: float = 0.0
    reasons: tuple[str, ...] = ()
    found: Element | None = None
    distance: float | None = None
    limitation: str = ""


@dataclass(frozen=True)
class SafetyPolicy:
    """Explicit safety guardrails controlling action execution."""

    execute_real: bool = False
    allowed_actions: frozenset[str] = ALLOWED_ACTIONS
    edge_margin_px: int = 0
    # Pre-inference max frame age (queue staleness) - should be tight for fresh grounding
    max_pre_inference_frame_age_s: float = 0.5
    # Post-inference max frame age (verification staleness) - allows for slow remote APIs
    max_post_inference_frame_age_s: float = 5.0
    # Legacy field for backward compatibility
    max_frame_age_s: float = 2.0
    max_reground_dist_px: float = 60.0
    min_action_confidence: float = 0.35
    min_semantic_confidence: float = 0.35
    require_semantic: bool = False
    allow_destructive: bool = False
    auto_reground_from_semantic: bool = False
    allow_reground_min_confidence: float = 0.85
    check_occlusion: bool = False
    enable_visual_anchor: bool = False
    max_type_chars: int = 500
    blocked_hotkeys: frozenset[frozenset[str]] = frozenset({
        frozenset({"meta", "r"}),
        frozenset({"alt", "f4"}),
        frozenset({"ctrl", "alt", "delete"}),
        frozenset({"ctrl", "shift", "escape"}),
        frozenset({"shift", "delete"}),
    })
    destructive_keywords: frozenset[str] = frozenset({
        "delete", "remove", "erase", "wipe", "format", "shutdown", "restart",
        "reboot", "uninstall", "terminate", "kill", "pay", "purchase", "buy",
        "transfer", "wire", "drop database", "reset all", "factory reset",
    })


@dataclass
class ExecutionResult:
    """Audit record returned by SafeExecutor for every attempted action."""

    action_id: str
    generation_id: int
    action: str
    target: str
    status: Literal["executed", "dry_run", "aborted"]
    reasons: list[str] = field(default_factory=list)
    fresh_frame_id: int | None = None
    fresh_layout_version: int | None = None
    revalidated: bool = False
    bounds_checked: bool = False
    semantic_status: str = "unavailable"
    semantic_method: str = "none"
    semantic_confidence: float = 0.0
    semantic_limitation: str = ""
    found_x: int | None = None
    found_y: int | None = None
    original_x: int | None = None
    original_y: int | None = None
    final_x: int | None = None
    final_y: int | None = None
    regrounded: bool = False
    exec_latency_ms: float = 0.0
    receipt_verified: bool = False
    receipt_method: str = "none"
    timestamp: float = field(default_factory=time.monotonic)


class InferenceCancelled(Exception):
    """Raised when an instruction generation is superseded or aborted."""


class CancellationToken:
    """Thread-safe cooperative + callback-assisted cancellation token."""

    def __init__(self, generation_id: int = 0) -> None:
        self.generation_id = generation_id
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._callbacks: list[Callable[[], None]] = []

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def add_callback(self, fn: Callable[[], None]) -> None:
        call_now = False
        with self._lock:
            if self._event.is_set():
                call_now = True
            else:
                self._callbacks.append(fn)
        if call_now:
            try:
                fn()
            except Exception:
                pass

    def cancel(self) -> None:
        with self._lock:
            if self._event.is_set():
                return
            self._event.set()
            callbacks = list(self._callbacks)
            self._callbacks.clear()
        for fn in callbacks:
            try:
                fn()
            except Exception:
                pass

    def raise_if_cancelled(self) -> None:
        if self._event.is_set():
            raise InferenceCancelled(f"generation {self.generation_id} cancelled")


class LatestFrameMailbox:
    """Thread-safe capacity-1 mailbox implementing latest-frame-wins backpressure.

    When a producer (e.g., 30 FPS screen capture) outpaces the consumer
    (e.g., ~2 FPS vision model), unconsumed frames are intentionally overwritten
    and counted as dropped. Frame age at consumption is tracked in a bounded
    ring buffer so memory stays strictly O(1).
    """

    def __init__(self, age_history_size: int = 512) -> None:
        self._lock = threading.Lock()
        self._frame: Frame | None = None
        self._put_count = 0
        self._dropped_count = 0
        self._taken_count = 0
        self._ages_ms: deque[float] = deque(maxlen=max(1, age_history_size))

    def put(self, frame: Frame) -> bool:
        """Store frame, dropping any unconsumed older frame. Returns True if replaced."""
        with self._lock:
            replaced = self._frame is not None
            if replaced:
                self._dropped_count += 1
            self._frame = frame
            self._put_count += 1
            return replaced

    def take(self, now: float | None = None) -> Frame | None:
        """Atomically pop the newest frame and record its queue age."""
        ref = time.monotonic() if now is None else now
        with self._lock:
            frame = self._frame
            self._frame = None
            if frame is not None:
                self._taken_count += 1
                self._ages_ms.append(max(0.0, (ref - frame.captured_at) * 1000.0))
            return frame

    def peek(self) -> Frame | None:
        with self._lock:
            return self._frame

    def clear(self) -> None:
        with self._lock:
            self._frame = None

    @property
    def dropped_count(self) -> int:
        with self._lock:
            return self._dropped_count

    @property
    def put_count(self) -> int:
        with self._lock:
            return self._put_count

    @property
    def taken_count(self) -> int:
        with self._lock:
            return self._taken_count

    def stats(self) -> dict[str, Any]:
        with self._lock:
            ages = sorted(self._ages_ms)
            put_c = self._put_count
            drop_c = self._dropped_count
            taken_c = self._taken_count
            has_pending = self._frame is not None

        def pct(p: float) -> float | None:
            if not ages:
                return None
            idx = max(0, min(len(ages) - 1, math.ceil(p / 100.0 * len(ages)) - 1))
            return round(ages[idx], 3)

        return {
            "capacity": 1,
            "has_pending": has_pending,
            "put_count": put_c,
            "taken_count": taken_c,
            "dropped_count": drop_c,
            "drop_rate": round(drop_c / put_c, 4) if put_c else 0.0,
            "age_samples": len(ages),
            "age_mean_ms": round(sum(ages) / len(ages), 3) if ages else None,
            "age_p50_ms": pct(50),
            "age_p95_ms": pct(95),
            "age_p99_ms": pct(99),
            "age_max_ms": round(ages[-1], 3) if ages else None,
        }
