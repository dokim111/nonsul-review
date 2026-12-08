"""Teacher approval, editing and return through the actual offline desktop entry points."""

import os
import time
from pathlib import Path

import pytest

tk = pytest.importorskip("tkinter")
from nonsul_review.grading import app, single_generation_ui  # noqa: E402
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
    desk.review_time_storage = tmp_path / "time.sqlite"
    desk.keys["openai"] = desk.keys["anthropic"] = "offline"
    monkeypatch.setattr(ui.messagebox, "askyesno", lambda *_a, **_k: True)
    try:
        yield desk
    finally:
        root.destroy()


def generate(provider, _task, request, *, model):
    bid, text = next(iter(request["answer_blocks"].items()))
    stage = request["stage"]
    return {
        "request_id": request["request_id"],
        "action": {1: "draft", 2: "revise", 3: "keep"}[stage],
        "reason": {
            1: "답안의 계산 순서를 확인했습니다.",
            2: "문장에 계산을 점검하는 방법을 덧붙였습니다.",
            3: "두 번째 문안이 원안의 취지를 잘 설명합니다.",
        }[stage],
        "instructor_review": False,
        "instructor_reason": "",
        "comments": []
        if stage == 3
        else [
            {
                "criterion_id": request["rubric"]["items"][0]["id"],
                "block_id": bid,
                "quote": text,
                "text": (
                    "고정비를 한 개당 남는 금액으로 나눈 식을 다시 살펴보세요."
                    if stage == 1
                    else "한 개당 남는 금액을 구한 과정은 맞았습니다. 손익분기 판매량을 검산하려면 구한 판매량에 12,000원을 곱해 고정비 1,200,000원이 되는지 확인해 보세요."
                ),
            }
        ],
    }, {"provider": provider, "requested_model": model, "response_model": model}


def execute(win, provider, *, model=None):
    win.selector.choice.set(next(k for k, v in win.selector.routes.items() if v == provider))
    if model:
        win.model.set(model)
    win.launch_stage()
    deadline = time.monotonic() + 5
    while win.desk.busy and time.monotonic() < deadline:
        win.desk.root.update()
        time.sleep(0.01)
    assert not win.desk.busy


def test_review_edit_and_student_file(desk, tmp_path, monkeypatch):
    monkeypatch.setattr(single_generation_ui, "generate", generate)
    desk.load_demo()
    fixed = digest(desk.score)
    win = desk.open_feedback_review()
    assert win.ribbon.get() and win.selector.provider() == "claude-plan"
    execute(win, "anthropic", model="synthetic-opus")
    execute(win, "openai", model="synthetic-sol")
    assert win.workflow["stages"][1]["action"] == "revise"
    assert win.adopted_stage is None
    assert win.selector.provider() == "anthropic" and win.model.get() == "synthetic-opus"
    target = os.environ.get("NONSUL_FEEDBACK_SCREENSHOT")
    if target:
        from PIL import ImageGrab

        win.geometry("980x690+20+20")
        win.deiconify()
        win.lift()
        win.update()
        x, y = win.winfo_rootx(), win.winfo_rooty()
        image = ImageGrab.grab(bbox=(x, y, x + win.winfo_width(), y + win.winfo_height()))
        assert len(image.convert("RGB").getcolors(1000000)) > 24
        Path(target).parent.mkdir(parents=True, exist_ok=True)
        image.save(target)
    execute(win, "anthropic", model="synthetic-opus")
    assert len(win.workflow["stages"]) == 3 and win.workflow["stages"][2]["action"] == "keep"
    win.choice.set(2)
    win.show_choice()
    original = win.right_text.get("1.0", "end-1c")
    win.edit_or_cancel()
    win.right_text.insert("end", " 폐기할 의견.")
    assert all("disabled" in b.state() for b in win.picks)
    win.edit_or_cancel()
    assert not win.editing and win.right_text.get("1.0", "end-1c") == original
    win.edit_or_cancel()
    win.right_text.insert("end", " 강사 보충 의견.")
    win.adopt()
    assert win.adopted_stage == 2
    assert "강사 편집" in win.approval.get()
    assert "강사 보충 의견" not in ui.student_text(win.workflow["stages"][1]["comments"])
    win.destroy()
    reopened = desk.open_feedback_review()
    assert reopened.adopted_stage == 2 and "강사 보충 의견" in reopened.teacher_text
    path = tmp_path / "student.md"
    monkeypatch.setattr(ui.filedialog, "asksaveasfilename", lambda **_: str(path))
    reopened.return_markdown()
    student_file = path.read_text(encoding="utf-8")
    assert student_file == original + " 강사 보충 의견.\n"
    assert digest(desk.score) == fixed and "synthetic-opus" not in student_file
    # A new editing session after approval times its additional work separately.
    reopened.choice.set(2)
    reopened.show_choice()
    assert not reopened.timer.enabled
    reopened.timer.enable()
    reopened.adopt()
    old_key = reopened.timer.clock.key
    reopened.edit_or_cancel()
    assert reopened.timer.clock.key != old_key
    reopened.edit_or_cancel()
    assert reopened.timer.clock.key == old_key
    desk.variables["reviewer"].set("검수 담당")
    desk.confirm_score()
    newer = desk.open_feedback_review()
    assert newer.adopted_stage is None and not newer.workflow["stages"]
    assert newer.show_history().winfo_exists()
    assert newer.restore_unchanged(newer.reusable_version()) and newer.editing
    assert newer.adopted_stage is None and "강사 보충 의견" in newer.right_text.get("1.0", "end")
    newer.adopt()
    assert newer.adopted_stage == 2


