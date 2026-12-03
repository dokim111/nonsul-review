"""Operate the subscription form through the desk, with external services replaced offline."""

import importlib
import json
import time
import urllib.request
from copy import deepcopy
from threading import Event

import pytest

from nonsul_review.grading.exam import finalize_exam
from nonsul_review.grading.subscription_grading import REPLY

tk = pytest.importorskip("tkinter")
ui = importlib.import_module("nonsul_review.grading.subscription_grading_ui")
plan_ui = importlib.import_module("nonsul_review.grading.chatgpt_plan_ui")
app = importlib.import_module("nonsul_review.grading.app")


def response(packet):
    return {
        "type": REPLY,
        "run_id": packet["run_id"],
        "students": {
            sid: {
                qid: {
                    r["id"]: {"level": "full", "evidence": next(iter(q["answer_blocks"]))}
                    for r in packet["rubrics"][q["rubric_id"]]["items"]
                }
                for qid, q in qs.items()
            }
            for sid, qs in packet["students"].items()
        },
    }


def find_widget(parent, predicate):
    for w in parent.winfo_children():
        if predicate(w):
            return w
        found = find_widget(w, predicate)
        if found:
            return found
    return None


def click(parent, title):
    button = find_widget(
        parent, lambda w: w.winfo_class() == "TButton" and str(w.cget("text")) == title
    )
    assert button is not None, title
    button.invoke()


@pytest.fixture
def desk(monkeypatch):
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if "display" in str(exc).lower():
            pytest.skip(str(exc))
        raise

    def forbid(*a, **kw):
        pytest.fail("unexpected network call")

    monkeypatch.setattr(urllib.request, "urlopen", forbid)
    monkeypatch.setattr(ui.messagebox, "askyesno", lambda *a, **kw: True)
    monkeypatch.setattr(ui.messagebox, "askokcancel", lambda *a, **kw: True)
    monkeypatch.setattr(ui.messagebox, "showerror", lambda *a, **kw: pytest.fail(str(a)))
    try:
        window = app.GradingDesk(root)
        window.exam.load_demo()
        yield window
    finally:
        root.destroy()


def test_gui_save_reopen_request_and_paste_verified_response(desk, tmp_path, monkeypatch):
    win = ui.open_dialog(desk.exam)
    model_file = tmp_path / "req.json"
    monkeypatch.setattr(ui.filedialog, "asksaveasfilename", lambda **kw: str(model_file))
    click(win, "요청 JSON 저장")
    packet = json.loads(model_file.read_text(encoding="utf-8"))
    win.destroy()
    del desk.exam._subscription_request
    other = ui.open_dialog(desk.exam)
    monkeypatch.setattr(ui.filedialog, "askopenfilename", lambda **kw: str(model_file))
    click(other, "기존 요청 열기")
    entry = find_widget(other, lambda w: w.winfo_class() == "Text")
    entry.insert("1.0", json.dumps(response(packet)))
    click(other, "붙여넣은 응답 적용")
    assert desk.exam.results[desk.exam.active]["total"] == 10
    assert desk.exam.results[desk.exam.active]["subscription_source"] == "user_reported_chat"


def test_gui_account_callback_keeps_selected_model_without_api_keys(desk, monkeypatch):
    invocations = []

    class Generator:
        model = "selected-on-this-test-account"

        def __call__(self, provider, task, packet):
            assert provider == "chatgpt-plan"
            assert packet["requested_model"] == self.model
            invocations.append(1)
            return response(packet), {
                "route": "chatgpt-subscription",
                "provider": provider,
                "requested_model": self.model,
                "response_model": "reported-by-test",
            }

    monkeypatch.setattr(
        plan_ui, "with_chatgpt_plan", lambda desk, parent, callback: callback(Generator())
    )
    monkeypatch.setattr(
        desk,
        "accounts",
        lambda *a, **kw: pytest.fail("subscription path asked for a developer key"),
    )
    desk.exam.results.clear()
    win = ui.open_dialog(desk.exam)
    click(win, "ChatGPT 구독으로 직접 실행")
    limit = time.monotonic() + 5
    while desk.busy and time.monotonic() < limit:
        desk.root.update()
        time.sleep(0.02)
    assert not desk.busy and invocations == [1]
    result = desk.exam.results[desk.exam.active]
    assert (
        result["total"] == 10 and result["subscription_source"] == "official_chatgpt_account_client"
    )
    assert result["questions"][0]["score"]["response_model"] == "reported-by-test"


