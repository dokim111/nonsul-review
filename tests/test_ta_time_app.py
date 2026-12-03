"""Observe human work time independently of grading and compare only equal workloads."""

import csv
import importlib
import urllib.request

import pytest

tk = pytest.importorskip("tkinter")
ta_time = importlib.import_module("nonsul_review.grading.ta_time")
GradingDesk = importlib.import_module("nonsul_review.grading.app").GradingDesk
METHODS, TASKS = ta_time.METHODS, ta_time.TASKS
TimeStudy, Work = ta_time.TimeStudy, ta_time.Work


def test_measurements_use_active_seconds_even_when_finishing_paused(tmp_path):
    now = [20.0]
    study = TimeStudy(lambda: now[0])
    work = Work("R01", TASKS[0], 2, 2)
    study.start(work, METHODS[0])
    now[0] += 240
    study.pause_or_resume()
    now[0] += 1000
    study.pause_or_resume()
    now[0] += 480
    study.pause_or_resume()
    now[0] += 11
    study.finish()
    assert study.rows[0].seconds == 720
    assert study.rows[0].pauses == 2
    assert study.comparison(work) is None
    single = tmp_path / "single.csv"
    study.export(single)
    with single.open(encoding="utf-8-sig", newline="") as f:
        partial = list(csv.DictReader(f))[0]
    assert partial["회차 절감률(%)"] == ""

    study.enter_minutes(work, METHODS[1], 9)
    assert study.comparison(work) == (180, 25)
    study.export(single)
    assert single.read_bytes().startswith(b"\xef\xbb\xbf")
    with single.open(encoding="utf-8-sig", newline="") as f:
        first, second = list(csv.DictReader(f))
    assert [first["실측 작업 시간(초)"], second["실측 작업 시간(초)"]] == ["720.0", "540.0"]
    assert [first["첨삭 방식"], second["첨삭 방식"]] == list(METHODS)
    assert second["기록 출처"] == "기존 실측 직접 입력"
    assert first["회차 절감 시간(초)"] == second["회차 절감 시간(초)"] == "180.0"
    assert first["측정 시작(UTC)"] and not second["측정 시작(UTC)"]


def test_comparable_scope_duplicates_and_slower_work():
    study = TimeStudy()
    work = Work("R-02", TASKS[1], 3, 1)
    study.enter_minutes(work, METHODS[1], 9)
    for different in (
        Work("R-02", TASKS[1], 2, 1),
        Work("R-02", TASKS[1], 3, 2),
        Work("R-02", TASKS[2], 3, 1),
    ):
        with pytest.raises(ValueError, match="같아야"):
            study.start(different, METHODS[0])
    with pytest.raises(ValueError, match="이미"):
        study.enter_minutes(work, METHODS[1], 9)
    for wrong in (0, -1, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            study.enter_minutes(work, METHODS[0], wrong)
    study.enter_minutes(work, METHODS[0], 6)
    assert study.comparison(work) == (-180, -50)
    with pytest.raises(ValueError):
        Work("=1+1", TASKS[1], 1, 1)


def test_export_failure_preserves_previous_file(tmp_path, monkeypatch):
    study = TimeStudy()
    study.enter_minutes(Work("R01", TASKS[0], 1, 1), METHODS[0], 2)
    output = tmp_path / "out.csv"
    output.write_bytes(b"existing")

    def fail(*args):
        raise PermissionError("busy")

    monkeypatch.setattr(ta_time.os, "replace", fail)
    with pytest.raises(PermissionError):
        study.export(output)
    assert output.read_bytes() == b"existing"
    assert list(tmp_path.iterdir()) == [output]


def test_timer_works_from_desk_while_window_is_hidden(tmp_path, monkeypatch):
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if "display" in str(exc).lower():
            pytest.skip(str(exc))
        raise

    def offline(*args, **kwargs):
        pytest.fail("timer tried to contact a provider")

    monkeypatch.setattr(urllib.request, "urlopen", offline)
    try:
        desk = GradingDesk(root)
        win = desk.layout.open_timer()
        now = [1.0]
        win.study.clock = lambda: now[0]
        win.toggle.invoke()
        now[0] += 30
        win.toggle.invoke()
        now[0] += 500
        win.withdraw()
        root.update()
        assert desk.layout.open_timer() is win
        win.toggle.invoke()
        now[0] += 90
        win.finish_btn.invoke()
        assert win.study.rows[0].seconds == 120
        assert "한 건" in win.result.get()
        win.values[-1].set(METHODS[1])
        monkeypatch.setattr(ta_time.simpledialog, "askfloat", lambda *a, **kw: 1.5)
        win.prior.invoke()
        assert "0.50분 감소 (25.0%)" in win.result.get()
        target = tmp_path / "time.csv"
        monkeypatch.setattr(ta_time.filedialog, "asksaveasfilename", lambda **kw: str(target))
        win.save_btn.invoke()
        assert target.is_file()
    finally:
        root.destroy()


def test_optional_stage_durations_do_not_count_wait_as_grader_time(tmp_path):
    now = [0.0]
    study = TimeStudy(lambda: now[0])
    work = Work("R03", TASKS[1], 1, 2)
    study.start(work, METHODS[1], stage="준비")
    now[0] = 6
    study.switch_stage("모델 대기")
    now[0] = 15
    study.pause_or_resume()
    now[0] = 100
    study.switch_stage("검수")
    study.pause_or_resume()
    now[0] = 109
    study.switch_stage("수정")
    now[0] = 114
    study.switch_stage("검수")
    now[0] = 115
    study.finish("반환 가능")
    study.enter_minutes(work, METHODS[0], 1)
    output = tmp_path / "stages.csv"
    study.export(output)
    with output.open(encoding="utf-8-sig", newline="") as stream:
        timed, manual = list(csv.DictReader(stream))
    assert timed["실측 작업 시간(초)"] == "21.0"
    assert timed["모델 대기(초)"] == "9.0"
    assert timed["작업과 대기 합계(초)"] == "30.0"
    assert timed["반환 상태"] == "반환 가능"
    assert [timed[f"{s}(초)"] for s in ("준비", "검수", "수정", "출력")] == [
        "6.0",
        "10.0",
        "5.0",
        "",
    ]
    assert all(manual[f"{s}(초)"] == "" for s in ta_time.STAGES)
    assert manual["작업과 대기 합계(초)"] == manual["반환 상태"] == ""
    assert study.comparison(work) == (39, 65)


def test_incomplete_work_is_saved_but_does_not_yield_a_savings_claim(tmp_path):
    study = TimeStudy()
    work = Work("R04", TASKS[1], 1, 1)
    study.enter_minutes(work, METHODS[0], 3, ready="반환 가능")
    study.enter_minutes(work, METHODS[1], 1, ready="작업 미완료")
    study.export(tmp_path / "unfinished.csv")
    assert study.comparison(work) is None
    with (tmp_path / "unfinished.csv").open(encoding="utf-8-sig", newline="") as stream:
        assert all(not row["회차 절감률(%)"] for row in csv.DictReader(stream))
