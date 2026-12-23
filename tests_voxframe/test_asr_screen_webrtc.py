"""Tests for ASR bounded windowing, hybrid screen diff, elements, synthetic UI, and WebRTC."""

from __future__ import annotations

import asyncio
import io
import json
import os
import tempfile
import unittest

from voxframe.asr import (
    ASRUnavailable,
    ChunkedASR,
    FakeMic,
    FasterWhisperASR,
    OpenAIWhisperASR,
    TextInputASR,
    VoskASR,
    make_asr,
    pcm_rms_int16,
    pcm_to_wav,
    wav_to_pcm,
)
from voxframe.elements import (
    Element,
    OCRElementProvider,
    TemplateElementProvider,
    UITreeElementProvider,
    make_element_provider,
    semantic_revalidate,
)
from voxframe.screen import (
    RealScreenSource,
    ScreenCaptureUnavailable,
    average_hash,
    compute_hybrid_diff,
    hash_distance,
    signatures_from_png,
)
from voxframe.synthetic_ui import render_synthetic_scene
from voxframe.types import Action, CapturedFrame
from voxframe.webrtc import (
    FakeAudioFrame,
    FakeAudioTrack,
    FakeVideoFrame,
    FakeVideoTrack,
    FileSignaling,
    InMemorySignaling,
    WebRTCScreenSource,
    WebRTCUnavailable,
    WebSocketSignaling,
    ensure_aiortc,
    make_signaling,
    make_webrtc_asr,
    run_fake_webrtc_demo,
    to_mono_16k,
)


class TestASRBoundedAndProviders(unittest.TestCase):
    def test_chunked_asr_bounded_buffer_and_silence_reset(self):
        loud = (b"\x00\x20" * 8000)   # 0.5s loud int16 PCM
        quiet = (b"\x00\x00" * 8000)  # 0.5s silence

        class DummyChunked(ChunkedASR):
            name = "dummy-chunked"

            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.seen_lens = []

            async def transcribe(self, pcm: bytes):
                self.seen_lens.append(len(pcm))
                return "click save", 0.85

        prov = DummyChunked(
            mic=FakeMic([loud, loud, quiet, quiet, loud, loud]),
            chunk_seconds=0.5,
            max_buffer_seconds=1.5,
            silence_chunks_to_finalize=2,
        )

        async def collect():
            return [e async for e in prov.stream()]

        events = asyncio.run(collect())
        self.assertGreaterEqual(prov.utterance_resets, 1)
        self.assertLessEqual(prov.max_buffer_seen_bytes, prov.max_buffer_bytes)
        self.assertTrue(all(not e.is_true_streaming_partial for e in events))
        self.assertGreater(pcm_rms_int16(loud), pcm_rms_int16(quiet))

    def test_vosk_true_streaming_partials_and_whisper_wrappers(self):
        class FakeRec:
            def __init__(self):
                self.n = 0

            def AcceptWaveform(self, chunk):
                del chunk
                self.n += 1
                return self.n >= 2

            def PartialResult(self):
                return json.dumps({"partial": "click sa"})

            def Result(self):
                return json.dumps({"text": "click save"})

            def FinalResult(self):
                return json.dumps({"text": ""})

        vosk = VoskASR(mic=FakeMic([b"\x00" * 160, b"\x00" * 160]), recognizer=FakeRec())
        events = asyncio.run(_collect(vosk))
        self.assertEqual([(e.text, e.is_final, e.is_true_streaming_partial) for e in events], [
            ("click sa", False, True),
            ("click save", True, True),
        ])

        fw = FasterWhisperASR(mic=FakeMic([b"\x01\x00" * 12000]), chunk_seconds=0.5, transcriber=lambda _p: ("open settings", 0.88))
        fevents = asyncio.run(_collect(fw))
        self.assertEqual(fevents[-1].text, "open settings")
        self.assertFalse(fevents[-1].is_true_streaming_partial)

        seen = {}
        oai = OpenAIWhisperASR(
            api_key="test",
            mic=FakeMic([b"\x01\x00" * 12000]),
            chunk_seconds=0.5,
            transport=lambda u, k, m, wav: (seen.update(hdr=wav[:4]) or {"text": "click submit"}),
        )
        oevents = asyncio.run(_collect(oai))
        self.assertEqual(oevents[-1].text, "click submit")
        self.assertEqual(seen["hdr"], b"RIFF")

    def test_text_asr_wav_and_errors(self):
        events = asyncio.run(_collect(TextInputASR(lines=["click Subm...", "click Submit", ""])))
        self.assertEqual([(e.text, e.is_final) for e in events], [("click Subm", False), ("click Submit", True)])
        pcm = b"\x01\x00\x02\x00" * 100
        back, sr = wav_to_pcm(pcm_to_wav(pcm))
        self.assertEqual((back, sr), (pcm, 16000))
        with self.assertRaises(ASRUnavailable):
            make_asr("nonexistent")


