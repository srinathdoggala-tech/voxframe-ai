# Third-Party Notices & Attribution

## Upstream Reference Repository (Not Redistributed)

This workspace was initialized from a local clone/download of:

- **Repository:** `https://github.com/minowau/scogo-computer-use-agent`
- **Attributed Author:** Jaswant Prabhas Jupalli (IIIT Bangalore, Integrated M.Tech CSE) — `github.com/minowau`
- **Challenge Reference:** Scogo AI Internship Challenge (public LinkedIn announcement referenced in upstream README)
- **License Found:** **None.** No `LICENSE` file or explicit reuse/redistribution permission was found in the repository files on disk or via web search.

### How It Was Handled

- The upstream files (`scogo_agent/`, `demo.py`, `benchmark.py`, `tests/`, starter `results.json`, `chart.svg`, `sensitivity.svg`, `requirements-optional.txt`) were treated strictly as a **technical reference** during the initial audit.
- Original author attribution was **not** removed from those reference files.
- **VoxFrame AI (`voxframe/`, `voxframe_demo.py`, `voxframe_benchmark.py`, `tests_voxframe/`) is a clean, original implementation** written from scratch with redesigned types, concurrency controls, intent/cancel semantics, safe action policy, hybrid frame differencing, bounded ASR, hardened streaming model client, privacy-safe synthetic UI benchmarking, and isolated benchmark harnesses.
- The upstream reference files are listed in `.gitignore` so they are **not** committed or redistributed without explicit written permission or an applicable license from the original author.

## Third-Party Open-Source Dependencies

VoxFrame AI's core simulation, concurrency loops, unit tests, and default HTTP streaming client use the **Python 3.11+ Standard Library** (PSF License).

Optional / development packages used in this environment:

| Package | Purpose | License |
|---|---|---|
| `Pillow` | Screen capture fallback (`ImageGrab`), image decoding, region verification, synthetic UI PNG generation | HPND / MIT-CMU |
| `httpx` | Optional persistent HTTP streaming transport | BSD-3-Clause |
| `websockets` | Optional WebSocket signaling client | BSD-3-Clause |
| `matplotlib` | Benchmark chart generation (PNG/SVG) | PSF-based |
| `python-docx` | Generation of `CHALLENGES_AND_SOLUTIONS.docx` | MIT |
| `numpy` | Optional numeric utilities / image diff acceleration | BSD-3-Clause |
| `pytest` / `ruff` | Development testing and linting | MIT |
| `mss`, `pyautogui`, `pywinauto`, `pytesseract`, `easyocr`, `opencv-python`, `faster-whisper`, `vosk`, `SpeechRecognition`, `sounddevice`, `pyaudio`, `aiortc` | Optional real-mode backends (not installed in default stdlib setup; consult each package's upstream license before bundling) | Various |
