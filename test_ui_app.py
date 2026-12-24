#!/usr/bin/env python3
"""Synthetic test UI application for VoxFrame AI physical execution verification.

This creates a harmless local Tkinter window with clearly identifiable buttons
(Save, Submit, Cancel, Settings) for safe physical click testing.

Prints each button's screen coordinates at startup so a caller can drive
`pyautogui.click(x, y)` against them and verify real OS input landed.
"""

from __future__ import annotations

import sys
import time
import json
from pathlib import Path
import tkinter as tk


class TestUIApp:
    """Safe synthetic UI with known button positions for execution testing."""

    def __init__(self) -> None:
        self.root = tk.Tk()
        self.root.title("VoxFrame Test Console - Safe Test Application")
        self.root.geometry("1024x640")
        self.root.resizable(False, False)
        self.root.attributes("-topmost", True)

        self.click_log: list[dict] = []
        self.element_positions: dict[str, tuple[int, int]] = {}

        self._build_ui()
        self._record_positions()

    def _build_ui(self) -> None:
        # Top bar
        top_bar = tk.Frame(self.root, bg="#182234", height=64)
        top_bar.pack(fill=tk.X)
        top_bar.pack_propagate(False)
        tk.Label(
            top_bar, text="VoxFrame Test Console", fg="white", bg="#182234",
            font=("Segoe UI", 16, "bold")
        ).pack(side=tk.LEFT, padx=28, pady=18)

        # Main dialog panel
        panel = tk.Frame(self.root, bg="white", bd=2, relief=tk.SOLID)
        panel.place(x=140, y=160, width=744, height=390)

        tk.Label(
            panel, text="Document Preferences", fg="#0f172a", bg="white",
            font=("Segoe UI", 20, "bold")
        ).place(x=45, y=35)

        tk.Label(
            panel, text="Choose an action below to verify multimodal grounding.",
            fg="#475569", bg="white", font=("Segoe UI", 11)
        ).place(x=45, y=85)

        # Buttons with known labels and positions
        buttons = [
            ("Settings", 560, 14, 120, 36, "#334155", "white"),
            ("Profile", 690, 14, 120, 36, "#2563eb", "white"),
            ("Cancel", 70, 280, 135, 50, "#e2e8f0", "#0f172a"),
            ("Save", 300, 280, 135, 50, "#16a34a", "white"),
            ("Submit", 530, 280, 135, 50, "#2563eb", "white"),
        ]

        for label, x, y, w, h, bg, fg in buttons:
            btn = tk.Button(
                panel, text=label, bg=bg, fg=fg, font=("Segoe UI", 14, "bold"),
                bd=0, activebackground=bg, activeforeground=fg,
                command=lambda lbl=label: self._on_click(lbl)
            )
            btn.place(x=x, y=y, width=w, height=h)

        # Status label
        self.status_var = tk.StringVar(value="Ready - Click buttons to test")
        status_label = tk.Label(
            self.root, textvariable=self.status_var, fg="#475569", bg="#f2f5f9",
            font=("Consolas", 10), anchor="w"
        )
        status_label.pack(side=tk.BOTTOM, fill=tk.X, padx=10, pady=10)

    def _record_positions(self) -> None:
        """Record the exact center coordinates of each button in screen space."""
        self.root.update_idletasks()
        for child in self.root.winfo_children():
            if isinstance(child, tk.Frame):
                for btn in child.winfo_children():
                    if isinstance(btn, tk.Button):
                        label = btn.cget("text")
                        # Get absolute screen coordinates
                        x = self.root.winfo_rootx() + child.winfo_x() + btn.winfo_x() + btn.winfo_width() // 2
                        y = self.root.winfo_rooty() + child.winfo_y() + btn.winfo_y() + btn.winfo_height() // 2
                        self.element_positions[label.lower()] = (x, y)

        # Also record top bar buttons
        for child in self.root.winfo_children():
            if isinstance(child, tk.Frame) and child.cget("bg") == "#182234":
                for btn in child.winfo_children():
                    if isinstance(btn, tk.Button):
                        label = btn.cget("text")
                        x = self.root.winfo_rootx() + child.winfo_x() + btn.winfo_x() + btn.winfo_width() // 2
                        y = self.root.winfo_rooty() + child.winfo_y() + btn.winfo_y() + btn.winfo_height() // 2
                        self.element_positions[label.lower()] = (x, y)

        print("=== Test UI Element Positions (screen coordinates) ===")
        for label, (x, y) in self.element_positions.items():
            print(f"  {label}: ({x}, {y})")
        print("========================================================", flush=True)

    def _on_click(self, label: str) -> None:
        self.click_log.append({
            "label": label,
            "time": time.time(),
            "expected_pos": self.element_positions.get(label.lower()),
        })
        self.status_var.set(f"Clicked: {label} at {self.element_positions.get(label.lower())}")
        print(f"[UI] Click recorded: {label} at {self.element_positions.get(label.lower())}", flush=True)
        try:
            Path("click_log.json").write_text(json.dumps(self.click_log, indent=2), encoding="utf-8")
        except Exception:
            pass

    def get_positions(self) -> dict[str, tuple[int, int]]:
        return dict(self.element_positions)

    def get_click_log(self) -> list[dict]:
        return list(self.click_log)

    def run(self) -> None:
        print("Test UI running. Close window to exit.", flush=True)
        self.root.mainloop()


def main() -> int:
    app = TestUIApp()
    app.run()
    print("\n=== Click Log ===")
    for entry in app.get_click_log():
        print(f"  {entry['label']} @ {entry['expected_pos']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
