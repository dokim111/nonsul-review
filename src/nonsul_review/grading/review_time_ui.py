"""Tk controls for timing review of the currently displayed answer and feedback route."""

from __future__ import annotations

import sqlite3
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .review_time import ReviewClock


class ReviewTimeBar(ttk.Frame):
    def __init__(self, parent, *, storage, case_key, route):
        super().__init__(parent)
        self.clock = ReviewClock(storage)
        self.top = self.winfo_toplevel()
        self.text = tk.StringVar(self)
        ttk.Label(self, textvariable=self.text).pack(side="left", padx=(0, 8))
        self.toggle = ttk.Button(self, command=self._toggle)
        self.toggle.pack(side="left")
        ttk.Button(self, text="검수시간 CSV", command=self._export).pack(side="left", padx=3)
        self.set_context(case_key, route)
        self.bindings = []
        self.focus_check = None
        for pattern in ("<KeyPress>", "<ButtonPress>", "<MouseWheel>", "<Motion>"):
            self.bindings.append((pattern, self.top.bind(pattern, self._activity, add="+")))
        self.bindings.append(("<FocusOut>", self.top.bind("<FocusOut>", self._left, add="+")))
        self.bindings.append(("<Unmap>", self.top.bind("<Unmap>", self._unmapped, add="+")))
        self.bind("<Destroy>", self._destroyed, add="+")
        self.callback = self.after(2000, self._tick)

    def _activity(self, _event):
        self.clock.activity()

    def _left(self, _event):
        # Moving from one editor to another in the same window is still review.
        if self.focus_check is None:
            self.focus_check = self.after_idle(self._check_focus)

    def _unmapped(self, event):
        if event.widget == self.top and self.clock.running:
            self.clock.pause()
            self._sync()

    def _check_focus(self):
        self.focus_check = None
        focused = self.top.focus_displayof()
        if self.clock.running and (focused is None or focused.winfo_toplevel() != self.top):
            self.clock.pause()
            self._sync()

    def _tick(self):
        self.clock.heartbeat()
        self._sync()
        self.callback = self.after(2000, self._tick)

    def _sync(self):
        row = self.clock.record()
        human = "미측정" if row["human"] is None else f"{row['human']:.0f}초"
        machine = "미측정" if row["machine"] is None else f"{row['machine']:.1f}초"
        state = " · 반환 가능" if row["ready"] else ""
        self.text.set(f"강사 {human}  ·  모델 {machine}{state}")
        label = "검수 시작" if row["human"] is None else "검수 재개"
        self.toggle.configure(
            text="일시정지" if self.clock.running else label,
            state="disabled" if self.clock.busy or row["ready"] else "normal",
        )

    def _toggle(self):
        try:
            if self.clock.running:
                self.clock.pause()
            else:
                self.clock.start()
            self._sync()
        except (ValueError, sqlite3.Error) as exc:
            messagebox.showerror("측정 상태", str(exc), parent=self)

    def _export(self):
        # The file chooser and file operation are outside active review.
        self.clock.pause()
        self._sync()
        path = filedialog.asksaveasfilename(
            parent=self,
            defaultextension=".csv",
            initialfile="익명_검수시간.csv",
            filetypes=[("CSV", "*.csv")],
        )
        if path:
            try:
                self.clock.export(path)
            except (OSError, ValueError, sqlite3.Error) as exc:
                messagebox.showerror("저장 실패", str(exc), parent=self)

    def set_context(self, case_key, route, *, revision="", machine_seconds=None):
        self.clock.set_context(case_key, route, revision=revision, machine_seconds=machine_seconds)
        self._sync()

    def set_busy(self, busy):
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
            for pattern, binding in self.bindings:
                self.top.unbind(pattern, binding)
            self.clock.close()
