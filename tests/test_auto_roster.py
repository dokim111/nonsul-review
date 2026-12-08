"""Offline original-page identity and continuity fixtures; no model or student material."""

import pytest

from nonsul_review.grading.auto_roster import assign_automatically


def page(n, text="풀이", **meta):
    return {"number": n, "text": text, "status": "ready", "roster": meta}


def assign(*pages, size=None):
    report = assign_automatically({"pages": list(pages)}, size)
    attributed = [p for group in report["groups"].values() for p in group]
    held = [row["page"] for row in report["unresolved"]]
    assert sorted(attributed + held + report["excluded"]) == sorted(p["number"] for p in pages)
    return report["groups"], held, report["excluded"]


def test_no_implicit_two_page_assumption_original_pages_and_positive_continuation():
    g, held, _ = assign(
        page(1, "이름: 가람\n답안지 1/3\n첫 풀이"),
        page(2),
        page(3),
        page(4),
        page(5, "이름: 마루"),
        page(6, "답안지 뒷면\n풀이"),
        page(7),
    )
    assert g == {"가람": [1, 2, 3], "마루": [5, 6]} and held == [4, 7]


def test_name_on_each_page_and_distinct_identifiers_for_two_students_with_identical_name():
    g, held, _ = assign(
        page(8, "성명: 가람   수험번호: A01"),
        page(9, student_id="A01"),
        page(10, "성명: 가람\n수험번호: B02"),
        page(11, student_name="가람"),
        page(12, "수험번호: B02"),
    )
    assert g == {"가람 (A01)": [8, 9], "가람 (B02)": [10, 12]}
    assert held == [11]
    g, held, _ = assign(page(1, "이름: 마루"), page(2, "이름: 마루"), page(3, "이름: 하늘"))
    assert g == {"마루": [1, 2], "하늘": [3]} and not held


def test_unlabelled_front_and_interior_held_when_anchors_disagree_and_after_uncertain():
    g, held, _ = assign(
        page(1),
        page(2, "이름: 가람\n답안지 1/3"),
        page(3),
        page(4, "이름: 마루\n답안지 3/3"),
        page(5, student_name="가람", uncertain=True),
        page(6, role="continuation"),
        page(7, "이름: 하늘"),
    )
    assert g == {"가람": [2], "마루": [4], "하늘": [7]}
    assert held == [1, 3, 5, 6]


def test_fixed_size_validated_against_positions_and_names_and_confident_blank():
    g, held, excluded = assign(
        page(1, "이름: 가람"),
        page(2),
        page(3),
        {**page(4, ""), "status": "excluded", "confirmed_blank": True, "reviewed": True},
        page(5, "이름: 마루"),
        page(6),
        page(7),
        {**page(8, ""), "status": "excluded", "confirmed_blank": True, "reviewed": True},
        page(9),
        size=4,
    )
    assert g == {"가람": [1, 2, 3], "마루": [5, 6, 7]} and held == [9] and excluded == [4, 8]
    g, held, _ = assign(page(1), page(2, "이름: 가람", role="start"), page(3), page(4), size=2)
    assert g == {"가람": [2]} and held == [1, 3, 4]
    g, held, _ = assign(page(1, "이름: 가람"), page(2), page(3, "이름: 마루"), page(4), size=4)
    assert g == {"가람": [1], "마루": [3]} and held == [2, 4]
    g, held, _ = assign(page(1), page(2), page(3), size=2)
    assert g == {} and held == [1, 2, 3]
    assert assign(page(1), page(2), page(3), page(4), size=2)[0] == {
        "익명 학생 01": [1, 2],
        "익명 학생 02": [3, 4],
    }


def test_manual_identity_overrides_stale_ocr_without_overriding_transcription_failure():
    g, held, _ = assign(
        {
            **page(1, "이름: 가람", student_name="오류", uncertain=True),
            "verified_student": "직접 확인 A",
        },
        {**page(2, student_id="옛번호"), "verified_student": "직접 확인 A"},
        {**page(3), "status": "review", "verified_student": "직접 확인 A"},
        page(4, "이름: 가람", student_name="마루"),
        page(5, student_name="B", confidence=0.2),
        page(6, "이름: 하늘\n[[판독불가]]"),
    )
    assert g == {"직접 확인 A": [1, 2]} and held == [3, 4, 5, 6]


def test_discontinuous_page_numbers_do_not_bridge_and_blank_exclusion_never_makes_student():
    g, held, excluded = assign(page(3, role="continuation"), page(1, student_name="가람"))
    assert g == {"가람": [1]} and held == [3] and not excluded
    all_blank = [
        {**page(n, ""), "status": "excluded", "confirmed_blank": True, "reviewed": True}
        for n in (1, 2)
    ]
    assert assign(*all_blank, size=2) == ({}, [], [1, 2])
    with pytest.raises(ValueError):
        assign(page(1), page(1))
    with pytest.raises(ValueError):
        assign(page(1), size=True)


def test_no_propagation_through_disputed_transcription_or_unverified_excluded_cover():
    a = page(1, "성명: 가람\n답안지 1/2")
    b = {**page(2, "성명: 하늘", student_id="A09"), "status": "needs_transcription"}
    c = page(3, "수험번호: A09", student_name="마루")
    assert assign(a, b, c) == ({"가람": [1], "마루 (A09)": [3]}, [2], [])
    assert assign({**page(1, ""), "status": "excluded"}, page(2), size=2) == ({}, [2], [1])


def test_unmarked_first_sheet_is_not_claimed_by_a_later_named_back_without_a_front_marker():
    g, held, _ = assign(page(1), page(2, student_name="나래", sheet_page=2, sheet_total=2))
    assert g == {"나래": [2]} and held == [1]
    g, held, _ = assign(
        page(1, "답안지 1/2\n계산"), page(2, student_name="나래", sheet_page=2, sheet_total=2)
    )
    assert g == {"나래": [1, 2]} and not held


def test_same_name_without_id_on_separated_sheets_is_not_silently_merged():
    g, held, _ = assign(page(1, "성 명: 가람"), page(2, "성명: 마루"), page(3, "이 름: 가람"))
    assert g == {"마루": [2]} and held == [1, 3]


@pytest.mark.parametrize("printed", ["답안지 1", "답안 1/2", "답안 1쪽"])
def test_numbered_answer_headings_are_distinct_from_a_printed_sheet_number(printed):
    from nonsul_review.grading.auto_roster import PAGE

    text = "성명: 김강사\n답안 1\n정답 A\n답안 2\n정답 B"
    assert PAGE.fullmatch(printed)
    assert not PAGE.fullmatch("답안 1") and not PAGE.fullmatch("답안 2")
    assert assign(page(1, printed + "\n" + text)) == ({"김강사": [1]}, [], [])
