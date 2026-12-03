"""Public synthetic regression for the whole-test handwritten heading importer (#9)."""

from pathlib import Path

import pytest
from PIL import Image

from nonsul_review.grading.auto_ingest import ingest
from nonsul_review.grading.auto_pipeline import run_auto_exam
from nonsul_review.grading.exam_workspace import read_workspace

PAPER = "문제 1 (4점)\n고정비와 공헌이익으로 손익분기 판매량을 구하시오.\n문제 2 (6점)\n주사위에서 짝수가 나올 확률을 설명하시오."
TEXT = "(1) 고정비를 공헌이익으로 나눈다.\n판매량은 40개다.\n\n(2) 주사위의 짝수는 2, 4, 6이다.\n확률은 3/6이다."


def inputs(folder, text=TEXT):
    files = [folder / n for n in ("시험지.md", "답안.md", "기준표.md")]
    files[0].write_text(PAPER, encoding="utf-8")
    files[1].write_text("수험번호: 연습01\n" + text, encoding="utf-8")
    table = "| id | criterion | level | points | descriptor |\n|---|---|---|---|---|\n| R1 | 설명 | none | 0 | 근거 누락 |\n| R1 | 설명 | full | %d | 근거 연결 |"
    files[2].write_text("문제 1\n" + table % 4 + "\n문제 2\n" + table % 6, encoding="utf-8")
    return files


def test_model_transcript_to_judge_input_and_workspace(tmp_path):
    paper, _, guide = inputs(tmp_path)
    answer = tmp_path / "스캔.png"
    Image.new("RGB", (650, 850), "white").save(answer)
    sent = []

    def ocr(_provider, _task, data, image=None):
        assert image[0] == "image/png"
        return dict(
            request_id=data["request_id"],
            page=1,
            text=TEXT,
            blank=False,
            uncertain=False,
            roster=dict(role="unknown", uncertain=False),
        ), {"response_model": "test-image"}

    def judge(_provider, _model, state, questions):
        blocks = state["answer_blocks"]
        sent.append(" ".join(blocks.values()))
        answers = {}
        for key, question in questions.items():
            choice = "full" if key.startswith("grade_") else next(iter(blocks))
            answers[key] = {
                "choice": choice,
                "probabilities": {k: float(k == choice) for k in question["criteria"]},
            }
        return {"answers": answers}, 0

    result = run_auto_exam(
        paper,
        answer,
        guide,
        tmp_path / "실행",
        pages_per_student=1,
        generate_fn=ocr,
        decision_fn=judge,
    )
    workspace = read_workspace(Path(result["workspace_path"]))
    student = workspace["students"][0]
    assert student["source_documents"][0]["pages"][0]["text"] == TEXT
    exam = student["reviewed_exam"]
    assert [m["label"] for m in exam["answer_heading_review"]["labels"]] == ["(1)", "(2)"]
    assert all(not q["auto_hold_reasons"] for q in exam["questions"])
    assert sorted(sent) == sorted(q["answer"] for q in exam["questions"])
    assert result["summary"]["complete"] == 1


@pytest.mark.parametrize(
    "source",
    [
        TEXT.replace("(2)", "(1)"),
        TEXT.replace("(1)", "(3)"),
        TEXT.split("(2)")[0],
        "증명을 두 단계로 나눈다.\n" + TEXT,
        "(1) 전개한다.\n(2) 이를 정리한다.",
        TEXT + "\n(1) 식을 다시 정리한다.",
        TEXT.replace("(1)", "문제 1"),
        TEXT.replace("(2)", "  (2)"),
        TEXT.replace("고정비를 공헌이익으로 나눈다.", "주사위의 짝수는 2, 4, 6이다.").replace(
            "판매량은 40개다.", "확률은 3/6이다."
        ),
    ],
)
def test_doubtful_mapping_holds_without_consuming_proof_steps(tmp_path, source):
    r = ingest(*inputs(tmp_path, source))
    exam = next(iter(r["exams"].values()))
    assert exam["answer_heading_review"]["status"] == "review"
    assert all(q["auto_hold_reasons"] for q in exam["questions"])
    assert source in r["documents"]["answer"]["pages"][0]["text"]


def test_explicit_questions_protect_inner_steps_and_subproblem_identifiers(tmp_path):
    txt = "문제 1\n(1) 고정비를 구한다.\n(2) 공헌이익을 구한다.\n문제 2\n주사위의 경우를 센다."
    result = ingest(*inputs(tmp_path, txt))
    exam = next(iter(result["exams"].values()))
    assert "answer_heading_review" not in exam
    assert "(2) 공헌이익" in exam["questions"][0]["answer"]
    assert not any(q["auto_hold_reasons"] for q in exam["questions"])
    files = inputs(tmp_path)
    files[0].write_text(PAPER.replace("고정비와", "(1) 고정비와"), encoding="utf-8")
    assert (
        next(iter(ingest(*files)["exams"].values()))["answer_heading_review"]["status"] == "review"
    )


def test_wide_and_circled_markers_keep_the_original_equation(tmp_path):
    result = ingest(
        *inputs(tmp_path, TEXT.replace("(1)", "（１）").replace("(2)", "②").replace("40", "４０"))
    )
    exam = next(iter(result["exams"].values()))
    assert exam["answer_heading_review"]["status"] == "mapped"
    assert [r["label"] for r in exam["answer_heading_review"]["labels"]] == ["（１）", "②"]
    assert "４０" in exam["questions"][0]["answer"]
