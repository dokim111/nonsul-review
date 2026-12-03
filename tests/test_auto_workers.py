"""Exercise class workers with deterministic citations, real local checks and no service traffic."""

from __future__ import annotations

from copy import deepcopy
from threading import Barrier, Lock

import pytest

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


class Subscription:
    model = "selected"

    def __init__(self, invalid=""):
        self.invalid = invalid
        self.calls = []
        self.other = Models()

    def __call__(self, provider, task, data):
        from nonsul_review.grading.subscription_grading import PLAN_ROUTES

        if "materials" in data:
            return self.other.rubric(provider, task, data)
        if "verdicts" in data:
            self.other.record("feedback", data)
            verdict = data["verdicts"][0]
            block = verdict["evidence"]
            return {
                "comments": [
                    {
                        "criterion": verdict["id"],
                        "block": block,
                        "quote": data["answer_blocks"][block][:3],
                        "comment": "풀이 과정을 확인하세요.",
                    }
                ]
            }, {"provider": provider}
        assert data["type"] == "subscription_question_grading_v1"
        self.calls.append(data)
        if self.invalid == "quota":
            raise RuntimeError("구독 한도 도달")
        rid = data["rubric"]["items"][0]["id"]
        loc = next(iter(data["answer_blocks"]))
        levels = data["rubric"]["items"][0]["levels"]
        selected = "partial" if "partial" in levels else "full"
        reply = {
            "request_id": data["request_id"],
            "items": {rid: {"level": selected, "evidence": loc}},
        }
        meta = {
            "provider": provider,
            "route": PLAN_ROUTES[provider],
            "requested_model": self.model,
            "response_model": None,
            "latency_seconds": 0.25,
        }
        if self.invalid == "unmapped":
            reply["items"][rid]["level"] = "unmapped"
        elif self.invalid == "absent":
            reply["items"][rid]["evidence"] = "absent"
        elif self.invalid == "review":
            reply["items"][rid]["level"] = "review"
        elif self.invalid == "wrong_id":
            reply["request_id"] = "wrong"
        elif self.invalid == "wrong_route":
            meta["route"] = "api"
        return reply, meta


def no_decision_api(*_args):
    pytest.fail("unexpected decision API call")


@pytest.mark.parametrize("provider", ["chatgpt-plan", "google-plan", "claude-plan"])
def test_account_only_exam_uses_rubric_points_without_decision_probabilities(provider):
    exam, _ = demo_exam()
    exam["threshold"] = 0.99
    exam["questions"][0]["answer"] = "이름: 홍길동\n\n300×3=900원"
    client = Subscription()
    opts = dict(
        judge="plan",
        rubric_provider=provider,
        rubric_generate=client,
        feedback_provider=provider,
        feedback_generate=client,
        decision_fn=no_decision_api,
        cache={},
    )
    ex = {"홍길동": exam}
    expected = auto_plan(ex, **opts)
    assert (expected["rubrics"], expected["judgments"], expected["feedback"]) == (0, 2, 2)
    report = auto_grade_class(ex, **opts)["홍길동"]
    assert report["total"] == 7 and report["subscription_source"] == "automatic_subscription"
    assert (
        len(client.calls) == 2 and [stage for stage, _ in client.other.requests] == ["feedback"] * 2
    )
    assert all("홍길동" not in str(packet["answer_blocks"]) for packet in client.calls)
    for row in report["questions"]:
        score = row["score"]
        assert score["raw_threshold"] is None and score["lowest_item_probability"] is None
        assert score["requested_model"] == "selected" and score["response_model"] is None
        assert all(
            i["raw_probability"] is None and i["distribution"] is None for i in score["items"]
        )
        assert row["feedback"]["score_hash"] == digest(score)
    check_result(report, exam)
    exam["threshold"] = 0
    assert auto_plan(ex, **opts)["max_calls"] == 0
    assert auto_grade_class(ex, **opts)["홍길동"] == report
    assert len(client.calls) == 2
    final = finalize_exam(report, {}, "teacher")
    assert auto_grade_class(ex, previous={"홍길동": final}, **opts)["홍길동"] == final


@pytest.mark.parametrize(
    "invalid", ["quota", "unmapped", "absent", "review", "wrong_id", "wrong_route"]
)
def test_unusable_plan_reply_cannot_create_points_or_call_developer_api(invalid):
    exam, _ = demo_exam()
    client = Subscription(invalid)
    one = {"A": exam}
    opts = dict(
        judge="plan",
        rubric_provider="claude-plan",
        rubric_generate=client,
        decision_fn=no_decision_api,
        cache={},
    )
    result = auto_grade_class(one, **opts)["A"]
    check_result(result, exam)
    assert result["total"] is None and result["complete"] == 0 and len(client.calls) == 2
    for row in result["questions"]:
        if invalid in ("absent", "review"):
            assert row["score"]["items"][0]["points"] is None
            assert row["score"]["items"][0]["review_reasons"]
        else:
            assert row["score"] is None and row["error"]
    if invalid in ("quota", "unmapped", "wrong_id", "wrong_route"):
        client.invalid = ""
        assert auto_grade_class(one, **opts)["A"]["total"] == 7 and len(client.calls) == 4


