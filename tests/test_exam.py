from copy import deepcopy

import pytest

from nonsul_review.grading.exam import (
    build_rubric,
    demo_exam,
    exam_batch_cost,
    exam_cost,
    finalize_exam,
    grade_exam,
    grade_exam_class,
    prepare_exam,
)


def decide(_judge, _model, _state, questions):
    answers = {}
    for name, question in questions.items():
        selected = "full" if name.startswith("grade_") else "b001"
        choices = list(question["criteria"])
        answers[name] = {
            "choice": selected,
            "probabilities": {c: float(c == selected) for c in choices},
        }
    return {"answers": answers, "model": "testing"}, 0.05


def generate_with_example_table(fields, maximum, generator, fixed):
    assert not fixed and generator == "generator"
    demo, _ = demo_exam()
    table = next(q["teacher"] for q in demo["questions"] if q["maximum"] == maximum)
    return build_rubric(dict(fields, teacher=table), maximum, generator, True)


def test_explicit_numbers_outrank_cover_and_appendix_stays_outside_exam():
    paper = (
        "1. 시험 안내\n공통 지문.\n<1> 구하시오. (4점)\n(1) 첫 소문항\n(2) 둘째 소문항\n"
        "<2> 서술하시오. (6점)\n국어Ⅱ를 비교한다.\n연습문제\n<1> 다른 연습. (100점)"
    )
    answer = "【2】\n학생 답안Ⅱ\n<1>\nⅢ×Ⅳ\n연습문제\n<1> 연습 답안"
    exam = prepare_exam(paper, answer)
    assert [(q["id"], q["maximum"]) for q in exam["questions"]] == [("Q1", 4), ("Q2", 6)]
    assert exam["questions"][0]["answer"] == "Ⅲ×Ⅳ"
    assert "(2) 둘째" in exam["questions"][0]["problem"]
    assert "1. 시험 안내" in exam["context"]
    assert exam["excluded"]["paper"].endswith("(100점)")
    assert "연습 답안" in exam["excluded"]["answer"]


def test_subquestion_does_not_claim_the_entire_question_maximum():
    exam = prepare_exam("논제 Ⅰ-1 (2점)\n계산\n논제 Ⅰ-2 (5점)\n설명\n논제 Ⅱ (3점)\n비교", "")
    first, second = exam["questions"]
    assert first["id"] == "Q1" and first["maximum"] is None
    assert "Ⅰ-2" in first["problem"]
    assert second["maximum"] == 3


def test_plain_markdown_and_empty_numbered_answers():
    exam = prepare_exam("# 1. 문항 (3점)\n지문\n2. 둘 (4점)", "1.\n2. (4점)")
    assert all(not q["answer"] for q in exam["questions"])
    missing = prepare_exam("문제 1 (3점)", "문제 1: 인라인 답안은 보존")
    assert "인라인 답안은 보존" in missing["questions"][0]["answer"]


def test_unassigned_answers_and_rubrics_block_all_requests():
    paper = "문제 1 (2점)\n첫째\n문제 2 (3점)\n둘째"
    exam = prepare_exam(paper, "문제 2\n둘째 답\n문제 3\n모름\n문제 2\n중복", "공통인지 불명확")
    assert "문제 3" in exam["unassigned"]["answer"] and "중복" in exam["unassigned"]["answer"]
    assert exam["unassigned"]["teacher"] == "공통인지 불명확"
    with pytest.raises(ValueError, match="미배정"):
        grade_exam(exam, "test", "m", "generator", {}, call=lambda *_: pytest.fail())
    with pytest.raises(ValueError, match="반복"):
        prepare_exam(paper + "\n문제 1 (4점)", "")


def test_unknown_maximum_prevents_work_and_fixed_table_can_supply_it():
    original, _ = demo_exam()
    table = original["questions"][0]["teacher"]
    exam = prepare_exam("문제 1\n배점을 밝히지 않은 문항", "답안", table)
    assert exam["questions"][0]["maximum"] == 4
    exam["questions"][0]["maximum"] = None
    with pytest.raises(ValueError, match="Q1.*만점"):
        exam_cost(exam, "test", "m", "g", {})


@pytest.mark.parametrize("problem", ["[[판독불가: 수식]]", "[[unreadable:formula]]"])
def test_unreadable_problem_prevents_prior_question_calls(problem):
    exam, _ = demo_exam()
    exam["questions"][1]["problem"] += problem
    with pytest.raises(ValueError, match="Q2.*판독"):
        grade_exam(exam, "test", "m", "g", {}, call=lambda *_: pytest.fail())


def test_invalid_table_or_answer_fails_before_first_paid_job():
    exam, _ = demo_exam()
    exam["questions"][0]["teacher"] = ""
    exam["questions"][1]["teacher"] += "\n| R1 | 속력과 단위 | full | 6 | 중복 |"
    with pytest.raises(ValueError, match="duplicate"):
        grade_exam(exam, "test", "m", "g", {}, call=lambda *_: pytest.fail())
    exam["questions"][1].update(teacher="", answer="---\nunclosed")
    with pytest.raises(ValueError, match="unclosed"):
        grade_exam(exam, "test", "m", "g", {}, call=lambda *_: pytest.fail())


