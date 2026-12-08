"""Exercise the review timing toolbar through its Tk controls."""

import pytest


def test_tk_toolbar_freezes_only_the_confirmed_result(tmp_path, monkeypatch):
    tk = pytest.importorskip("tkinter")
    from nonsul_review.grading.review_time_ui import ReviewTimeBar

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if "display" in str(exc).lower():
            pytest.skip(str(exc))
        raise
    try:
        path = tmp_path / "clock.db"
        shell = ReviewTimeBar(root, storage=path, case_key="example", route="sol")
        shell.pack()
        root.update()
        assert shell.clock is None and not path.exists()
        shell.entry.focus_force()
        root.update()
        shell.entry.invoke()
        bar = shell.active
        assert bar.clock.running and path.is_file()
        source = tk.Toplevel(root)
        bar.include_window(source)
        source.update()
        source.focus_force()
        root.update()
        assert bar.clock.running
        other = tk.Toplevel(root)
        other.update()
        other.focus_force()
        root.update()
        assert not bar.clock.running
        # Leave only the main review window eligible. Windows can legitimately
        # move focus to a second visible source window after the main one hides.
        source.destroy()
        other.destroy()
        bar.toggle.focus_force()
        root.update()
        assert bar.clock.running  # focus returned to the same armed task
        root.withdraw()
        root.update()
        assert not bar.clock.running
        # Simulate a late Win32 focus/mouse event targeting the withdrawn toplevel.
        with monkeypatch.context() as patch:
            from types import SimpleNamespace

            patch.setattr(root, "focus_displayof", lambda: bar.toggle)
            bar._refresh_foreground()
            bar._activity(SimpleNamespace(widget=bar.toggle))
            bar.set_busy(True)
            bar.set_busy(False)
            root.update_idletasks()
            assert not bar.clock.running
        root.deiconify()
        root.update()  # Map the native window before asking Windows to focus a child.
        bar.toggle.focus_force()
        root.update()
        assert bar.clock.running
        bar.set_busy(True)
        assert not bar.clock.running and bar.toggle.cget("text") == "자동 재개 끄기"
        bar.set_context("example", "sol-opus", revision="v2", machine_seconds=8)
        assert not bar.clock.running
        bar.set_busy(False)
        assert bar.clock.running
        bar.read_option.invoke()
        assert bar.clock.reading
        bar.mark_returnable()
        assert "반환 가능" in bar.text.get() and bar.toggle.instate(["disabled"])
        bar.set_context("example", "sol")
        assert bar.toggle.instate(["!disabled"])
    finally:
        root.destroy()


def test_never_opted_in_can_return_and_read_saved_csv_without_tracking(tmp_path, monkeypatch):
    tk = pytest.importorskip("tkinter")
    import csv
    import hashlib
    from tkinter import filedialog

    from nonsul_review.grading.review_time_ui import ReviewTimeBar

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if "display" in str(exc).lower():
            pytest.skip(str(exc))
        raise
    try:
        path = tmp_path / "not-created-yet" / "review.db"

        def open_bar():
            bar = ReviewTimeBar(root, storage=path, case_key="fiction", route="sol")
            bar.pack()
            root.update()
            return bar

        bar = open_bar()
        bar.set_context("fiction", "sol-opus", revision="v2", machine_seconds=40)
        bar.set_busy(True)
        bar.set_busy(False)
        bar.mark_returnable()
        bar.pause()
        assert not bar.enabled and not bar.is_returnable and not path.parent.exists()
        bar.destroy()
        bar = open_bar()
        assert not bar.enabled
        bar.entry.focus_force()
        bar.entry.invoke()
        assert bar.enabled and bar.clock.running
        bar.disable_button.invoke()
        assert not bar.enabled
        baseline = hashlib.sha256(path.read_bytes()).digest()
        bar.set_context("fiction", "sol-opus", revision="v2", machine_seconds=40)
        bar.mark_returnable()
        bar.destroy()
        bar = open_bar()
        assert not bar.enabled and bar.history.winfo_ismapped()
        dest = tmp_path / "history.csv"
        monkeypatch.setattr(filedialog, "asksaveasfilename", lambda **options: str(dest))
        bar.history.invoke()
        assert not bar.enabled and hashlib.sha256(path.read_bytes()).digest() == baseline
        with dest.open(encoding="utf-8-sig", newline="") as src:
            rows = list(csv.DictReader(src))
        assert len(rows) == 1 and rows[0]["반환 상태"] == "미확정" and rows[0]["경로"] == "sol"
        bar.set_context("fiction", "sol-opus", revision="v2", machine_seconds=40)
        bar.entry.invoke()
        bar.mark_returnable()
        bar.disable_button.invoke()
        bar.history.invoke()
        with dest.open(encoding="utf-8-sig", newline="") as src:
            final = next(r for r in csv.DictReader(src) if r["반환 상태"] == "반환 가능")
        assert "측정 끔 구간 제외" in final["누적 측정 범위"]
    finally:
        root.destroy()
