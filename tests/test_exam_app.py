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
        return exam.grade_exam(*args, call=judge, **kwargs)

    monkeypatch.setattr(exam_ui, "grade_exam", fake_grade)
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
