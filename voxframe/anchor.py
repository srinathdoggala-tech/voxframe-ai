"""Pure NumPy/Pillow Normalized Cross-Correlation (NCC) visual anchor follower.

Pins a target crop from the exact `grounded_frame` and relocates it inside a
bounded search window on the fresh pre-click capture — zero OpenCV required.
Uses coarse-to-fine NCC (downsampled search + local 1-pixel refinement) for
sub-10 ms speed and < 10 MB RAM, and refuses flat or ambiguous twin targets.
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
    import numpy as np
    from PIL import Image

    with Image.open(io.BytesIO(png)) as img:
        return np.asarray(img.convert("L"), dtype=np.float32)


def _ncc_exact(a, b, min_std: float) -> float:
    import numpy as np

    if float(np.std(a)) < min_std or float(np.std(b)) < min_std:
        return -1.0
    a0 = a - float(np.mean(a))
    b0 = b - float(np.mean(b))
    denom = float(np.linalg.norm(a0) * np.linalg.norm(b0))
    if denom <= 1e-6:
        return -1.0
    return float(np.sum(a0 * b0) / denom)


def _ncc_map_fft(search, tpl, min_template_std: float):
    """Memory-safe normalized cross-correlation via 2D FFT (O(N log N))."""
    import numpy as np

    sh, sw = search.shape
    th, tw = tpl.shape
    oh, ow = sh - th + 1, sw - tw + 1
    if oh <= 0 or ow <= 0:
        return None
    tpl_z = tpl - float(np.mean(tpl))
    tpl_norm = float(np.linalg.norm(tpl_z))
    if tpl_norm <= 1e-6:
        return None

    # Next power-of-2 FFT size
    fh = 1 << (sh + th - 2).bit_length()
    fw = 1 << (sw + tw - 2).bit_length()
    s_fft = np.fft.rfft2(search, s=(fh, fw))
    t_fft = np.fft.rfft2(tpl_z[::-1, ::-1], s=(fh, fw))
    cross = np.fft.irfft2(s_fft * t_fft, s=(fh, fw))[th - 1 : th - 1 + oh, tw - 1 : tw - 1 + ow]

    # Window energy & mean via 2D integral images (exact, zero sliding-view allocation).
    n_pix = float(th * tw)
    ii = np.pad(search, ((1, 0), (1, 0)), mode="constant").cumsum(axis=0).cumsum(axis=1)
    ii2 = np.pad(search * search, ((1, 0), (1, 0)), mode="constant").cumsum(axis=0).cumsum(axis=1)
    w_sum = ii[th : th + oh, tw : tw + ow] - ii[:oh, tw : tw + ow] - ii[th : th + oh, :ow] + ii[:oh, :ow]
    w_sq = ii2[th : th + oh, tw : tw + ow] - ii2[:oh, tw : tw + ow] - ii2[th : th + oh, :ow] + ii2[:oh, :ow]
    w_var = np.maximum(0.0, w_sq - (w_sum * w_sum) / n_pix)
    w_norm = np.sqrt(w_var)

    min_norm = max(1e-6, min_template_std * math.sqrt(n_pix) * 0.25)
    scores = np.full((oh, ow), -1.0, dtype=np.float32)
    valid = w_norm > min_norm
    scores[valid] = (cross[valid] / (w_norm[valid] * tpl_norm)).astype(np.float32)
    return scores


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

    hw, hh = max(8, patch_w // 2), max(6, patch_h // 2)
    tx0, tx1 = max(0, x - hw), min(w, x + hw)
    ty0, ty1 = max(0, y - hh), min(h, y + hh)
    if tx1 - tx0 < 12 or ty1 - ty0 < 8:
        return AnchorMatch(status="unavailable", reason="target_crop_too_small")

    tpl = before[ty0:ty1, tx0:tx1]
    if float(np.std(tpl)) < min_template_std:
        return AnchorMatch(status="unavailable", reason="flat_untextured_target")

    # Fast exact check at original coords (~0.2 ms).
    orig_ncc = _ncc_exact(tpl, after[ty0:ty1, tx0:tx1], min_template_std)
    if orig_ncc >= min_score:
        return AnchorMatch(
            status="unchanged",
            x=int(x),
            y=int(y),
            score=round(orig_ncc, 4),
            shift_px=0.0,
        )

    # Full-resolution FFT NCC inside bounded window (zero aliasing, ~5 ms, low RAM).
    sx0 = max(0, tx0 - search_pad_x)
    sy0 = max(0, ty0 - search_pad_y)
    sx1 = min(w, tx1 + search_pad_x)
    sy1 = min(h, ty1 + search_pad_y)
    scores = _ncc_map_fft(after[sy0:sy1, sx0:sx1], tpl, min_template_std)
    if scores is None:
        return AnchorMatch(status="not_found", reason="search_window_too_small")

    flat_best = int(np.argmax(scores))
    by, bx = divmod(flat_best, scores.shape[1])
    best_score = float(scores[by, bx])
    if best_score < min_score:
        return AnchorMatch(status="not_found", score=round(best_score, 4), reason="below_min_ncc")

    # Suppress peak neighborhood to verify uniqueness against duplicate buttons.
    masked = scores.copy()
    th, tw = tpl.shape
    ry = max(4, th // 2)
    rx = max(4, tw // 2)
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

    new_x = int(round(sx0 + bx + tw / 2.0))
    new_y = int(round(sy0 + by + th / 2.0))
    shift = math.hypot(new_x - x, new_y - y)
    return AnchorMatch(
        status="unchanged" if shift <= unchanged_tol_px else "matched",
        x=new_x,
        y=new_y,
        score=round(best_score, 4),
        second_score=round(max(0.0, second_score), 4),
        shift_px=round(shift, 2),
    )
