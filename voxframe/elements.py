"""Semantic element maps and identity verification for safe re-grounding.

A pixel hash alone cannot prove semantic element identity. Providers here
extract labelled bounding boxes from:
  - Windows native UI Automation (`WindowsUIAPowerShellProvider`, zero pip deps)
  - OS accessibility trees (`UITreeElementProvider`: pywinauto / atomacos / pyatspi)
  - OCR word boxes (`OCRElementProvider`: pytesseract / easyocr)
  - OpenCV template matching (`TemplateElementProvider`)
  - Synthetic / test element maps (`StaticElementMapProvider`)
"""

from __future__ import annotations

import atexit
import io
import json
import math
import os
import queue
import subprocess
import sys
import threading
from abc import ABC, abstractmethod

from .types import Action, Element, ElementMap, SemanticResult


class ElementProviderUnavailable(RuntimeError):
    """Raised when a semantic element backend is unavailable on this host."""


def semantic_revalidate(
    action: Action,
    fresh_frame,
    provider: ElementMapProvider | None,
    *,
    max_distance: float = 60.0,
    min_confidence: float = 0.35,
) -> SemanticResult:
    """Verify semantically that `action.target` still exists near (action.x, action.y)."""
    if provider is None:
        return SemanticResult(
            status="unavailable",
            method="none",
            limitation="no semantic element provider configured",
        )
    if not action.target or action.x is None or action.y is None:
        return SemanticResult(
            status="unavailable",
            method=getattr(provider, "name", "unknown"),
            limitation="action has no target label or coordinates",
        )
    try:
        elem_map = provider.element_map(fresh_frame)
    except ElementProviderUnavailable as exc:
        return SemanticResult(
            status="unavailable",
            method=getattr(provider, "name", "unknown"),
            limitation=str(exc),
        )
    except Exception as exc:
        return SemanticResult(
            status="unavailable",
            method=getattr(provider, "name", "unknown"),
            limitation=f"semantic provider error: {exc}",
        )

    found = elem_map.find(action.target)
    if found is None:
        return SemanticResult(
            status="mismatch",
            method=elem_map.source,
            reasons=("semantic_target_not_found",),
            limitation=f"{len(elem_map.elements)} elements scanned; none safely matched {action.target!r}",
        )
    dist = math.hypot(found.x - action.x, found.y - action.y)
    if found.confidence < min_confidence:
        return SemanticResult(
            status="mismatch",
            method=elem_map.source,
            confidence=found.confidence,
            reasons=("semantic_low_confidence",),
            found=found,
            distance=dist,
        )
    if dist > max_distance:
        return SemanticResult(
            status="mismatch",
            method=elem_map.source,
            confidence=found.confidence,
            reasons=("semantic_target_moved",),
            found=found,
            distance=dist,
        )
    return SemanticResult(
        status="verified",
        method=elem_map.source,
        confidence=found.confidence,
        found=found,
        distance=dist,
    )


class ElementMapProvider(ABC):
    name: str = "abstract"

    @abstractmethod
    def element_map(self, frame) -> ElementMap:
        raise NotImplementedError


class StaticElementMapProvider(ElementMapProvider):
    """Fixed or callable ElementMap for tests and synthetic UI scenes."""

    name = "static"

    def __init__(self, source) -> None:
        self._source = source

    def element_map(self, frame) -> ElementMap:
        raw = self._source(frame) if callable(self._source) else self._source
        if isinstance(raw, ElementMap):
            return raw
        if isinstance(raw, dict):
            elems = [
                Element(label=str(k), x=int(v[0]), y=int(v[1]), confidence=0.98, source="static")
                for k, v in raw.items()
            ]
        else:
            elems = list(raw)
        return ElementMap(
            elements=elems,
            source="static",
            frame_version=getattr(frame, "layout_version", None),
            frame_id=getattr(frame, "frame_id", None),
        )