def test_demo_total_and_question_evidence_remain_auditable():
    exam, result = demo_exam()
    assert result["is_demo"] and result["total"] == 7 and result["maximum"] == 10
    assert result["complete"] == 2 and result["status"] == "proposed"
    for q, row in zip(exam["questions"], result["questions"], strict=True):
        assert row["score"]["items"][0]["evidence_text"] in q["answer"]
        assert row["score"]["response_model"] == "illustrative-handwritten"
    changes = {"Q2": {"R1": {"level": "full", "reason": "교사가 원본에서 단위를 확인함"}}}
    final = finalize_exam(result, changes, "검토자")
    assert final["total"] == 10 and final["status"] == "expert_final" and final["is_demo"]
    item = final["questions"][1]["score"]["items"][0]
    assert item["original_machine_level"] == "partial" and item["reviewer_reason"]
    assert result["total"] == 7
    with pytest.raises(ValueError, match="확정할"):
        finalize_exam(final, {}, "검토자")
    with pytest.raises(ValueError, match="등록되지"):
        finalize_exam(result, {"Q3": {}}, "검토자")


def test_missing_answer_is_not_zero_and_can_be_assessed_by_instructor():
    exam, _ = demo_exam()
    exam["questions"][1]["answer"] = ""
    counted = []

    def count(*args):
        counted.append(True)
        return decide(*args)

    result = grade_exam(exam, "test", "m", "g", {}, call=count)
    assert len(counted) == 1
    assert result["total"] is None and result["complete"] == 1 and result["maximum"] == 10
    assert result["questions"][1]["score"]["items"][0]["review_reasons"] == [
        "empty_or_missing_answer"
    ]
    with pytest.raises(ValueError, match="Q2.*unresolved"):
        finalize_exam(result, {}, "검토자")
    final = finalize_exam(
        result, {"Q2": {"R1": {"level": "none", "reason": "백지 원본 확인"}}}, "검토자"
    )
    assert final["total"] == 4


def test_question_failure_retries_only_affected_call_and_shares_rubrics_across_students():
    exam, _ = demo_exam()
    exam["questions"][1]["teacher"] = "근거가 맞으면 풀이 과정에 점수를 부여한다."
    cache, attempts, rubrics, progress = {}, [], [], []

    def flaky(*args):
        text = args[2]["answer_blocks"]["b001"]
        attempts.append(text)
        if text.startswith("120") and attempts.count(text) == 1:
            raise RuntimeError("connection lost")
        return decide(*args)

    def build(*args):
        rubrics.append(args[0]["teacher"])
        return generate_with_example_table(*args)

    def submit(candidate):
        return grade_exam(
            candidate,
            "test",
            "m",
            "generator",
            cache,
            call=flaky,
            rubric_builder=build,
            on_update=lambda row: progress.append(row["id"]),
        )

    def cost(candidate):
        return exam_cost(candidate, "test", "m", "generator", cache)

    assert cost(exam) == {"rubrics": 1, "judgments": 2, "cached": 0}
    first = submit(exam)
    assert first["questions"][1]["error"] == "connection lost"
    assert first["total"] is None and first["complete"] == 1
    assert progress == ["Q1", "Q2"] and len(attempts) == 2 and len(rubrics) == 1
    assert cost(exam) == {"rubrics": 0, "judgments": 1, "cached": 1}
    assert submit(exam)["total"] == 10 and len(attempts) == 3
    assert cost(exam) == {"rubrics": 0, "judgments": 0, "cached": 2}
    another = deepcopy(exam)
    another["questions"][1]["answer"] = "다른 학생의 답안"
    assert cost(another) == {"rubrics": 0, "judgments": 1, "cached": 1}
    assert submit(another)["total"] == 10 and len(attempts) == 4 and len(rubrics) == 1
    another["questions"][1]["teacher"] += " 새 지침"
    assert cost(another) == {"rubrics": 1, "judgments": 1, "cached": 1}


def test_answer_uncertainty_is_held_and_document_mutation_detected():
    exam, result = demo_exam()
    exam["questions"][0]["answer"] = "900원 [[판독불가]]"
    held = grade_exam(exam, "test", "m", "g", {}, call=decide)
    assert "uncertain_transcription" in held["questions"][0]["score"]["items"][0]["review_reasons"]
    assert held["total"] is None
    result["questions"][0]["answer"] = "다른 원문"
    with pytest.raises(ValueError, match="답안 원문"):
        finalize_exam(result, {}, "검토자")


def test_optional_strict_threshold_replays_cached_raw_response_without_rebilling():
    exam, _ = demo_exam()
    count = []

    def respond(*args):
        raw, elapsed = decide(*args)
        count.append(1)
        for key, data in raw["answers"].items():
            if key.startswith("grade_"):
                data["probabilities"]["full"] = 0.62
                data["probabilities"]["none"] = 0.38
        return raw, elapsed

    cache = {}
    proposed = grade_exam(exam, "test", "m", "g", cache, call=respond)
    assert proposed["total"] == 10 and len(count) == 2
    exam["threshold"] = 0.70
    strict = grade_exam(exam, "test", "m", "g", cache, call=respond)
    assert len(count) == 2 and strict["complete"] == 0
    assert strict["questions"][0]["score"]["items"][0]["review_reasons"] == ["below_raw_threshold"]


