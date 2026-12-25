"""Safe execution engine with generation, freshness, bounds, policy, and semantic checks.

Dry-run mode is ALWAYS the default. Physical mouse/keyboard actuation requires
both `policy.execute_real=True` and explicit CLI opt-in (`--execute`).
"""

from __future__ import annotations

import math
import sys
import time
from typing import Callable

from .anchor import relocate_visual_anchor
from .elements import ElementMapProvider, semantic_revalidate
from .intent import looks_like_prompt_injection, normalize_label
from .screen import ScreenSource
from .types import Action, ExecutionResult, Frame, SafetyPolicy, SemanticResult

REGION_MAE_THRESHOLD = 0.14
PIXEL_FALLBACK_CONFIDENCE = 0.35

_KEY_ALIASES = {
    "control": "ctrl",
    "ctl": "ctrl",
    "win": "meta",
    "windows": "meta",
    "super": "meta",
    "cmd": "meta",
    "command": "meta",
    "del": "delete",
    "esc": "escape",
    "return": "enter",
}

_SAFE_KEYS = frozenset({
    *(chr(c) for c in range(ord("a"), ord("z") + 1)),
    *(str(d) for d in range(10)),
    *(f"f{i}" for i in range(1, 13)),
    "enter", "tab", "escape", "backspace", "delete", "space", "insert",
    "up", "down", "left", "right", "home", "end", "pageup", "pagedown",
    "ctrl", "alt", "shift", "meta",
    "-", "=", "[", "]", ";", "'", ",", ".", "/", "\\",
})


def _norm_key(k: str) -> str:
    low = k.strip().lower()
    return _KEY_ALIASES.get(low, low)


def validate_coordinates(
    x,
    y,
    width: int | None,
    height: int | None,
    margin: int = 0,
    *,
    origin_x: int = 0,
    origin_y: int = 0,
) -> list[str]:
    """Validate finite numeric coordinates within (possibly offset) monitor bounds."""
    for val in (x, y):
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            return ["coordinate_not_a_number"]
        if not math.isfinite(val):
            return ["coordinate_not_finite"]
    if width is None or height is None or width <= 0 or height <= 0:
        return ["screen_dimensions_unknown"]
    if margin < 0 or 2 * margin >= min(width, height):
        return ["invalid_margin"]
    left = origin_x + margin
    top = origin_y + margin
    right = origin_x + width - margin
    bottom = origin_y + height - margin
    if x < left or y < top or x >= right or y >= bottom:
        return ["coordinate_out_of_bounds"]
    return []


def _bytes_mae(a: bytes, b: bytes) -> float:
    if not a or not b or len(a) != len(b):
        return 1.0
    return sum(abs(x - y) for x, y in zip(a, b)) / (255.0 * len(a))


class RecordingInput:
    """In-memory input sink used in dry-run mode and tests."""

    name = "recording"

    def __init__(self) -> None:
        self.events: list[dict] = []

    def click(self, x: int, y: int) -> None:
        self.events.append({"action": "click", "x": x, "y": y})

    def type_text(self, text: str) -> None:
        self.events.append({"action": "type", "text": text})

    def press_key(self, key: str) -> None:
        self.events.append({"action": "press_key", "key": key})

    def scroll(self, dx: int, dy: int) -> None:
        self.events.append({"action": "scroll", "dx": dx, "dy": dy})

    def hotkey(self, keys: tuple[str, ...]) -> None:
        self.events.append({"action": "hotkey", "keys": list(keys)})

    @property
    def clicks(self) -> list[tuple[int, int]]:
        return [(e["x"], e["y"]) for e in self.events if e["action"] == "click"]


def _win32_check_occlusion(x: int, y: int) -> str | None:
    """Return a reason string if another top-level window covers (x, y), else None.

    Uses pure ctypes calls to user32 (`GetForegroundWindow`, `WindowFromPoint`,
    `GetAncestor`). Returns None safely on non-Windows or if APIs are unavailable.
    """
    if not sys.platform.startswith("win"):
        return None
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        GA_ROOT = 2
        fg = user32.GetForegroundWindow()
        if not fg:
            return None
        pt = wintypes.POINT(int(x), int(y))
        hit = user32.WindowFromPoint(pt)
        if not hit:
            return None
        fg_root = user32.GetAncestor(fg, GA_ROOT) or fg
        hit_root = user32.GetAncestor(hit, GA_ROOT) or hit
        if int(fg_root) != int(hit_root):
            return "target_occluded_by_other_window"
    except Exception:
        return None
    return None