def provision_roster(desk):
    exam = desk.exam
    template = exam.exams[exam.active]
    example = exam.results.pop(exam.active)
    for name in ("두번째", "세번째", "확정학생"):
        exam.exams[name] = deepcopy(template)
        exam.students[name] = deepcopy(exam.students[exam.active])
    exam.results["확정학생"] = finalize_exam(example, {}, "강사")
    exam.binding = exam.signature()


def settle(desk):
    limit = time.monotonic() + 5
    while desk.busy and time.monotonic() < limit:
        desk.root.update()
        time.sleep(0.01)
    assert not desk.busy


def test_direct_middle_failure_and_keyless_resume_protects_each_score(desk, monkeypatch):
    provision_roster(desk)
    packets, confirmations = [], []

    class Generator:
        model = "mock-signed-in"

        def __call__(self, provider, task, packet):
            assert len(packet["students"]) == 1
            packets.append(packet)
            if len(packets) == 2:
                raise RuntimeError("mock quota error")
            return response(packet), {
                "provider": "chatgpt-plan",
                "route": "chatgpt-subscription",
                "requested_model": self.model,
                "response_model": None,
            }

    monkeypatch.setattr(plan_ui, "with_chatgpt_plan", lambda desk, parent, cb: cb(Generator()))
    monkeypatch.setattr(desk, "accounts", lambda *a: pytest.fail("asked for developer keys"))
    monkeypatch.setattr(
        ui.messagebox, "askokcancel", lambda title, text, **k: confirmations.append(text) or True
    )
    win = ui.open_dialog(desk.exam)
    click(win, "ChatGPT 구독으로 직접 실행")
    settle(desk)
    assert len(packets) == 2
    saved = deepcopy(desk.exam.results)
    assert set(saved) == {desk.exam.active, "확정학생"}
    assert saved[desk.exam.active]["subscription_run_id"] == packets[0]["run_id"]
    assert "1/3명" in desk.status.get()
    click(win, "ChatGPT 구독으로 직접 실행")
    settle(desk)
    assert len(packets) == 4
    assert (
        len(confirmations) == 2
        and "최대 3회" in confirmations[0]
        and "최대 2회" in confirmations[1]
    )
    assert len({p["run_id"] for p in packets}) == 4
    assert all(desk.exam.results[n] == result for n, result in saved.items())
    for name, packet in zip(("두번째", "세번째"), packets[2:]):
        result = desk.exam.results[name]
        assert result["total"] == 10 and result["subscription_run_id"] == packet["run_id"]
        assert result["subscription_request_students"] == 1


def test_cancel_confirmation_and_stop_after_current(desk, monkeypatch):
    provision_roster(desk)
    began, release = Event(), Event()
    calls = []

    class Generator:
        model = "mock-signed-in"

        def __call__(self, provider, task, packet):
            calls.append(packet["run_id"])
            began.set()
            assert release.wait(3)
            return response(packet), {
                "provider": "chatgpt-plan",
                "route": "chatgpt-subscription",
                "requested_model": self.model,
                "response_model": None,
            }

    monkeypatch.setattr(plan_ui, "with_chatgpt_plan", lambda desk, parent, cb: cb(Generator()))
    monkeypatch.setattr(ui.messagebox, "askokcancel", lambda *a, **kw: False)
    win = ui.open_dialog(desk.exam)
    click(win, "ChatGPT 구독으로 직접 실행")
    assert not desk.busy and not calls
    monkeypatch.setattr(ui.messagebox, "askokcancel", lambda *a, **kw: True)
    click(win, "ChatGPT 구독으로 직접 실행")
    assert began.wait(3)
    click(win, "현재 학생 후 중단")
    release.set()
    settle(desk)
    assert len(calls) == 1 and set(desk.exam.results) == {desk.exam.active, "확정학생"}
