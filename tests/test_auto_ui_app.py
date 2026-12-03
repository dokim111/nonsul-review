"""The desktop routes source files and credentials only after explicit run approval."""

import json
import time
from importlib import import_module

import pytest

from nonsul_review.grading.common import digest

tk = pytest.importorskip("tkinter")
ui = import_module("nonsul_review.grading.auto_ui")
app = import_module("nonsul_review.grading.app")
engine = import_module("nonsul_review.grading.auto_pipeline")


@pytest.fixture
def desk(monkeypatch):
    try:
        root = tk.Tk()
    except tk.TclError as err:
        if "display" in str(err).lower():
            pytest.skip("needs Tk display")
        raise
    root.withdraw()
    import urllib.request

    monkeypatch.setattr(urllib.request, "urlopen", lambda *_a, **_kw: pytest.fail("HTTP"))
    try:
        yield app.GradingDesk(root)
    finally:
        root.destroy()


def set_files(dialog, tmp_path):
    for kind in ("paper", "answer"):
        p = tmp_path / (kind + ".md")
        p.write_text("Q1\n연습", encoding="utf8")
        dialog.files[kind].set(str(p))
    dialog.files["output"].set(str(tmp_path))
    return dialog


def test_routes_confirm_once_progress_output_and_feedback(desk, tmp_path, monkeypatch):
    dialog = set_files(desk.exam.auto_class(), tmp_path)
    assert desk.exam.auto_class() is dialog
    desk.keys.update({"jev": "fixture", "anthropic": "fixture", "gemini": "fixture"})
    dialog.generation.set("Claude Opus 5.5 · API")
    dialog.feedback.set(True)
    dialog.feedback_route.set("Gemini Neon · API")
    _, options = dialog.options()
    assert options["gen_model"] == "claude-opus-5-5"
    assert options["feedback_model"] == "gemini-4-neon"
    assert options["default_maximum"] == 10
    assert options["policy"] == ""
    dialog.policy_choice.current(1)
    assert dialog.options()[1]["policy"] == ui.POLICIES[1]
    dialog.policy_choice.current(2)
    assert dialog.options()[1]["policy"] == ui.POLICIES[2]
    dialog.policy_choice.current(3)
    dialog.policy_choice.event_generate("<<ComboboxSelected>>")
    assert dialog.policy.get() == ""
    dialog.policy.set("  사용한 단위를 풀이에서 확인하세요.  ")
    calls = []

    def run(paper, answer, guide, out, **kw):
        assert guide is None and paper.is_file() and answer.is_file()
        assert kw["policy"] == "사용한 단위를 풀이에서 확인하세요."
        assert kw["generate_fn"] is ui.generate
        assert kw["feedback_generate"] is ui.generate
        kw["on_progress"]("모의 읽기")
        calls.append(kw)
        return {
            "summary": {"students": 2, "questions": 3, "complete": 2},
            "issues": [{"role": "answer", "page": 1, "reason": "쪽 배정 확인"}],
            "workspace_path": None,
            "run_dir": str(out),
            "issues_path": str(out / "issues.json"),
        }

    monkeypatch.setattr(engine, "run_auto_exam", run)
    confirms = []
    monkeypatch.setattr(
        ui.messagebox, "askokcancel", lambda title, msg, **kw: confirms.append(msg) or False
    )
    dialog.run()
    assert not calls and not desk.busy
    monkeypatch.setattr(
        ui.messagebox, "askokcancel", lambda title, msg, **kw: confirms.append(msg) or True
    )
    dialog.run()
    deadline = time.monotonic() + 5
    while desk.busy and time.monotonic() < deadline:
        desk.root.update()
        time.sleep(0.02)
    assert not desk.busy and not dialog.running and len(calls) == 1 and len(confirms) == 2
    assert "학생 2명" in dialog.stage.get()
    assert "쪽 배정 확인" in dialog.issues.item("0", "values")
    assert "학생·문항별 추가 생성" in confirms[-1]
    assert "사용한 단위를 풀이에서 확인하세요. (고정 배점표 우선)" in confirms[-1]