class PyAutoGuiInput:
    """Real OS mouse/keyboard input via `pyautogui` (opt-in only, failsafe ON)."""

    name = "pyautogui"

    def _mod(self):
        try:
            import pyautogui
        except ImportError as exc:
            raise RuntimeError(
                "Real OS execution requires pyautogui: pip install pyautogui "
                "(or stay in dry-run mode, the default)."
            ) from exc
        pyautogui.FAILSAFE = True
        return pyautogui

    def check_occlusion(self, x: int, y: int) -> str | None:
        return _win32_check_occlusion(x, y)

    def release_stuck_inputs(self) -> None:
        """Best-effort release of mouse button and modifier keys after an error."""
        try:
            pg = self._mod()
        except Exception:
            return
        try:
            pg.mouseUp(button="left")
        except Exception:
            pass
        for key in ("shift", "ctrl", "alt"):
            try:
                pg.keyUp(key)
            except Exception:
                pass

    def click(self, x: int, y: int) -> None:
        pg = self._mod()
        try:
            pg.click(int(x), int(y))
        except Exception:
            self.release_stuck_inputs()
            raise

    def type_text(self, text: str) -> None:
        pg = self._mod()
        try:
            pg.write(text, interval=0.01)
        except Exception:
            self.release_stuck_inputs()
            raise

    def press_key(self, key: str) -> None:
        pg = self._mod()
        try:
            pg.press(key)
        except Exception:
            self.release_stuck_inputs()
            raise

    def scroll(self, dx: int, dy: int) -> None:
        pg = self._mod()
        if dy:
            pg.scroll(int(dy) * 120)
        if dx:
            pg.hscroll(int(dx) * 120)

    def hotkey(self, keys: tuple[str, ...]) -> None:
        pg = self._mod()
        try:
            pg.hotkey(*keys)
        except Exception:
            self.release_stuck_inputs()
            raise


