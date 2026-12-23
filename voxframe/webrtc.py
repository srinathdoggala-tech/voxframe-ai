"""WebRTC streaming adapters wired into VoxFrame's mailbox and ASR loops.

Remote video tracks feed the thread-safe capacity-1 `LatestFrameMailbox` so a
30 FPS screen stream never creates a queue backlog behind a slower vision model.
Remote audio tracks downmix/resample to 16 kHz mono int16 PCM for any ASR
provider in `voxframe.asr`. `aiortc` is imported lazily; fake tracks exercise
conversion, backpressure, and signaling with stdlib only and are explicitly
labelled as not wire WebRTC.
"""

from __future__ import annotations

import array
import asyncio
import importlib
import io
import json
import os
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from .asr import SAMPLE_RATE, MicSource, make_asr
from .screen import ScreenSource, compute_hybrid_diff, signatures_from_png
from .types import CapturedFrame, Frame, LatestFrameMailbox

AIORTC_INSTALL_HINT = (
    "Real WebRTC peer connections require aiortc: pip install aiortc "
    "(installs av/PyAV). Core VoxFrame loops and fake-track tests require none."
)


class WebRTCUnavailable(RuntimeError):
    """Raised when aiortc or signaling prerequisites are missing."""


def ensure_aiortc(importer=None):
    loader = importer or importlib.import_module
    try:
        return loader("aiortc")
    except ImportError as exc:
        raise WebRTCUnavailable(AIORTC_INSTALL_HINT) from exc


@dataclass
class FakeVideoFrame:
    image_png: bytes | None = None
    width: int = 1280
    height: int = 800
    elements: dict[str, tuple[int, int]] = field(default_factory=dict)
    timestamp: float = 0.0


@dataclass
class FakeAudioFrame:
    pcm: bytes = b""
    sample_rate: int = SAMPLE_RATE
    channels: int = 1


class _FakeTrack:
    kind = "unknown"

    def __init__(self, frames: list, delay_s: float = 0.0) -> None:
        self._frames = list(frames)
        self.delay_s = delay_s
        self.received = 0
        self.stopped = False

    async def recv(self):
        if self.delay_s > 0:
            await asyncio.sleep(self.delay_s)
        if not self._frames:
            raise StopAsyncIteration
        self.received += 1
        return self._frames.pop(0)

    def stop(self) -> None:
        self.stopped = True


class FakeVideoTrack(_FakeTrack):
    kind = "video"


class FakeAudioTrack(_FakeTrack):
    kind = "audio"


def _png_from_av_frame(raw) -> bytes | None:
    to_image = getattr(raw, "to_image", None)
    if to_image is None:
        return None
    try:
        img = to_image()
        buf = io.BytesIO()
        img.save(buf, format="PNG", compress_level=1)
        return buf.getvalue()
    except Exception:
        return None


def convert_video_frame(
    raw,
    *,
    frame_id: int,
    layout_version: int,
    timestamp: float,
    last_hash: str | None = None,
    last_grid: tuple[int, ...] = (),
) -> CapturedFrame:
    if isinstance(raw, CapturedFrame):
        return raw
    if isinstance(raw, Frame):
        return CapturedFrame(
            frame_id=raw.frame_id,
            layout_version=raw.layout_version,
            captured_at=raw.captured_at,
            image_png=raw.image_png,
            width=raw.width,
            height=raw.height,
            frame_hash=raw.frame_hash,
            diff_score=raw.diff_score,
            source=raw.source or "webrtc",
            elements=dict(raw.elements),
            grid_sig=raw.grid_sig,
        )
    if isinstance(raw, (bytes, bytearray)):
        png, width, height, elements = bytes(raw), 1280, 800, {}
    else:
        png = getattr(raw, "image_png", None) or _png_from_av_frame(raw)
        width = int(getattr(raw, "width", 1280) or 1280)
        height = int(getattr(raw, "height", 800) or 800)
        elements = dict(getattr(raw, "elements", {}) or {})
    if png:
        fhash, grid = signatures_from_png(png)
    else:
        fhash, grid = f"{layout_version:016x}", ()
    diff = compute_hybrid_diff(last_hash, fhash, last_grid, grid)
    return CapturedFrame(
        frame_id=frame_id,
        layout_version=layout_version,
        captured_at=timestamp,
        image_png=png,
        width=width,
        height=height,
        frame_hash=fhash,
        diff_score=diff,
        source="webrtc",
        elements=elements,
        grid_sig=grid,
    )


def _is_stream_ended_error(exc: BaseException) -> bool:
    return isinstance(exc, StopAsyncIteration) or type(exc).__name__ == "MediaStreamError"