def test_plan_cache_distinguishes_subscription_provider_and_decisions():
    exam, _ = demo_exam()
    client = Subscription()
    cache = {}
    opts = dict(judge="plan", rubric_generate=client, decision_fn=no_decision_api, cache=cache)
    for provider in ("google-plan", "claude-plan"):
        assert auto_grade_class({"A": exam}, rubric_provider=provider, **opts)["A"]["total"] == 7
    assert len(client.calls) == 4 and len(cache["scores"]) == 4
    assert (
        auto_plan(
            {"A": exam},
            judge="jev",
            model=client.model,
            rubric_provider="google-plan",
            rubric_generate=client,
            cache=cache,
        )["judgments"]
        == 2
    )
    with pytest.raises(ValueError, match="구독"):
        auto_grade_class({"A": exam}, rubric_provider="anthropic", **opts)
    with pytest.raises(ValueError, match="구독"):
        auto_grade_class(
            {"A": exam}, judge="plan", rubric_provider="chatgpt-plan", model=client.model
        )


def test_account_only_generates_common_rubrics_then_grades_and_comments_without_keys(monkeypatch):
    from nonsul_review.grading.providers import KEY

    for key in KEY.values():
        monkeypatch.delenv(key, raising=False)
    exams = examples()
    client = Subscription()
    opts = dict(
        judge="plan",
        rubric_provider="google-plan",
        rubric_generate=client,
        feedback_provider="google-plan",
        feedback_generate=client,
        decision_fn=no_decision_api,
        cache={},
    )
    reports = auto_grade_class(exams, **opts)
    assert (len(client.calls), len(client.other.requests)) == (3, 5)
    assert sorted(stage for stage, _ in client.other.requests) == ["feedback"] * 3 + ["rubric"] * 2
    for name, report in reports.items():
        check_result(report, exams[name])
        assert report["status"] == "proposed" and report["total"] == 10
    assert auto_plan(exams, **opts)["max_calls"] == 0


def test_missing_scan_keeps_question_grades_and_holds_whole_total_through_export(tmp_path):
    import csv

    from nonsul_review.grading.class_review import review_items, save_gradebook
    from nonsul_review.grading.exam import grade_exam

    exam, _ = demo_exam()
    hold = ["학생당 원본 4쪽 중 3쪽만 있어 마지막 쪽을 확인하세요."]
    exam["completion_hold_reasons"] = hold
    exams = {"학생": exam}
    client = Subscription()
    opts = dict(
        judge="plan",
        rubric_provider="google-plan",
        rubric_generate=client,
        decision_fn=no_decision_api,
        cache={},
    )
    report = auto_grade_class(exams, **opts)["학생"]
    assert all(q["score"]["total"] is not None for q in report["questions"])
    assert (
        report["complete"] == 2
        and report["total"] is None
        and report["status"] == "review_required"
    )
    assert report["completion_hold_reasons"] == hold and report["maximum"] == 10
    check_result(report, exam)
    with pytest.raises(ValueError):
        check_result({**report, "completion_hold_reasons": []}, exam)
    with pytest.raises(ValueError):
        check_result({**report, "total": 7}, exam)
    with pytest.raises(ValueError, match="원본"):
        finalize_exam(report, {}, "조교")
    assert review_items({"학생": report}) == [("학생", "", "", "총점 보류 · " + hold[0], None)]
    output = tmp_path / "class.csv"
    save_gradebook(output, exams, {"학생": report})
    with output.open(encoding="utf-8-sig") as f:
        row = next(csv.DictReader(f))
    assert (row["상태"], row["총점"], row["Q1"], row["Q2"]) == ("보류", "", "4.0", "3.0")
    decision = Models()
    legacy = grade_exam(exam, "jev", "jev-latest", "", {}, call=decision.judge)
    assert legacy["total"] is None and legacy["completion_hold_reasons"] == hold
    # Once the input's completeness is actually resolved, valid existing decisions remain usable.
    exam["completion_hold_reasons"] = []
    resumed = auto_grade_class(exams, **opts)["학생"]
    assert resumed["total"] == 7 and len(client.calls) == 2
    check_result(resumed, exam)
    assert finalize_exam(resumed, {}, "조교")["total"] == 7