class SafeExecutor:
    """Verifies safety, generation, freshness, bounds, and target identity before acting."""

    def __init__(
        self,
        screen_source: ScreenSource | None = None,
        policy: SafetyPolicy | None = None,
        input_backend=None,
        current_generation: Callable[[], int] | None = None,
        element_provider: ElementMapProvider | None = None,
        log: Callable[[str], None] = lambda _msg: None,
    ) -> None:
        self.screen_source = screen_source
        self.policy = policy or SafetyPolicy()
        self.input_backend = input_backend or (
            PyAutoGuiInput() if self.policy.execute_real else RecordingInput()
        )
        self.current_generation = current_generation
        self.element_provider = element_provider
        self.log = log

        self.revalidations = 0
        self.aborted = 0
        self.dry_runs = 0
        self.real_executions = 0
        self.regrounded_count = 0
        self.bounds_rejections = 0
        self.destructive_blocks = 0
        self.semantic_verified = 0
        self.semantic_mismatches = 0
        self.pixel_fallbacks = 0

    def _is_destructive(self, action: Action) -> bool:
        haystack = normalize_label(f"{action.target} {action.reason} {action.text or ''}")
        if not haystack:
            return False
        for kw in self.policy.destructive_keywords:
            if kw in haystack:
                return True
        if action.action == "hotkey" and set(action.keys) >= {"alt", "f4"}:
            return True
        return False

    def execute_action(
        self,
        action: Action,
        grounded_frame: Frame | None = None,
        *,
        user_confirmed_destructive: bool = False,
    ) -> ExecutionResult:
        t0 = time.monotonic()
        reasons: list[str] = []
        final_x, final_y = action.x, action.y
        regrounded = False
        bounds_checked = False
        fresh = None
        semantic = SemanticResult("unavailable", "none", limitation="no capture source")

        # 1. Action allowlist
        if action.action not in self.policy.allowed_actions:
            reasons.append("action_not_allowed")

        # 2. Target presence & confidence
        if not action.found:
            reasons.append("target_not_found_by_model")
        if action.confidence < self.policy.min_action_confidence:
            reasons.append("low_action_confidence")

        # 3. Generation check (before re-capture)
        if self.current_generation is not None:
            curr_gen = self.current_generation()
            if action.generation_id != curr_gen:
                reasons.append("superseded_instruction")

        # 4. Prompt-injection sanity guard on untrusted target labels
        if action.target and looks_like_prompt_injection(action.target):
            reasons.append("suspicious_untrusted_label")

        # 5. Destructive action, hotkey blocklist, key allowlist, and type cap
        if action.action == "type" and action.text is not None and len(action.text) > self.policy.max_type_chars:
            reasons.append("type_text_too_long")
        if action.action == "press_key" and action.key:
            nk = _norm_key(action.key)
            if nk not in _SAFE_KEYS:
                reasons.append("key_not_allowed")
        if action.action == "hotkey" and action.keys:
            norm_keys = [_norm_key(k) for k in action.keys]
            if any(k not in _SAFE_KEYS for k in norm_keys):
                reasons.append("key_not_allowed")
            elif frozenset(norm_keys) in self.policy.blocked_hotkeys and not (
                self.policy.allow_destructive or user_confirmed_destructive
            ):
                reasons.append("blocked_hotkey")
                self.destructive_blocks += 1

        if self._is_destructive(action) and not (self.policy.allow_destructive or user_confirmed_destructive):
            reasons.append("destructive_action_blocked")
            self.destructive_blocks += 1

        # 6. Fresh re-capture immediately prior to pointer actions
        needs_coords = action.action == "click" or (action.action == "type" and action.x is not None)
        if self.screen_source is not None:
            cap = self.screen_source.capture()
            fresh = cap.to_frame()
            self.revalidations += 1
            # Re-check generation after blocking capture in case user spoke during capture.
            if self.current_generation is not None and action.generation_id != self.current_generation():
                if "superseded_instruction" not in reasons:
                    reasons.append("superseded_instruction")

        # 7. Frame freshness check (compare grounded frame age only when wall-clocked)
        # Use post-inference age limit for verification (allows slower remote APIs)
        ref_frame = fresh or grounded_frame
        if grounded_frame is not None and grounded_frame.source != "simulated":
            max_age = getattr(self.policy, "max_post_inference_frame_age_s", self.policy.max_frame_age_s)
            if grounded_frame.age_seconds(t0) > max_age:
                reasons.append("grounded_frame_too_stale")

        # 8. Coordinate bounds check
        if needs_coords:
            bounds = validate_coordinates(
                action.x,
                action.y,
                getattr(ref_frame, "width", None),
                getattr(ref_frame, "height", None),
                self.policy.edge_margin_px,
                origin_x=getattr(ref_frame, "origin_x", 0),
                origin_y=getattr(ref_frame, "origin_y", 0),
            )
            bounds_checked = "screen_dimensions_unknown" not in bounds
            if bounds:
                if not (bounds == ["screen_dimensions_unknown"] and ref_frame is None and not self.policy.execute_real):
                    reasons.extend(bounds)
                    self.bounds_rejections += 1

        # 9. Target position & semantic verification on fresh frame
        if fresh is not None and needs_coords and "coordinate_out_of_bounds" not in reasons and "coordinate_not_finite" not in reasons and "coordinate_not_a_number" not in reasons:
            elem_moved = False
            if action.target and action.target in fresh.elements:
                live_pos = fresh.elements[action.target]
                if tuple(live_pos) != (action.x, action.y):
                    elem_moved = True
                    reasons.append("target_moved")

            semantic = semantic_revalidate(
                action,
                fresh,
                self.element_provider,
                max_distance=self.policy.max_reground_dist_px,
                min_confidence=self.policy.min_semantic_confidence,
            )
            if semantic.status == "verified":
                self.semantic_verified += 1
                if (
                    semantic.found is not None
                    and not elem_moved
                    and self.policy.auto_reground_from_semantic
                ):
                    final_x, final_y = semantic.found.x, semantic.found.y
            elif semantic.status == "mismatch":
                self.semantic_mismatches += 1
                if (
                    self.policy.auto_reground_from_semantic
                    and "semantic_target_moved" in semantic.reasons
                    and semantic.found is not None
                    and semantic.found.confidence >= self.policy.allow_reground_min_confidence
                    and "superseded_instruction" not in reasons
                    and "destructive_action_blocked" not in reasons
                ):
                    # Validate new semantic coordinates before accepting re-grounding.
                    new_bounds = validate_coordinates(
                        semantic.found.x,
                        semantic.found.y,
                        fresh.width,
                        fresh.height,
                        self.policy.edge_margin_px,
                        origin_x=fresh.origin_x,
                        origin_y=fresh.origin_y,
                    )
                    if not new_bounds:
                        final_x, final_y = semantic.found.x, semantic.found.y
                        regrounded = True
                        self.regrounded_count += 1
                        reasons = [r for r in reasons if r != "target_moved"]
                    else:
                        reasons.extend(semantic.reasons)
                else:
                    reasons.extend(semantic.reasons)
            elif self.policy.require_semantic:
                reasons.append("semantic_unavailable")
            elif (
                self.policy.enable_visual_anchor
                and grounded_frame is not None
                and grounded_frame.image_png
                and fresh.image_png
                and action.x is not None
                and action.y is not None
                and "superseded_instruction" not in reasons
                and "destructive_action_blocked" not in reasons
            ):
                anchor = relocate_visual_anchor(
                    grounded_frame.image_png, fresh.image_png, int(action.x), int(action.y)
                )
                if anchor.status == "unchanged":
                    semantic = SemanticResult(
                        "verified",
                        "visual_anchor_ncc",
                        anchor.score,
                        limitation="NCC pixel anchor matched original coords",
                    )
                    self.semantic_verified += 1
                    reasons = [r for r in reasons if r != "target_moved"]
                elif anchor.status == "matched" and anchor.x is not None and anchor.y is not None:
                    new_bounds = validate_coordinates(
                        anchor.x, anchor.y, fresh.width, fresh.height,
                        self.policy.edge_margin_px,
                        origin_x=fresh.origin_x, origin_y=fresh.origin_y,
                    )
                    if not new_bounds:
                        final_x, final_y = anchor.x, anchor.y
                        regrounded = True
                        self.regrounded_count += 1
                        self.semantic_verified += 1
                        semantic = SemanticResult(
                            "verified",
                            "visual_anchor_ncc",
                            anchor.score,
                            limitation=f"NCC re-grounded shift={anchor.shift_px:.1f}px",
                        )
                        reasons = [r for r in reasons if r != "target_moved"]
                    else:
                        reasons.append("visual_anchor_out_of_bounds")
                elif anchor.status == "ambiguous":
                    self.semantic_mismatches += 1
                    reasons.append("visual_anchor_ambiguous")
                elif anchor.status == "not_found":
                    self.semantic_mismatches += 1
                    reasons.append("visual_anchor_lost")
                else:
                    self.pixel_fallbacks += 1
                    semantic = self._pixel_region_fallback(action, grounded_frame, fresh, semantic)
                    if "target_region_changed" in semantic.reasons:
                        reasons.append("target_region_changed")
            else:
                self.pixel_fallbacks += 1
                semantic = self._pixel_region_fallback(action, grounded_frame, fresh, semantic)
                if "target_region_changed" in semantic.reasons:
                    reasons.append("target_region_changed")

        # 10. Optional Win32 foreground occlusion check prior to real clicks
        if (
            self.policy.check_occlusion
            and self.policy.execute_real
            and needs_coords
            and final_x is not None
            and final_y is not None
        ):
            checker = getattr(self.input_backend, "check_occlusion", None)
            if checker is not None:
                occ_reason = checker(int(final_x), int(final_y))
                if occ_reason:
                    reasons.append(occ_reason)

        # Deduplicate preserving order
        dedup_reasons = list(dict.fromkeys(reasons))
        exec_ms = (time.monotonic() - t0) * 1000.0
        result = ExecutionResult(
            action_id=action.action_id,
            generation_id=action.generation_id,
            action=action.action,
            target=action.target,
            status="aborted",
            reasons=dedup_reasons,
            fresh_frame_id=fresh.frame_id if fresh else None,
            fresh_layout_version=fresh.layout_version if fresh else None,
            revalidated=fresh is not None,
            bounds_checked=bounds_checked,
            semantic_status=semantic.status,
            semantic_method=semantic.method,
            semantic_confidence=semantic.confidence,
            semantic_limitation=semantic.limitation,
            found_x=semantic.found.x if semantic.found else None,
            found_y=semantic.found.y if semantic.found else None,
            original_x=action.x,
            original_y=action.y,
            final_x=final_x,
            final_y=final_y,
            regrounded=regrounded,
            exec_latency_ms=round(exec_ms, 3),
        )

        if dedup_reasons:
            self.aborted += 1
            moved_note = (
                f" (found @ {result.found_x},{result.found_y})"
                if result.found_x is not None
                else ""
            )
            self.log(
                f"EXECUTE ABORT {action.action} {action.target!r} "
                f"({', '.join(dedup_reasons)}){moved_note}"
            )
            return result

        # Execute or dry-run
        if not self.policy.execute_real:
            self.dry_runs += 1
            result.status = "dry_run"
            reground_tag = f" [regrounded {action.x},{action.y}->{final_x},{final_y}]" if regrounded else ""
            self.log(
                f"EXECUTE DRY-RUN {action.action} {action.target!r} "
                f"@ ({final_x},{final_y}){reground_tag} "
                f"[semantic={semantic.method}/{semantic.status} conf={semantic.confidence:.2f}]"
            )
            return result

        try:
            self._dispatch(action, final_x, final_y)
        except Exception:
            release = getattr(self.input_backend, "release_stuck_inputs", None)
            if release is not None:
                try:
                    release()
                except Exception:
                    pass
            raise
        self.real_executions += 1
        result.status = "executed"

        # Receipt verification: re-capture after the action and confirm the target
        # region changed (strong evidence the pointer event landed). Uses final_x/final_y
        # so post-reground clicks check the actual clicked coordinates.
        if self.screen_source is not None and needs_coords:
            try:
                after = self.screen_source.capture()
                receipt_frame = after.to_frame()
                if final_x is not None and final_y is not None:
                    before_sig = fresh.region_signature(final_x, final_y) if fresh else None
                    after_sig = receipt_frame.region_signature(final_x, final_y)
                    if before_sig is not None and after_sig is not None:
                        diff = _bytes_mae(before_sig, after_sig)
                        result.receipt_verified = diff > REGION_MAE_THRESHOLD
                        result.receipt_method = "post_click_region_diff" if result.receipt_verified else "region_unchanged"
                    else:
                        result.receipt_method = "region_unavailable"
            except Exception:
                result.receipt_method = "capture_error"

        self.log(
            f"EXECUTE REAL {action.action} {action.target!r} "
            f"@ ({final_x},{final_y}) "
            f"[semantic={semantic.method}/{semantic.status} conf={semantic.confidence:.2f}]"
        )
        return result

    def _pixel_region_fallback(
        self,
        action: Action,
        grounded_frame: Frame | None,
        fresh: Frame,
        prior: SemanticResult,
    ) -> SemanticResult:
        limitation = (
            (prior.limitation + "; " if prior.limitation else "")
            + "pixel-region fallback only: similar pixels do not prove semantic identity"
        )
        if grounded_frame is None or action.x is None or action.y is None:
            return SemanticResult("unavailable", "pixel_hash", 0.0, limitation=limitation)
        sig_before = grounded_frame.region_signature(action.x, action.y)
        sig_after = fresh.region_signature(action.x, action.y)
        if sig_before is None or sig_after is None:
            return SemanticResult("unavailable", "pixel_hash", 0.0, limitation=limitation)
        diff = _bytes_mae(sig_before, sig_after)
        if diff > REGION_MAE_THRESHOLD:
            return SemanticResult(
                "mismatch",
                "pixel_hash",
                PIXEL_FALLBACK_CONFIDENCE,
                ("target_region_changed",),
                limitation=f"{limitation} (local_mae={diff:.3f})",
            )
        return SemanticResult(
            "verified",
            "pixel_hash",
            PIXEL_FALLBACK_CONFIDENCE,
            limitation=f"{limitation} (local_mae={diff:.3f})",
        )

    def _dispatch(self, action: Action, x: int | None, y: int | None) -> None:
        if action.action == "click" and x is not None and y is not None:
            self.input_backend.click(int(x), int(y))
        elif action.action == "type":
            if x is not None and y is not None:
                self.input_backend.click(int(x), int(y))
            if action.text:
                self.input_backend.type_text(action.text)
        elif action.action == "press_key" and action.key:
            self.input_backend.press_key(action.key)
        elif action.action == "scroll":
            self.input_backend.scroll(action.scroll_dx, action.scroll_dy)
        elif action.action == "hotkey" and action.keys:
            self.input_backend.hotkey(action.keys)