async def _collect(provider):
    return [e async for e in provider.stream()]


class TestHybridDiffAndSyntheticUI(unittest.TestCase):
    def test_hybrid_diff_detects_localized_shift_and_synthetic_scene_hits(self):
        s1 = render_synthetic_scene("base")
        s2 = render_synthetic_scene("shift", shift_submit=(-200, -40))
        h1, g1 = signatures_from_png(s1.png_bytes)
        h2, g2 = signatures_from_png(s2.png_bytes)
        diff = compute_hybrid_diff(h1, h2, g1, g2)
        self.assertGreater(diff, 0.02)
        self.assertEqual(compute_hybrid_diff(h1, h1, g1, g1), 0.0)
        self.assertEqual(hash_distance(average_hash([128] * 64), average_hash([128] * 64)), 0.0)

        sx, sy = s2.elements["submit"]
        self.assertTrue(s2.is_hit("submit", sx, sy))
        self.assertFalse(s1.is_hit("submit", sx, sy))

    def test_real_screen_source_probe_local_only(self):
        try:
            src = RealScreenSource(cache_last_png=True, encode_png=False)
            cap = src.capture()
            self.assertGreater(cap.width, 0)
            self.assertGreater(cap.height, 0)
            self.assertGreaterEqual(cap.capture_ms, 0.0)
            src.close()
        except ScreenCaptureUnavailable:
            self.skipTest("No desktop capture backend available on host")


class TestElementProviders(unittest.TestCase):
    def test_ocr_ui_tree_and_template_unavailable(self):
        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGB", (320, 200), (255, 255, 255)).save(buf, format="PNG")
        shot = CapturedFrame(1, 1, 0.0, buf.getvalue(), 320, 200, "0" * 16, 1.0, "test")

        class FakeTess:
            class Output:
                DICT = "dict"

            @staticmethod
            def image_to_data(_img, output_type=None):
                del output_type
                return {
                    "text": ["Save", "noise"],
                    "conf": [95, 10],
                    "left": [100, 0],
                    "top": [40, 0],
                    "width": [60, 10],
                    "height": [24, 10],
                }

        ocr = OCRElementProvider(ocr_module=FakeTess)
        res = semantic_revalidate(Action("a1", 1, "click", "save", 130, 52), shot, ocr)
        self.assertEqual(res.status, "verified")

        tree = UITreeElementProvider(tree_walker=lambda: [Element("Save", 130, 52, source="ui-tree")])
        self.assertEqual(tree.element_map(shot).find("save").x, 130)

        self.assertIsNone(make_element_provider("none"))
        with self.assertRaises(Exception):
            make_element_provider("template")
        tpl = TemplateElementProvider(template_dir="missing_dir_xyz")
        with self.assertRaises(Exception):
            tpl.element_map(shot)


