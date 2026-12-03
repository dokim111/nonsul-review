"""Exercise the public whole-exam UI with real rubric/score logic and no web traffic."""

import importlib
import json
import time
import urllib.request

import pytest

from nonsul_review.grading import exam

tk = pytest.importorskip("tkinter")
app = importlib.import_module("nonsul_review.grading.app")
exam_ui = importlib.import_module("nonsul_review.grading.exam_ui")


@pytest.fixture
def window(monkeypatch):
    try:
        root = tk.Tk()
    except tk.TclError as error:
        if "display" in str(error).lower():
            pytest.skip("Tk needs a display to run the integration test")
        raise
    root.withdraw()

    def no_network(*_args, **_kwargs):
        pytest.fail("Offline exam test attempted to contact a provider")

    monkeypatch.setattr(urllib.request, "urlopen", no_network)
    desk = app.GradingDesk(root)
    try:
        yield desk
    finally:
        root.destroy()


def test_two_students_share_rubric_then_resolve_missing_answer(window, monkeypatch, tmp_path):
    work = window.exam
    work.load_demo()
    window.root.update()
    assert work.snapshot()["students"][0]["result"]["total"] == 7
    monkeypatch.setattr(exam_ui.simpledialog, "askstring", lambda *a, **kw: "학생 B")
    work.add_student()
    work.replace(work.sources["answer"], "Q1\n300 × 3 = 900원이다.\nQ2\n")
    work.prepare()
    assert work.exams["학생 B"]["questions"][1]["answer"] == ""
    calls = []

    def judge(provider, model, state, questions):
        calls.append((provider, model, state))
        answers = {}
        for name, q in questions.items():
            choice = "full" if name.startswith("grade_") else "b001"
            answers[name] = {
                "choice": choice,
                "probabilities": {k: float(k == choice) for k in q["criteria"]},
            }
        return {"model": "fixture", "answers": answers}, 0

    def fake_grade(*args, **kwargs):
        return exam.grade_exam_class(*args, call=judge, **kwargs)

    monkeypatch.setattr(exam_ui, "grade_exam_class", fake_grade)
    monkeypatch.setattr(exam_ui.messagebox, "askokcancel", lambda *a, **kw: True)
    window.keys["jev"] = "never-saved-test-key"
    work.run(True)
    deadline = time.monotonic() + 5
    while window.busy and time.monotonic() < deadline:
        window.root.update()
        time.sleep(0.02)
    assert not window.busy
    assert len(calls) == 3
    assert all(provider == "jev" for provider, _, _ in calls)
    assert work.results["예시 학생"]["total"] == 10
    assert work.results["학생 B"]["total"] is None
    assert work.results["학생 B"]["complete"] == 1

    window.variables["reviewer"].set("교사")
    with pytest.raises(ValueError):
        work.finalize()
    work.edits["학생 B"] = {
        "Q2": {"R1": {"level": "none", "reason": "답안지에서 빈 답안을 확인함"}}
    }
    work.finalize()
    assert work.results["학생 B"]["total"] == 4
    file = tmp_path / "students.json"
    monkeypatch.setattr(exam_ui.filedialog, "asksaveasfilename", lambda **kw: str(file))
    work.export()
    raw = file.read_text(encoding="utf-8")
    assert "never-saved-test-key" not in raw
    assert len(json.loads(raw)["students"]) == 2
    work.sources["answer"].insert("end", "새로 확인한 원문")
    with pytest.raises(ValueError, match="시험 자료가 변경"):
        work.export()
    work.prepare()
    assert "학생 B" not in work.results
    assert work.results["예시 학생"]["total"] == 10


