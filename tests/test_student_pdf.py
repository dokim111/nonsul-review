from contextlib import closing
from copy import deepcopy
from pathlib import Path

import pypdfium2 as pdfium
import pytest

from nonsul_review.grading.common import digest
from nonsul_review.grading.exam import demo_exam, finalize_exam, grade_exam
from nonsul_review.grading.feedback_return import approval_id
from nonsul_review.grading.student_pdf import (
    MissingGlyphError,
    preliminary_counts,
    save_return_pdfs,
)


def bundle(score, edited=None, adopted=True):
    stage = {
        "stage": 1,
        "comments": [{"quote": "학생의 인용", "text": "채택한 자동 문안"}],
        "instructor_reason": "강사 전용 코멘트",
    }
    stamp = digest(score)
    return {
        "workflow": {"score_hash": stamp, "stages": [stage]},
        "adopted_stage": 1 if adopted else None,
        "teacher_text": edited,
        "approval_id": approval_id(stage, stamp, edited) if adopted else None,
    }


def contents(file):
    pages = []
    with closing(pdfium.PdfDocument(file)) as doc:
        for page in doc:
            with closing(page), closing(page.get_textpage()) as tp:
                pages.append(tp.get_text_bounded())
    return pages


def test_batch_returns_include_only_current_adopted_text_and_leave_sources_alone(tmp_path):
    exam, proposed = demo_exam()
    prior = deepcopy(proposed)
    rows = proposed["questions"]
    edited = "마지막 단위를 다시 써보세요. $\\sqrt{4}$"
    rows[0]["feedback_review"] = bundle(rows[0]["score"], edited)
    rows[1]["feedback_review"] = bundle(rows[1]["score"], adopted=False)
    rows[1]["feedback"] = {"comments": ["미채택 자동 초안"]}
    src = tmp_path / "원본.pdf"
    src.write_bytes(b"unchanged scan")
    out = save_return_pdfs(
        tmp_path, {"가람": exam, "나래": exam, "마루": exam}, {"가람": proposed, "나래": prior}
    )
    a, b, c = sorted(out.glob("*.pdf"))
    text = contents(a)[0]
    assert "가람" in text and "점수 미확정" in text and "7 / 10점" not in text
    assert "4 / 4" not in text and "R1" not in text and "3 / 6" not in text
    assert "마지막 단위를 다시 써보세요" in text and "√" in text
    for off in ("강사 전용 코멘트", "채택한 자동 문안", "미채택 자동 초안", "나래"):
        assert off not in text
    assert "채택된 첨삭 없음" in text and "나래" in contents(b)[0]
    assert "마지막 단위를" not in contents(b)[0] and "미채점" in contents(c)[0]
    assert src.read_bytes() == b"unchanged scan"
    assert rows[0]["feedback_review"]["teacher_text"] == edited


def test_updated_score_held_and_zero_distinguished(tmp_path):
    e, r = demo_exam()
    old = bundle(r["questions"][0]["score"], "기존 점수 때 채택한 의견")
    changes = {q["id"]: {"R1": {"level": "none", "reason": "원본 재확인"}} for q in e["questions"]}
    final = finalize_exam(r, changes, "강사")
    final["questions"][0]["feedback_review"] = old
    exam2 = deepcopy(e)
    for q in exam2["questions"]:
        q["answer"] = ""
    held = grade_exam(exam2, "fixture", "fixture", "", {}, call=lambda *_: pytest.fail("call"))
    saved = save_return_pdfs(tmp_path, {"가람": e, "나래": exam2}, {"가람": final, "나래": held})
    a, b = sorted(saved.glob("*.pdf"))
    assert "강사 확정 · 총점 0 / 10점" in contents(a)[0]
    assert "기존 점수 때" not in contents(a)[0]
    assert "총점 보류" in contents(b)[0] and "점수 보류" in contents(b)[0]


