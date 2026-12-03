"""Opening the native model picker never invokes a model or external authentication."""

import tkinter as tk
from types import SimpleNamespace

import pytest

from nonsul_review.grading import chatgpt_auth as auth
from nonsul_review.grading import chatgpt_plan_ui as ui


def test_connected_model_selection_and_parent_grab(tmp_path, monkeypatch):
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display required")
    try:
        root.withdraw()
        path, _, _ = auth.registrations(tmp_path)
        session = auth.Session(
            "client",
            "sub",
            "Sample",
            {
                "scope": auth.DIRECT,
                "token_type": "Bearer",
                "expires_in": 100,
                "access_token": "test",
            },
        )
        auth.remember(path, "client", "sub", "Sample")
        session.catalog = {"old": "Older model", "gpt-6.2-sol": "Sol"}
        monkeypatch.setattr(ui, "registrations", lambda *args: auth.registrations(tmp_path))
        received = []
        desk = SimpleNamespace(
            root=root,
            busy=False,
            status=tk.StringVar(root),
            chatgpt_plan_sessions={"client": session},
            chatgpt_plan_session=session,
        )
        parent = tk.Toplevel(root)
        parent.grab_set()
        w = ui.with_chatgpt_plan(desk, parent, received.append)

        def widgets(win):
            for child in win.winfo_children():
                yield child
                yield from widgets(child)

        pickers = [c for c in widgets(w) if c.winfo_class() == "TCombobox"]
        assert pickers[-1].get().endswith("gpt-6.2-sol")
        pickers[-1].current(0)
        next(
            c
            for c in widgets(w)
            if c.winfo_class() == "TButton" and c.cget("text") == "선택한 모델 사용"
        ).invoke()
        assert (
            received[0].model == "old"
            and desk.chatgpt_plan_model == "old"
            and parent.grab_current() == parent
        )
        # Reopening the same local account preserves the explicit older model.
        reopened = ui.with_chatgpt_plan(desk, parent, received.append)
        picker = [c for c in widgets(reopened) if c.winfo_class() == "TCombobox"][-1]
        assert picker.get().endswith(" · old")
        reopened.destroy()
        session.catalog = {"remaining": "Only model"}
        changed = ui.with_chatgpt_plan(desk, parent, received.append)
        picker = [c for c in widgets(changed) if c.winfo_class() == "TCombobox"][-1]
        assert not picker.get()
        next(
            c
            for c in widgets(changed)
            if c.winfo_class() == "TButton" and c.cget("text") == "선택한 모델 사용"
        ).invoke()
        assert len(received) == 1 and changed.winfo_exists()
    finally:
        root.destroy()