def test_assign_reviewed_scan_to_students_once_with_original_page_numbers(
    window, monkeypatch, tmp_path
):
    import hashlib

    import pypdfium2 as pdfium

    from nonsul_review.grading import exam_input, exam_roster, exam_sources

    path = tmp_path / "연습반.pdf"
    with pdfium.PdfDocument.new() as pdf:
        for _ in range(4):
            pdf.new_page(220, 220).close()
        pdf.save(path)
    original = exam_input.read_exam_file(path)
    assert original["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    texts = ["이름: 가람\n문제 1\n300×3", "문제 2\n120÷2", "수험번호: S02\n문제 1\n900원", ""]
    for page, text in zip(original["pages"], texts):
        page.update(text=text, status="ready" if text else "excluded")
    initial = exam_roster.allocation_draft(original)
    assert "가람: 1" in initial and "S02: 3" in initial and "제외: 4" in initial
    for bad in ("가람: 1-2\nS02: 2-3\n제외: 4", initial, "가람: 1-4", "제외: 1-4"):
        with pytest.raises(ValueError):
            exam_roster.split_reviewed(original, bad)
    work = window.exam
    calls = []

    def fake_review(_desk, paths, on_done):
        assert list(map(str, paths)) == [str(path)]
        calls.append(tuple(paths))
        on_done([original])

    monkeypatch.setattr(exam_sources, "review_files", fake_review)
    monkeypatch.setattr(exam_ui.filedialog, "askopenfilename", lambda **k: str(path))
    monkeypatch.setattr(exam_roster.messagebox, "askokcancel", lambda *a, **k: True)
    work.open_class_scan()
    window.root.update()

    def descendants(widget):
        for child in widget.winfo_children():
            yield child
            yield from descendants(child)

    dialog = next(w for w in window.root.winfo_children() if w.winfo_class() == "Toplevel")
    editor = next(w for w in descendants(dialog) if w.winfo_class() == "Text")
    editor.delete("1.0", "end")
    editor.insert("end", "가람: 1-2\nS02: 3\n제외: 4")
    done = next(
        w
        for w in descendants(dialog)
        if w.winfo_class() == "TButton" and w.cget("text") == "학생별 배정 적용"
    )
    done.invoke()
    assert len(calls) == 1
    assert list(work.students) == ["가람", "S02"]
    assert work.students["가람"]["docs"][0]["assigned_pages"] == [1, 2]
    assert work.students["S02"]["docs"][0]["excluded_pages"] == [4]
    assert "가람" not in work.students["가람"]["raw"]
    assert "120÷2" in work.students["가람"]["raw"] and "120÷2" not in work.students["S02"]["raw"]


def test_three_source_controls_and_start_fresh_without_losing_session_keys(window, monkeypatch):
    work = window.exam
    assert work.prepare_button.instate(["disabled"])
    opened = []
    monkeypatch.setattr(work, "open_sources", opened.append)
    for key, opener in (("paper", "paper"), ("answer", "separate"), ("teacher", "teacher")):
        work.open_source_card(key)
        assert work.source_kind.get() == key
        assert opened[-1] == opener
    work.load_demo()
    window.root.update()
    assert work.source_counts["answer"].get().endswith("입력 1명")
    assert not work.prepare_button.instate(["disabled"])
    window.keys["jev"] = "demo-session"
    confirmations = iter((False, True))
    monkeypatch.setattr(exam_ui.messagebox, "askyesno", lambda *a, **kw: next(confirmations))
    work.new_exam()
    assert work.snapshot()["students"][0]["result"]["total"] == 7
    work.new_exam()
    window.root.update()
    assert list(work.students) == ["학생 1"]
    assert work.sources["paper"].get("1.0", "end-1c") == ""
    assert not any((work.results, work.exams, work.edits, work.cache, work.binding))
    assert work.source_kind.get() == "paper"
    assert work.source_counts["answer"].get().endswith("입력 0명")
    assert work.prepare_button.instate(["disabled"])
    assert window.keys["jev"] == "demo-session"
    work.sources["paper"].insert("end", "Q1 (5점)\n질문")
    work.sources["answer"].insert("end", "Q1\n답안")
    window.root.update()
    assert work.source_counts["answer"].get().endswith("입력 1명")
    assert work.prepare_button.instate(["!disabled"])


def test_short_window_keeps_answer_editor_and_student_tools_accessible(window, monkeypatch):
    root = window.root
    root.geometry("660x540")
    root.deiconify()
    work = window.exam
    work.show_source("answer")
    root.update()
    assert work.short_source_view and work.student_menu.winfo_ismapped()
    assert work.sources["answer"].winfo_ismapped()
    assert work.sources["answer"].winfo_height() >= 30
    menu = root.nametowidget(work.student_menu.cget("menu"))
    buttons = [menu.entrycget(i, "label") for i in range(menu.index("end") + 1)]
    assert {
        "학생 추가",
        "이름 변경",
        "학생 제외",
        "이 학생 답안지 추가",
        "한 스캔을 학생별로 나누기",
    } == set(buttons)
    monkeypatch.setattr(exam_ui.simpledialog, "askstring", lambda *a, **kw: "학생 B")
    menu.invoke(buttons.index("학생 추가"))
    assert work.active == "학생 B"
    # Deliver a real Tk Configure event for a taller desktop. This also exercises
    # the expanded layout on hosted displays that cannot fit a 760px window.
    root.event_generate("<Configure>", width=900, height=760)
    root.update_idletasks()
    assert work.student_files.winfo_ismapped() and not work.student_menu.winfo_ismapped()
    root.event_generate("<Configure>", width=660, height=540)
    root.update_idletasks()
    assert work.student_menu.winfo_ismapped() and not work.student_files.winfo_ismapped()


def test_open_exported_workspaces_review_save_and_reopen_without_credentials(
    window, monkeypatch, tmp_path
):
    from copy import deepcopy

    work = window.exam
    work.load_demo()
    original = work.snapshot()
    other = deepcopy(original["students"][0])
    other["name"] = "학생 B"
    original["students"].append(other)
    blank = deepcopy(other)
    blank.update(name="대기 학생", result=None)
    original["students"].append(blank)
    path = tmp_path / "class.json"
    path.write_text(json.dumps(original), encoding="utf-8")
    monkeypatch.setattr(exam_ui.messagebox, "askyesno", lambda *_a, **_kw: True)
    work.new_exam()
    picked = [path]
    monkeypatch.setattr(exam_ui.filedialog, "askopenfilename", lambda **_kw: str(picked[0]))
    work.open_result()
    assert work.phase.index("current") == 2
    assert work.snapshot() == original
    assert not work.cache
    work.change_student("학생 B")
    work.grades.selection_set("Q2:R1")
    work.show_evidence()
    assert "120÷2" in work.evidence.get("1.0", "end")
    work.edits["학생 B"] = {"Q2": {"R1": {"level": "full", "reason": "교사가 원본을 확인함"}}}
    window.variables["reviewer"].set("검토 강사")
    work.finalize()
    final = work.snapshot()
    assert final["students"][1]["result"]["total"] == 10
    assert final["students"][0]["result"]["status"] == "proposed"
    saved = tmp_path / "reviewed.json"
    monkeypatch.setattr(exam_ui.filedialog, "asksaveasfilename", lambda **_kw: str(saved))
    work.export()
    picked[0] = saved
    work.open_result()
    assert work.snapshot() == final
    work.change_student("학생 B")
    work.grades.selection_set("Q2:R1")
    work.show_evidence()
    assert "강사 확정" in work.report.get()
    assert "검토 강사" in work.evidence.get("1.0", "end")
    assert "교사가 원본을 확인함" in work.evidence.get("1.0", "end")
    with pytest.raises(ValueError):
        work.finalize()


def test_open_invalid_or_cancelled_workspace_preserves_in_progress_state(
    window, monkeypatch, tmp_path
):
    from copy import deepcopy

    work = window.exam
    work.load_demo()
    original = work.snapshot()
    path = tmp_path / "incoming.json"
    monkeypatch.setattr(exam_ui.filedialog, "askopenfilename", lambda **_kw: str(path))
    monkeypatch.setattr(exam_ui.messagebox, "askyesno", lambda *_a, **_kw: False)
    original_results = work.results
    work.edits[work.active] = {"Q1": {"R1": {"level": "full", "reason": "검토 중"}}}
    path.write_text(json.dumps(original), encoding="utf-8")
    work.open_result()
    broken = deepcopy(original)
    broken["students"][0]["result"]["questions"][0]["score"]["items"][0]["points"] = "?"
    for invalid in ({"type": "unrelated"}, dict(original, schema_version=2), broken):
        path.write_text(json.dumps(invalid), encoding="utf-8")
        with pytest.raises(ValueError, match="유효한 결과 파일"):
            work.open_result()
    assert work.results is original_results
    assert work.edits[work.active]["Q1"]["R1"]["reason"] == "검토 중"


def test_fresh_home_manual_paste_demo_and_new_exam(window, monkeypatch):
    work, root = window.exam, window.root
    root.deiconify()
    root.geometry("660x540")
    root.update()
    home = work.source_home

    def controls(parent):
        for child in parent.winfo_children():
            if child.winfo_class() == "TButton":
                yield child
            yield from controls(child)

    actions = {btn.cget("text"): btn for btn in controls(home) if btn.winfo_ismapped()}
    assert set(actions) == {
        "시험 자동채점",
        "시험 자료 직접 편집",
        "저장한 결과 열기",
        "문제지 없이 배점표로 시작",
        "오프라인 시험지 예제",
    }
    assert not work.sources["paper"].winfo_ismapped()
    for btn in actions.values():
        assert btn.winfo_rooty() + btn.winfo_height() <= root.winfo_rooty() + root.winfo_height()

    actions["시험 자료 직접 편집"].invoke()
    root.update()
    paper = work.sources["paper"]
    assert paper.winfo_ismapped() and not home.winfo_ismapped()
    root.clipboard_clear()
    root.clipboard_append("문제 1 (2점)\n시험 자료")
    paper.event_generate("<<Paste>>")
    root.update()
    assert "시험 자료" in paper.get("1.0", "end-1c")

    work.show_source_home()
    actions["시험 자료 직접 편집"].invoke()
    assert "시험 자료" in paper.get("1.0", "end-1c")
    monkeypatch.setattr(exam_ui.messagebox, "askyesno", lambda *a, **kw: True)
    work.new_exam()
    root.update()
    assert home.winfo_ismapped()
    actions["오프라인 시험지 예제"].invoke()
    root.update()
    assert work.results and work.phase.index(work.phase.select()) == 2
    work.phase.select(0)
    root.update()
    assert work.sources["paper"].winfo_ismapped()
