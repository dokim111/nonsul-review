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
    dialog.plans["main", "chatgpt-plan"] = plan
    dialog.feedback.set(True)
    dialog.default_maximum.set("보류")
    _, opts = dialog.options()
    assert opts["provider"] == opts["feedback_provider"] == "chatgpt-plan"
    assert opts["generate_fn"] is opts["feedback_generate"] is plan
    assert opts["default_maximum"] is None
    dialog.pages.set("0")
    with pytest.raises(ValueError, match="학생당 쪽 수"):
        dialog.options()


def test_subscriptions_first_selection_and_provider_specific_connection(
    desk, tmp_path, monkeypatch
):
    from types import SimpleNamespace

    # The user can register keys in advance; they do not opt into a billable generation route.
    desk.keys["anthropic"] = "fixture_only"
    dialog = set_files(desk.exam.auto_class(), tmp_path)
    assert dialog.generation.get() == ui.PLAN
    assert ui.JUDGES[dialog.judge.get()][0] == "jev"
    calls = []

    def connect(_desk, _parent, provider, done):
        calls.append(provider)
        done(SimpleNamespace(model=provider + "-model", session=SimpleNamespace(closed=False)))

    monkeypatch.setattr(ui.plan_connections_ui, "connect_plan", connect)
    google = next(label for label, p in ui.PLANS.items() if p == "google-plan")
    dialog.generation.set(google)
    dialog.connect("main")
    dialog.judge.set(ui.PLAN_JUDGE)
    dialog.feedback.set(True)
    claude = next(label for label, p in ui.PLANS.items() if p == "claude-plan")
    dialog.feedback_route.set(claude)
    with pytest.raises(ui.NeedsConnection):
        dialog.options()
    dialog.connect("feedback")
    _, opts = dialog.options()
    assert calls == ["google-plan", "claude-plan"]
    assert (opts["provider"], opts["model"], opts["feedback_provider"]) == (
        "google-plan",
        "google-plan-model",
        "claude-plan",
    )
    dialog.generation.set(ui.PLAN)
    with pytest.raises(ui.NeedsConnection):
        dialog.options()
    dialog.generation.set("Gemini Neon · API")
    with pytest.raises(ValueError, match="개인 구독"):
        dialog.options()


def test_class_roster_and_canonical_owner_from_menu(desk, tmp_path, monkeypatch):
    dialog = set_files(desk.exam.auto_class(), tmp_path)
    dialog.generation.set("GPT-6.2 Sol · API")
    dialog.input_settings()
    roster = tmp_path / "students.csv"
    roster.write_text("수험번호,이름\nA01,김민수\nA02,김민수", encoding="utf8")
    dialog.roster.set(str(roster))
    assert "명단 있음" in dialog.input_summary.get()
    assert dialog.options()[1]["roster_path"] == roster
    dialog.input_dialog.destroy()
    transcript = tmp_path / "transcripts.json"
    transcript.write_text(
        json.dumps({"answer": {"pages": [{"number": 1, "text": "Q1\n풀이"}]}}), encoding="utf8"
    )
    dialog.last_files = {"answer": tmp_path / "answer.md"}
    names = ["김민수 · A01", "김민수 · A02"]
    dialog.finished(
        {
            "summary": {},
            "issues": [{"role": "answer", "page": 1, "reason": "확인"}],
            "transcripts_path": str(transcript),
            "run_dir": str(tmp_path),
            "known_students": names,
        }
    )
    saved = []
    monkeypatch.setattr(
        engine, "save_page_override", lambda *args, **kw: saved.append(kw["student"])
    )
    dialog.fix_issue()
    win = next(w for w in dialog.window.winfo_children() if w.winfo_class() == "Toplevel")

    def walk(w):
        for child in w.winfo_children():
            yield child
            yield from walk(child)

    controls = list(walk(win))
    picker = next(w for w in controls if w.winfo_class() == "TCombobox")
    assert tuple(picker.cget("values")) == ("", *names, "새 학생 직접 추가…")
    picker.set(names[1])
    next(
        w for w in controls if w.winfo_class() == "TButton" and w.cget("text") == "쪽 수정 저장"
    ).invoke()
    assert saved == [names[1]]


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

    page_dialog = next(w for w in dialog.window.winfo_children() if isinstance(w, tk.Toplevel))
    tools = list(walk(page_dialog))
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


