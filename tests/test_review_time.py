"""Use only synthetic answers to check resumable and anonymous review timing."""

import csv

import pytest

from nonsul_review.grading.review_time import IDLE_SECONDS, LEASE_SECONDS, ReviewClock


@pytest.fixture
def workspace(tmp_path):
    ticks = [100.0]
    path = tmp_path / "review.sqlite"

    def create():
        clock = ReviewClock(path, monotonic=lambda: ticks[0], wall=lambda: ticks[0])
        clock.set_context("synthetic-answer-1", "sol", revision="draft-1", machine_seconds=14.25)
        return clock

    return ticks, create


def test_review_wait_resume_and_frozen_returnable(workspace):
    ticks, create = workspace
    review = create()
    assert review.record()["human"] is None
    review.start()
    ticks[0] += 3
    review.set_busy(True)
    ticks[0] += 120
    with pytest.raises(ValueError):
        review.start()
    review.set_busy(False)
    assert not review.running
    review.start()
    ticks[0] += 4
    review.mark_returnable()
    review.set_context("synthetic-answer-1", "sol", revision="draft-1", machine_seconds=99)
    row = review.record()
    assert (row["human"], row["machine"], row["ready"]) == (7, 14.25, 1)
    with pytest.raises(ValueError):
        review.start()
    review.mark_returnable()
    review.close()


def test_idle_focus_and_missing_heartbeat_do_not_reconstruct_time(workspace):
    ticks, create = workspace
    review = create()
    review.start()
    for _ in range(IDLE_SECONDS // 2 + 1):
        ticks[0] += 2
        review.heartbeat()
    assert not review.running
    assert review.record()["human"] == IDLE_SECONDS
    ticks[0] += 20
    review.activity()
    assert not review.running
    review.start()
    ticks[0] += 300
    review.heartbeat()
    assert review.record()["human"] == IDLE_SECONDS
    assert not review.running
    review.start()
    for _ in range(IDLE_SECONDS):
        ticks[0] += 2
        review.activity()
        review.heartbeat()
    assert review.running and review.record()["human"] == 3 * IDLE_SECONDS
    review.close()


def test_crash_and_concurrent_window_exclude_closed_interval(workspace):
    ticks, create = workspace
    first = create()
    second = create()
    first.start()
    ticks[0] += 2
    first.heartbeat()
    with pytest.raises(ValueError):
        second.start()
    with pytest.raises(ValueError):
        second.mark_returnable()
    first.db.close()  # no GUI shutdown hook on abrupt process exit
    ticks[0] += LEASE_SECONDS + 10
    second.start()
    ticks[0] += 1
    second.pause()
    assert second.record()["human"] == 3
    second.close()


def test_context_versions_machine_time_and_anonymous_csv(workspace, tmp_path):
    ticks, create = workspace
    review = create()
    review.start()
    ticks[0] += 2
    review.set_context("synthetic-answer-1", "sol-opus", revision="draft-2")
    assert not review.running and review.record()["human"] is None
    review.mark_returnable()  # legitimate confirmation without timing
    with pytest.raises(ValueError):
        review.export(tmp_path / "review.sqlite")
    review.set_context("unopened-placeholder", "manual")
    target = tmp_path / "report.csv"
    review.export(target)
    with target.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 2
    assert rows[0]["익명 답안"] == rows[1]["익명 답안"]
    assert rows[0]["익명 결과 버전"] != rows[1]["익명 결과 버전"]
    assert rows[0]["모델 처리(초)"] == "14.25"
    assert rows[1]["모델 처리(초)"] == rows[1]["강사 검수(초)"] == ""
    assert rows[0]["강사 검수(초)"] == "2.0"
    assert rows[1]["반환 상태"] == "반환 가능"
    assert "synthetic-answer" not in target.read_text(encoding="utf-8-sig")
    review.close()


def test_invalid_machine_time_and_route_are_rejected(workspace):
    _, create = workspace
    review = create()
    for amount in [-1.5, float("nan")]:
        with pytest.raises(ValueError):
            review.set_context("x", "opus", machine_seconds=amount)
    with pytest.raises(ValueError):
        review.set_context("x", "=something")
    review.close()


def test_later_edit_keeps_human_work_separate_and_links_same_generation(workspace, tmp_path):
    ticks, create = workspace
    review = create()
    for revision, duration in [("first", 4), ("teacher-edit", 2)]:
        review.set_context(
            "same-answer",
            "opus-sol",
            revision=revision,
            machine_seconds=5,
            machine_revision="same-completed-pipeline",
        )
        review.start()
        ticks[0] += duration
        review.mark_returnable()
    target = tmp_path / "edits.csv"
    review.export(target)
    with target.open(encoding="utf-8-sig", newline="") as stream:
        versions = [r for r in csv.DictReader(stream) if r["경로"] == "opus-sol"]
    assert len({r["익명 결과 버전"] for r in versions}) == 2
    assert len({r["익명 생성 기록"] for r in versions}) == 1
    assert all(r["익명 생성 기록"] and r["모델 처리(초)"] == "5.0" for r in versions)
    assert sorted(float(r["강사 검수(초)"]) for r in versions) == [2, 4]
    review.close()
