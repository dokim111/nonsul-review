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
    assert review.running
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
    assert review.running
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
    review.pause()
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


def advance(ticks, clock, duration, *, interacting=False):
    for _ in range(duration):
        ticks[0] += 1
        clock.heartbeat()
        if interacting:
            clock.activity()


def export_rows(clock, destination):
    clock.export(destination)
    with destination.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


@pytest.mark.parametrize("reading, expected", [(False, 180), (True, 420)])
def test_five_minutes_reading_then_two_minutes_input(workspace, tmp_path, reading, expected):
    ticks, create = workspace
    c = create()
    c.start()
    c.set_reading(reading)
    advance(ticks, c, 300)
    c.activity()
    c.set_reading(False)
    advance(ticks, c, 120, interacting=True)
    c.mark_returnable()
    assert c.total() == expected
    row = export_rows(c, tmp_path / "reading.csv")[0]
    assert float(row["강사 검수(초)"]) == float(row["반환까지 누적 강사 검수(초)"]) == expected
    assert float(row["누적 중 읽기 모드(초)"]) == (300 if reading else 0)
    assert row["누적 중단 횟수"] == ("0" if reading else "1")
    c.close()


def test_return_across_two_editions_wait_reopen_and_freeze(workspace, tmp_path):
    ticks, create = workspace
    c = create()
    c.start()
    advance(ticks, c, 30, interacting=True)
    c.set_busy(True)
    advance(ticks, c, 120)
    c.set_context("synthetic-answer-1", "sol-opus", revision="draft-2", machine_seconds=120)
    assert not c.running
    advance(ticks, c, 15)
    c.set_busy(False)
    assert c.running
    advance(ticks, c, 60, interacting=True)
    c.mark_returnable()
    assert c.total() == 90
    c.close()
    reopened = create()
    assert not reopened.running
    advance(ticks, reopened, 120)
    reopened.set_context("synthetic-answer-1", "sol-opus", revision="edited-2", machine_seconds=120)
    assert not reopened.running
    reopened.start()
    advance(ticks, reopened, 7, interacting=True)
    reopened.mark_returnable()
    rows = export_rows(reopened, tmp_path / "editions.csv")
    assert sorted(
        float(x["반환까지 누적 강사 검수(초)"]) for x in rows if x["반환까지 누적 강사 검수(초)"]
    ) == [90, 97]
    reopened.set_context("synthetic-answer-1", "sol-opus", revision="draft-2")
    assert reopened.total() == 90  # first, frozen selection before re-adoption
    reopened.mark_returnable()
    assert reopened.total() == 97
    decisions = export_rows(reopened, tmp_path / "decisions.csv")
    final = next(r for r in decisions if r["측정 회차의 최종 선택"] == "예")
    assert final["이 문안의 이전 반환 누적(초)"] == "90.0"
    row = next(x for x in rows if x["반환까지 누적 강사 검수(초)"] == "90.0")
    assert row["강사 검수(초)"] == "60.0" and row["누적 중단 사유별 횟수"] == "모델 대기 1"
    reopened.close()


def test_no_spurious_start_after_manual_pause_unopened_or_change_of_answer(workspace):
    ticks, create = workspace
    c = create()
    for initial in ("unstarted", "explicit-pause", "other-answer"):
        if initial != "unstarted":
            c.start()
        if initial == "explicit-pause":
            c.pause()
        c.set_busy(True)
        if initial == "other-answer":
            c.set_context("another case", "sol")
        c.set_busy(False)
        c.set_foreground(False)
        c.set_foreground(True)
        c.activity()
        assert not c.running
    c.mark_returnable()
    assert c.total() is None
    c.close()


def test_focus_sleep_retry_and_manual_pause_during_wait(workspace):
    ticks, create = workspace
    c = create()
    c.start()
    c.set_reading(True)
    advance(ticks, c, 10)
    c.set_foreground(False)
    advance(ticks, c, 90)
    c.set_busy(True)
    c.set_foreground(True)
    assert not c.running
    c.set_busy(False)
    advance(ticks, c, 5)
    ticks[0] += 300
    c.heartbeat()
    assert not c.running and not c.reading
    c.activity()
    advance(ticks, c, 3)
    c.set_busy(True)
    c.pause()
    ticks[0] += 100
    c.set_busy(False)
    c.activity()
    assert not c.running and c.total() == 18
    c.close()