def test_exam_frozen_return_and_failed_followup(desk, monkeypatch):
    monkeypatch.setattr(single_generation_ui, "generate", generate)
    work = desk.exam
    work.load_demo()
    work.grades.selection_set("Q2")
    desk.root.update()
    win = work.open_feedback_review()
    row, _, _ = work.selected_item()
    frozen = digest(row["score"])
    execute(win, "openai")
    win.adopt()
    saved = digest(row["feedback_review"])

    def failure(*args, **kwargs):
        raise ValueError("검토 응답 미완료")

    monkeypatch.setattr(single_generation_ui, "generate", failure)
    execute(win, "anthropic")
    assert digest(row["feedback_review"]) == saved and win.adopted_stage == 1
    assert "검토 응답 미완료" in win.ribbon.get()
    assert digest(row["score"]) == frozen and "disabled" not in win.launch.state()
    win.destroy()
    assert work.open_feedback_review().adopted_stage == 1
    assert (
        work.snapshot()["students"][0]["result"]["questions"][1]["feedback_review"]["adopted_stage"]
        == 1
    )


def test_regrade_with_changed_grade_archives_instead_of_reusing(desk, monkeypatch):
    monkeypatch.setattr(single_generation_ui, "generate", generate)
    desk.load_demo()
    win = desk.open_feedback_review()
    execute(win, "openai")
    win.adopt()
    row = desk.score["items"][0]
    levels = next(r["levels"] for r in desk.rubric["items"] if r["id"] == row["id"])
    level = next(k for k in levels if k != row["level"])
    desk.edits[row["id"]] = {"level": level, "reason": "계산 근거를 직접 검토했습니다."}
    desk.variables["reviewer"].set("검수 담당")
    desk.confirm_score()
    again = desk.open_feedback_review()
    assert again.reusable_version() is None and again.adopted_stage is None
    assert again.show_history().winfo_exists() and not again.workflow["stages"]