class TestWebRTCAdapters(unittest.TestCase):
    def test_video_backpressure_and_audio_resample(self):
        async def run():
            track = FakeVideoTrack([FakeVideoFrame(elements={"save": (i, 100)}) for i in range(30)])
            src = WebRTCScreenSource(track)
            n = await src.sink.pump()
            self.assertEqual(n, 30)
            self.assertEqual(src.mailbox.dropped_count, 29)
            self.assertEqual(src.capture().elements["save"], (29, 100))

            stereo_8k = b"".join(int(v).to_bytes(2, "little", signed=True) for _ in range(8000) for v in (500, 1500))
            out = to_mono_16k(stereo_8k, 8000, channels=2)
            self.assertEqual(len(out), 32000)

            demo = await run_fake_webrtc_demo(frames=20)
            self.assertEqual(demo["mode"], "fake_tracks_only_not_wire_webrtc")
            self.assertEqual(demo["video"]["mailbox"]["dropped_count"], 19)

        asyncio.run(run())

    def test_signaling_and_missing_aiortc(self):
        async def run():
            a, b = InMemorySignaling.pair()
            await a.send({"type": "offer", "sdp": "o1"})
            self.assertEqual((await b.recv())["sdp"], "o1")

            with tempfile.TemporaryDirectory() as tmp:
                fa = FileSignaling(os.path.join(tmp, "a.jsonl"), os.path.join(tmp, "b.jsonl"), poll_s=0.01)
                fb = FileSignaling(os.path.join(tmp, "b.jsonl"), os.path.join(tmp, "a.jsonl"), poll_s=0.01)
                await fa.send({"type": "offer", "sdp": "f1"})
                self.assertEqual((await asyncio.wait_for(fb.recv(), 2.0))["sdp"], "f1")

            class FakeWS:
                async def send(self, _d):
                    pass

                async def recv(self):
                    return json.dumps({"type": "answer", "sdp": "w1"})

            async def _conn(_url):
                return FakeWS()

            ws = WebSocketSignaling("ws://example.invalid", connect=_conn)
            self.assertEqual((await ws.recv())["sdp"], "w1")

        asyncio.run(run())
        with self.assertRaises(WebRTCUnavailable):
            ensure_aiortc(importer=lambda _n: (_ for _ in ()).throw(ImportError("missing")))
        with self.assertRaises(WebRTCUnavailable):
            make_signaling("invalid")
        with self.assertRaises(WebRTCUnavailable):
            make_webrtc_asr(FakeAudioTrack([FakeAudioFrame(b"")]), provider="text")

    def test_webrtc_media_stream_error_and_planar_stereo_downmix(self):
        import array
        import numpy as np
        from voxframe.webrtc import WebRTCAudioMic, _pcm_from_audio_frame

        class MediaStreamError(Exception):
            pass

        class EndingVideoTrack:
            kind = "video"

            def __init__(self):
                self.n = 0

            async def recv(self):
                self.n += 1
                if self.n == 1:
                    return FakeVideoFrame(elements={"save": (10, 20)})
                raise MediaStreamError("ended")

        class EndingAudioTrack:
            kind = "audio"

            def __init__(self):
                self.n = 0

            async def recv(self):
                self.n += 1
                if self.n == 1:
                    return FakeAudioFrame(pcm=b"\x01\x00" * 160)
                raise MediaStreamError("ended")

        class PlanarAVFrame:
            sample_rate = 16000

            class format:
                is_planar = True

            class layout:
                channels = [0, 1]

            def to_ndarray(self):
                left = np.full(100, 0.5, dtype=np.float32)
                right = np.full(100, -0.5, dtype=np.float32)
                return np.stack([left, right], axis=0)

        pcm, sr, ch = _pcm_from_audio_frame(PlanarAVFrame())
        self.assertEqual((sr, ch), (16000, 1))
        samples = array.array("h")
        samples.frombytes(pcm)
        self.assertEqual(len(samples), 100)
        self.assertTrue(all(abs(s) <= 1 for s in samples))

        async def run():
            vs = WebRTCScreenSource(EndingVideoTrack())
            self.assertEqual(await vs.sink.pump(), 1)
            mic = WebRTCAudioMic(EndingAudioTrack())
            chunks = [c async for c in mic.chunks()]
            self.assertEqual(len(chunks), 1)

        asyncio.run(run())


class TestPersistentUIAProvider(unittest.TestCase):
    def test_persistent_uia_reuses_worker_and_restarts_after_exit(self):
        import io as _io
        import time as _time
        from unittest import mock
        from voxframe.elements import WindowsUIAPowerShellProvider

        spawned: list = []

        class FakeStdin:
            def __init__(self, stdout_ref):
                self.stdout_ref = stdout_ref
                self.commands: list[str] = []

            def write(self, data: str):
                self.commands.append(data)
                if data.startswith("QUERY"):
                    idx = len(spawned)
                    self.stdout_ref.write(
                        f'[{{"label":"Save-{idx}","x":100,"y":50,"w":60,"h":24,"type":"Button"}}]\n'
                        "__VOXFRAME_UIA_END__\n"
                    )
                return len(data)

            def flush(self):
                pass

        class FakeStdout:
            def __init__(self):
                self._q: list[str] = []
                self._closed = False

            def write(self, text: str):
                self._q.extend(text.splitlines(keepends=True))

            def __iter__(self):
                return self

            def __next__(self):
                while not self._q and not self._closed:
                    _time.sleep(0.005)
                if not self._q:
                    raise StopIteration
                return self._q.pop(0)

        class FakeProc:
            def __init__(self):
                self.stdout = FakeStdout()
                self.stdin = FakeStdin(self.stdout)
                self.stderr = _io.StringIO()
                self._dead = False

            def poll(self):
                return 1 if self._dead else None

            def wait(self, timeout=None):
                del timeout
                self._dead = True
                self.stdout._closed = True
                return 0

            def kill(self):
                self._dead = True
                self.stdout._closed = True

        def fake_popen(*_args, **_kwargs):
            p = FakeProc()
            spawned.append(p)
            return p

        prov = WindowsUIAPowerShellProvider(max_elements=20, timeout_s=1.0)
        try:
            with mock.patch("voxframe.elements.sys.platform", "win32"):
                with mock.patch("voxframe.elements.subprocess.Popen", side_effect=fake_popen):
                    m1 = prov.element_map(None)
                    m2 = prov.element_map(None)
                    self.assertEqual(len(spawned), 1)
                    self.assertEqual(m1.elements[0].label, "Save-1")
                    self.assertEqual(m2.elements[0].label, "Save-1")
                    spawned[0]._dead = True
                    m3 = prov.element_map(None)
                    self.assertEqual(len(spawned), 2)
                    self.assertEqual(m3.elements[0].label, "Save-2")
        finally:
            prov.close()


if __name__ == "__main__":
    unittest.main()
