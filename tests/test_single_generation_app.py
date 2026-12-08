"""Verify the visible answer can be discussed, graded against a rubric and given feedback offline."""

import time
from types import SimpleNamespace

import pytest

tk = pytest.importorskip("tkinter")
from nonsul_review.grading import app, single_generation_ui  # noqa: E402
from nonsul_review.grading.common import digest  # noqa: E402


@pytest.fixture
def desk():
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if "display" in str(exc).lower():
            pytest.skip(str(exc))
        raise
    root.withdraw()
    d = app.GradingDesk(root)
    try:
        yield d
    finally:
        root.destroy()


def wait_for(desk):
    limit = time.monotonic() + 5
    while desk.busy and time.monotonic() < limit:
        desk.root.update()
        time.sleep(0.015)
    assert not desk.busy


def widgets(parent):
    for widget in parent.winfo_children():
        yield widget
        yield from widgets(widget)


def fake_generation(monkeypatch, code, handler):
    handler.model = code + "-fixture-model"
    handler.session = SimpleNamespace(closed=False, close=lambda: None)
    monkeypatch.setattr(
        single_generation_ui.plan_connections_ui,
        "connected_plan",
        lambda desk, p: handler if p == code else None,
    )
    return handler


def test_subscription_handles_single_rubric_and_finalized_feedback_without_keys(desk, monkeypatch):
    calls = []

    def generate(code, task, data):
        calls.append(code)
        if "materials" in data:
            value = {
                "maximum": 10,
                "conflicts": [],
                "reference": "근거",
                "items": [
                    {
                        "id": "R1",
                        "criterion": "풀이",
                        "levels": {
                            "none": {"points": 0, "description": "불충분"},
                            "full": {"points": 10, "description": "충족"},
                        },
                        "citations": [{"source": "P", "quote": data["problem"]}],
                    }
                ],
            }
        else:
            block, quote = next(iter(data["answer_blocks"].items()))
            value = {
                "comments": [
                    {
                        "criterion_id": "R1",
                        "block_id": block,
                        "quote": quote,
                        "text": "계산 과정이 명시되어 있어요.",
                    }
                ]
            }
        return value, {"provider": code, "requested_model": "fixture"}

    assert desk.single.provider() == "chatgpt-plan"
    assert desk.provider() == "openai" and desk.judge() == "jev"
    desk.single.choice.set("Google AI 개인 구독")
    fake_generation(monkeypatch, "google-plan", generate)
    monkeypatch.setattr(desk, "accounts", lambda *_: pytest.fail("Unexpected API key prompt"))
    desk.put("problem", "기대 비용을 계산하세요.")
    desk.prepare_rubric(False)
    wait_for(desk)
    assert desk.rubric["generation"]["provider"] == "google-plan"
    monkeypatch.setattr(app.messagebox, "askyesno", lambda *a, **k: True)
    desk.load_demo()
    desk.variables["reviewer"].set("조교")
    desk.confirm_score()
    frozen = digest(desk.score)
    desk.generate_feedback()
    wait_for(desk)
    assert desk.feedback["fixed_total"] == 6
    assert desk.feedback["score_hash"] == frozen == digest(desk.score)
    assert calls == ["google-plan", "google-plan"]


def test_unconnected_subscription_never_falls_back_and_consultation_is_scoped(desk, monkeypatch):
    desk.put("problem", "문제 A")
    desk.put("answer", "학생 A의 풀이")
    desk.single.choice.set("ChatGPT · GPT-6.2 Sol 기본")
    pending = []
    monkeypatch.setattr(
        single_generation_ui.plan_connections_ui,
        "connect_plan",
        lambda desk, owner, code, cb: pending.append(code),
    )
    monkeypatch.setattr(desk, "accounts", lambda *_: pytest.fail("Unexpected API key prompt"))
    desk.prepare_rubric(False)
    assert pending == ["chatgpt-plan"] and not desk.busy
    packets = []

    def gen(code, task, data):
        packets.append(data)
        return {"reply": "분모의 의미를 확인해 주세요."}, {
            "provider": code,
            "requested_model": "fixture",
        }

    fake_generation(monkeypatch, "chatgpt-plan", gen)
    win = desk.single.consultation()
    question = next(w for w in widgets(win) if w.winfo_class() == "TEntry")
    ask = next(
        w for w in widgets(win) if w.winfo_class() == "TButton" and w.cget("text") == "질문 보내기"
    )
    question.insert(0, "무엇을 보완하면 좋나요?")
    ask.invoke()
    wait_for(desk)
    question.insert(0, "왜 그런가요?")
    ask.invoke()
    wait_for(desk)
    assert packets[0]["conversation"] == [] and len(packets[1]["conversation"]) == 1
    assert packets[1]["answer"] == "학생 A의 풀이"
    desk.fields["answer"].insert("end", " 변경")
    desk.root.update()
    assert not win.winfo_exists()
    another = desk.single.consultation()
    qq = next(w for w in widgets(another) if w.winfo_class() == "TEntry")
    qq.insert(0, "이번 답안은요?")
    next(
        w
        for w in widgets(another)
        if w.winfo_class() == "TButton" and w.cget("text") == "질문 보내기"
    ).invoke()
    wait_for(desk)
    assert packets[-1]["conversation"] == []


def test_fixed_rubric_and_explicit_api_path_stay_available(desk, monkeypatch):
    desk.load_demo()
    desk.prepare_rubric(True)
    wait_for(desk)
    assert desk.rubric and desk.rubric["mode"] == "teacher_table" and desk.rubric["maximum"] == 10
    started = []
    desk.single.choice.set("Claude Opus 5.5 · API")
    monkeypatch.setattr(
        desk, "start", lambda text, provider, work, done: started.append((text, provider))
    )
    desk.prepare_rubric(False)
    assert started[0][1] == "anthropic" and "개발자 API" in started[0][0]


def test_single_answer_scan_is_reviewed_before_replacing_editor(desk, monkeypatch, tmp_path):
    from nonsul_review.grading import exam_sources

    image = tmp_path / "answer.png"
    desk.put("answer", "기존 답안")
    captured = []
    monkeypatch.setattr(app.filedialog, "askopenfilename", lambda **kw: str(image))
    monkeypatch.setattr(
        exam_sources, "review_files", lambda current, paths, done: captured.append((paths, done))
    )
    desk.open_file("answer")
    assert desk.text("answer") == "기존 답안" and captured[0][0] == [image]
    reviewed = [{"name": image.name, "pages": [{"text": "학생이 기입한 702", "status": "ready"}]}]
    captured[0][1](reviewed)
    assert desk.text("answer") == "학생이 기입한 702"
    desk.open_file("answer")
    desk.put("answer", "기다리는 동안 직접 수정")
    captured[1][1](reviewed)
    assert desk.text("answer") == "기다리는 동안 직접 수정"
