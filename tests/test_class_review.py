import csv
from copy import deepcopy
from pathlib import Path

from nonsul_review.grading.class_review import review_items, save_gradebook
from nonsul_review.grading.exam import demo_exam


def test_gradebook_distinguishes_pending_missing_and_zero(tmp_path: Path):
    exam, result = demo_exam()
    zero = deepcopy(result)
    zero["total"] = 0
    for row in zero["questions"]:
        row["score"]["total"] = 0
    held = deepcopy(result)
    held["questions"][0]["score"] = None
    held.update(status="review_required", total=None)
    names = ("학생", " =sum(1,2)", "미응시", "0점")
    save_gradebook(
        tmp_path / "class.csv",
        dict.fromkeys(names, exam),
        dict(zip((names[0], names[1], names[3]), (result, held, zero))),
    )
    with (tmp_path / "class.csv").open(encoding="utf-8-sig", newline="") as stream:
        header, whole, partial, missing, bottom = list(csv.reader(stream))
    assert header == ["학생", "상태", "총점", "만점", "Q1", "Q2"]
    assert whole[1:3] == ["채점 제안", "7.0"]
    assert partial[:3] == ["' =sum(1,2)", "보류", ""]
    assert partial[4] == "" and partial[5]
    assert missing[1:3] == ["미채점", ""] and missing[4:] == ["", ""]
    assert bottom[2] == bottom[4] == bottom[5] == "0"


def test_review_items_prioritise_holds_and_skip_final():
    _, result = demo_exam()
    for row in result["questions"]:
        for item in row["score"]["items"]:
            item["raw_probability"] = 0.65
    assert review_items({"일반": result}) == []
    result["questions"][0]["score"]["items"][0]["raw_probability"] = 0.64
    result["questions"][1]["score"] = None
    final = {**result, "status": "expert_final"}
    assert review_items({"가": result, "나": final}) == [
        ("가", "Q2", "", "채점 오류", None),
        ("가", "Q1", "R1", "낮은 확신", 0.64),
    ]
