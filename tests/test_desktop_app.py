"""Exercise the desktop UI with the bundled example and no provider traffic."""

import importlib
import json
import os
import time
import urllib.request
from threading import Event

import pytest

from nonsul_review.grading.common import digest

tkinter = pytest.importorskip("tkinter")
app = importlib.import_module("nonsul_review.grading.app")


@pytest.fixture
def desk(monkeypatch):
    try:
        root = tkinter.Tk()
    except tkinter.TclError as exc:
        if "display" in str(exc).lower():
            pytest.skip(f"No graphical display for the Tk integration test: {exc}")
        raise

    def deny_network(*args, **kwargs):
        pytest.fail("A desktop offline test attempted to contact a provider")

    monkeypatch.setattr(urllib.request, "urlopen", deny_network)
    root.withdraw()
    window = app.GradingDesk(root)
    try:
        yield window
    finally:
        root.destroy()


def test_review_recommendation_preserves_points_and_excludes_the_boundary():
    criterion = {"points": 1, "maximum": 2, "raw_probability": 0.6499, "review_reasons": []}
    assert app.score_text(criterion) == ("1 / 2", "0.6499", "재검토 권장")
    criterion["raw_probability"] = 0.65
    assert app.score_text(criterion) == ("1 / 2", "0.6500", "")
    criterion.update(points=None, review_reasons=["judge_abstained"])
    assert app.score_text(criterion)[0] == "보류"
    assert "judge_abstained" in app.score_text(criterion)[2]


def test_review_export_keeps_audit_and_invalidates_a_changed_answer(desk, tmp_path, monkeypatch):
    desk.load_demo()
    desk.root.update()
    assert (desk.score["total"], desk.score["maximum"], desk.score["is_demo"]) == (6, 10, True)
    original_hash = digest(desk.score)
    desk.rows.selection_set("R1")
    desk.detail()
    assert "12{,}000" in desk.details.get("1.0", "end")

    replies = iter(["partial", "식은 맞았으나 일부 근거가 생략됨"])
    monkeypatch.setattr(app.simpledialog, "askstring", lambda *a, **kw: next(replies))
    desk.edit_item()
    desk.variables["reviewer"].set("테스트 검수자")
    desk.confirm_score()
    assert desk.score["total"] == 5
    assert desk.score["status"] == "expert_final"
    assert desk.score["parent_hash"] == original_hash
    assert desk.score["review_edits"]["R1"]["level"] == "partial"

    file = tmp_path / "review.json"
    monkeypatch.setattr(app.filedialog, "asksaveasfilename", lambda **kw: str(file))
    desk.keys["jev"] = "mock-session-key-do-not-write"
    desk.export()
    raw = file.read_text(encoding="utf-8")
    assert desk.keys["jev"] not in raw
    record = json.loads(raw)
    assert record["score"]["review_edits"] == desk.score["review_edits"]
    assert record["score"]["items"][0]["original_machine_level"] == "full"
    assert record["review_threshold"] == 0.65

    desk.fields["answer"].insert("end", " 다른 학생 원문")
    desk.root.update()
    assert desk.score is None
    assert desk.rubric is not None
    assert not desk.rows.get_children()


def test_late_provider_response_cannot_replace_changed_input(desk, monkeypatch):
    desk.load_demo()
    desk.root.update()
    old = desk.score
    began, release = Event(), Event()
    monkeypatch.setenv("TYPESAFE_API_KEY", "old-test-key")
    desk.keys["jev"] = "ephemeral-test-key"
    keys_seen = []

    def offline_decision(provider, model, state, questions):
        keys_seen.append(os.environ["TYPESAFE_API_KEY"])
        began.set()
        assert release.wait(8)
        return old["raw_response"], 0

    monkeypatch.setattr(app, "decision", offline_decision)
    desk.run_grade()
    try:
        assert began.wait(5)
        desk.fields["answer"].insert("end", " 채점 중 추가된 문장")
        desk.root.update()
        assert desk.score is None
    finally:
        release.set()
    until = time.monotonic() + 8
    while desk.busy and time.monotonic() < until:
        desk.root.update()
        time.sleep(0.01)
    assert not desk.busy
    assert desk.score is None
    assert keys_seen == ["ephemeral-test-key"]
    assert os.environ["TYPESAFE_API_KEY"] == "old-test-key"
