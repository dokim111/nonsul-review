"""Tk controls for timing review of the currently displayed answer and feedback route."""

from __future__ import annotations

import sqlite3
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .review_time import ReviewClock


class ReviewTimeBar(ttk.Frame):
    def __init__(self, parent, *, storage, case_key, route, workflow_key=""):
        super().__init__(parent)
        self.clock = ReviewClock(storage, workflow_key=workflow_key)
        self.top = self.winfo_toplevel()
        self.text = tk.StringVar(self)
        ttk.Label(self, textvariable=self.text).pack(side="left", padx=(0, 8))
        self.toggle = ttk.Button(self, command=self._toggle)
        self.toggle.pack(side="left")
        self.reading = tk.BooleanVar(self)
        self.read_option = ttk.Checkbutton(
            self, text="읽기 중", variable=self.reading, command=self._reading
        )
        self.read_option.pack(side="left", padx=3)
        ttk.Button(self, text="검수시간 CSV", command=self._export).pack(side="left", padx=3)
        self.set_context(case_key, route)
        self.bindings = {}
        self.focus_check = None
        self.include_window(self.top)
        self.bind("<Destroy>", self._destroyed, add="+")
        self.callback = self.after(2000, self._tick)

    def include_window(self, window):
        """Count interaction with a source-reading window for this same answer."""
        if window in self.bindings:
            return
        bindings = []
        self.bindings[window] = bindings
        for pattern in ("<KeyPress>", "<ButtonPress>", "<MouseWheel>", "<Motion>"):
            bindings.append((pattern, window.bind(pattern, self._activity, add="+")))
        bindings.append(("<FocusIn>", window.bind("<FocusIn>", self._left, add="+")))
        bindings.append(("<FocusOut>", window.bind("<FocusOut>", self._left, add="+")))
        bindings.append(("<Unmap>", window.bind("<Unmap>", self._unmapped, add="+")))
        bindings.append(("<Map>", window.bind("<Map>", self._left, add="+")))
        if window != self.top:

            def remove(event):
                if event.widget == window:
                    self.bindings.pop(window, None)
                    self._left(event)

            bindings.append(("<Destroy>", window.bind("<Destroy>", remove, add="+")))

    def _visible_review_window(self, widget):
        if widget is None:
            return None
        try:
            window = widget.winfo_toplevel()
            if (
                window in self.bindings
                and window.winfo_viewable()
                and window.state() not in ("withdrawn", "iconic")
            ):
                return window
        except (tk.TclError, KeyError):
            pass  # A native dialog or a window being destroyed need not have a Tk widget.
        return None

    def _refresh_foreground(self, *, excluding=None):
        # On Win32 focus_displayof can still name the last widget in a hidden window.
        try:
            focused = self._visible_review_window(self.top.focus_displayof())
        except (tk.TclError, KeyError):
            focused = None
        if focused == excluding:
            focused = None
        self.clock.set_foreground(focused is not None)
        return focused

    def _activity(self, event):
        focused = self._refresh_foreground()
        if focused is not None and focused == self._visible_review_window(event.widget):
            self.clock.activity()

    def _left(self, _event):
        if self.focus_check is None:
            self.focus_check = self.after_idle(self._check_focus)

    def _unmapped(self, event):
        if event.widget in self.bindings:
            self._refresh_foreground(excluding=event.widget)
            self._sync()

    def _check_focus(self):
        self.focus_check = None
        self._refresh_foreground()
        self._sync()

    def _tick(self):
        self._refresh_foreground()
        self.clock.heartbeat()
        self._sync()
        self.callback = self.after(2000, self._tick)

    def _sync(self):
        row = self.clock.record()
        human = "미측정" if row["human"] is None else f"{row['human']:.0f}초"
        machine = "미측정" if row["machine"] is None else f"{row['machine']:.1f}초"
        state = " · 반환 가능" if row["ready"] else ""
        cumulative = self.clock.total()
        total = "미측정" if cumulative is None else f"{cumulative:.0f}초"
        self.text.set(f"현재 판 {human} · 누적 {total} · 모델 {machine}{state}")
        self.reading.set(self.clock.reading)
        self.read_option.configure(state="normal" if self.clock.running else "disabled")
        label = "검수 시작" if row["human"] is None else "검수 재개"
        self.toggle.configure(
            text=("일시정지" if self.clock.running else "자동 재개 끄기")
            if self.clock.armed
            else label,
            state="disabled"
            if (row["ready"] or self.clock.busy) and not self.clock.armed
            else "normal",
        )

    def _reading(self):
        self.clock.set_reading(self.reading.get())
        self._sync()

    def _toggle(self):
        try:
            if self.clock.armed:
                self.clock.pause()
            else:
                self.clock.start()
            self._sync()
        except (ValueError, sqlite3.Error) as exc:
            messagebox.showerror("측정 상태", str(exc), parent=self)

    def _export(self):
        # The file chooser and file operation are outside active review.
        self.clock.set_foreground(False)
        self._sync()
        path = filedialog.asksaveasfilename(
            parent=self,
            defaultextension=".csv",
            initialfile="익명_검수시간.csv",
            filetypes=[("CSV", "*.csv")],
        )
        self._refresh_foreground()
        self._sync()
        if path:
            try:
                self.clock.export(path)
            except (OSError, ValueError, sqlite3.Error) as exc:
                messagebox.showerror("저장 실패", str(exc), parent=self)

    def set_context(
        self, case_key, route, *, revision="", machine_seconds=None, machine_revision=None
    ):
        self.clock.set_context(
            case_key,
            route,
            revision=revision,
            machine_seconds=machine_seconds,
            machine_revision=machine_revision,
        )
        self._sync()

    def set_busy(self, busy):
        if not busy and self.clock.busy:
            self._refresh_foreground()
        self.clock.set_busy(busy)
        self._sync()

    def mark_returnable(self):
        self.clock.mark_returnable()
        self._sync()

    def _destroyed(self, event):
        if event.widget == self:
            self.after_cancel(self.callback)
            if self.focus_check is not None:
                self.after_cancel(self.focus_check)
            for window, bindings in self.bindings.items():
                for pattern, binding in bindings:
                    window.unbind(pattern, binding)
            self.bindings.clear()
            self.clock.close()