def test_old_database_keeps_per_version_measurement_without_fabricating_total(tmp_path):
    import hashlib
    import hmac
    import sqlite3

    salt = b"old-workspace"

    def token(kind, source):
        return hmac.new(salt, f"{kind}|{source}".encode(), hashlib.sha256).hexdigest()[:32]

    path = tmp_path / "old.sqlite"
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE settings(id INTEGER PRIMARY KEY,salt BLOB NOT NULL);
        CREATE TABLE reviews(answer TEXT,route TEXT,version TEXT,human REAL,machine REAL,ready INTEGER,
                             owner TEXT,lease_until REAL,PRIMARY KEY(answer,route,version));
    """)
    db.execute("INSERT INTO settings VALUES(1,?)", (salt,))
    db.execute(
        "INSERT INTO reviews VALUES(?,?,?,?,?,?,NULL,NULL)",
        (token("answer", "legacy"), "sol", token("version", "v1"), 30, 2, 1),
    )
    db.commit()
    db.close()
    c = ReviewClock(path, workflow_key="current score")
    c.set_context("legacy", "sol", revision="v1")
    c.mark_returnable()
    assert c.record()["human"] == 30 and c.total() is None
    row = export_rows(c, tmp_path / "old.csv")[0]
    assert row["반환까지 누적 강사 검수(초)"] == row["누적 중단 횟수"] == ""
    assert row["누적 측정 범위"] == "이전 판 · 누적 미기록"
    c.close()


def test_due_regeneration_wait_keeps_new_result_timing_in_its_own_trial(tmp_path):
    ticks = [20.0]
    store = tmp_path / "trial.sqlite"

    def open_trial(scope):
        return ReviewClock(
            store, workflow_key=scope, monotonic=lambda: ticks[0], wall=lambda: ticks[0]
        )

    a, b, other = (
        open_trial("original score"),
        open_trial("original score"),
        open_trial("new score"),
    )
    a.set_context("case", "sol", revision="1")
    b.set_context("case", "sol-opus", revision="2")
    other.set_context("case", "sol", revision="1")
    a.start()
    with pytest.raises(ValueError):
        b.start()
    with pytest.raises(ValueError):
        b.mark_returnable()
    advance(ticks, a, 3)
    a.pause()
    other.start()
    advance(ticks, other, 7)
    other.mark_returnable()
    assert other.total() == 7
    a.start()
    a.set_busy(True)
    a.set_context("case", "sol-opus", revision="2")
    a.set_busy(False)
    advance(ticks, a, 2)
    a.mark_returnable()
    assert a.total() == 5
    for clock in (a, b, other):
        clock.close()


def test_focus_reading_reread_and_all_three_steps_reconfirm(tmp_path):
    ticks = [10.0]
    c = ReviewClock(tmp_path / "track.sqlite", monotonic=lambda: ticks[0], wall=lambda: ticks[0])
    c.set_context("case", "sol", revision="one")
    c.start()
    for route, revision, seconds in [
        ("sol", "one", 15),
        ("sol-opus", "two", 20),
        ("sol", "one", 15),
        ("sol-opus-sol", "three", 10),
    ]:
        c.set_context("case", route, revision=revision)
        advance(ticks, c, seconds, interacting=True)
    c.mark_returnable()
    assert c.total() == 60
    c.mark_returnable()
    assert c.total() == 60
    c.close()


def test_reading_a_frozen_version_for_new_decision_preserves_both_snapshots(workspace, tmp_path):
    ticks, create = workspace
    c = create()
    c.start()
    advance(ticks, c, 30, interacting=True)
    c.mark_returnable()
    c.set_context("synthetic-answer-1", "sol-opus", revision="review-2")
    c.start()
    advance(ticks, c, 60, interacting=True)
    c.set_context("synthetic-answer-1", "sol", revision="draft-1")
    assert c.running
    advance(ticks, c, 5, interacting=True)
    assert c.record()["human"] == 30 and c.total() == 95
    c.mark_returnable()
    c.mark_returnable()
    row = next(
        x for x in export_rows(c, tmp_path / "return.csv") if x["측정 회차의 최종 선택"] == "예"
    )
    assert row["이 문안의 이전 반환 누적(초)"] == "30.0" and row["회차 내 반환 순번"] == "1, 2"
    assert row["반환까지 누적 강사 검수(초)"] == "95.0" and row["강사 검수(초)"] == "30.0"
    c.close()


def test_export_describes_only_teacher_edit_in_actual_return(workspace, tmp_path):
    _, create = workspace
    c = create()
    c.mark_returnable()  # old caller with no evidence about the final text
    c.set_context("synthetic-answer-1", "sol-opus", revision="teacher-variant")
    c.mark_returnable(teacher_edited=True)
    c.mark_returnable()  # do not lose observation on a repeated call
    c.set_context("synthetic-answer-1", "sol-opus", revision="model-original")
    c.mark_returnable(teacher_edited=False)
    with pytest.raises(ValueError):
        c.mark_returnable(teacher_edited="no")
    rows = export_rows(c, tmp_path / "edit.csv")
    assert sorted(x["강사 편집 여부"] for x in rows) == ["미확인", "아니요", "예"]
    final = next(x for x in rows if x["측정 회차의 최종 선택"] == "예")
    assert final["강사 편집 여부"] == "아니요" and final["회차 내 반환 순번"] == "3"
    c.close()
