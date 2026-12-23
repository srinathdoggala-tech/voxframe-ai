"""Screen capture sources, hybrid change detection, and simulated desktop world.

Optimizations over naive screenshot polling:
  - Computes a compact 32x18 grayscale diff grid + 64-bit average hash from raw
    image pixels *before* PNG encoding. Unchanged frames can skip PNG encoding
    entirely when cache_last_png=True.
  - Combines perceptual Hamming distance with mean absolute pixel difference so
    localized UI changes (a button turning red or shifting 60 px) are detected
    reliably even when global average luminance barely flips.
  - Keeps a thread-local `mss` instance instead of recreating it per frame.
  - Tracks Windows DPI scale, virtual desktop origin offsets, and per-frame
    capture latency.
"""

from __future__ import annotations

import hashlib
import io
import sys
import threading
import time
from abc import ABC, abstractmethod

from .types import CapturedFrame

GRID_W = 32
GRID_H = 18


class ScreenCaptureUnavailable(RuntimeError):
    """Raised when no screenshot backend is installed or display access fails."""


def average_hash(gray_pixels: list[int] | tuple[int, ...]) -> str:
    """64-bit average hash over an 8x8 grayscale thumbnail."""
    if not gray_pixels:
        return "0" * 16
    sample = gray_pixels[:64]
    mean = sum(sample) / len(sample)
    bits = 0
    for idx, val in enumerate(sample):
        if val >= mean:
            bits |= 1 << idx
    return f"{bits:016x}"


def hash_distance(a: str, b: str) -> float:
    """Normalized Hamming distance [0.0, 1.0] between two 64-bit hex hashes."""
    try:
        return (int(a, 16) ^ int(b, 16)).bit_count() / 64.0
    except (ValueError, TypeError):
        return 1.0


def grid_mae_distance(a: tuple[int, ...], b: tuple[int, ...]) -> float:
    """Normalized L1 mean absolute pixel difference [0.0, 1.0] on compact grids."""
    if not a or not b or len(a) != len(b):
        return 1.0
    return sum(abs(x - y) for x, y in zip(a, b)) / (255.0 * len(a))


def compute_hybrid_diff(
    prev_hash: str | None,
    curr_hash: str,
    prev_grid: tuple[int, ...],
    curr_grid: tuple[int, ...],
) -> float:
    """Combine perceptual hash distance and local grid MAE.

    Takes the weighted max so neither localized button shifts (missed by 8x8
    average hash) nor uniform brightness flips pass silently.
    """
    if prev_hash is None:
        return 1.0
    h_dist = hash_distance(prev_hash, curr_hash)
    if prev_grid and curr_grid and len(prev_grid) == len(curr_grid):
        mae = grid_mae_distance(prev_grid, curr_grid)
        # Scale MAE gently so ~5% region shifting significantly triggers diff.
        return min(1.0, max(h_dist, min(1.0, mae * 2.5)))
    return h_dist


def _gray_bytes_from_pil(pil_img) -> tuple[str, tuple[int, ...]]:
    from PIL import Image

    gray = pil_img.convert("L")
    thumb8 = gray.resize((8, 8), Image.Resampling.BILINEAR)
    p8 = list(thumb8.tobytes())
    grid = gray.resize((GRID_W, GRID_H), Image.Resampling.BILINEAR)
    return average_hash(p8), tuple(grid.tobytes())


def signatures_from_png(png: bytes) -> tuple[str, tuple[int, ...]]:
    try:
        from PIL import Image

        with Image.open(io.BytesIO(png)) as img:
            return _gray_bytes_from_pil(img)
    except Exception:
        return hashlib.sha256(png).hexdigest()[:16], ()


def enable_windows_dpi_awareness() -> float:
    """Best-effort DPI awareness on Windows; returns primary scale factor."""
    if not sys.platform.startswith("win"):
        return 1.0
    try:
        import ctypes

        user32 = ctypes.windll.user32
        shcore = getattr(ctypes.windll, "shcore", None)
        try:
            # Per-monitor v2 aware (-4)
            user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except Exception:
            try:
                user32.SetProcessDPIAware()
            except Exception:
                pass
        if shcore is not None:
            try:
                dpi = user32.GetDpiForSystem()
                return round(float(dpi) / 96.0, 2)
            except Exception:
                pass
    except Exception:
        pass
    return 1.0


def get_active_window_title() -> str:
    """Lightweight Windows active window title lookup (empty elsewhere)."""
    if not sys.platform.startswith("win"):
        return ""
    try:
        import ctypes

        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ""
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value
    except Exception:
        return ""


