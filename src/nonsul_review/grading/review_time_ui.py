"""Tk controls for timing review of the currently displayed answer and feedback route."""

from __future__ import annotations

import sqlite3
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from weakref import WeakSet

from .review_time import ReviewClock


class ReviewTimeBar(ttk.Frame):
    """Keep all measurement opt-in, including creation of the local time log."""

    def __init__(self, parent, *, storage, case_key, route, workflow_key=""):
        super().__init__(parent)
        self.storage = Path(storage)
        self.workflow_key = workflow_key
        self.context = {"case_key": case_key, "route": route}
        self.active = None
        self.busy = False
        self.sources = WeakSet()
        self.entry = ttk.Button(self, text="검수시간 측정", command=self.enable)
        self.entry.pack(side="left")
        self.history = ttk.Button(self, text="검수시간 CSV", command=self.export_history)
        self.disable_button = ttk.Button(self, text="측정 끄기", command=self.disable)
        if self.storage.is_file():
            self.history.pack(side="left", padx=3)

    @property
    def enabled(self):
        return self.active is not None

    @property
    def clock(self):
        return self.active.clock if self.enabled else None

    @property
    def is_returnable(self):
        return self.enabled and bool(self.clock.record()["ready"])

    def enable(self):
        if self.enabled or self.busy:
            return
        try:
            self.active = _ActiveTimeBar(
                self, storage=self.storage, workflow_key=self.workflow_key, **self.context
            )
            self.active.pack(side="left")
            for window in self.sources:
                if window.winfo_exists():
                    self.active.include_window(window)
            if not self.is_returnable:
                self.clock.start()
            self.active._sync()
        except (OSError, ValueError, sqlite3.Error) as exc:
            if self.active is not None:
                self.active.destroy()
                self.active = None
            messagebox.showerror("검수시간 측정", str(exc), parent=self)
            return
        self.entry.pack_forget()
        self.history.pack_forget()
        self.disable_button.pack(side="left", padx=3)

    def disable(self):
        if not self.enabled:
            return
        self.clock.opt_out()
        self.active.destroy()
        self.active = None
        self.disable_button.pack_forget()
        self.entry.pack(side="left")
        self.history.pack(side="left", padx=3)

    def pause(self):
        if self.enabled:
            self.clock.pause()
            self.active._sync()

    def include_window(self, window):
        self.sources.add(window)
        if self.enabled:
            self.active.include_window(window)

    def set_context(
        self, case_key, route, *, revision="", machine_seconds=None, machine_revision=None
    ):
        self.context = dict(
            case_key=case_key,
            route=route,
            revision=revision,
            machine_seconds=machine_seconds,
            machine_revision=machine_revision,
        )
        if self.enabled:
            self.active.set_context(**self.context)

    def set_busy(self, busy):
        self.busy = busy
        self.entry.configure(state="disabled" if busy else "normal")
        if self.enabled:
            self.active.set_busy(busy)

    def mark_returnable(self, *, teacher_edited=None):
        if self.enabled:
            self.active.mark_returnable(teacher_edited=teacher_edited)

    def export_history(self):
        path = filedialog.asksaveasfilename(
            parent=self,
            defaultextension=".csv",
            initialfile="익명_검수시간.csv",
            filetypes=[("CSV", "*.csv")],
        )
        if path:
            try:
                ReviewClock.export_existing(self.storage, path)
            except (OSError, ValueError, sqlite3.Error) as exc:
                messagebox.showerror("저장 실패", str(exc), parent=self)


class _ActiveTimeBar(ttk.Frame):
    def __init__(self, parent, *, storage, case_key, route, workflow_key="", **context):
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
        self.set_context(case_key, route, **context)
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

    def mark_returnable(self, *, teacher_edited=None):
        self.clock.mark_returnable(teacher_edited=teacher_edited)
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
