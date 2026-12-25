"""Pure NumPy/Pillow Normalized Cross-Correlation (NCC) visual anchor follower.

Pins a button/target crop from the exact `grounded_frame` and relocates it in a
bounded search window on the fresh pre-click capture — zero OpenCV required.
Refuses flat regions and ambiguous duplicate targets (`best - second < margin`)
so it never clicks blindly when identical buttons exist side by side.
"""

from __future__ import annotations

import io
import math
from dataclasses import dataclass


@dataclass(frozen=True)
class AnchorMatch:
    status: str  # "unchanged" | "matched" | "ambiguous" | "not_found" | "unavailable"
    x: int | None = None
    y: int | None = None
    score: float = 0.0
    second_score: float = 0.0
    shift_px: float = 0.0
    reason: str = ""


def _load_gray(png: bytes):
    from PIL import Image
    import numpy as np

    with Image.open(io.BytesIO(png)) as img:
        return np.asarray(img.convert("L"), dtype=np.float32)


def relocate_visual_anchor(
    before_png: bytes | None,
    after_png: bytes | None,
    x: int,
    y: int,
    *,
    patch_w: int = 88,
    patch_h: int = 38,
    search_pad_x: int = 280,
    search_pad_y: int = 120,
    downsample: int = 2,
    min_score: float = 0.88,
    min_uniqueness: float = 0.04,
    min_template_std: float = 4.0,
    unchanged_tol_px: float = 4.0,
) -> AnchorMatch:
    """Locate the target seen at `(x, y)` in `before_png` inside `after_png`."""
    if not before_png or not after_png:
        return AnchorMatch(status="unavailable", reason="missing_frame_bytes")
    try:
        import numpy as np
        from numpy.lib.stride_tricks import sliding_window_view
    except ImportError:
        return AnchorMatch(status="unavailable", reason="numpy_not_installed")
    try:
        before = _load_gray(before_png)
        after = _load_gray(after_png)
    except Exception as exc:
        return AnchorMatch(status="unavailable", reason=f"decode_error: {exc}")

    if before.shape != after.shape:
        return AnchorMatch(status="unavailable", reason="frame_size_changed")
    h, w = before.shape
    ds = max(1, int(downsample))

    hw, hh = max(8, patch_w // 2), max(6, patch_h // 2)
    tx0, tx1 = max(0, x - hw), min(w, x + hw)
    ty0, ty1 = max(0, y - hh), min(h, y + hh)
    if tx1 - tx0 < 12 or ty1 - ty0 < 8:
        return AnchorMatch(status="unavailable", reason="target_crop_too_small")

    tpl_full = before[ty0:ty1, tx0:tx1]
    if float(np.std(tpl_full)) < min_template_std:
        return AnchorMatch(status="unavailable", reason="flat_untextured_target")

    # Quick exact check at the original coordinates first (fast path ~0.2 ms).
    cur_full = after[ty0:ty1, tx0:tx1]
    cur_std = float(np.std(cur_full))
    if cur_std >= min_template_std:
        t0 = tpl_full - float(np.mean(tpl_full))
        c0 = cur_full - float(np.mean(cur_full))
        denom = float(np.linalg.norm(t0) * np.linalg.norm(c0))
        if denom > 1e-6:
            orig_ncc = float(np.sum(t0 * c0) / denom)
            if orig_ncc >= min_score:
                return AnchorMatch(
                    status="unchanged",
                    x=int(x),
                    y=int(y),
                    score=round(orig_ncc, 4),
                    shift_px=0.0,
                )

    # Bounded downsampled NCC search for relocated target.
    tpl = tpl_full[::ds, ::ds]
    th, tw = tpl.shape
    tpl_z = tpl - float(np.mean(tpl))
    tpl_norm = float(np.linalg.norm(tpl_z))
    if tpl_norm < 1e-6 or th < 4 or tw < 4:
        return AnchorMatch(status="unavailable", reason="degenerate_template")

    sx0 = max(0, tx0 - search_pad_x)
    sy0 = max(0, ty0 - search_pad_y)
    sx1 = min(w, tx1 + search_pad_x)
    sy1 = min(h, ty1 + search_pad_y)
    search = after[sy0:sy1, sx0:sx1][::ds, ::ds]
    if search.shape[0] < th or search.shape[1] < tw:
        return AnchorMatch(status="not_found", reason="search_window_smaller_than_template")

    wins = sliding_window_view(search, (th, tw))
    means = np.mean(wins, axis=(-2, -1), keepdims=True)
    centered = wins - means
    dots = np.sum(centered * tpl_z, axis=(-2, -1))
    win_norms = np.sqrt(np.sum(centered * centered, axis=(-2, -1)))
    valid = win_norms > max(1e-6, min_template_std * math.sqrt(th * tw) * 0.25)
    scores = np.full(dots.shape, -1.0, dtype=np.float32)
    scores[valid] = dots[valid] / (win_norms[valid] * tpl_norm)

    flat_best = int(np.argmax(scores))
    by, bx = divmod(flat_best, scores.shape[1])
    best_score = float(scores[by, bx])
    if best_score < min_score:
        return AnchorMatch(status="not_found", score=round(best_score, 4), reason="below_min_ncc")

    # Mask peak neighborhood to measure second-best distinct match (uniqueness check).
    masked = scores.copy()
    ry = max(2, th // 2)
    rx = max(2, tw // 2)
    masked[
        max(0, by - ry) : min(scores.shape[0], by + ry + 1),
        max(0, bx - rx) : min(scores.shape[1], bx + rx + 1),
    ] = -1.0
    second_score = float(np.max(masked)) if masked.size > 0 else -1.0
    if second_score >= min_score and (best_score - second_score) < min_uniqueness:
        return AnchorMatch(
            status="ambiguous",
            score=round(best_score, 4),
            second_score=round(second_score, 4),
            reason="duplicate_target_matches",
        )

    new_x = int(round(sx0 + bx * ds + (tx1 - tx0) / 2.0))
    new_y = int(round(sy0 + by * ds + (ty1 - ty0) / 2.0))
    shift = math.hypot(new_x - x, new_y - y)
    return AnchorMatch(
        status="unchanged" if shift <= unchanged_tol_px else "matched",
        x=new_x,
        y=new_y,
        score=round(best_score, 4),
        second_score=round(max(0.0, second_score), 4),
        shift_px=round(shift, 2),
    )