class ScreenSource(ABC):
    """Abstract screen capture contract shared by simulation, real, and WebRTC."""

    name: str = "abstract"

    @abstractmethod
    def capture(self) -> CapturedFrame:
        raise NotImplementedError

    def close(self) -> None:
        return None


class SimulatedWorld:
    """Deterministic virtual desktop used for tests and reproducible benchmarks."""

    def __init__(self, width: int = 1280, height: int = 800) -> None:
        self.width = width
        self.height = height
        self._lock = threading.Lock()
        self.elements: dict[str, tuple[int, int]] = {
            "submit": (800, 600),
            "cancel": (640, 600),
            "save": (720, 600),
            "settings": (120, 80),
            "profile": (1180, 60),
        }
        self.layout_version = 1
        self._frame_seq = 0
        self.active_window = "VoxFrame Simulated Desktop"
        # Ground-truth spoken user intent updated exclusively by ScenarioDriver
        # so both concurrent and sequential agents are scored against the TRUE
        # user intent at execution time (not each agent's possibly lagged state).
        self.gt_generation = 0
        self.gt_target: str | None = None
        self.gt_intended_gens: set[int] = set()
        self.gt_target_by_gen: dict[int, str] = {}
        self.gt_onset_by_gen: dict[int, float] = {}
        self.gt_enabled = False

    def register_ground_truth(self, text: str, timestamp: float, *, is_cancel: bool = False, target: str | None = None, intended: bool = False) -> None:
        with self._lock:
            self.gt_enabled = True
            if is_cancel:
                self.gt_generation += 1
                self.gt_target = None
                return
            if target is None:
                return
            if target != self.gt_target or self.gt_generation == 0:
                self.gt_generation += 1
                self.gt_target = target
                self.gt_target_by_gen[self.gt_generation] = target
                self.gt_onset_by_gen[self.gt_generation] = timestamp
                if intended:
                    self.gt_intended_gens.add(self.gt_generation)
            elif intended:
                self.gt_intended_gens.add(self.gt_generation)

    def register_repeat_ground_truth(self, target: str, timestamp: float, *, intended: bool = False) -> None:
        with self._lock:
            self.gt_enabled = True
            self.gt_generation += 1
            self.gt_target = target
            self.gt_target_by_gen[self.gt_generation] = target
            self.gt_onset_by_gen[self.gt_generation] = timestamp
            if intended:
                self.gt_intended_gens.add(self.gt_generation)

    def move_element(self, name: str, pos: tuple[int, int]) -> int:
        with self._lock:
            self.elements[name] = (int(pos[0]), int(pos[1]))
            self.layout_version += 1
            return self.layout_version

    def add_element(self, name: str, pos: tuple[int, int]) -> int:
        with self._lock:
            self.elements[name] = (int(pos[0]), int(pos[1]))
            self.layout_version += 1
            return self.layout_version

    def remove_element(self, name: str) -> int:
        with self._lock:
            self.elements.pop(name, None)
            self.layout_version += 1
            return self.layout_version

    def snapshot(self, timestamp: float | None = None, diff_score: float = 0.0) -> CapturedFrame:
        with self._lock:
            self._frame_seq += 1
            fid = self._frame_seq
            ver = self.layout_version
            elems = dict(self.elements)
            w, h = self.width, self.height
            win = self.active_window
        ts = time.monotonic() if timestamp is None else timestamp
        return CapturedFrame(
            frame_id=fid,
            layout_version=ver,
            captured_at=ts,
            image_png=None,
            width=w,
            height=h,
            frame_hash=f"{ver:016x}",
            diff_score=diff_score,
            source="simulated",
            elements=elems,
            active_window=win,
        )


class SimulatedScreenSource(ScreenSource):
    """Wraps SimulatedWorld behind the ScreenSource contract."""

    name = "simulated"

    def __init__(self, world: SimulatedWorld) -> None:
        self.world = world
        self._last_layout_version = world.layout_version

    def capture(self) -> CapturedFrame:
        current_ver = self.world.layout_version
        diff = 0.9 if current_ver != self._last_layout_version else 0.03
        self._last_layout_version = current_ver
        return self.world.snapshot(diff_score=diff)


