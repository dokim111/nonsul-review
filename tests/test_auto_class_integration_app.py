"""Drive one confirmation through the real class workflow. Only provider responses are fixtures."""

import csv
import time
from collections import Counter
from pathlib import Path

import pytest

from nonsul_review.grading import auto_pipeline
from nonsul_review.grading.exam_workspace import read_workspace

tk = pytest.importorskip("tkinter")
from nonsul_review.grading import app, auto_ui  # noqa: E402


@pytest.mark.parametrize("judge", ["jev", "plan"])
def test_one_click_class_reuses_rubrics_and_only_resumes_changed_student(
    tmp_path, monkeypatch, judge
):
    import pypdfium2 as pdfium

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if "display" in str(exc).lower():
            pytest.skip(str(exc))
        raise
    try:
        desk = app.GradingDesk(root)
        if judge == "jev":
            desk.keys.update(jev="fixture", openai="fixture")
        paper = tmp_path / "paper.md"
        paper.write_text("\n".join(f"Q{i} (3점)\n설명 {i}" for i in (1, 2, 3)), encoding="utf8")
        source = tmp_path / "answers.pdf"
        doc = pdfium.PdfDocument.new()
        pages = {}
        for owner, count in (("A01", 4), ("B02", 4), ("C03", 3)):
            for index in range(1, count + 1):
                doc.new_page(90, 120).close()
                text = f"Q{index}\n{owner[0]} 풀이 {index}"
                if index == 1:
                    text = f"수험번호: {owner}\n{text}"
                pages[len(pages) + 1] = text if index < count else ""
        doc.save(str(source))
        doc.close()
        calls = Counter()
        confirmations = []

        def generate(provider, task, packet, image=None):
            if image is not None:
                calls["scan"] += 1
                n = packet["page"]
                text = pages[n]
                sid = text.splitlines()[0][5:].strip() if text.startswith("수험번호:") else None
                return {
                    "request_id": packet["request_id"],
                    "page": n,
                    "text": text,
                    "blank": not text,
                    "uncertain": False,
                    "roster": {
                        "student_name": None,
                        "student_id": sid,
                        "uncertain": False,
                        "role": "start" if sid else "unknown",
                        "sheet_page": None,
                        "sheet_total": None,
                    },
                }, {}
            if "materials" in packet:
                calls["rubric"] += 1
                return {
                    "maximum": 3,
                    "conflicts": [],
                    "reference": "예시",
                    "items": [
                        {
                            "id": "R1",
                            "criterion": "논증",
                            "levels": {
                                "none": {"points": 0, "description": "누락"},
                                "full": {"points": 3, "description": "충족"},
                            },
                            "citations": [{"source": "P", "quote": packet["problem"][-4:]}],
                        }
                    ],
                }, {}
            if packet.get("type") == "subscription_question_grading_v1":
                assert judge == "plan" and provider == "google-plan"
                calls["grade"] += 1
                return {
                    "request_id": packet["request_id"],
                    "items": {
                        "R1": {"level": "full", "evidence": next(iter(packet["answer_blocks"]))}
                    },
                }, {
                    "provider": provider,
                    "route": "google-antigravity-subscription",
                    "requested_model": "test-plan-model",
                    "response_model": None,
                }
            calls["feedback"] += 1
            block, quote = next(iter(packet["answer_blocks"].items()))
            return {
                "comments": [
                    {"criterion": "R1", "block": block, "quote": quote, "comment": "풀이 확인"}
                ]
            }, {}

        def decide(provider, model, state, questions):
            assert judge == "jev" and provider == "jev" and model == "jev-latest"
            calls["grade"] += 1
            selected = next(iter(state["answer_blocks"]))
            answers = {}
            for name, question in questions.items():
                choice = "full" if name.startswith("grade_") else selected
                answers[name] = {
                    "choice": choice,
                    "probabilities": {k: float(k == choice) for k in question["criteria"]},
                }
            return {"answers": answers}, 0

        run = auto_pipeline.run_auto_exam

        def with_fixtures(*args, **options):
            return run(*args, **options, decision_fn=decide)

        monkeypatch.setattr(auto_pipeline, "run_auto_exam", with_fixtures)
        monkeypatch.setattr(auto_ui, "generate", generate)
        monkeypatch.setattr(
            auto_ui.messagebox,
            "askokcancel",
            lambda title, msg, **kw: confirmations.append(title) or True,
        )
        monkeypatch.setattr(
            auto_ui.messagebox, "showerror", lambda title, msg, **kw: pytest.fail(msg)
        )

        ui = auto_ui.open_auto_exam(desk.exam)
        for key, path in (("paper", paper), ("answer", source), ("output", tmp_path / "output")):
            ui.files[key].set(str(path))
        ui.judge.set(next(k for k, pair in auto_ui.JUDGES.items() if pair[0] == judge))
        gen = "google-plan" if judge == "plan" else "openai"
        ui.generation.set(next(k for k, code in auto_ui.ROUTES.items() if code == gen))
        if judge == "plan":

            def subscription(*args, **kwargs):
                return generate(*args, **kwargs)

            subscription.model = "test-plan-model"
            ui.plans[("main", "google-plan")] = subscription
            monkeypatch.setattr(
                desk, "accounts", lambda *_a: pytest.fail("unrequested developer key")
            )
        ui.pages.set("4")
        ui.feedback.set(True)

        def submit():
            ui.go.invoke()
            deadline = time.monotonic() + 15
            while (ui.running or desk.busy) and time.monotonic() < deadline:
                root.update()
                time.sleep(0.01)
            assert not ui.running and ui.result, ui.stage.get()
            return ui.result

        unchecked = submit()
        assert calls["scan"] == 11
        assert unchecked["summary"]["complete"] == 0
        assert len(confirmations) == 1
        for page in (4, 8, 11):
            with pytest.raises(ValueError, match="원본 쪽"):
                auto_pipeline.save_page_override(unchecked["run_dir"], "answer", page, exclude=True)
            auto_pipeline.save_page_override(
                unchecked["run_dir"], "answer", page, exclude=True, source_checked=True
            )
        first = submit()
        assert calls == {"scan": 11, "rubric": 3, "grade": 6, "feedback": 6}
        assert len(confirmations) == 2
        assert first["summary"]["complete"] == 2
        assert all(not i.get("student", "").endswith(("A01", "B02")) for i in first["issues"])
        snap = read_workspace(first["workspace_path"])
        if judge == "plan":
            result = snap["students"][0]["result"]
            assert result["subscription_source"] == "automatic_subscription"
            assert result["questions"][0]["score"]["items"][0]["raw_probability"] is None
        scores = {s["name"][-3:]: s["result"]["total"] for s in snap["students"]}
        assert scores == {"A01": 9, "B02": 9, "C03": None}
        with Path(first["csv_path"]).open(encoding="utf-8-sig") as f:
            assert [r["총점"] for r in csv.DictReader(f)] == ["9.0", "9.0", ""]
        again = submit()
        assert not again["summary"]["new_requests"]
        auto_pipeline.save_page_override(first["run_dir"], "answer", 10, student="수험번호 C03")
        resumed = submit()
        assert calls == {"scan": 11, "rubric": 3, "grade": 8, "feedback": 8}
        assert resumed["summary"]["complete"] == 2
    finally:
        root.destroy()
