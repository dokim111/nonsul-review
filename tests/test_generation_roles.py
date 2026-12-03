"""An optional transcription model receives only answer pages. No live account is needed."""

import json
from pathlib import Path

import pytest
from PIL import Image

from nonsul_review.grading.auto_pipeline import run_auto_exam
from nonsul_review.grading.claude_host import ClaudeHostSession
from nonsul_review.grading.generation_preferences import CLAUDE_MODEL, HOST_SELECTION, SOL_MODEL


def test_only_handwritten_answers_use_selected_sol_and_cached_run_is_free(tmp_path):
    paper, answers = tmp_path / "exam.png", tmp_path / "answers.png"
    Image.new("RGB", (96, 100), "#eee").save(paper)
    Image.new("RGB", (96, 100), "#ddd").save(answers)
    calls = []

    def page(packet, text, student=None):
        return {
            "request_id": packet["request_id"],
            "page": packet["page"],
            "text": text,
            "uncertain": False,
            "blank": False,
            "roster": {
                "student_name": None,
                "student_id": student,
                "role": "start",
                "uncertain": False,
                "sheet_page": 1,
                "sheet_total": 1,
            },
        }

    def opus(provider, task, packet, image=None):
        assert provider == "claude-plan"
        meta = {"requested_model": CLAUDE_MODEL, "response_model": None}
        if image is not None:
            assert packet["document_role"] == "paper"
            calls.append("opus paper")
            return page(packet, "문제 1 (3점)\n합을 구하시오."), meta
        if "materials" in packet:
            calls.append("opus rubric")
            return {
                "maximum": 3,
                "conflicts": [],
                "reference": "해설",
                "items": [
                    {
                        "id": "R1",
                        "criterion": "합",
                        "levels": {
                            "none": {"points": 0, "description": "누락"},
                            "full": {"points": 3, "description": "충족"},
                        },
                        "citations": [{"source": "P", "quote": "합을 구하시오."}],
                    }
                ],
            }, meta
        calls.append("opus feedback")
        block, quote = next(iter(packet["answer_blocks"].items()))
        return {
            "comments": [
                {
                    "criterion": "R1",
                    "block": block,
                    "quote": quote,
                    "comment": "계산을 확인했습니다.",
                }
            ]
        }, meta

    def sol(provider, task, packet, image=None):
        assert provider == "chatgpt-plan" and image and packet["document_role"] == "answer"
        calls.append("sol answer")
        observed = page(packet, "수험번호: A01\n문제 1\n답은 3이다.", "A01")
        observed["written_final_value"] = "864"
        return observed, {
            "requested_model": SOL_MODEL,
            "response_model": "actual-fixture-sol",
        }

    def judge(provider, model, state, questions):
        assert provider == "jev"
        calls.append("jev score")
        selections = {}
        for name, q in questions.items():
            chosen = "full" if name.startswith("grade_") else next(iter(state["answer_blocks"]))
            selections[name] = {
                "choice": chosen,
                "probabilities": {option: float(option == chosen) for option in q["criteria"]},
            }
        return {"answers": selections}, 0

    opts = dict(
        provider="claude-plan",
        gen_model=CLAUDE_MODEL,
        generate_fn=opus,
        answer_ocr_provider="chatgpt-plan",
        answer_ocr_model=SOL_MODEL,
        answer_ocr_generate=sol,
        feedback_provider="claude-plan",
        feedback_model=CLAUDE_MODEL,
        feedback_generate=opus,
        decision_fn=judge,
    )
    result = run_auto_exam(paper, answers, None, tmp_path / "out", **opts)
    assert calls == ["opus paper", "sol answer", "opus rubric", "jev score", "opus feedback"]
    assert result["summary"]["complete"] == 1
    source = json.loads((Path(result["run_dir"]) / "transcripts.json").read_text(encoding="utf-8"))
    answer_page = source["answer"]["pages"][0]
    assert answer_page["requested_model"] == SOL_MODEL and answer_page["status"] == "ready"
    assert "864" not in answer_page["text"] and answer_page["written_final_value"] == "864"
    advisories = [item for item in result["issues"] if item.get("kind") == "transcription_advisory"]
    assert len(advisories) == 1 and advisories[0]["reason"] == answer_page["transcription_notice"]
    assert result["summary"]["complete"] == 1 and advisories[0]["page"] == 1
    assert advisories[0] in json.loads(Path(result["issues_path"]).read_text(encoding="utf-8"))

    assert source["paper"]["pages"][0]["requested_model"] == CLAUDE_MODEL
    assert source["paper"]["pages"][0]["response_model"] is None
    assert not run_auto_exam(paper, answers, None, tmp_path / "out", **opts)["summary"][
        "new_requests"
    ]
    assert len(calls) == 5
    with pytest.raises(ValueError, match="구독을 연결"):
        run_auto_exam(
            paper,
            answers,
            None,
            tmp_path / "other",
            provider="anthropic",
            answer_ocr_provider="chatgpt-plan",
        )


def test_claude_host_default_and_host_override_do_not_invent_response_model(tmp_path, monkeypatch):
    session = ClaudeHostSession(root=tmp_path)
    monkeypatch.setattr(session, "_request", lambda *_: {"ok": True})
    try:
        for preferred in (CLAUDE_MODEL, HOST_SELECTION):
            session.preferred_model = preferred
            gen = session.generator()
            assert gen.model == preferred
            _, meta = gen("claude-plan", "전사", {})
            assert meta["requested_model"] == preferred
            assert meta["response_model"] is None
    finally:
        session.close()