class RealScreenSource(ScreenSource):
    """Real desktop screenshot capture (mss -> Pillow ImageGrab -> pyautogui).

    Thread-local mss handle avoids per-frame GDI/DXGI context churn. Grayscale
    diffing runs on raw pixels before PNG encoding so unchanged frames avoid
    redundant zlib compression when cache_last_png=True.
    """

    def __init__(
        self,
        monitor: int = 1,
        *,
        backend: str = "auto",
        cache_last_png: bool = True,
        layout_diff_threshold: float = 0.015,
        encode_png: bool = True,
    ) -> None:
        self.monitor = monitor
        self.cache_last_png = cache_last_png
        self.layout_diff_threshold = layout_diff_threshold
        self.encode_png = encode_png
        self.scale_factor = enable_windows_dpi_awareness()
        self._backend = self._select_backend(backend)
        self.name = self._backend
        self._local = threading.local()
        self._lock = threading.Lock()
        self._frame_seq = 0
        self._layout_version = 0
        self._last_hash: str | None = None
        self._last_grid: tuple[int, ...] = ()
        self._last_png: bytes | None = None

    @staticmethod
    def _select_backend(requested: str) -> str:
        req = (requested or "auto").lower()
        candidates = ["mss", "pillow-imagegrab", "pyautogui"] if req == "auto" else [req]
        for cand in candidates:
            if cand == "mss":
                try:
                    import mss  # noqa: F401
                    return "mss"
                except ImportError:
                    continue
            if cand in ("pillow", "pillow-imagegrab", "imagegrab"):
                try:
                    from PIL import ImageGrab  # noqa: F401
                    return "pillow-imagegrab"
                except ImportError:
                    continue
            if cand == "pyautogui":
                try:
                    import pyautogui  # noqa: F401
                    return "pyautogui"
                except ImportError:
                    continue
        raise ScreenCaptureUnavailable(
            "No screenshot backend installed. Install one of:\n"
            "  pip install mss        (recommended, fastest)\n"
            "  pip install Pillow     (ImageGrab on Windows/macOS)\n"
            "  pip install pyautogui\n"
            "or run without --real-screen for simulation mode."
        )

    def _get_mss(self):
        sct = getattr(self._local, "sct", None)
        if sct is None:
            import mss

            sct = mss.mss()
            self._local.sct = sct
        return sct

    def _grab_pil_and_origin(self):
        if self._backend == "mss":
            from PIL import Image

            sct = self._get_mss()
            idx = self.monitor if 0 <= self.monitor < len(sct.monitors) else 1
            mon = sct.monitors[idx]
            shot = sct.grab(mon)
            img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
            return img, int(mon.get("left", 0)), int(mon.get("top", 0))
        if self._backend == "pillow-imagegrab":
            from PIL import ImageGrab

            img = ImageGrab.grab()
            if img is None:
                raise ScreenCaptureUnavailable("ImageGrab returned None (headless session?).")
            return img.convert("RGB"), 0, 0
        import pyautogui

        img = pyautogui.screenshot()
        return img.convert("RGB"), 0, 0

    def capture(self) -> CapturedFrame:
        t0 = time.monotonic()
        try:
            img, origin_x, origin_y = self._grab_pil_and_origin()
        except ScreenCaptureUnavailable:
            raise
        except Exception as exc:
            raise ScreenCaptureUnavailable(
                f"Screen capture via {self._backend} failed: {exc}"
            ) from exc

        width, height = img.size
        frame_hash, grid_sig = _gray_bytes_from_pil(img)

        with self._lock:
            self._frame_seq += 1
            fid = self._frame_seq
            diff = compute_hybrid_diff(self._last_hash, frame_hash, self._last_grid, grid_sig)
            changed = self._last_hash is None or diff >= self.layout_diff_threshold
            if changed:
                self._layout_version += 1
            ver = self._layout_version

            png: bytes | None = None
            if self.encode_png:
                if changed or not self.cache_last_png or self._last_png is None:
                    buf = io.BytesIO()
                    img.save(buf, format="PNG", compress_level=1)
                    png = buf.getvalue()
                    self._last_png = png
                else:
                    png = self._last_png

            self._last_hash = frame_hash
            self._last_grid = grid_sig

        elapsed_ms = (time.monotonic() - t0) * 1000.0
        return CapturedFrame(
            frame_id=fid,
            layout_version=ver,
            captured_at=time.monotonic(),
            image_png=png,
            width=width,
            height=height,
            frame_hash=frame_hash,
            diff_score=diff,
            source=self._backend,
            grid_sig=grid_sig,
            origin_x=origin_x,
            origin_y=origin_y,
            scale_factor=self.scale_factor,
            capture_ms=round(elapsed_ms, 3),
            active_window=get_active_window_title(),
        )

    def close(self) -> None:
        sct = getattr(self._local, "sct", None)
        if sct is not None:
            try:
                sct.close()
            except Exception:
                pass
            self._local.sct = None


def make_screen_source(
    real: bool = False,
    world: SimulatedWorld | None = None,
    monitor: int = 1,
    **kwargs,
) -> ScreenSource:
    if real:
        return RealScreenSource(monitor=monitor, **kwargs)
    if world is None:
        world = SimulatedWorld()
    return SimulatedScreenSource(world)
