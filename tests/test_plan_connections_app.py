"""Exercise the public account UI without using real credentials or starting a provider."""

from types import SimpleNamespace

import pytest

from nonsul_review.grading import google_plan
from nonsul_review.grading.generation_preferences import HOST_SELECTION

tk = pytest.importorskip("tkinter")
from nonsul_review.grading import plan_connections_ui as ui  # noqa: E402


@pytest.fixture
def window():
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if "display" in str(exc).lower():
            pytest.skip(str(exc))
        raise
    try:
        yield root
    finally:
        root.destroy()


def child(widget, name):
    if widget.winfo_name() == name:
        return widget
    for w in widget.winfo_children():
        found = child(w, name)
        if found is not None:
            return found
    return None


def test_google_gates_requests_shows_actual_catalog_and_chooses_from_it(window, monkeypatch):
    class FakeSession:
        connected = False
        catalog = {"g-flash": "Short", "g-neon-only": "Neon"}
        current = "g-flash"
        supports_images = True

        def connect(self):
            self.connected = True

        def close(self):
            self.connected = False

    desk = SimpleNamespace(root=window, busy=False, status=tk.StringVar(window))
    desk.start = lambda _, provider, work, then: (
        then(work()) if provider is None else pytest.fail("unexpected API provider")
    )
    monkeypatch.setattr(google_plan, "GoogleSession", FakeSession)
    monkeypatch.setattr(google_plan, "discover", lambda: "/fake/agy")
    got = []
    win = ui.connect_plan(desk, window, "google-plan", got.append)
    assert child(win, "apply_google_plan").instate(["disabled"])
    child(win, "login_google_plan").invoke()
    assert list(child(win, "google_plan_models").cget("values")) == [
        "Short · g-flash",
        "Neon · g-neon-only",
    ]
    child(win, "apply_google_plan").invoke()
    assert got[0].model == "g-neon-only"
    assert ui.connected_plan(desk, "google-plan").session is got[0].session


def test_claude_config_then_session_and_manual_handoff_without_pasting_files(
    window, tmp_path, monkeypatch
):
    from nonsul_review.grading import claude_host

    desk = SimpleNamespace(root=window, busy=False, status=tk.StringVar(window))
    cfg = tmp_path / "settings.json"
    monkeypatch.setattr(ui.settings, "claude_config_path", lambda: cfg)
    monkeypatch.setattr(
        ui.settings, "claude_server_entry", lambda: {"command": "/test/tool", "args": []}
    )
    monkeypatch.setattr(ui.messagebox, "askokcancel", lambda *a, **k: False)
    monkeypatch.setattr(claude_host, "ClaudeHostSession", lambda: FakeHost())

    class FakeHost:
        closed = False
        prompt = "이 회차에서 확인된 자료를 처리하세요."

        def generator(self):
            return SimpleNamespace(model="Claude Desktop", session=self)

    got = []
    win = ui.connect_plan(desk, window, "claude-plan", got.append)
    selector = child(win, "claude_model")
    assert selector.get() == ui.CLAUDE_MODEL
    selector.set(HOST_SELECTION)
    child(win, "register_claude_tool").invoke()
    assert not cfg.is_file() and child(win, "apply_claude_plan").instate(["disabled"])
    monkeypatch.setattr(ui.messagebox, "askokcancel", lambda *a, **k: True)
    child(win, "register_claude_tool").invoke()
    assert cfg.is_file()
    child(win, "apply_claude_plan").invoke()
    session = got[0].session
    assert desk.claude_plan_model == session.preferred_model == HOST_SELECTION
    assert ui.connected_plan(desk, "claude-plan").session is session
    panel = ui.show_claude_handoff(desk, window, session)
    assert ui.show_claude_handoff(desk, window, session) is panel
    child(panel, "copy_start").invoke()
    assert window.clipboard_get() == session.prompt
    session.closed = True
    assert ui.connected_plan(desk, "claude-plan") is None
    assert ui.show_claude_handoff(desk, window, session) is None
    assert not panel.winfo_exists()