def _pcm_from_audio_frame(raw) -> tuple[bytes, int, int]:
    if isinstance(raw, (bytes, bytearray)):
        return bytes(raw), SAMPLE_RATE, 1
    pcm = getattr(raw, "pcm", None)
    if pcm is not None:
        return (
            bytes(pcm),
            int(getattr(raw, "sample_rate", SAMPLE_RATE)),
            int(getattr(raw, "channels", 1)),
        )
    to_ndarray = getattr(raw, "to_ndarray", None)
    if to_ndarray is not None:
        import numpy as np

        arr = np.asarray(to_ndarray())
        if arr.dtype.kind == "f":
            arr_f = np.clip(arr, -1.0, 1.0)
        else:
            arr_f = arr.astype(np.float32) / 32768.0 if arr.dtype == np.int16 else arr.astype(np.float32)

        fmt = getattr(raw, "format", None)
        is_planar = getattr(fmt, "is_planar", None)
        layout = getattr(raw, "layout", None)
        layout_channels = getattr(layout, "channels", None)
        n_channels = len(layout_channels) if layout_channels else int(getattr(raw, "channels", 1) or 1)

        if arr_f.ndim == 2:
            if is_planar is True or (is_planar is None and arr_f.shape[0] > 1 and arr_f.shape[0] <= 8):
                # Planar layout: (channels, samples) -> average channels directly to mono.
                mono_f = arr_f.mean(axis=0)
                mono_i16 = (np.clip(mono_f, -1.0, 1.0) * 32767.0).astype(np.int16)
                return mono_i16.tobytes(), int(getattr(raw, "sample_rate", SAMPLE_RATE)), 1
            # Packed layout: (1, samples * channels)
            flat = arr_f.reshape(-1)
            packed_i16 = (np.clip(flat, -1.0, 1.0) * 32767.0).astype(np.int16)
            return packed_i16.tobytes(), int(getattr(raw, "sample_rate", SAMPLE_RATE)), max(1, n_channels)

        flat_i16 = (np.clip(arr_f.reshape(-1), -1.0, 1.0) * 32767.0).astype(np.int16)
        return flat_i16.tobytes(), int(getattr(raw, "sample_rate", SAMPLE_RATE)), max(1, n_channels)
    raise WebRTCUnavailable(f"Unsupported audio frame type: {type(raw)!r}")