def test_plan_never_falls_back_to_api_and_optional_maximum(desk, tmp_path):
    dialog = set_files(desk.exam.auto_class(), tmp_path)
    dialog.generation.set(ui.PLAN)
    with pytest.raises(ValueError, match="구독 연결"):
        dialog.options()

    def plan(*_args):
        pass

    plan.model = "account-selected"
    dialog.plans["main"] = plan
    dialog.feedback.set(True)
    dialog.default_maximum.set("보류")
    _, opts = dialog.options()
    assert opts["provider"] == opts["feedback_provider"] == "chatgpt-plan"
    assert opts["generate_fn"] is opts["feedback_generate"] is plan
    assert opts["default_maximum"] is None
    dialog.pages.set("0")
    with pytest.raises(ValueError, match="학생당 쪽 수"):
        dialog.options()


def test_importing_feedback_shows_evidence_and_records_prior_score(desk, tmp_path, monkeypatch):
    exam = desk.exam
    exam.load_demo()
    doc = exam.snapshot()
    row = doc["students"][0]["result"]["questions"][0]
    row["feedback"] = {
        "status": "teacher_review_draft",
        "score_hash": digest(row["score"]),
        "comments": [
            {
                "criterion": "R1",
                "block": "b001",
                "quote": "900원",
                "comment": "곱셈에서 단위를 확인했어요.",
            }
        ],
    }
    path = tmp_path / "auto.json"
    path.write_text(json.dumps(doc), encoding="utf8")
    monkeypatch.setattr(ui.messagebox, "askyesno", lambda *_a, **_k: True)
    exam.open_snapshot(path)
    assert "곱셈에서 단위를" in exam.evidence.get("1.0", "end")
    desk.variables["reviewer"].set("연습 강사")
    exam.finalize()
    assert "이전 채점 기준" in exam.evidence.get("1.0", "end")


def test_held_unknown_maximum_can_be_reopened_without_changing_other_scores(
    desk, tmp_path, monkeypatch
):
    from nonsul_review.grading.exam import _report

    exam = desk.exam
    exam.load_demo()
    data = exam.snapshot()
    entry = data["students"][0]
    rows = entry["result"]["questions"]
    entry["reviewed_exam"]["questions"][1]["maximum"] = None
    rows[1].update(maximum=None, score=None, rubric=None, status="error", error="배점 확인")
    entry["result"] = _report(rows)
    path = tmp_path / "held.json"
    path.write_text(json.dumps(data), encoding="utf8")
    monkeypatch.setattr(ui.messagebox, "askyesno", lambda *_a, **_k: True)
    assert exam.open_snapshot(path)
    assert exam.snapshot()["students"][0]["result"]["total"] is None
    assert "보류" in exam.report.get()
    data["students"][0]["result"]["total"] = 4
    path.write_text(json.dumps(data), encoding="utf8")
    with pytest.raises(ValueError):
        exam.open_snapshot(path)


def test_exception_editor_updates_selected_original_page_without_model_calls(
    desk, tmp_path, monkeypatch
):
    dialog = set_files(desk.exam.auto_class(), tmp_path)
    transcript = tmp_path / "transcripts.json"
    transcript.write_text(
        json.dumps({"answer": {"pages": [{"number": 2, "text": "읽기어려운답안"}]}}),
        encoding="utf8",
    )
    dialog.last_files = {"answer": tmp_path / "answer.md"}
    dialog.finished(
        {
            "summary": {},
            "issues": [{"role": "answer", "page": 2, "reason": "배정 보류"}],
            "transcripts_path": str(transcript),
            "run_dir": str(tmp_path),
            "workspace_path": None,
        }
    )
    stored = []
    monkeypatch.setattr(engine, "save_page_override", lambda *a, **kw: stored.append((a, kw)))
    dialog.fix_issue()

    def walk(w):
        for child in w.winfo_children():
            yield child
            yield from walk(child)

    tools = list(walk(dialog.window))
    editor = next(w for w in tools if w.winfo_class() == "Text")
    assert editor.get("1.0", "end-1c") == "읽기어려운답안"
    editor.insert("end-1c", " 보완")
    button = next(
        w for w in tools if w.winfo_class() == "TButton" and w.cget("text") == "쪽 수정 저장"
    )
    button.invoke()
    assert stored == [
        (
            (str(tmp_path), "answer", 2),
            {"text": "읽기어려운답안 보완", "student": None, "exclude": False},
        )
    ]
    assert not desk.busy