def test_class_plan_counts_common_rubrics_once_and_handles_student_local_errors():
    exam, _ = demo_exam()
    for row in exam["questions"]:
        row["teacher"] = ""
    students = {"가": exam, "나": deepcopy(exam), "다": deepcopy(exam)}
    students["나"]["questions"][1]["answer"] = "나의 답"
    students["다"]["questions"][1]["answer"] = ""
    calls, generations, updates = [], [], []
    cache = {}

    def build(*args):
        generations.append(args[1])
        return generate_with_example_table(*args)

    def unreliable(*args):
        text = args[2]["answer_blocks"]["b001"]
        calls.append(text)
        if text == exam["questions"][0]["answer"] and calls.count(text) == 1:
            raise RuntimeError("공급자 오류")
        return decide(*args)

    def run():
        return grade_exam_class(
            students,
            "test",
            "m",
            "generator",
            cache,
            call=unreliable,
            rubric_builder=build,
            on_update=lambda name, row: updates.append((name, row["id"])),
        )

    assert exam_batch_cost(students, "test", "m", "generator", cache) == {
        "rubrics": 2,
        "judgments": 3,
        "cached": 0,
    }
    first = run()
    assert len(calls) == 3 and len(generations) == 2 and len(updates) == 6
    assert all(result["questions"][0]["error"] == "공급자 오류" for result in first.values())
    assert first["가"]["complete"] == first["나"]["complete"] == 1
    assert first["다"]["complete"] == 0
    second = run()
    assert len(calls) == 4 and len(generations) == 2
    assert second["가"]["total"] == second["나"]["total"] == 10
    assert second["다"]["total"] is None
    assert second["다"]["questions"][1]["score"]["items"][0]["review_reasons"] == [
        "empty_or_missing_answer"
    ]
    final = finalize_exam(
        second["다"],
        {"Q2": {"R1": {"level": "none", "reason": "학생 다의 원본 백지 확인"}}},
        "검수자",
    )
    assert final["total"] == 4 and second["가"]["total"] == 10


def test_class_validates_every_student_before_sending_any_documents():
    exam, _ = demo_exam()
    bad = deepcopy(exam)
    bad["questions"][1]["maximum"] = None
    with pytest.raises(ValueError, match="나:.*Q2"):
        grade_exam_class(
            {"가": exam, "나": bad}, "test", "m", "gen", {}, call=lambda *_: pytest.fail()
        )


def test_failed_shared_rubric_does_not_repeat_until_explicit_retry():
    exam, _ = demo_exam()
    exam["questions"][0]["teacher"] = ""
    other = deepcopy(exam)
    other["questions"][1]["answer"] += " 학생 나"
    students = {"가": exam, "나": other}
    generations = []

    def build(*args):
        generations.append(1)
        if len(generations) == 1:
            raise RuntimeError("생성 서비스 오류")
        return generate_with_example_table(*args)

    cache = {}

    def run():
        return grade_exam_class(
            students, "test", "m", "generator", cache, call=decide, rubric_builder=build
        )

    first = run()
    assert len(generations) == 1 and all(r["complete"] == 1 for r in first.values())
    second = run()
    assert len(generations) == 2 and all(r["total"] == 10 for r in second.values())


def test_explicit_appendix_numbers_do_not_hide_plain_numbered_main_questions():
    exam = prepare_exam("1. 첫째 (4점)\n2. 둘째 (6점)\n부록\n<1> 별도 연습 (100점)", "")
    assert [row["maximum"] for row in exam["questions"]] == [4, 6]
    assert "<1> 별도 연습" in exam["excluded"]["paper"]
    standalone = prepare_exam("연습문제\n문제 1 (4점)\n채점할 문항", "답안")
    assert standalone["questions"][0]["maximum"] == 4


def test_auto_page_hold_survives_standard_regrade_and_result_restore():
    from nonsul_review.grading.exam_workspace import check_result

    exam, previous = demo_exam()
    exam["questions"][0]["auto_hold_reasons"] = ["2쪽 백지 후보입니다. 원본을 확인하세요."]
    # An earlier full score for a partly transcribed answer cannot resolve a new page hold.
    with pytest.raises(ValueError):
        check_result(previous, exam)
    with pytest.raises(ValueError, match="Q1 원본 검토.*2쪽"):
        exam_cost(exam, "fixture", None, "", {})
    with pytest.raises(ValueError, match="Q1 원본 검토.*2쪽"):
        grade_exam_class(
            {"가상 학생": exam},
            "fixture",
            None,
            "",
            {},
            call=lambda *_: pytest.fail("unreviewed page sent to judge"),
        )

    exam["questions"][0]["auto_hold_reasons"] = []
    check_result(previous, exam)
    assert grade_exam(exam, "fixture", None, "", {}, call=decide)["complete"]