class WindowsUIAPowerShellProvider(ElementMapProvider):
    """Zero-dependency Windows UI Automation walker using a persistent PowerShell host.

    Reuses one background PowerShell process over stdin/stdout so the .NET
    `UIAutomationClient` assembly is loaded ONCE instead of paying ~1.1s cold
    start per query. Walks the focused top-level window's Descendants so nested
    controls (buttons inside dialogs, panels, browsers) are grounded properly.
    Falls back to one clean restart if the worker dies or times out.
    """

    name = "win-uia"
    _END_MARKER = "__VOXFRAME_UIA_END__"
    _SERVER_SCRIPT = (
        "Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes; "
        "$walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker; "
        "$cond = [System.Windows.Automation.Condition]::TrueCondition; "
        "$root = [System.Windows.Automation.AutomationElement]::RootElement; "
        "while ($null -ne ($line = [Console]::In.ReadLine())) { "
        "  if ($line -eq 'EXIT') { break }; "
        "  $max = 120; "
        "  if ($line -match '^QUERY\\s+(\\d+)$') { $max = [int]$matches[1] }; "
        "  try { "
        "    $fg = [System.Windows.Automation.AutomationElement]::FocusedElement; "
        "    if ($null -eq $fg) { $fg = $root }; "
        "    $win = $fg; "
        "    while ($null -ne $win) { "
        "      $p = $walker.GetParent($win); "
        "      if ($null -eq $p -or $p -eq $root) { break }; "
        "      $win = $p "
        "    }; "
        "    $all = $win.FindAll([System.Windows.Automation.TreeScope]::Descendants, $cond); "
        "    $out = @(); "
        "    for ($i = 0; $i -lt $all.Count -and $out.Count -lt $max; $i++) { "
        "      $el = $all.Item($i); "
        "      $name = $el.Current.Name; "
        "      if ([string]::IsNullOrWhiteSpace($name)) { continue }; "
        "      $r = $el.Current.BoundingRectangle; "
        "      if ($r.IsEmpty -or $r.Width -le 0 -or $r.Height -le 0) { continue }; "
        "      if ([double]::IsInfinity($r.Left) -or [double]::IsNaN($r.Left)) { continue }; "
        "      $out += [pscustomobject]@{ "
        "        label = $name; "
        "        x = [int]($r.Left + $r.Width / 2); "
        "        y = [int]($r.Top + $r.Height / 2); "
        "        w = [int]$r.Width; "
        "        h = [int]$r.Height; "
        "        type = $el.Current.ControlType.ProgrammaticName "
        "      } "
        "    }; "
        "    $json = if ($out.Count -eq 0) { '[]' } else { $out | ConvertTo-Json -Compress }; "
        "    [Console]::Out.WriteLine($json); "
        "  } catch { "
        "    [Console]::Out.WriteLine('ERR:' + $_.Exception.Message.Replace(\"`n\", ' ')); "
        "  }; "
        "  [Console]::Out.WriteLine('__VOXFRAME_UIA_END__'); "
        "  [Console]::Out.Flush(); "
        "}"
    )

    def __init__(self, max_elements: int = 120, timeout_s: float = 4.0) -> None:
        self.max_elements = max(1, max_elements)
        self.timeout_s = timeout_s
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._lines: queue.Queue[str | None] | None = None
        self._reader: threading.Thread | None = None
        atexit.register(self.close)

    def _start_worker(self) -> None:
        proc = subprocess.Popen(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", self._SERVER_SCRIPT],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        lines: queue.Queue[str | None] = queue.Queue()

        def _pump() -> None:
            try:
                assert proc.stdout is not None
                for ln in proc.stdout:
                    lines.put(ln.rstrip("\r\n"))
            finally:
                lines.put(None)

        reader = threading.Thread(target=_pump, daemon=True)
        reader.start()
        self._proc = proc
        self._lines = lines
        self._reader = reader

    def close(self) -> None:
        with self._lock:
            self._kill_unlocked()

    def _kill_unlocked(self) -> None:
        proc = self._proc
        self._proc = None
        self._lines = None
        self._reader = None
        if proc is None:
            return
        try:
            if proc.poll() is None and proc.stdin is not None:
                try:
                    proc.stdin.write("EXIT\n")
                    proc.stdin.flush()
                except Exception:
                    pass
                try:
                    proc.wait(timeout=0.3)
                except Exception:
                    proc.kill()
        except Exception:
            pass

    def _query_raw(self) -> str:
        with self._lock:
            for attempt in range(2):
                try:
                    if self._proc is None or self._proc.poll() is not None or self._lines is None:
                        self._start_worker()
                    assert self._proc is not None and self._proc.stdin is not None and self._lines is not None
                    self._proc.stdin.write(f"QUERY {self.max_elements}\n")
                    self._proc.stdin.flush()
                    payload_lines: list[str] = []
                    while True:
                        try:
                            item = self._lines.get(timeout=self.timeout_s)
                        except queue.Empty as exc:
                            raise TimeoutError(f"Windows UIA query timed out after {self.timeout_s}s") from exc
                        if item is None:
                            raise RuntimeError("Windows UIA worker exited unexpectedly")
                        if item == self._END_MARKER:
                            break
                        payload_lines.append(item)
                    out = "\n".join(payload_lines).strip()
                    if out.startswith("ERR:"):
                        raise ElementProviderUnavailable(f"Windows UIA error: {out[4:].strip()[:200]}")
                    return out
                except ElementProviderUnavailable:
                    raise
                except Exception as exc:
                    self._kill_unlocked()
                    if attempt == 1:
                        raise ElementProviderUnavailable(f"Windows UIA query failed: {exc}") from exc
            raise ElementProviderUnavailable("Windows UIA query failed")

    def element_map(self, frame) -> ElementMap:
        if not sys.platform.startswith("win"):
            raise ElementProviderUnavailable("win-uia is only supported on Windows.")
        raw = self._query_raw()
        if not raw:
            return ElementMap(
                elements=[],
                source=self.name,
                frame_version=getattr(frame, "layout_version", None),
                frame_id=getattr(frame, "frame_id", None),
            )
        data = json.loads(raw)
        if isinstance(data, dict):
            data = [data]
        elems = [
            Element(
                label=str(item.get("label", "")),
                x=int(item["x"]),
                y=int(item["y"]),
                width=int(item.get("w", 0)),
                height=int(item.get("h", 0)),
                confidence=0.95,
                source=self.name,
                control_type=str(item.get("type", "")),
            )
            for item in data
            if item.get("label")
        ]
        return ElementMap(
            elements=elems,
            source=self.name,
            frame_version=getattr(frame, "layout_version", None),
            frame_id=getattr(frame, "frame_id", None),
        )


class UITreeElementProvider(ElementMapProvider):
    """Cross-platform accessibility tree provider (bounded traversal)."""

    name = "ui-tree"

    def __init__(self, tree_walker=None, max_elements: int = 300) -> None:
        self._walker = tree_walker
        self.max_elements = max(1, max_elements)

    def element_map(self, frame) -> ElementMap:
        if self._walker is not None:
            return ElementMap(
                elements=list(self._walker())[: self.max_elements],
                source=self.name,
                frame_version=getattr(frame, "layout_version", None),
                frame_id=getattr(frame, "frame_id", None),
            )
        if sys.platform.startswith("win"):
            try:
                elems = self._windows_pywinauto()
                src = "ui-tree"
            except ElementProviderUnavailable:
                return WindowsUIAPowerShellProvider(max_elements=self.max_elements).element_map(frame)
        elif sys.platform == "darwin":
            elems = self._macos()
            src = self.name
        else:
            elems = self._linux()
            src = self.name
        return ElementMap(
            elements=elems[: self.max_elements],
            source=src,
            frame_version=getattr(frame, "layout_version", None),
            frame_id=getattr(frame, "frame_id", None),
        )

    def _windows_pywinauto(self) -> list[Element]:
        try:
            from pywinauto import Desktop
        except ImportError as exc:
            raise ElementProviderUnavailable("pywinauto not installed: pip install pywinauto") from exc
        elems: list[Element] = []
        # Stop early as soon as max_elements is reached (bounded walk).
        for win in Desktop(backend="uia").windows():
            stack = [win]
            while stack and len(elems) < self.max_elements:
                ctrl = stack.pop()
                try:
                    rect = ctrl.rectangle()
                    label = ctrl.window_text()
                    if label and rect.width() > 0 and rect.height() > 0:
                        elems.append(
                            Element(
                                label=label,
                                x=(rect.left + rect.right) // 2,
                                y=(rect.top + rect.bottom) // 2,
                                width=rect.width(),
                                height=rect.height(),
                                confidence=0.95,
                                source="ui-tree",
                            )
                        )
                    stack.extend(ctrl.children()[:50])
                except Exception:
                    continue
            if len(elems) >= self.max_elements:
                break
        return elems

    def _macos(self) -> list[Element]:
        try:
            import atomacos
        except ImportError as exc:
            raise ElementProviderUnavailable("macOS UI-tree needs: pip install atomacos") from exc
        elems: list[Element] = []
        app = atomacos.getFrontmostApp()
        stack = [app] if app else []
        while stack and len(elems) < self.max_elements:
            node = stack.pop()
            try:
                label = node.AXTitle or node.AXDescription
                pos, size = node.AXPosition, node.AXSize
                if label and pos and size:
                    elems.append(
                        Element(
                            label=str(label),
                            x=int(pos[0] + size[0] / 2),
                            y=int(pos[1] + size[1] / 2),
                            width=int(size[0]),
                            height=int(size[1]),
                            confidence=0.95,
                            source="ui-tree",
                        )
                    )
                stack.extend(node.AXChildren or [])
            except Exception:
                continue
        return elems

    def _linux(self) -> list[Element]:
        try:
            import pyatspi
        except ImportError as exc:
            raise ElementProviderUnavailable("Linux UI-tree needs pyatspi.") from exc
        elems: list[Element] = []
        desktop = pyatspi.Registry.getDesktop(0)
        stack = [desktop]
        while stack and len(elems) < self.max_elements:
            node = stack.pop()
            try:
                label = node.name
                ext = node.queryComponent().getExtents(pyatspi.DESKTOP_COORDS)
                if label and ext and ext.width > 0:
                    elems.append(
                        Element(
                            label=str(label),
                            x=ext.x + ext.width // 2,
                            y=ext.y + ext.height // 2,
                            width=ext.width,
                            height=ext.height,
                            confidence=0.95,
                            source="ui-tree",
                        )
                    )
                stack.extend(node[i] for i in range(node.childCount))
            except Exception:
                continue
        return elems


class OCRElementProvider(ElementMapProvider):
    """OCR word-box provider supporting pytesseract and easyocr."""

    name = "ocr"

    def __init__(self, backend: str = "auto", min_confidence: float = 0.35, ocr_module=None) -> None:
        self.backend = backend
        self.min_confidence = min_confidence
        self._module = ocr_module

    def _load(self):
        if self._module is not None:
            return (self.backend if self.backend != "auto" else "pytesseract"), self._module
        if self.backend in ("auto", "pytesseract"):
            try:
                import pytesseract
                return "pytesseract", pytesseract
            except ImportError:
                if self.backend == "pytesseract":
                    raise ElementProviderUnavailable(
                        "pytesseract not installed: pip install pytesseract (+ tesseract-ocr binary)."
                    )
        if self.backend in ("auto", "easyocr"):
            try:
                import easyocr
                return "easyocr", easyocr
            except ImportError:
                pass
        raise ElementProviderUnavailable(
            "No OCR backend installed: pip install pytesseract (+ tesseract-ocr) or easyocr."
        )

    def element_map(self, frame) -> ElementMap:
        png = getattr(frame, "image_png", None)
        if not png:
            raise ElementProviderUnavailable("OCR requires PNG image bytes on frame.")
        backend, mod = self._load()
        if backend == "pytesseract":
            elems = self._from_tesseract(mod, png)
        else:
            elems = self._from_easyocr(mod, png)
        return ElementMap(
            elements=elems,
            source="ocr",
            frame_version=getattr(frame, "layout_version", None),
            frame_id=getattr(frame, "frame_id", None),
        )

    def _from_tesseract(self, pytesseract, png: bytes) -> list[Element]:
        try:
            from PIL import Image
        except ImportError as exc:
            raise ElementProviderUnavailable("OCR requires Pillow.") from exc
        with Image.open(io.BytesIO(png)) as img:
            data = pytesseract.image_to_data(img, output_type=pytesseract.Output.DICT)
        elems: list[Element] = []
        for i, text in enumerate(data.get("text", [])):
            cleaned = str(text).strip()
            if not cleaned:
                continue
            try:
                conf = float(data["conf"][i]) / 100.0
                left, top = int(data["left"][i]), int(data["top"][i])
                w, h = int(data["width"][i]), int(data["height"][i])
            except (KeyError, IndexError, TypeError, ValueError):
                continue
            if conf < self.min_confidence:
                continue
            elems.append(Element(cleaned, left + w // 2, top + h // 2, w, h, conf, "ocr"))
        return elems

    def _from_easyocr(self, easyocr, png: bytes) -> list[Element]:
        reader = getattr(self, "_reader", None)
        if reader is None:
            reader = self._reader = easyocr.Reader(["en"], gpu=False, verbose=False)
        elems: list[Element] = []
        for bbox, text, conf in reader.readtext(png):
            cleaned = str(text).strip()
            if not cleaned or float(conf) < self.min_confidence:
                continue
            xs = [p[0] for p in bbox]
            ys = [p[1] for p in bbox]
            elems.append(
                Element(
                    cleaned,
                    int(sum(xs) / len(xs)),
                    int(sum(ys) / len(ys)),
                    int(max(xs) - min(xs)),
                    int(max(ys) - min(ys)),
                    float(conf),
                    "ocr",
                )
            )
        return elems


class TemplateElementProvider(ElementMapProvider):
    """OpenCV template matching for icon-only UI controls."""

    name = "template"

    def __init__(self, template_dir: str, threshold: float = 0.85, cv2_module=None) -> None:
        self.template_dir = template_dir
        self.threshold = threshold
        self._cv2 = cv2_module

    def element_map(self, frame) -> ElementMap:
        png = getattr(frame, "image_png", None)
        if not png:
            raise ElementProviderUnavailable("Template matching requires PNG image bytes.")
        cv2 = self._cv2
        if cv2 is None:
            try:
                import cv2 as _cv2
                cv2 = _cv2
            except ImportError as exc:
                raise ElementProviderUnavailable("Template matching needs: pip install opencv-python") from exc
        if not os.path.isdir(self.template_dir):
            raise ElementProviderUnavailable(f"Template directory not found: {self.template_dir}")
        import numpy as np

        screen = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_GRAYSCALE)
        elems: list[Element] = []
        for fname in sorted(os.listdir(self.template_dir)):
            if not fname.lower().endswith((".png", ".jpg")):
                continue
            tpl = cv2.imread(os.path.join(self.template_dir, fname), cv2.IMREAD_GRAYSCALE)
            if tpl is None or tpl.shape[0] > screen.shape[0] or tpl.shape[1] > screen.shape[1]:
                continue
            res = cv2.matchTemplate(screen, tpl, cv2.TM_CCOEFF_NORMED)
            _, best, _, loc = cv2.minMaxLoc(res)
            if best >= self.threshold:
                h, w = tpl.shape
                label = os.path.splitext(fname)[0]
                elems.append(Element(label, loc[0] + w // 2, loc[1] + h // 2, w, h, float(best), "template"))
        return ElementMap(
            elements=elems,
            source="template",
            frame_version=getattr(frame, "layout_version", None),
            frame_id=getattr(frame, "frame_id", None),
        )


class ChainedElementProvider(ElementMapProvider):
    """Tries semantic providers in priority order; returns first usable map."""

    name = "auto"

    def __init__(self, providers: list[ElementMapProvider]) -> None:
        self.providers = providers

    def element_map(self, frame) -> ElementMap:
        errors: list[str] = []
        for prov in self.providers:
            try:
                return prov.element_map(frame)
            except ElementProviderUnavailable as exc:
                errors.append(f"{prov.name}: {exc}")
        raise ElementProviderUnavailable("No semantic provider available (" + "; ".join(errors) + ")")


def make_element_provider(kind: str = "none", template_dir: str | None = None) -> ElementMapProvider | None:
    mode = (kind or "none").strip().lower()
    if mode == "none":
        return None
    if mode == "win-uia":
        return WindowsUIAPowerShellProvider()
    if mode in ("ui-tree", "uitree", "accessibility"):
        return UITreeElementProvider()
    if mode == "ocr":
        return OCRElementProvider()
    if mode == "template":
        if not template_dir:
            raise ElementProviderUnavailable("--element-provider template requires --template-dir.")
        return TemplateElementProvider(template_dir)
    if mode == "auto":
        providers: list[ElementMapProvider] = [UITreeElementProvider(), OCRElementProvider()]
        if template_dir:
            providers.append(TemplateElementProvider(template_dir))
        return ChainedElementProvider(providers)
    raise ValueError(f"Unknown element provider {kind!r} (none|win-uia|ui-tree|ocr|template|auto).")