def to_mono_16k(pcm: bytes, sample_rate: int, channels: int = 1) -> bytes:
    """Downmix and linearly resample int16 PCM to 16 kHz mono."""
    samples = array.array("h")
    samples.frombytes(pcm[: len(pcm) // 2 * 2])
    if channels > 1:
        mono = array.array(
            "h",
            (sum(samples[i : i + channels]) // channels for i in range(0, len(samples) - channels + 1, channels)),
        )
    else:
        mono = samples
    if sample_rate == SAMPLE_RATE or not mono:
        return mono.tobytes()
    ratio = SAMPLE_RATE / float(sample_rate)
    out_len = max(1, int(len(mono) * ratio))
    out = array.array("h")
    for i in range(out_len):
        pos = i / ratio
        lo = int(pos)
        hi = min(lo + 1, len(mono) - 1)
        frac = pos - lo
        out.append(int(mono[lo] * (1.0 - frac) + mono[hi] * frac))
    return out.tobytes()


class WebRTCFrameSink:
    """Pumps a WebRTC video track directly into a capacity-1 mailbox."""

    def __init__(self, track=None, mailbox: LatestFrameMailbox | None = None) -> None:
        self.track = track
        self.mailbox = mailbox or LatestFrameMailbox()
        self.latest: CapturedFrame | None = None
        self.frames_received = 0
        self._frame_seq = 0
        self._layout_version = 0
        self._last_hash: str | None = None
        self._last_grid: tuple[int, ...] = ()
        self._task: asyncio.Task | None = None

    def ingest(self, raw, timestamp: float | None = None) -> CapturedFrame:
        self._frame_seq += 1
        probe = convert_video_frame(
            raw,
            frame_id=self._frame_seq,
            layout_version=self._layout_version,
            timestamp=time.monotonic() if timestamp is None else timestamp,
            last_hash=self._last_hash,
            last_grid=self._last_grid,
        )
        if self._last_hash is None or probe.diff_score > 0.02:
            self._layout_version += 1
            probe = CapturedFrame(
                frame_id=probe.frame_id,
                layout_version=self._layout_version,
                captured_at=probe.captured_at,
                image_png=probe.image_png,
                width=probe.width,
                height=probe.height,
                frame_hash=probe.frame_hash,
                diff_score=probe.diff_score,
                source=probe.source,
                elements=probe.elements,
                grid_sig=probe.grid_sig,
            )
        self._last_hash = probe.frame_hash
        self._last_grid = probe.grid_sig
        self.latest = probe
        self.frames_received += 1
        self.mailbox.put(probe.to_frame())
        return probe

    async def pump(self, max_frames: int | None = None) -> int:
        if self.track is None:
            raise WebRTCUnavailable("No WebRTC video track attached.")
        count = 0
        while max_frames is None or count < max_frames:
            try:
                raw = await self.track.recv()
            except Exception as exc:
                if _is_stream_ended_error(exc):
                    break
                raise
            self.ingest(raw)
            count += 1
        return count

    def start(self) -> asyncio.Task:
        self._task = asyncio.create_task(self.pump())
        return self._task

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        stop_fn = getattr(self.track, "stop", None)
        if stop_fn is not None:
            stop_fn()

    def stats(self) -> dict:
        return {
            "frames_received": self.frames_received,
            "mailbox": self.mailbox.stats(),
            "latest_layout_version": self.latest.layout_version if self.latest else None,
        }


class WebRTCScreenSource(ScreenSource):
    """Adapts a remote WebRTC video track to VoxFrame's ScreenSource contract."""

    name = "webrtc"

    def __init__(self, track=None, mailbox: LatestFrameMailbox | None = None) -> None:
        self.sink = WebRTCFrameSink(track, mailbox)
        self.mailbox = self.sink.mailbox

    def attach(self, track) -> None:
        self.sink.track = track

    def start(self) -> asyncio.Task:
        return self.sink.start()

    async def stop(self) -> None:
        await self.sink.stop()

    def capture(self) -> CapturedFrame:
        if self.sink.latest is None:
            raise WebRTCUnavailable("No WebRTC video frame received yet.")
        return self.sink.latest


class WebRTCAudioMic(MicSource):
    """Adapts a remote WebRTC audio track to 16 kHz mono PCM chunks (bounded queue)."""

    name = "webrtc-audio"

    def __init__(self, track=None, max_queued_chunks: int = 32) -> None:
        self.track = track
        self.chunks_received = 0
        self.chunks_dropped = 0
        self._queue: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=max(4, max_queued_chunks))
        self._task: asyncio.Task | None = None

    def attach(self, track) -> None:
        self.track = track

    async def _pump(self) -> None:
        try:
            while True:
                raw = await self.track.recv()
                pcm, rate, channels = _pcm_from_audio_frame(raw)
                converted = to_mono_16k(pcm, rate, channels)
                self.chunks_received += 1
                if self._queue.full():
                    try:
                        self._queue.get_nowait()
                        self.chunks_dropped += 1
                    except asyncio.QueueEmpty:
                        pass
                self._queue.put_nowait(converted)
        except Exception as exc:
            if not _is_stream_ended_error(exc):
                raise
        finally:
            if self._queue.full():
                try:
                    self._queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            self._queue.put_nowait(None)

    async def chunks(self):
        if self.track is None:
            raise WebRTCUnavailable("No WebRTC audio track attached.")
        self._task = asyncio.create_task(self._pump())
        try:
            while True:
                item = await self._queue.get()
                if item is None:
                    return
                yield item
        finally:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)


def make_webrtc_asr(audio_track, provider: str = "vosk", **kwargs):
    if provider == "text":
        raise WebRTCUnavailable("Text ASR cannot consume a WebRTC audio track; choose vosk or whisper.")
    return make_asr(provider, mic=WebRTCAudioMic(audio_track), **kwargs)


class SignalingChannel(ABC):
    name: str = "abstract"

    @abstractmethod
    async def send(self, message: dict) -> None:
        raise NotImplementedError

    @abstractmethod
    async def recv(self) -> dict:
        raise NotImplementedError


class InMemorySignaling(SignalingChannel):
    name = "in-memory"

    def __init__(self, inbox: asyncio.Queue, outbox: asyncio.Queue) -> None:
        self._inbox = inbox
        self._outbox = outbox

    @classmethod
    def pair(cls) -> tuple[InMemorySignaling, InMemorySignaling]:
        a_to_b: asyncio.Queue = asyncio.Queue()
        b_to_a: asyncio.Queue = asyncio.Queue()
        return cls(b_to_a, a_to_b), cls(a_to_b, b_to_a)

    async def send(self, message: dict) -> None:
        await self._outbox.put(dict(message))

    async def recv(self) -> dict:
        return await self._inbox.get()


class FileSignaling(SignalingChannel):
    name = "file"

    def __init__(self, send_path: str, recv_path: str, poll_s: float = 0.15) -> None:
        self.send_path = send_path
        self.recv_path = recv_path
        self.poll_s = poll_s
        self._offset = 0
        self._buffer: list[dict] = []

    async def send(self, message: dict) -> None:
        def _write() -> None:
            with open(self.send_path, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(message) + "\n")

        await asyncio.to_thread(_write)

    async def recv(self) -> dict:
        while not self._buffer:
            def _read() -> list[dict]:
                if not os.path.exists(self.recv_path):
                    return []
                with open(self.recv_path, encoding="utf-8") as handle:
                    handle.seek(self._offset)
                    lines = handle.readlines()
                    self._offset = handle.tell()
                return [json.loads(line) for line in lines if line.strip()]

            self._buffer = await asyncio.to_thread(_read)
            if not self._buffer:
                await asyncio.sleep(self.poll_s)
        return self._buffer.pop(0)


class WebSocketSignaling(SignalingChannel):
    name = "websocket"

    def __init__(self, url: str, connect=None) -> None:
        self.url = url
        self._connect = connect
        self._ws = None

    async def _ensure(self):
        if self._ws is None:
            if self._connect is not None:
                self._ws = await self._connect(self.url)
            else:
                try:
                    import websockets
                except ImportError as exc:
                    raise WebRTCUnavailable("WebSocket signaling needs: pip install websockets") from exc
                self._ws = await websockets.connect(self.url)
        return self._ws

    async def send(self, message: dict) -> None:
        ws = await self._ensure()
        await ws.send(json.dumps(message))

    async def recv(self) -> dict:
        ws = await self._ensure()
        return json.loads(await ws.recv())


def make_signaling(kind: str = "loopback", *, send_path=None, recv_path=None, url=None):
    mode = (kind or "loopback").lower()
    if mode in ("loopback", "memory", "in-memory"):
        return InMemorySignaling.pair()
    if mode == "file":
        if not send_path or not recv_path:
            raise WebRTCUnavailable("File signaling requires --webrtc-send-file and --webrtc-recv-file.")
        return FileSignaling(send_path, recv_path)
    if mode in ("websocket", "ws"):
        if not url:
            raise WebRTCUnavailable("WebSocket signaling requires --webrtc-websocket-url.")
        return WebSocketSignaling(url)
    raise WebRTCUnavailable(f"Unknown signaling channel {kind!r}.")


class WebRTCPeer:
    """Lazy-imported `aiortc` peer wrapper (untested over NAT/WAN without aiortc)."""

    def __init__(
        self,
        signaling: SignalingChannel,
        screen_source: WebRTCScreenSource | None = None,
        audio_mic: WebRTCAudioMic | None = None,
    ) -> None:
        self._aiortc = ensure_aiortc()
        self.pc = self._aiortc.RTCPeerConnection()
        self.signaling = signaling
        self.screen_source = screen_source or WebRTCScreenSource()
        self.audio_mic = audio_mic or WebRTCAudioMic()
        self._tasks: list[asyncio.Task] = []

        @self.pc.on("track")
        def on_track(track) -> None:
            if track.kind == "video":
                self.screen_source.attach(track)
                self._tasks.append(self.screen_source.start())
            elif track.kind == "audio":
                self.audio_mic.attach(track)

    async def negotiate(self, role: str = "offerer") -> None:
        if role == "offerer":
            await self.pc.setLocalDescription(await self.pc.createOffer())
            await self.signaling.send({"type": "offer", "sdp": self.pc.localDescription.sdp})
            ans = await self.signaling.recv()
            await self.pc.setRemoteDescription(
                self._aiortc.RTCSessionDescription(sdp=ans["sdp"], type=ans["type"])
            )
        elif role == "answerer":
            offer = await self.signaling.recv()
            await self.pc.setRemoteDescription(
                self._aiortc.RTCSessionDescription(sdp=offer["sdp"], type=offer["type"])
            )
            await self.pc.setLocalDescription(await self.pc.createAnswer())
            await self.signaling.send({"type": "answer", "sdp": self.pc.localDescription.sdp})
        else:
            raise WebRTCUnavailable(f"Unknown role {role!r}")

    async def close(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await self.pc.close()


async def run_fake_webrtc_demo(frames: int = 30) -> dict:
    """Stdlib-only fake-track validation (explicitly NOT wire WebRTC)."""
    video = FakeVideoTrack([
        FakeVideoFrame(elements={"save": (700 + i, 600)}, timestamp=time.monotonic())
        for i in range(frames)
    ])
    source = WebRTCScreenSource(video)
    await source.sink.pump()
    audio = FakeAudioTrack([FakeAudioFrame(pcm=b"\x01\x00" * 1600) for _ in range(3)])
    mic = WebRTCAudioMic(audio)
    chunks = [chunk async for chunk in mic.chunks()]
    return {
        "mode": "fake_tracks_only_not_wire_webrtc",
        "video": source.sink.stats(),
        "audio_chunks_received": len(chunks),
    }