def test_offline_exam_first_question_opens_comparison_without_account_or_timer(desk, monkeypatch):
    from nonsul_review.grading.feedback_workflow import run_stage

    def forbidden(*args, **kwargs):
        pytest.fail(
            "the offline example must not access model connections or start an external request"
        )

    monkeypatch.setattr(ui, "connected_plan", forbidden)
    monkeypatch.setattr(single_generation_ui, "generate", forbidden)
    desk.keys.clear()
    desk.exam.load_demo()
    window = desk.exam.open_feedback_review()
    row, _, _ = desk.exam.selected_item()
    assert row["id"] == "Q1" and row["score"]["total"] == 4
    assert window.offline_example and window.timer is None
    desk.status.set("구독 연결 · 다른 창의 알림")
    assert not desk.review_time_storage.exists()
    assert window.launch.instate(["disabled"])
    assert "고정 예시" in window.explanation.get()
    assert "금액 단위" in window.left_text.get("1.0", "end")
    assert "네 개" in window.right_text.get("1.0", "end")
    assert all(
        step["requested_model"] is None
        and step["response_model"] is None
        and step["elapsed_seconds"] is None
        and "usage" not in step["generation"]
        for step in window.workflow["stages"]
    )
    window.launch_stage()
    with pytest.raises(ValueError, match="오프라인"):
        run_stage(window.workflow, *window.inputs, 3, "anthropic", generate_fn=forbidden)
    window.choice.set(1)
    window.show_choice()
    window.edit_or_cancel()
    window.right_text.insert("end", " 예제 검수")
    window.adopt()
    assert window.adopted_stage == 1 and not desk.review_time_storage.exists()
    window.destroy()
    reopened = desk.exam.open_feedback_review()
    assert reopened.offline_example and reopened.adopted_stage == 1 and reopened.timer is None
    assert desk.exam.results[desk.exam.active]["questions"][1].get("feedback_review") is None


def test_adopted_versions_switch_restore_and_preserve_route_choice(desk, monkeypatch, tmp_path):
    import json

    desk.exam.load_demo()
    win = desk.exam.open_feedback_review()
    row, _, _ = desk.exam.selected_item()
    original = win.workflow["stages"][1]["comments"]
    first = "첫 단계에서 돌려줄 문장입니다."
    second = "두 번째 단계에서 돌려줄 문장입니다."

    def edit_and_adopt(n, text):
        win.choice.set(n)
        win.show_choice()
        win.edit_or_cancel()
        win.right_text.delete("1.0", "end")
        win.right_text.insert("1.0", text)
        win.adopt()

    edit_and_adopt(1, first)
    win.choice.set(2)
    win.show_choice()
    win.edit_or_cancel()
    win.right_text.delete("1.0", "end")
    win.right_text.insert("1.0", second)
    monkeypatch.setattr(ui.messagebox, "askyesno", lambda *_args, **_kw: False)
    win.adopt()
    assert win.adopted_stage == 1 and win.editing and win.teacher_text == first
    monkeypatch.setattr(ui.messagebox, "askyesno", lambda *_args, **_kw: True)
    win.adopt()
    edit_and_adopt(1, "다시 검산해 주세요.")
    assert win.stage_edits == {"1": [first, "다시 검산해 주세요."], "2": [second]}
    assert win.workflow["stages"][1]["comments"] == original
    # Return to model original, then restore an earlier teacher version after a JSON round trip.
    win.versions.current(0)
    win._pick_version()
    win.adopt()
    assert win.teacher_text is None
    packed = json.dumps(row["feedback_review"], ensure_ascii=False)
    win.destroy()
    row["feedback_review"] = json.loads(packed)
    win = desk.exam.open_feedback_review()
    win.choice.set(1)
    win.show_choice()
    assert win.versions.current() == 0 and len(win.versions["values"]) == 3
    win.versions.current(1)
    win._pick_version()
    assert win.right_text.get("1.0", "end-1c") == first
    win.adopt()
    assert ui.adopted_student_text(row["feedback_review"], score=row["score"]) == first
    from nonsul_review.grading.feedback_return import load_versions

    damaged = json.loads(packed)
    damaged["stage_edits"]["1"][0] += "!"
    with pytest.raises(ValueError):
        load_versions(damaged, win.workflow)
    seen = []

    def save_dialog(**kw):
        seen.append(kw["initialfile"])
        return str(tmp_path / kw["initialfile"])

    monkeypatch.setattr(ui.filedialog, "asksaveasfilename", save_dialog)
    win.return_markdown()
    win.return_markdown()
    assert "예시_학생_Q1" in seen[0] and seen[0] == seen[1]
    assert (
        sorted(path.read_text(encoding="utf-8") for path in tmp_path.glob("*.md"))
        == [first + "\n"] * 2
    )


