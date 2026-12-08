"""Launch from the desktop using real route adapters and only local synthetic responses."""

import io
import json
import time
from types import SimpleNamespace

import pytest

tk = pytest.importorskip("tkinter")

from nonsul_review.grading import (  # noqa: E402
    app,
    chatgpt_plan,
    claude_host,
    plan_connections_ui,
    single_generation_ui,
)
from nonsul_review.grading import feedback_workflow_ui as ui  # noqa: E402
from nonsul_review.grading.common import digest  # noqa: E402


@pytest.fixture
def desk(tmp_path, monkeypatch):
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if "display" in str(exc).lower():
            pytest.skip(str(exc))
        raise
    root.withdraw()
    desk = app.GradingDesk(root)
    desk.review_time_storage = tmp_path / "review.sqlite"
    monkeypatch.setattr(ui.messagebox, "askyesno", lambda *a, **k: True)
    monkeypatch.setattr(desk, "accounts", lambda *a, **k: pytest.fail("API key dialog"))
    desk.load_demo()
    try:
        yield desk
    finally:
        root.destroy()


def reply(data):
    bid, text = next(iter(data["answer_blocks"].items()))
    initial = data["stage"] == 1
    return {
        "request_id": data["request_id"],
        "action": "draft" if initial else "keep",
        "reason": "식의 조건과 단위를 확인했습니다.",
        "instructor_review": False,
        "instructor_reason": "",
        "comments": [
            {"criterion_id": "R1", "block_id": bid, "quote": text[:5], "text": "식을 검산하세요."}
        ]
        if initial
        else [],
    }


def select(win, route, model=None):
    win.selector.choice.set(next(k for k, v in single_generation_ui.ROUTES.items() if v == route))
    if model:
        win.model.set(model)
    win.launch_stage()


def finish(desk):
    until = time.monotonic() + 5
    while desk.busy and time.monotonic() < until:
        desk.root.update()
        time.sleep(0.01)
    assert not desk.busy


def install_chatgpt(desk, monkeypatch):
    calls = []
    desk.chatgpt_plan_session = SimpleNamespace(
        access="offline", catalog={"selected-sol": "Sol"}, bearer=lambda: "synthetic"
    )
    desk.chatgpt_plan_model = "selected-sol"

    def http(request):
        assert request.get_header("Authorization") == "Bearer synthetic"
        data = json.loads(json.loads(request.data)["input"][0]["content"][0]["text"])
        calls.append(data["stage"])
        response = {
            "status": "completed",
            "model": "wire-sol",
            "output": [{"content": [{"type": "output_text", "text": json.dumps(reply(data))}]}],
        }
        event = {"type": "response.completed", "response": response}
        return io.BytesIO(("data: " + json.dumps(event) + "\n\n").encode())

    monkeypatch.setattr(chatgpt_plan, "http", http)
    return calls


def finish_claude(desk, session):
    task = json.loads(claude_host.next_item(session.code, root=session.root)[0]["text"])
    response = reply(task["input"])
    claude_host.submit(session.code, task["task_id"], task["claim"], response, root=session.root)
    finish(desk)
    assert session.closed
    assert plan_connections_ui.connected_plan(desk, "claude-plan") is None


def find_button(widget, name):
    if widget.winfo_name() == name:
        return widget
    for child in widget.winfo_children():
        found = find_button(child, name)
        if found is not None:
            return found
    return None


def test_claude_reopens_new_handoff_after_chatgpt_review_without_api(desk, tmp_path, monkeypatch):
    first = claude_host.ClaudeHostSession(root=tmp_path / "sessions", timeout=5)
    session_class = claude_host.ClaudeHostSession
    monkeypatch.setattr(
        claude_host, "ClaudeHostSession", lambda: session_class(root=first.root, timeout=5)
    )
    entry = {"command": "/synthetic/registered", "args": []}
    config = tmp_path / "claude.json"
    config.write_text(json.dumps({"mcpServers": {plan_connections_ui.settings.SERVER: entry}}))
    monkeypatch.setattr(plan_connections_ui.settings, "claude_config_path", lambda: config)
    monkeypatch.setattr(plan_connections_ui.settings, "claude_server_entry", lambda: entry)
    desk.claude_plan_session = first
    calls = install_chatgpt(desk, monkeypatch)
    win = desk.open_feedback_review()
    fixed = digest(desk.score)

    select(win, "claude-plan")
    assert desk.busy
    finish_claude(desk, first)
    select(win, "chatgpt-plan")
    finish(desk)
    select(win, "claude-plan")
    assert not desk.busy
    use_new_session = find_button(desk.root, "apply_claude_plan")
    assert use_new_session is not None and not use_new_session.instate(["disabled"])
    use_new_session.invoke()
    second = desk.claude_plan_session
    assert desk.busy and second.code != first.code
    finish_claude(desk, second)
    assert calls == [2]
    history = win.workflow["stages"]
    assert [s["generation"]["route"] for s in history] == [
        "claude-desktop-mcp",
        "chatgpt-subscription",
        "claude-desktop-mcp",
    ]
    assert [s["response_model"] for s in history] == [None, "wire-sol", None]
    assert digest(desk.score) == fixed


def test_mixed_api_plan_and_third_google_route_from_visible_desk(desk, monkeypatch):
    calls = install_chatgpt(desk, monkeypatch)
    google = []

    def google_reply(model, prompt, image):
        data = json.loads(prompt.split("\n\n시험 자료\n", 1)[1])
        google.append((data["stage"], model))
        return json.dumps(reply(data))

    desk.google_plan_session = SimpleNamespace(
        connected=True, catalog={"selected-neon": "Neon"}, generate=google_reply
    )
    desk.google_plan_model = "selected-neon"
    api = []

    def api_reply(provider, task, data, *, model):
        api.append((provider, model, data["stage"]))
        return reply(data), {
            "provider": provider,
            "requested_model": model,
            "response_model": model,
        }

    desk.keys["anthropic"] = "synthetic"
    monkeypatch.setattr(single_generation_ui, "generate", api_reply)
    win = desk.open_feedback_review()
    fixed = digest(desk.score)
    select(win, "chatgpt-plan")
    finish(desk)
    select(win, "anthropic", "selected-opus")
    finish(desk)
    select(win, "google-plan")
    finish(desk)
    assert (calls, api, google) == (
        [1],
        [("anthropic", "selected-opus", 2)],
        [(3, "selected-neon")],
    )
    history = win.workflow["stages"]
    assert [s["provider"] for s in history] == ["chatgpt-plan", "anthropic", "google-plan"]
    assert history[2]["generation"]["route"] == "google-antigravity-subscription"
    assert history[2]["requested_model"] == "selected-neon" and history[2]["response_model"] is None
    win.destroy()
    assert desk.open_feedback_review().workflow["stages"] == history
    assert digest(desk.score) == fixed


@pytest.mark.parametrize("provider", ["chatgpt-plan", "google-plan"])
def test_stale_plan_catalog_prompts_reconnection_without_sending(desk, monkeypatch, provider):
    slug = "chatgpt" if provider == "chatgpt-plan" else "google"
    session = SimpleNamespace(connected=True, access="synthetic", catalog={"present": "Present"})
    setattr(desk, slug + "_plan_session", session)
    setattr(desk, slug + "_plan_model", "removed")
    attempts = []
    monkeypatch.setattr(
        plan_connections_ui, "connect_plan", lambda d, owner, p, ready: attempts.append(p)
    )
    win = desk.open_feedback_review()
    select(win, provider)
    assert attempts == [provider]
    assert not desk.busy and not win.pending and win.workflow["stages"] == []
