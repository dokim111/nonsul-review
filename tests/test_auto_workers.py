"""Exercise class workers with deterministic citations, real local checks and no service traffic."""

from __future__ import annotations

from copy import deepcopy
from threading import Barrier, Lock

from nonsul_review.grading.auto_workers import auto_grade_class, auto_plan
from nonsul_review.grading.common import digest
from nonsul_review.grading.exam import demo_exam, finalize_exam
from nonsul_review.grading.exam_workspace import check_result


def examples():
    original, _ = demo_exam()
    for q in original["questions"]:
        q["teacher"] = "풀이와 단위를 확인합니다."
    original["policy"] = "같은 계산은 한 번 인정"
    first, second = deepcopy(original), deepcopy(original)
    second["questions"][0]["answer"] += " 따라서 900원."
    return {"A": first, "B": second}


class Models:
    def __init__(self, concurrent=False):
        self.requests = []
        self.lock = Lock()
        self.barrier = Barrier(2, timeout=3) if concurrent else None
        self.invalid_feedback = False
        self.bad_rubric = False

    def record(self, stage, data):
        with self.lock:
            self.requests.append((stage, deepcopy(data)))

    def rubric(self, provider, task, data):
        self.record("rubric", data)
        if self.barrier:
            self.barrier.wait()
        levels = {
            "zero": {"points": 0, "description": "없음"},
            "full": {"points": data["maximum"], "description": "충족"},
        }
        item = {
            "id": "R1",
            "criterion": "답안",
            "levels": levels,
            "citations": [{"source": "P", "quote": data["problem"][:5]}],
        }
        return {
            "conflicts": ["고정 만점과 충돌"] if self.bad_rubric else [],
            "maximum": data["maximum"],
            "reference": "정답",
            "items": [item],
        }, {"provider": provider}

    def judge(self, provider, model, state, questions):
        self.record("judge", state)
        selected = {"grade_0": "full", "evidence_0": "b001"}
        answers = {
            k: {
                "choice": v,
                "probabilities": {label: float(label == v) for label in questions[k]["criteria"]},
            }
            for k, v in selected.items()
        }
        return {"model": "test", "answers": answers}, 1

    def feedback(self, provider, task, data):
        self.record("feedback", data)
        return {
            "comments": [
                {
                    "criterion": "R1",
                    "block": "b001",
                    "quote": "invented"
                    if self.invalid_feedback
                    else data["answer_blocks"]["b001"][:3],
                    "comment": "근거를 확인하세요.",
                }
            ]
        }, {"provider": provider}

    def options(self):
        return dict(
            judge="gemini",
            rubric_provider="openai",
            feedback_provider="anthropic",
            decision_fn=self.judge,
            rubric_generate=self.rubric,
            feedback_generate=self.feedback,
            workers=2,
            policy="같은 계산은 한 번 인정",
        )


def test_bounded_question_parallelism_once_per_rubric_source_then_resumes():
    models = Models(concurrent=True)
    exams = examples()
    cache = {}
    seen, snapshots = [], []
    config = models.options()
    plan = auto_plan(exams, cache=cache, **config)
    assert (
        plan["rubrics"],
        plan["judgments"],
        plan["feedback"],
        plan["workers"],
        plan["max_calls"],
    ) == (2, 3, 3, 2, 13)
    assert not models.requests
    results = auto_grade_class(
        exams,
        cache=cache,
        on_progress=lambda *x: seen.append(x),
        on_checkpoint=snapshots.append,
        **config,
    )
    assert len(snapshots) == 4 and all(s is not cache for s in snapshots)
    assert sorted(p[0] for p in seen) == [1, 2, 3, 4]
    for stage, expected in (("rubric", 2), ("judge", 3), ("feedback", 3)):
        layer = [d for label, d in models.requests if label == stage]
        assert len(layer) == expected
        if stage == "rubric":
            assert all(
                "answer_blocks" not in d and d["policy"] == "같은 계산은 한 번 인정" for d in layer
            )
    for name, r in results.items():
        check_result(r, exams[name])
        assert r["total"] == 10 and r["status"] == "proposed"
        rows = r["questions"]
        for row in rows:
            assert row["feedback"]["status"] == "teacher_review_draft"
            assert row["feedback"]["score_hash"] == digest(row["score"])
            assert "quote" in row["feedback"]["comments"][0]
    before = len(models.requests)
    assert auto_plan(exams, previous=results, **config)["max_calls"] == 0
    assert auto_grade_class(exams, previous=results, **config) == results
    prior = deepcopy(results)
    prior["A"] = finalize_exam(prior["A"], {}, "teacher")
    assert auto_grade_class(exams, previous=prior, **config)["A"] == prior["A"]
    assert len(models.requests) == before


def test_feedback_error_preserves_points_and_retry_uses_only_feedback():
    exams = examples()
    models = Models()
    models.invalid_feedback = True
    options = models.options()
    results = auto_grade_class(exams, **options)
    for r in results.values():
        assert r["total"] == 10
        assert all(
            q["feedback"] is None and q["feedback_error"] and not q["error"] for q in r["questions"]
        )
    models.requests.clear()
    models.invalid_feedback = False
    plan = auto_plan(exams, previous=results, **options)
    assert (plan["rubrics"], plan["judgments"], plan["feedback"]) == (0, 0, 3)
    now = auto_grade_class(exams, previous=results, **options)
    assert [label for label, d in models.requests] == ["feedback"] * 3
    assert all(
        q["feedback"] and not q["feedback_error"] for r in now.values() for q in r["questions"]
    )


def test_fixed_rubric_retains_points_and_unsafe_questions_are_isolated():
    exam, _ = demo_exam()
    exam["questions"][0].update(maximum=None, auto_hold_reasons=["페이지 소유 미확인"])
    models = Models()
    results = auto_grade_class({"A": exam}, **models.options())["A"]
    assert results["maximum"] is None and results["total"] is None and results["complete"] == 1
    held, complete = results["questions"]
    assert (
        held["score"] is None
        and held["rubric"] is None
        and held["feedback"] is None
        and held["error"].startswith("원본 검토")
    )
    assert complete["score"]["total"] == 6 and complete["policy_notice"] and not complete["error"]
    assert sorted(label for label, _ in models.requests) == ["feedback", "judge"]


def test_conflicting_rubric_and_cancellation_cannot_propose_or_charge_other_stages():
    exams = examples()
    models = Models()
    models.bad_rubric = True
    results = auto_grade_class(exams, **models.options())
    assert all(q["error"] and not q["score"] for r in results.values() for q in r["questions"])
    assert [label for label, _ in models.requests] == ["rubric", "rubric"]
    models.requests.clear()
    stopped = auto_grade_class(exams, cancelled=lambda: True, **models.options())
    assert all("중단" in q["error"] for r in stopped.values() for q in r["questions"])
    assert not models.requests