def test_answer_ocr_choice_is_separate_optional_and_survives_reopening(desk, tmp_path):
    from types import SimpleNamespace

    dialog = set_files(desk.exam.auto_class(), tmp_path)
    assert dialog.generation.get() == ui.PLAN
    assert dialog.answer_ocr_route.get() == ui.SAME
    assert dialog.ocr_connect.instate(["disabled"])
    dialog.generation.set(ui.CLAUDE)
    opus = SimpleNamespace(model=ui.CLAUDE_MODEL, session=SimpleNamespace(closed=False))
    sol = SimpleNamespace(model=ui.SOL_MODEL)
    dialog.plans["main", "claude-plan"] = opus
    dialog.answer_ocr_route.set(ui.PLAN)
    assert not dialog.ocr_connect.instate(["disabled"])
    # Text-only answer imports do not need to connect a second account.
    assert dialog.options()[1]["answer_ocr_provider"] is None
    image = tmp_path / "answer.png"
    image.write_bytes(b"fixture; options validation checks file, no model call")
    dialog.files["answer"].set(str(image))
    with pytest.raises(ui.NeedsConnection) as error:
        dialog.options()
    assert error.value.role == "answer"
    dialog.plans["answer", "chatgpt-plan"] = sol
    opts = dialog.options()[1]
    assert opts["generate_fn"] is opus and opts["answer_ocr_generate"] is sol
    assert opts["answer_ocr_model"] == ui.SOL_MODEL and opts["provider"] == "claude-plan"
    assert "학생 답안 전사" in dialog.details.get() and ui.SOL_MODEL in dialog.details.get()
    dialog.generation.set("Gemini Neon · API")
    dialog.judge.set("Gemini Decisions · 판단 API (권장)")
    dialog.close()
    other = desk.exam.auto_class()
    assert ui.JUDGES[other.judge.get()][0] == "gemini"
    assert other.generation.get() == "Gemini Neon · API" and other.answer_ocr_route.get() == ui.PLAN


def test_answer_review_switches_student_and_only_edits_selected_page(desk, tmp_path, monkeypatch):
    # A user opens this transient review window from the visible grading desk. Updating
    # the hidden parent instead stalls Aqua's nested update even when mainloop is responsive.
    desk.root.deiconify()
    desk.root.update()
    assert desk.root.winfo_viewable()
    dialog = set_files(desk.exam.auto_class(), tmp_path)
    dialog.last_files = {"answer": tmp_path / "answer.md"}
    called = []
    monkeypatch.setattr(ui, "edit_page", lambda dlg, role, page, path: called.append((role, page)))
    entries = []
    for first, name in ((1, "가명A"), (3, "가명B")):
        pages = [
            {"number": n, "text": f"원문 {name} {n}쪽", "source": "local_text"}
            for n in (first, first + 1)
        ]
        entries.append(
            {
                "name": name,
                "source_documents": [{"pages": pages}],
                "reviewed_exam": {
                    "questions": [
                        {"id": "Q1", "answer": f"{name} 풀이", "answer_pages": [first, first + 1]}
                    ]
                },
            }
        )
    dialog.finished({"issues": [], "summary": {}, "workspace": {"students": entries}})
    pane = dialog.mapping
    dialog.tabs.select(pane)
    desk.root.update()
    assert dialog.window.winfo_viewable() and pane.winfo_viewable()
    assert (
        pane.source.winfo_viewable() and pane.answer.winfo_viewable() and pane.edit.winfo_viewable()
    )
    assert pane.source.get("1.0", "end").strip().endswith("원문 가명A 1쪽")
    pane.page.set("2쪽")
    pane.render()
    pane.edit.invoke()
    assert called == [("answer", 2)]
    pane.student.set("가명B")
    pane.select_student()
    assert pane.current_page == 3
    assert "가명A" not in pane.source.get("1.0", "end")
    assert pane.answer.get("1.0", "end").strip() == "가명B 풀이"


def test_blank_exclusion_opens_selected_scan_first(desk, tmp_path, monkeypatch):
    from PIL import Image, ImageDraw

    from nonsul_review.grading.exam_input import read_exam_file

    dialog = set_files(desk.exam.auto_class(), tmp_path)
    pdf = tmp_path / "scan.pdf"
    frames = [Image.new("RGB", (90, 120), "white") for _ in range(2)]
    ImageDraw.Draw(frames[1]).text((10, 20), "x = 4", fill="#aaaaaa")
    frames[0].save(pdf, "PDF", save_all=True, append_images=frames[1:])
    doc = read_exam_file(pdf)
    doc["pages"][1].update(source="auto_transcription", status="review", blank_candidate=True)
    path = tmp_path / "transcripts.json"
    path.write_text(json.dumps({"answer": doc}), encoding="utf-8")
    dialog.result = {"run_dir": str(tmp_path), "transcripts_path": str(path)}
    errors = []
    monkeypatch.setattr(ui.messagebox, "showerror", lambda _, message, **kw: errors.append(message))
    ui.edit_page(dialog, "answer", 2, pdf)
    editor = next(w for w in dialog.window.winfo_children() if isinstance(w, tk.Toplevel))

    def descendants(widget):
        for child in widget.winfo_children():
            yield child
            yield from descendants(child)

    buttons = {
        w.cget("text"): w
        for w in descendants(editor)
        if w.winfo_class() in ("TButton", "TCheckbutton")
    }
    buttons["원본에서 백지 확인 · 제외"].invoke()
    buttons["쪽 수정 저장"].invoke()
    assert "원본 쪽" in errors[0] and not (tmp_path / "overrides.json").exists()
    buttons["원본 보기"].invoke()
    preview = next(w for w in editor.winfo_children() if isinstance(w, tk.Toplevel))
    assert preview.title() == "scan.pdf · 2쪽"
    assert any(w.cget("image") for w in descendants(preview) if w.winfo_class() == "TLabel")
    preview.destroy()
    buttons["쪽 수정 저장"].invoke()
    saved = json.loads((tmp_path / "overrides.json").read_text(encoding="utf-8"))
    assert saved == {"answer": {"2": {"exclude": True}}}
