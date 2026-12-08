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
        bar = ReviewTimeBar(root, storage=tmp_path / "clock.db", case_key="example", route="sol")
        bar.pack()
        root.update()
        assert "미측정" in bar.text.get()
        bar.toggle.focus_force()
        root.update()
        bar.toggle.invoke()
        assert bar.clock.running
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
