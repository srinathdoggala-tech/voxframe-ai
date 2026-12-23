"""Streaming speech-recognition interface and bounded audio providers.

Every provider implements `async def stream() -> AsyncIterator[TranscriptEvent]`
and explicitly flags whether partials are true incremental streaming partials
(e.g., Vosk `KaldiRecognizer`) or growing-chunk re-transcriptions (Whisper).
`ChunkedASR` enforces a bounded rolling buffer with silence resets so long
sessions never grow audio memory or transcription latency without bound.
"""

from __future__ import annotations

import array
import asyncio
import http.client
import io
import json
import os
import sys
import time
import urllib.parse
import uuid
import wave
from abc import ABC, abstractmethod
from typing import AsyncIterator

from .types import TranscriptEvent

SAMPLE_RATE = 16000


class ASRUnavailable(RuntimeError):
    """Raised when a requested ASR backend or microphone source is unavailable."""


def pcm_to_wav(pcm: bytes, sample_rate: int = SAMPLE_RATE) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm)
    return buf.getvalue()


def wav_to_pcm(wav_bytes: bytes) -> tuple[bytes, int]:
    with wave.open(io.BytesIO(wav_bytes), "rb") as wav:
        return wav.readframes(wav.getnframes()), wav.getframerate()


def pcm_rms_int16(pcm: bytes) -> float:
    """Fast RMS amplitude [0..32768] for simple energy-based silence detection."""
    usable = len(pcm) // 2 * 2
    if usable <= 0:
        return 0.0
    samples = array.array("h")
    samples.frombytes(pcm[:usable])
    if not samples:
        return 0.0
    # Subsample slightly for very large buffers while staying accurate.
    step = max(1, len(samples) // 1024)
    total = 0
    count = 0
    for i in range(0, len(samples), step):
        val = samples[i]
        total += val * val
        count += 1
    return (total / max(1, count)) ** 0.5


class MicSource(ABC):
    name: str = "abstract"

    @abstractmethod
    async def chunks(self) -> AsyncIterator[bytes]:
        raise NotImplementedError
        yield b""  # pragma: no cover


class FakeMic(MicSource):
    """Deterministic PCM chunk source for tests and offline replay."""

    name = "fake"

    def __init__(self, chunks: list[bytes], delay_s: float = 0.0) -> None:
        self._chunks = list(chunks)
        self._delay_s = delay_s

    async def chunks(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            if self._delay_s > 0:
                await asyncio.sleep(self._delay_s)
            yield chunk


class SoundDeviceMic(MicSource):
    """16 kHz mono int16 PCM microphone stream via `sounddevice` (bounded queue)."""

    name = "sounddevice"

    def __init__(
        self,
        sample_rate: int = SAMPLE_RATE,
        chunk_seconds: float = 0.25,
        max_queued_chunks: int = 32,
    ) -> None:
        self.sample_rate = sample_rate
        self.chunk_frames = max(160, int(sample_rate * chunk_seconds))
        self.max_queued_chunks = max(4, max_queued_chunks)
        self.dropped_chunks = 0

    async def chunks(self) -> AsyncIterator[bytes]:
        try:
            import sounddevice as sd
        except ImportError as exc:
            raise ASRUnavailable(
                "Microphone capture requires sounddevice: pip install sounddevice "
                "(or pyaudio), or use --asr text / --audio-file."
            ) from exc

        queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=self.max_queued_chunks)
        loop = asyncio.get_running_loop()

        def _enqueue(data: bytes) -> None:
            if queue.full():
                try:
                    queue.get_nowait()
                    self.dropped_chunks += 1
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(data)
            except asyncio.QueueFull:
                self.dropped_chunks += 1

        def callback(indata, frames, time_info, status) -> None:
            del frames, time_info, status
            try:
                loop.call_soon_threadsafe(_enqueue, bytes(indata))
            except RuntimeError:
                pass

        stream = sd.RawInputStream(
            samplerate=self.sample_rate,
            channels=1,
            dtype="int16",
            blocksize=self.chunk_frames,
            callback=callback,
        )
        with stream:
            while True:
                yield await queue.get()


class PyAudioMic(MicSource):
    """Fallback 16 kHz mono int16 PCM microphone capture via `pyaudio`."""

    name = "pyaudio"

    def __init__(self, sample_rate: int = SAMPLE_RATE, chunk_seconds: float = 0.25) -> None:
        self.sample_rate = sample_rate
        self.chunk_frames = max(160, int(sample_rate * chunk_seconds))

    async def chunks(self) -> AsyncIterator[bytes]:
        try:
            import pyaudio
        except ImportError as exc:
            raise ASRUnavailable(
                "Microphone capture requires pyaudio: pip install pyaudio "
                "(or sounddevice), or use --asr text / --audio-file."
            ) from exc

        audio = pyaudio.PyAudio()
        stream = audio.open(
            format=pyaudio.paInt16,
            channels=1,
            rate=self.sample_rate,
            input=True,
            frames_per_buffer=self.chunk_frames,
        )
        try:
            while True:
                yield await asyncio.to_thread(stream.read, self.chunk_frames, False)
        finally:
            stream.stop_stream()
            stream.close()
            audio.terminate()


def make_mic() -> MicSource:
    try:
        import sounddevice  # noqa: F401
        return SoundDeviceMic()
    except ImportError:
        pass
    try:
        import pyaudio  # noqa: F401
        return PyAudioMic()
    except ImportError as exc:
        raise ASRUnavailable(
            "No microphone backend installed (sounddevice or pyaudio). "
            "Install one (`pip install sounddevice`) or use --asr text / --audio-file."
        ) from exc


class ASRProvider(ABC):
    name: str = "abstract"
    supports_true_partials: bool = False

    @abstractmethod
    async def stream(self) -> AsyncIterator[TranscriptEvent]:
        raise NotImplementedError
        yield TranscriptEvent("", True)  # pragma: no cover


class TextInputASR(ASRProvider):
    """Queue, file, list, or stdin transcript stream (always available).

    Lines ending in `...` emit a partial event; all others emit final events.
    """

    name = "text"
    supports_true_partials = True

    def __init__(
        self,
        lines: list[str] | None = None,
        path: str | None = None,
        queue: asyncio.Queue | None = None,
    ) -> None:
        self._lines = lines
        self._path = path
        self._queue = queue
        self._utt_seq = 0

    def _to_event(self, raw_line: str) -> TranscriptEvent | None:
        text = raw_line.strip()
        if not text:
            return None
        now = time.monotonic()
        if text.endswith("..."):
            return TranscriptEvent(
                text=text[:-3].strip(),
                is_final=False,
                confidence=0.70,
                provider=self.name,
                timestamp=now,
                utterance_id=f"text-{self._utt_seq}",
                is_true_streaming_partial=True,
            )
        event = TranscriptEvent(
            text=text,
            is_final=True,
            confidence=1.0,
            provider=self.name,
            timestamp=now,
            utterance_id=f"text-{self._utt_seq}",
            is_true_streaming_partial=True,
        )
        self._utt_seq += 1
        return event

    async def stream(self) -> AsyncIterator[TranscriptEvent]:
        if self._queue is not None:
            while True:
                item = await self._queue.get()
                if item is None:
                    return
                ev = self._to_event(str(item))
                if ev is not None:
                    yield ev
        if self._path and self._path != "-":
            with open(self._path, encoding="utf-8") as handle:
                lines = handle.read().splitlines()
            for line in lines:
                ev = self._to_event(line)
                if ev is not None:
                    yield ev
            return
        if self._lines is not None:
            for line in self._lines:
                ev = self._to_event(line)
                if ev is not None:
                    yield ev
            return
        while True:
            line = await asyncio.to_thread(sys.stdin.readline)
            if not line:
                return
            ev = self._to_event(line)
            if ev is not None:
                yield ev


class ChunkedASR(ASRProvider):
    """Bounded rolling-window ASR for chunk-based models (Whisper family).

    Prevents unbounded buffer growth by finalizing and flushing once silence
    persists for `silence_chunks` consecutive windows OR when buffered audio
    reaches `max_buffer_seconds`. Emits `is_true_streaming_partial=False` so
    callers know partials are chunked re-transcriptions.
    """

    name = "chunked"
    supports_true_partials = False

    def __init__(
        self,
        mic: MicSource | None = None,
        audio_path: str | None = None,
        chunk_seconds: float = 0.75,
        max_buffer_seconds: float = 8.0,
        silence_rms_threshold: float = 200.0,
        silence_chunks_to_finalize: int = 2,
        sample_rate: int = SAMPLE_RATE,
        enable_silence_reset: bool = True,
    ) -> None:
        self.mic = mic
        self.audio_path = audio_path
        self.sample_rate = sample_rate
        self.chunk_bytes = max(320, int(sample_rate * 2 * chunk_seconds))
        self.max_buffer_bytes = max(self.chunk_bytes, int(sample_rate * 2 * max_buffer_seconds))
        self.silence_rms_threshold = silence_rms_threshold
        self.silence_chunks_to_finalize = max(1, silence_chunks_to_finalize)
        self.enable_silence_reset = enable_silence_reset
        self.max_buffer_seen_bytes = 0
        self.utterance_resets = 0

    async def _audio_chunks(self) -> AsyncIterator[bytes]:
        if self.audio_path:
            with open(self.audio_path, "rb") as handle:
                data = handle.read()
            pcm, _ = wav_to_pcm(data) if data[:4] == b"RIFF" else (data, self.sample_rate)
            for idx in range(0, len(pcm), self.chunk_bytes):
                yield pcm[idx : idx + self.chunk_bytes]
            return
        mic = self.mic or make_mic()
        async for chunk in mic.chunks():
            yield chunk

    @abstractmethod
    async def transcribe(self, pcm: bytes) -> tuple[str, float]:
        raise NotImplementedError

    async def stream(self) -> AsyncIterator[TranscriptEvent]:
        buffer = bytearray()
        last_partial = ""
        silent_streak = 0
        utt_idx = 0

        async for chunk in self._audio_chunks():
            if not chunk:
                continue
            buffer.extend(chunk)
            if len(buffer) > self.max_buffer_bytes:
                # Retain the most recent max_buffer_bytes after finalizing.
                text, conf = await self.transcribe(bytes(buffer))
                text = text.strip()
                if text:
                    yield TranscriptEvent(
                        text=text,
                        is_final=True,
                        confidence=conf,
                        provider=self.name,
                        timestamp=time.monotonic(),
                        utterance_id=f"{self.name}-{utt_idx}",
                        is_true_streaming_partial=False,
                    )
                    utt_idx += 1
                buffer.clear()
                last_partial = ""
                silent_streak = 0
                self.utterance_resets += 1
                continue

            self.max_buffer_seen_bytes = max(self.max_buffer_seen_bytes, len(buffer))
            if len(buffer) < self.chunk_bytes:
                continue

            if self.enable_silence_reset and pcm_rms_int16(chunk) < self.silence_rms_threshold:
                silent_streak += 1
                if silent_streak >= self.silence_chunks_to_finalize and last_partial:
                    text, conf = await self.transcribe(bytes(buffer))
                    text = text.strip() or last_partial
                    yield TranscriptEvent(
                        text=text,
                        is_final=True,
                        confidence=conf,
                        provider=self.name,
                        timestamp=time.monotonic(),
                        utterance_id=f"{self.name}-{utt_idx}",
                        is_true_streaming_partial=False,
                    )
                    utt_idx += 1
                    buffer.clear()
                    last_partial = ""
                    silent_streak = 0
                    self.utterance_resets += 1
                    continue
            else:
                silent_streak = 0

            text, conf = await self.transcribe(bytes(buffer))
            text = text.strip()
            if text and text != last_partial:
                last_partial = text
                yield TranscriptEvent(
                    text=text,
                    is_final=False,
                    confidence=conf,
                    provider=self.name,
                    timestamp=time.monotonic(),
                    utterance_id=f"{self.name}-{utt_idx}",
                    is_true_streaming_partial=False,
                )

        if buffer:
            text, conf = await self.transcribe(bytes(buffer))
            text = text.strip()
            if text:
                yield TranscriptEvent(
                    text=text,
                    is_final=True,
                    confidence=conf,
                    provider=self.name,
                    timestamp=time.monotonic(),
                    utterance_id=f"{self.name}-{utt_idx}",
                    is_true_streaming_partial=False,
                )


class FasterWhisperASR(ChunkedASR):
    """Local `faster-whisper` provider (chunked re-transcriptions)."""

    name = "faster-whisper"

    def __init__(self, model_size: str | None = None, transcriber=None, **kwargs) -> None:
        super().__init__(**kwargs)
        self.model_size = model_size or os.environ.get("WHISPER_MODEL", "base")
        self._transcriber = transcriber
        self._model = None

    def _load(self):
        if self._model is None:
            try:
                from faster_whisper import WhisperModel
            except ImportError as exc:
                raise ASRUnavailable(
                    "faster-whisper not installed: pip install faster-whisper "
                    "(or use --asr vosk|openai-whisper|text)."
                ) from exc
            self._model = WhisperModel(self.model_size, device="auto", compute_type="int8")
        return self._model

    async def transcribe(self, pcm: bytes) -> tuple[str, float]:
        if self._transcriber is not None:
            result = self._transcriber(pcm)
            return result if isinstance(result, tuple) else (str(result), 0.85)
        model = await asyncio.to_thread(self._load)

        def _run() -> tuple[str, float]:
            samples = array.array("h")
            samples.frombytes(pcm[: len(pcm) // 2 * 2])
            floats = [s / 32768.0 for s in samples]
            try:
                import numpy as np

                audio = np.array(floats, dtype=np.float32)
            except ImportError:
                audio = floats
            segments, _ = model.transcribe(audio, language="en", beam_size=1)
            parts: list[str] = []
            logprobs: list[float] = []
            for seg in segments:
                parts.append(seg.text)
                logprobs.append(float(getattr(seg, "avg_logprob", -0.3)))
            conf = max(0.0, min(1.0, 1.0 + sum(logprobs) / len(logprobs))) if logprobs else 0.0
            return "".join(parts).strip(), conf

        return await asyncio.to_thread(_run)


class OpenAIWhisperASR(ChunkedASR):
    """OpenAI Whisper-compatible HTTP transcription API with keep-alive reuse."""

    name = "openai-whisper"

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        transport=None,
        **kwargs,
    ) -> None:
        super().__init__(**kwargs)
        self.api_key = api_key if api_key is not None else os.environ.get("OPENAI_API_KEY")
        if not self.api_key and transport is None:
            raise ASRUnavailable(
                "OPENAI_API_KEY not set for --asr openai-whisper; set it or use --asr text|vosk."
            )
        self.base_url = (
            base_url or os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1")
        ).rstrip("/")
        self.model = model or os.environ.get("WHISPER_API_MODEL", "whisper-1")
        self.transport = transport
        self._conn: http.client.HTTPConnection | None = None

    def _post(self, wav: bytes) -> dict:
        if self.transport is not None:
            return self.transport(self.base_url, self.api_key, self.model, wav)
        boundary = "----voxframe" + uuid.uuid4().hex
        parts = [
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"model\"\r\n\r\n{self.model}\r\n".encode(),
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"response_format\"\r\n\r\njson\r\n".encode(),
            (
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
                f"filename=\"chunk.wav\"\r\nContent-Type: audio/wav\r\n\r\n"
            ).encode()
            + wav
            + f"\r\n--{boundary}--\r\n".encode(),
        ]
        body = b"".join(parts)
        parsed = urllib.parse.urlsplit(f"{self.base_url}/audio/transcriptions")
        scheme = parsed.scheme or "https"
        host = parsed.hostname or ""
        port = parsed.port or (443 if scheme == "https" else 80)
        path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Content-Length": str(len(body)),
            "Connection": "keep-alive",
        }
        for attempt in range(2):
            if self._conn is None:
                cls = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
                self._conn = cls(host, port, timeout=30.0)
            try:
                self._conn.request("POST", path, body=body, headers=headers)
                resp = self._conn.getresponse()
                raw = resp.read()
                if resp.status >= 400:
                    raise ASRUnavailable(f"Whisper HTTP {resp.status}: {raw[:200]!r}")
                if resp.will_close:
                    self._conn.close()
                    self._conn = None
                return json.loads(raw.decode("utf-8"))
            except (http.client.RemoteDisconnected, ConnectionResetError, BrokenPipeError):
                try:
                    self._conn.close()
                except Exception:
                    pass
                self._conn = None
                if attempt == 1:
                    raise
        return {}

    async def transcribe(self, pcm: bytes) -> tuple[str, float]:
        result = await asyncio.to_thread(self._post, pcm_to_wav(pcm, self.sample_rate))
        return str(result.get("text", "")).strip(), 0.85


class VoskASR(ASRProvider):
    """Offline streaming ASR (`KaldiRecognizer`) emitting true incremental partials."""

    name = "vosk"
    supports_true_partials = True

    def __init__(
        self,
        mic: MicSource | None = None,
        audio_path: str | None = None,
        model_path: str | None = None,
        recognizer=None,
    ) -> None:
        self.mic = mic
        self.audio_path = audio_path
        self.model_path = model_path or os.environ.get("VOSK_MODEL_PATH")
        self._recognizer = recognizer

    def _load_recognizer(self):
        if self._recognizer is not None:
            return self._recognizer
        try:
            from vosk import KaldiRecognizer, Model
        except ImportError as exc:
            raise ASRUnavailable(
                "vosk not installed: pip install vosk, download a model, and set VOSK_MODEL_PATH."
            ) from exc
        if not self.model_path:
            raise ASRUnavailable("VOSK_MODEL_PATH is not set.")
        return KaldiRecognizer(Model(self.model_path), SAMPLE_RATE)

    async def stream(self) -> AsyncIterator[TranscriptEvent]:
        rec = await asyncio.to_thread(self._load_recognizer)
        if self.audio_path:
            with open(self.audio_path, "rb") as handle:
                data = handle.read()
            pcm, _ = wav_to_pcm(data) if data[:4] == b"RIFF" else (data, SAMPLE_RATE)
            source: MicSource = FakeMic([pcm[i : i + 8000] for i in range(0, len(pcm), 8000)])
        else:
            source = self.mic or make_mic()

        last_partial = ""
        utt_idx = 0
        async for chunk in source.chunks():
            if rec.AcceptWaveform(chunk):
                text = str(json.loads(rec.Result()).get("text", "")).strip()
                if text:
                    yield TranscriptEvent(
                        text=text,
                        is_final=True,
                        confidence=0.90,
                        provider=self.name,
                        timestamp=time.monotonic(),
                        utterance_id=f"vosk-{utt_idx}",
                        is_true_streaming_partial=True,
                    )
                    utt_idx += 1
                    last_partial = ""
            else:
                text = str(json.loads(rec.PartialResult()).get("partial", "")).strip()
                if text and text != last_partial:
                    last_partial = text
                    yield TranscriptEvent(
                        text=text,
                        is_final=False,
                        confidence=0.72,
                        provider=self.name,
                        timestamp=time.monotonic(),
                        utterance_id=f"vosk-{utt_idx}",
                        is_true_streaming_partial=True,
                    )
        tail = str(json.loads(rec.FinalResult()).get("text", "")).strip()
        if tail:
            yield TranscriptEvent(
                text=tail,
                is_final=True,
                confidence=0.90,
                provider=self.name,
                timestamp=time.monotonic(),
                utterance_id=f"vosk-{utt_idx}",
                is_true_streaming_partial=True,
            )


class SpeechRecognitionASR(ASRProvider):
    """SpeechRecognition library adapter (emits final transcripts only)."""

    name = "speechrecognition"
    supports_true_partials = False

    def __init__(self, engine: str = "google", recognizer=None, audio_path: str | None = None) -> None:
        self.engine = engine
        self._recognizer = recognizer
        self.audio_path = audio_path

    def _load(self):
        if self._recognizer is not None:
            return self._recognizer
        try:
            import speech_recognition as sr
        except ImportError as exc:
            raise ASRUnavailable(
                "SpeechRecognition not installed: pip install SpeechRecognition PyAudio."
            ) from exc
        return sr.Recognizer()

    def _recognize(self, recognizer, audio) -> str:
        method = {
            "vosk": "recognize_vosk",
            "google": "recognize_google",
            "sphinx": "recognize_sphinx",
        }.get(self.engine, "recognize_google")
        return str(getattr(recognizer, method)(audio))

    async def stream(self) -> AsyncIterator[TranscriptEvent]:
        rec = self._load()
        if self.audio_path:
            import speech_recognition as sr

            with sr.AudioFile(self.audio_path) as src:
                audio = rec.record(src)
            text = (await asyncio.to_thread(self._recognize, rec, audio)).strip()
            if text:
                yield TranscriptEvent(text, True, 0.85, self.name, time.monotonic(), "sr-0", False)
            return

        import speech_recognition as sr

        queue: asyncio.Queue[str] = asyncio.Queue(maxsize=32)
        loop = asyncio.get_running_loop()

        def cb(r, audio) -> None:
            try:
                text = self._recognize(r, audio).strip()
            except Exception:
                return
            if text:
                try:
                    loop.call_soon_threadsafe(queue.put_nowait, text)
                except Exception:
                    pass

        stop = rec.listen_in_background(sr.Microphone(), cb)
        utt_idx = 0
        try:
            while True:
                text = await queue.get()
                yield TranscriptEvent(
                    text, True, 0.85, self.name, time.monotonic(), f"sr-{utt_idx}", False
                )
                utt_idx += 1
        finally:
            stop(wait_for_stop=False)


def make_asr(
    provider: str = "text",
    *,
    mic: MicSource | None = None,
    audio_path: str | None = None,
    input_path: str | None = None,
    lines: list[str] | None = None,
    queue: asyncio.Queue | None = None,
) -> ASRProvider:
    kind = (provider or "text").strip().lower()
    if kind == "text":
        return TextInputASR(lines=lines, path=input_path, queue=queue)
    if kind in ("vosk",):
        return VoskASR(mic=mic, audio_path=audio_path)
    if kind in ("faster-whisper", "faster_whisper", "whisper-local"):
        return FasterWhisperASR(mic=mic, audio_path=audio_path)
    if kind in ("openai-whisper", "whisper-api", "whisper"):
        return OpenAIWhisperASR(mic=mic, audio_path=audio_path)
    if kind in ("speechrecognition", "speech-recognition", "sr"):
        return SpeechRecognitionASR(audio_path=audio_path)
    raise ASRUnavailable(
        f"Unknown ASR provider {provider!r} (text|vosk|faster-whisper|openai-whisper|speechrecognition)."
    )
