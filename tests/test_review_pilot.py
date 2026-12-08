import csv
from collections import Counter

from nonsul_review.grading.review_pilot import exam_case_key, save_route_schedule
from nonsul_review.grading.review_time import ReviewClock


def test_assignment_stable_balanced_links_time_and_keeps_content_local(tmp_path):
    students = {
        f"=이름{i}": {
            "questions": [
                {
                    "id": q,
                    "problem": "비공개 문제",
                    "answer": f"비공개 풀이{i}",
                    "score": {"total": 0},
                    "rubric": {"id": 1},
                }
                for q in ["1", "2"]
            ]
            + [{"id": "3", "score": None}]
        }
        for i in range(10)
    }
    path = tmp_path / "계획.csv"
    db = tmp_path / "시간.db"
    for third, expected in [(False, [5, 5]), (True, [3, 3, 4])]:
        assert save_route_schedule(path, students, db, include_third=third) == 20
        before = path.read_bytes()
        save_route_schedule(path, dict(reversed(students.items())), db, include_third=third)
        assert path.read_bytes() == before
        with path.open(encoding="utf-8-sig") as f:
            plan = list(csv.DictReader(f))
        assert [int(r["진행 순번"]) for r in plan] == list(range(1, 21))
        for q in ("1", "2"):
            ordered = [r["사전 배정 경로"] for r in plan if r["문항"] == q]
            assert all(a != b for a, b in zip(ordered, ordered[1:]))
            assert len(set(ordered[: len(expected)])) == len(expected)
            assert (
                sorted(Counter(r["사전 배정 경로"] for r in plan if r["문항"] == q).values())
                == expected
            )
        assert all(r["학생"].startswith("'=") for r in plan)
        assert "비공개" not in before.decode("utf-8-sig")
        clock = ReviewClock(db)
        try:
            row = students["=이름0"]["questions"][0]
            clock.set_context(exam_case_key("=이름0", row), "opus")
            selected = next(r for r in plan if r["학생"] == "'=이름0" and r["문항"] == "1")
            assert selected["익명 답안"] == clock.record()["answer"]
        finally:
            clock.close()
