"""Round-trip fixed answers and real local rubric tables without a model call."""

import json
from copy import deepcopy

import pytest

from nonsul_review.grading.exam import demo_exam, finalize_exam
from nonsul_review.grading.exam_workspace import check_result, read_workspace
from nonsul_review.grading.subscription_grading import (
    REPLY,
    format_subscription_request,
    import_subscription_response,
    parse_chat_json,
    pending_students,
    prepare_subscription_request,
    validate_subscription_request,
)


def class_set():
    exam, _ = demo_exam()
    first = deepcopy(exam)
    first["questions"][0]["answer"] = "성명: 김수강\n학번: 2026-98765\n\n김수강의 풀이 300×3"
    return {"김수강": first, "정연구": exam}


def full_response(packet):
    students = {}
    for sid, questions in packet["students"].items():
        students[sid] = {}
        for qid, q in questions.items():
            criterion = packet["rubrics"][q["rubric_id"]]["items"]
            evidence = next(iter(q["answer_blocks"]), "absent")
            students[sid][qid] = {
                r["id"]: {"level": "full", "evidence": evidence} for r in criterion
            }
    return {"type": REPLY, "run_id": packet["run_id"], "students": students}


@pytest.mark.parametrize("provider", ["chatgpt", "claude", "gemini"])
def test_class_roundtrip_keeps_roster_private_and_verifies_real_scores(tmp_path, provider):
    exams = class_set()
    packet = prepare_subscription_request(exams, provider, "chosen model")
    text = format_subscription_request(packet)
    assert all(label not in text for label in ("김수강", "정연구", "2026-98765"))
    assert "b001" not in packet["students"]["S001"]["Q1"]["answer_blocks"]
    assert len(packet["rubrics"]) == 2
    assert (
        packet["run_id"] != prepare_subscription_request(exams, provider, "chosen model")["run_id"]
    )
    raw = full_response(packet)
    raw["students"]["S002"]["Q2"]["R1"]["level"] = "partial"
    results = import_subscription_response(
        exams, parse_chat_json(text), "```json\n" + json.dumps(raw) + "\n```"
    )
    assert results["김수강"]["total"] == 10
    assert results["정연구"]["total"] == 7
    row = results["김수강"]["questions"][0]["score"]
    assert row["items"][0]["evidence"] == "b002"
    assert row["items"][0]["evidence_text"] == "김수강의 풀이 300×3"
    assert row["items"][0]["raw_probability"] is None and row["items"][0]["distribution"] is None
    assert row["response_model"] is None and row["actual_cost"] is None
    assert row["requested_model"] == "chosen model"
    assert row["routing"] == {
        "route": "subscription_chat",
        "service": provider,
        "source": "user_reported_chat",
        "usage_verified": False,
    }
    for name, result in results.items():
        check_result(finalize_exam(result, {}, "교사"), exams[name])
    ws = {
        "schema_version": 1,
        "type": "whole_exam_workspace",
        "input_paper": "",
        "input_teacher": "",
        "source_documents": {"paper": [], "teacher": []},
        "students": [
            {
                "name": name,
                "source_documents": [],
                "input_answer": "",
                "reviewed_exam": exam,
                "result": results[name],
            }
            for name, exam in exams.items()
        ],
    }
    file = tmp_path / "class.json"
    file.write_text(json.dumps(ws), encoding="utf-8")
    assert read_workspace(file) == ws


@pytest.mark.parametrize(
    "mutation",
    [
        "missing_student",
        "extra_student",
        "missing_q",
        "missing_item",
        "level",
        "evidence",
        "wrong_run",
        "duplicate",
        "guessed_points",
        "not_object",
    ],
)
def test_rejects_bad_reply_as_a_whole(mutation):
    exams = class_set()
    packet = prepare_subscription_request(exams, "claude")
    raw = full_response(packet)
    students = raw["students"]
    item = students["S002"]["Q2"]["R1"]
    if mutation == "missing_student":
        del students["S002"]
    elif mutation == "extra_student":
        students["S099"] = {}
    elif mutation == "missing_q":
        del students["S002"]["Q2"]
    elif mutation == "missing_item":
        del students["S002"]["Q2"]["R1"]
    elif mutation == "level":
        item["level"] = "top"
    elif mutation == "evidence":
        item["evidence"] = "b999"
    elif mutation == "wrong_run":
        raw["run_id"] = "different"
    elif mutation == "duplicate":
        raw = json.dumps(raw).replace('"type":', '"type":"dup","type":', 1)
    elif mutation == "guessed_points":
        item["points"] = 999
    else:
        raw = "[]"
    with pytest.raises(ValueError):
        import_subscription_response(exams, packet, raw)


def test_fixed_only_and_mismatched_binding():
    exams = class_set()
    packet = prepare_subscription_request(exams, "gemini")
    tampered = deepcopy(packet)
    tampered["instructions"] = "different"
    with pytest.raises(ValueError):
        validate_subscription_request(exams, tampered)
    renamed = {"다른학생": exams["김수강"], "정연구": exams["정연구"]}
    with pytest.raises(ValueError):
        import_subscription_response(renamed, packet, full_response(packet))
    exams["김수강"]["questions"][0]["answer"] += " 123"
    with pytest.raises(ValueError):
        import_subscription_response(exams, packet, full_response(packet))
    exams["김수강"]["questions"][0]["teacher"] = "정의를 설명했는지 확인"
    with pytest.raises(ValueError, match="고정 배점표"):
        prepare_subscription_request(exams, "gemini")


def test_held_and_missing_answers_do_not_become_zero_or_fabricated_confidence():
    exams = class_set()
    exams["김수강"]["questions"][0]["answer"] = "성명: 김수강"
    exams["김수강"]["questions"][1]["answer"] += " [[판독불가]]"
    packet = prepare_subscription_request(exams, "chatgpt", "mock-request")
    raw = full_response(packet)
    raw["students"]["S002"]["Q1"]["R1"]["evidence"] = "absent"
    raw["students"]["S002"]["Q2"]["R1"]["level"] = "review"
    meta = {
        "provider": "chatgpt-plan",
        "route": "chatgpt-subscription",
        "requested_model": "mock-request",
        "response_model": "mock-response",
    }
    results = import_subscription_response(exams, packet, raw, sdk_metadata=meta)
    for result in results.values():
        assert result["total"] is None and result["status"] == "review_required"
        assert result["subscription_source"] == "official_chatgpt_account_client"
        for row in result["questions"]:
            assert row["score"]["items"][0]["points"] is None
            assert row["score"]["response_model"] == "mock-response"
    for key in ("provider", "route", "requested_model"):
        with pytest.raises(ValueError):
            import_subscription_response(
                exams, packet, raw, sdk_metadata={**meta, key: "unexpected"}
            )


def test_repeat_control_protects_instructor_finals_and_pending_edits():
    exams = dict.fromkeys(("not_attempted", "valid", "error", "abstained", "draft", "final"))
    complete = {"status": "proposed", "questions": [{"score": {"total": 0}}]}
    error = {"status": "review_required", "questions": [{"score": None}]}
    held = {"status": "review_required", "questions": [{"score": {"total": None}}]}
    results = {
        "valid": complete,
        "error": error,
        "abstained": held,
        "draft": error,
        "final": {"status": "expert_final", "questions": []},
    }
    edits = {"draft": {"Q1": {"R1": "full"}}}
    assert pending_students(exams, results, edits) == ["not_attempted", "error"]
    assert pending_students(exams, results, edits, regrade=True) == [
        "not_attempted",
        "valid",
        "error",
        "abstained",
        "draft",
    ]