def test_model_choice_survives_adoption_and_reopen_and_third_provider(desk, monkeypatch):
    monkeypatch.setattr(single_generation_ui, "generate", generate)
    desk.keys["gemini"] = "offline"
    desk.load_demo()
    win = desk.open_feedback_review()
    execute(win, "anthropic", model="stage-one")
    execute(win, "openai", model="stage-two")
    win.selector.choice.set(
        next(label for label, p in win.selector.routes.items() if p == "gemini")
    )
    win.model.set("third-reviewer-choice")
    win.adopt()
    assert win.selector.provider() == "gemini" and win.model.get() == "third-reviewer-choice"
    assert win.request_close()
    win = desk.open_feedback_review()
    assert win.selector.provider() == "gemini" and win.model.get() == "third-reviewer-choice"
    win.launch_stage()
    deadline = time.monotonic() + 5
    while desk.busy and time.monotonic() < deadline:
        desk.root.update()
        time.sleep(0.01)
    assert win.workflow["stages"][2]["requested_model"] == "third-reviewer-choice"
    assert win.workflow["stages"][2]["provider"] == "gemini"
    assert win.adopted_stage == 2


def test_prior_release_adopted_edit_migrates_without_changing_hash(desk):
    from nonsul_review.grading.feedback_return import approval_id

    desk.exam.load_demo()
    win = desk.exam.open_feedback_review()
    row, _, _ = desk.exam.selected_item()
    legacy = r"학생에게 $\theta$의 범위를 다시 물어보세요."
    state = win.workflow
    signature = approval_id(state["stages"][1], state["score_hash"], legacy)
    row["feedback_review"] = {
        "workflow": state,
        "adopted_stage": 2,
        "teacher_text": legacy,
        "approval_id": signature,
    }
    win.destroy()
    win = desk.exam.open_feedback_review()
    assert win.teacher_text == legacy and win.stage_edits == {"2": [legacy]}
    assert "θ" in win.right_text.get("1.0", "end")
    assert win.adoption_history == [[2, 1, signature]]
    assert (
        ui.adopted_student_text(row["feedback_review"], score=row["score"])
        == "학생에게 θ의 범위를 다시 물어보세요."
    )
    win.adopt()
    assert (
        row["feedback_review"]["approval_id"] == signature
        and row["feedback_review"]["teacher_text"] == legacy
    )


def test_pilot_export_follows_adopted_text_even_after_restoring_original(
    desk, tmp_path, monkeypatch
):
    import csv

    monkeypatch.setattr(single_generation_ui, "generate", generate)
    desk.load_demo()
    win = desk.open_feedback_review()
    execute(win, "anthropic", model="synthetic-opus")
    win.timer.enable()
    win.edit_or_cancel()
    original = win.edit_start
    win.right_text.insert("end", " 강사의 추가 질문")
    win.adopt()
    path = tmp_path / "pilot.csv"

    def final_row():
        win.timer.clock.export(path)
        with path.open(encoding="utf-8-sig", newline="") as stream:
            return next(
                row for row in csv.DictReader(stream) if row["측정 회차의 최종 선택"] == "예"
            )

    assert win.teacher_text is not None and final_row()["강사 편집 여부"] == "예"
    win.edit_or_cancel()
    win.right_text.delete("1.0", "end")
    win.right_text.insert("1.0", original)
    win.adopt()
    assert win.teacher_text is None and final_row()["강사 편집 여부"] == "아니요"
    assert any(win.stage_edits.values())