def test_long_hangul_paginates_and_invalid_signature_does_not_publish(tmp_path):
    e, r = demo_exam()
    row = r["questions"][0]
    edited = "머리표식\n" + ("가나다라마바사 " + "1≤x≤2 ") * 600 + "\n마지막표식"
    row["feedback_review"] = bundle(row["score"], edited)
    pdf = next(save_return_pdfs(tmp_path, {"학생": e}, {"학생": r}).glob("*.pdf"))
    pages = contents(pdf)
    assert len(pages) > 1 and "머리표식" in pages[0] and "마지막표식" in pages[-1]
    content_lines = (line for page in pages for line in page.splitlines()[:-1])
    joined = "".join("".join(content_lines).split())
    assert joined.count("가나다라마바사") == 600 and joined.count("1≤x≤2") == 600
    prior = set(tmp_path.iterdir())
    row["feedback_review"]["approval_id"] = "invalid"
    with pytest.raises(ValueError, match="채택 확인"):
        save_return_pdfs(tmp_path, {"다른 학생": e, "학생": e}, {"학생": r})
    assert set(tmp_path.iterdir()) == prior


def test_unsupported_glyph_never_produces_partial_pdf(tmp_path):
    e, r = demo_exam()
    with pytest.raises(MissingGlyphError):
        save_return_pdfs(tmp_path, {"학생": e, "\U0001f9d0": e}, {"학생": r})
    assert list(Path(tmp_path).iterdir()) == []


def test_partial_marks_and_all_held_students_have_separate_denominators(tmp_path):
    from nonsul_review.grading.exam import prepare_exam

    table = """Q1
| id | criterion | level | points | descriptor |
|---|---|---|---|---|
| R1 | 조건 | none | 0 | 조건 누락 |
| R1 | 조건 | full | 2 | 조건 확인 |
| R2 | 단위 | none | 0 | 단위 누락 |
| R2 | 단위 | full | 3 | 단위 제시 |"""
    partial_exam = prepare_exam("Q1 (5점)\n답하라.", "Q1\n둘을 비교했다.", table)

    def partial(_judge, _model, _state, questions):
        return {
            "answers": {
                name: {
                    "choice": ("none" if name.startswith("grade_") else "b001"),
                    "probabilities": {
                        k: float(k == ("none" if name.startswith("grade_") else "b001"))
                        for k in question["criteria"]
                    },
                }
                for name, question in questions.items()
                if name.endswith("_0")
            }
        }, 0

    partial_result = grade_exam(partial_exam, "fixture", "fixture", "", {}, call=partial)
    item1, item2 = partial_result["questions"][0]["score"]["items"]
    assert item1["points"] == 0 and item2["points"] is None and partial_result["total"] is None
    exam, proposed = demo_exam()
    confirmed = finalize_exam(proposed, {}, "확인 강사")
    empty_exam = deepcopy(exam)
    for q in empty_exam["questions"]:
        q["answer"] = ""
    empty = grade_exam(
        empty_exam, "fixture", "fixture", "", {}, call=lambda *_: pytest.fail("call")
    )
    exams = {"가람": partial_exam, "나래": exam, "다솔": exam, "라온": empty_exam, "마루": exam}
    results = {"가람": partial_result, "나래": proposed, "다솔": confirmed, "라온": empty}
    original = deepcopy(results)
    assert preliminary_counts(exams, results) == (5, 4, 2, 3)
    dirs = [
        save_return_pdfs(tmp_path, exams, results, include_preliminary=mode)
        for mode in (False, True)
    ]
    hidden = [contents(p)[0] for p in sorted(dirs[0].glob("*.pdf"))]
    shown = [contents(p)[0] for p in sorted(dirs[1].glob("*.pdf"))]
    assert "총점 보류" in hidden[0] and "점수 보류" in hidden[0]
    assert "0 / 2" not in hidden[0] and "R1" not in hidden[0] and "만점" not in hidden[0]
    assert "잠정 항목 점수" in shown[0] and "0 / 2" in shown[0] and "R2 보류" in shown[0]
    assert "7 / 10" not in hidden[1] and "잠정 점수 · 총점 7 / 10" in shown[1]
    assert "Q1 잠정 점수 4 / 4" in shown[1]
    assert hidden[2:] == shown[2:] and "강사 확정 · 총점 7 / 10" in hidden[2]
    assert "총점 보류" in hidden[3] and "미채점" in hidden[4]
    assert results == original
