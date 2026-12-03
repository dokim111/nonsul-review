"""The published score schedule survives whole-paper imports without invented levels."""

from copy import deepcopy

import pytest

from nonsul_review.grading.exam import exam_batch_cost, prepare_exam
from nonsul_review.grading.exam_rubric import ai_proposal, local_proposal, skeleton, verify_fixed

PAPER = "문제 1 (6점)\n2+3을 설명.\n문제 2 (4점)\n4-1을 설명."
TABLE = (
    "문제 1 (6점)\n계산: 다른 결과 0점\n계산: 식만 맞음 2점\n계산: 결과까지 맞음 3점\n"
    "단위: 단위 없음 0점\n단위: 단위 있음 3점\n문제 2 (4점)\n논증: 누락 0점\n논증: 타당 4점"
)
RESPONSE = {
    "questions": [
        {
            "id": "Q1",
            "criteria": [
                {
                    "title": "계산",
                    "quotes": ["다른 결과 0점", "식만 맞음 2점", "결과까지 맞음 3점"],
                },
                {"title": "단위", "quotes": ["단위 없음 0점", "단위 있음 3점"]},
            ],
        },
        {"id": "Q2", "criteria": [{"title": "논증", "quotes": ["누락 0점", "타당 4점"]}]},
    ],
    "unresolved": [],
}


def test_table_round_trip_local_and_ai():
    local = local_proposal(PAPER, TABLE)
    assert local_proposal(PAPER, local) == local
    sent = []

    def fake(provider, instructions, data):
        sent.append(data)
        return RESPONSE, {}

    assert ai_proposal(PAPER, TABLE, "gemini", generate_fn=fake) == local
    assert set(sent[0]) == {"sections"} and list(sent[0]["sections"]) == ["Q1", "Q2"]
    assert verify_fixed(PAPER, TABLE, local) == local
    assert "| R1 | 계산 | partial1 | 2 | 식만 맞음 2점 |" in local
    exam = prepare_exam(PAPER, "문제 1\n5\n문제 2\n3", local)
    assert exam_batch_cost({"A": exam}, "jev", "jev-latest", None, {}) == {
        "rubrics": 0,
        "judgments": 2,
        "cached": 0,
    }


@pytest.mark.parametrize(
    "case",
    [
        "invented",
        "unresolved",
        "omit",
        "changed point",
        "missing zero",
        "wrong section",
        "bare points",
        "adjustment",
        "exception",
        "extra question",
    ],
)
def test_ambiguous_unverifiable_or_incomplete_ai_results_require_manual_review(case):
    response = deepcopy(RESPONSE)
    original = TABLE
    levels = response["questions"][0]["criteria"][0]["quotes"]
    if case == "invented":
        levels[0] = "임의 0점"
    if case == "unresolved":
        response["unresolved"] = ["판독 보류"]
    if case == "omit":
        levels.pop(1)
    if case == "changed point":
        levels[1] = "식만 맞음 1점"
    if case == "missing zero":
        levels.pop(0)
    if case == "wrong section":
        levels[0] = "누락 0점"
    if case == "bare points":
        levels[0] = "0점"
    if case == "adjustment":
        levels[1] = "식만 맞음 최대 2점"
        original = original.replace("식만 맞음 2점", levels[1])
    if case == "exception":
        original += "\n서로 다른 풀이를 사용하면 점수 대신 재검토"
    if case == "extra question":
        response["questions"].append({"id": "Q3", "criteria": []})
    with pytest.raises(ValueError):
        ai_proposal(PAPER, original, "gemini", generate_fn=lambda *args: (response, {}))


def test_human_approved_table_checks_paper_and_original_maxima_and_all_sections():
    fixed = local_proposal(PAPER, TABLE)
    bad = fixed.replace("| full | 4 |", "| full | 14 |")
    for paper, original, draft in [
        (PAPER, TABLE, bad),
        (PAPER, TABLE.replace("문제 1 (6점)", "문제 1 (9점)"), fixed),
        (PAPER, TABLE, skeleton(PAPER)),
        (PAPER, TABLE, fixed.split("## Q2")[0]),
        (PAPER, TABLE, fixed.replace("## Q2", "## Q2 (8점)")),
    ]:
        with pytest.raises(ValueError):
            verify_fixed(paper, original, draft)


def test_combined_teacher_guide_recognizes_only_confirmed_verbatim_question_lines():
    paper = "Q1 (6점)\n2+3을 설명.\n단위를 포함하세요.\nQ2 (4점)\n4-1을 설명."
    combined = TABLE.replace(
        "문제 1 (6점)", "문제 1 (6점)\n2+3을 설명.\n단위를 포함하세요."
    ).replace("문제 2 (4점)", "문제 2 (4점)\n4-1을 설명.")
    assert local_proposal(paper, combined) == local_proposal(PAPER, TABLE)
    for modified in (
        combined.replace("단위를 포함하세요.", "단위를 포함"),
        combined.replace("2+3을 설명.", "별도 조건\n2+3을 설명."),
    ):
        with pytest.raises(ValueError):
            local_proposal(paper, modified)
