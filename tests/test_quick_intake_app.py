"""Exercise the guided intake using small synthetic local materials."""

from importlib import import_module
from pathlib import Path

import pytest

from nonsul_review.grading.exam_input import document_text

tk = pytest.importorskip("tkinter")
quick_intake = import_module("nonsul_review.grading.quick_intake")
exam_rubric_review = import_module("nonsul_review.grading.exam_rubric_review")
GradingDesk = import_module("nonsul_review.grading.app").GradingDesk
split_reviewed = import_module("nonsul_review.grading.exam_roster").split_reviewed

PROBLEM = "바구니에 든 사과의 개수를 구하시오."
TEACHER = f"Q1 (4점)\n문제 문구: {PROBLEM}\n정답이 세 개이면 4점, 나머지 0점."
FIXED = (
    "Q1\n| id | criterion | level | points | descriptor |\n|---|---|---|---|---|\n"
    "| R1 | 개수 | none | 0 | 개수가 다름 |\n| R1 | 개수 | full | 4 | 세 개 |"
)


@pytest.fixture
def desk(monkeypatch):
    import urllib.request

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if "display" in str(exc).lower():
            pytest.skip("requires Tk display")
        raise
    root.withdraw()
    monkeypatch.setattr(urllib.request, "urlopen", lambda *_a, **_kw: pytest.fail("network"))
    try:
        yield GradingDesk(root)
    finally:
        root.destroy()


def doc(name, *texts):
    return {
        "name": name,
        "sha256": "synthetic",
        "pages": [
            {"number": i, "text": text, "status": "ready", "source": "synthetic"}
            for i, text in enumerate(texts, 1)
        ],
    }


def test_excerpt_is_verified_against_teacher_text():
    assert quick_intake.confirmed_excerpt(f"Q1 (4점)\n{PROBLEM}", TEACHER)
    for bad in ("Q1\n", "Q1\n추측으로 작성한 문제", "Q1\n" + PROBLEM + "\nQ1\n" + PROBLEM):
        with pytest.raises(ValueError):
            quick_intake.confirmed_excerpt(bad, TEACHER)


@pytest.mark.parametrize("separate_paper", [False, True])
def test_stage_whole_class_then_prepare_without_paid_calls(desk, monkeypatch, separate_paper):
    work = desk.exam
    flow = quick_intake.QuickIntake(work)
    paper = "Q1 (4점)\n" + PROBLEM
    source = {
        "teacher": doc("rubric.pdf", TEACHER),
        "scan": doc("class.pdf", "수험번호: A01\nQ1\n3개", "수험번호: A02\nQ1\n4개"),
        "paper": doc("test.pdf", paper),
    }
    flow.paths = {"teacher": "rubric.pdf", "scan": "class.pdf"}
    if separate_paper:
        flow.paths["paper"] = "test.pdf"
    stages = []

    def files(_desk, paths, done):
        assert paths == list(flow.paths.values())
        stages.append("files")
        done([source[k] for k in flow.paths])

    def excerpt(_desk, text, done, _pick):
        assert text == TEACHER
        stages.append("excerpt")
        done(quick_intake.confirmed_excerpt(paper, text))

    def table(_desk, p, t, done):
        assert (p, t) == (paper, TEACHER)
        assert list(work.students) == ["학생 1"]
        stages.append("table")
        done(FIXED)

    def roster(_desk, path, scan, done):
        assert Path(path).name == "class.pdf" and scan is source["scan"]
        stages.append("roster")
        done(split_reviewed(scan, "A01: 1\nA02: 2"))

    monkeypatch.setattr(quick_intake, "review_files", files)
    monkeypatch.setattr(quick_intake, "choose_excerpt", excerpt)
    monkeypatch.setattr(exam_rubric_review, "review_teacher_table", table)
    monkeypatch.setattr(quick_intake, "assign_scan", roster)
    flow.review()
    assert stages == ["files", *([] if separate_paper else ["excerpt"]), "table", "roster"]
    assert work.phase.index("current") == 1
    assert work.sources["paper"].get("1.0", "end-1c") == paper
    assert work.sources["teacher"].get("1.0", "end-1c") == FIXED
    assert document_text(work.docs["teacher"][0]) == TEACHER
    assert work.docs["paper"][0]["name"] == ("test.pdf" if separate_paper else "rubric.pdf")
    assert list(work.students) == ["A01", "A02"]
    assert work.exams["A01"]["questions"][0]["maximum"] == 4
    assert work.exams["A01"]["questions"][0]["answer"] == "3개"
    assert work.students["A02"]["docs"][0]["assigned_pages"] == [2]
    assert not desk.busy and not work.results


def test_cancel_or_stale_materials_leave_original_exam_intact(desk, monkeypatch):
    work = desk.exam
    work.load_demo()
    original = work.snapshot()
    flow = quick_intake.QuickIntake(work)
    original_groups = flow.groups
    # A review window may be closed without invoking its accept callback.
    monkeypatch.setattr(exam_rubric_review, "review_teacher_table", lambda *_args: None)
    flow.review()
    assert work.snapshot() == original
    monkeypatch.setattr(quick_intake.messagebox, "askyesno", lambda *_a, **_k: False)
    flow.apply(original_groups)
    assert work.snapshot() == original
    # Do not overwrite edits made behind a document review window.
    work.sources["paper"].insert("end", "추가 후 보존")
    with pytest.raises(ValueError, match="시험 자료가 바뀌"):
        flow.apply(original_groups)
    assert work.sources["paper"].get("1.0", "end-1c").endswith("추가 후 보존")
