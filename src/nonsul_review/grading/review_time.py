"""Account separately for active review of a result and time spent reaching a return decision."""

from __future__ import annotations

import contextlib
import csv
import hashlib
import hmac
import io
import json
import math
import re
import sqlite3
import time
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory

from nonsul_review.io import _atomic_write

MAX_HEARTBEAT_GAP = 8
IDLE_SECONDS = 60
LEASE_SECONDS = 12
STOP_LABELS = {
    "idle": "무조작",
    "away": "다른 창",
    "model": "모델 대기",
    "manual": "직접 정지",
    "gap": "장시간 응답 공백",
    "close": "창 닫기",
    "off": "측정 끔",
}
CSV_COLUMNS = (
    "익명 답안",
    "경로",
    "익명 결과 버전",
    "익명 생성 기록",
    "모델 처리(초)",
    "강사 검수(초)",
    "반환 상태",
    "익명 측정 회차",
    "반환까지 누적 강사 검수(초)",
    "누적 중 읽기 모드(초)",
    "누적 측정 범위",
    "누적 중단 횟수",
    "누적 중단 사유별 횟수",
    "측정 회차의 최종 선택",
    "이 문안의 이전 반환 누적(초)",
    "회차 내 반환 순번",
    "강사 편집 여부",
)


class ReviewClock:
    def __init__(self, storage, *, workflow_key="", monotonic=time.monotonic, wall=time.time):
        self.storage = Path(storage).resolve()
        self.storage.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.storage)
        self.db.row_factory = sqlite3.Row
        self.clock, self.wall = monotonic, wall
        self.owner = uuid.uuid4().hex
        self.workflow_key = workflow_key
        self.key = ()
        self.trial = ""
        self.last_tick = self.last_activity = None
        self.busy = self.armed = self.reading = False
        self.foreground = True
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY, salt BLOB NOT NULL);
            INSERT OR IGNORE INTO settings VALUES(1, randomblob(32));
            CREATE TABLE IF NOT EXISTS reviews(
                answer TEXT NOT NULL, route TEXT NOT NULL, version TEXT NOT NULL,
                human REAL, machine REAL, ready INTEGER NOT NULL DEFAULT 0,
                owner TEXT, lease_until REAL, PRIMARY KEY (answer, route, version)
            );
            CREATE TABLE IF NOT EXISTS machine_snapshots(
                answer TEXT, route TEXT, version TEXT, generation TEXT NOT NULL,
                PRIMARY KEY (answer,route,version)
            );
            CREATE TABLE IF NOT EXISTS review_parts(
                answer TEXT, route TEXT, version TEXT, trial TEXT NOT NULL,
                measured REAL, reading REAL NOT NULL DEFAULT 0, legacy INTEGER NOT NULL,
                return_snapshot TEXT, PRIMARY KEY (answer,route,version)
            );
            CREATE TABLE IF NOT EXISTS measurement_gaps(trial TEXT PRIMARY KEY);
            CREATE INDEX IF NOT EXISTS trial_parts ON review_parts(trial);
            CREATE TABLE IF NOT EXISTS review_returns(
                seq INTEGER PRIMARY KEY, trial TEXT NOT NULL, route TEXT NOT NULL,
                version TEXT NOT NULL, snapshot TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS trial_returns ON review_returns(trial,seq);
            CREATE TABLE IF NOT EXISTS review_stops(
                answer TEXT, route TEXT, version TEXT, reason TEXT, count INTEGER NOT NULL,
                PRIMARY KEY (answer,route,version,reason)
            );
            """
        )
        self.salt = self.db.execute("SELECT salt FROM settings WHERE id=1").fetchone()[0]

    def _token(self, kind, source):
        return hmac.new(self.salt, f"{kind}|{source}".encode(), hashlib.sha256).hexdigest()[:32]

    def answer_id(self, case_key):
        """Use the same workspace-local pseudonym for assignment and review exports."""
        if not case_key:
            raise ValueError("답안 식별자가 필요합니다.")
        return self._token("answer", case_key)

    def set_context(
        self, case_key, route, *, revision="", machine_seconds=None, machine_revision=None
    ):
        if not case_key or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./>+ -]{0,79}", route):
            raise ValueError("검수할 답안과 경로를 확인하세요.")
        if machine_seconds is not None and (
            not math.isfinite(machine_seconds) or machine_seconds < 0
        ):
            raise ValueError("모델 처리 시간은 0 이상의 유한한 초로 입력하세요.")
        answer = self.answer_id(case_key)
        trial = self._token("trial", json.dumps([answer, self.workflow_key]))
        key = answer, route, self._token("version", revision)
        # Reserve the legacy-compatible key atomically. A second assessment of
        # an identical version may have a different frozen score or pilot arm.
        with self.db:
            for candidate in (
                key,
                (answer, route, self._token("scoped-version", json.dumps([trial, revision]))),
            ):
                self.db.execute(
                    """INSERT OR IGNORE INTO review_parts(answer,route,version,trial,legacy)
                       VALUES(?,?,?,?,EXISTS(SELECT 1 FROM reviews WHERE answer=? AND route=? AND version=?
                       AND (human IS NOT NULL OR ready=1)))""",
                    (*candidate, trial, *candidate),
                )
                assigned = self.db.execute(
                    "SELECT trial FROM review_parts WHERE answer=? AND route=? AND version=?",
                    candidate,
                ).fetchone()
                if assigned["trial"] == trial:
                    key = candidate
                    break
            self.db.execute(
                """INSERT INTO reviews(answer,route,version,machine) VALUES(?,?,?,?)
                   ON CONFLICT(answer,route,version) DO UPDATE SET machine=excluded.machine
                   WHERE reviews.ready=0 AND reviews.machine IS NULL""",
                (*key, machine_seconds),
            )
            if machine_revision and machine_seconds is not None:
                self.db.execute(
                    "INSERT OR IGNORE INTO machine_snapshots VALUES(?,?,?,?)",
                    (*key, self._token("generation", machine_revision)),
                )
        changed = key != self.key
        if changed:
            self._stop()
            if self.trial != trial:
                self.armed = False
            self.reading = False
        self.key, self.trial = key, trial
        if changed:
            self._resume_if_armed()

    def record(self):
        return self.db.execute(
            "SELECT * FROM reviews WHERE answer=? AND route=? AND version=?", self.key
        ).fetchone()

    @property
    def running(self):
        return self.last_tick is not None

    def _claim(self, *, revisit=False):
        if self.running:
            return True
        now = self.wall()
        with self.db:
            claim = self.db.execute(
                """UPDATE reviews SET owner=?,lease_until=?,
                   human=CASE WHEN ready=1 THEN human ELSE coalesce(human,0) END
                   WHERE answer=? AND route=? AND version=? AND (ready=0 OR ?=1)
                   AND (owner IS NULL OR owner=? OR lease_until<=?)
                   AND NOT EXISTS(SELECT 1 FROM reviews r JOIN review_parts p USING(answer,route,version)
                       WHERE p.trial=? AND r.owner<>? AND r.lease_until>?)""",
                (
                    self.owner,
                    now + LEASE_SECONDS,
                    *self.key,
                    revisit,
                    self.owner,
                    now,
                    self.trial,
                    self.owner,
                    now,
                ),
            )
            if not claim.rowcount:
                return False
            self.db.execute(
                """UPDATE review_parts SET measured=coalesce(measured,0)
                               WHERE answer=? AND route=? AND version=?""",
                self.key,
            )
        self.last_tick = self.last_activity = self.clock()
        self.last_wall = self.wall()
        return True

    def start(self):
        if self.busy or not self.foreground:
            raise ValueError("모델 작업이 끝난 뒤 검수 창에서 시작하세요.")
        if not self._claim():
            raise ValueError("이미 확정했거나 다른 창에서 측정 중인 답안입니다.")
        self.armed = True

    def _resume_if_armed(self):
        if self.armed and self.foreground and not self.busy:
            self._claim(revisit=True)

    def _checkpoint(self, reason=None, *, stopping=False):
        if not self.running:
            return
        now = self.clock()
        gap = now - self.last_tick
        wall_now = self.wall()
        if (
            not 0 <= gap <= MAX_HEARTBEAT_GAP
            or not -1 <= wall_now - self.last_wall <= MAX_HEARTBEAT_GAP
        ):
            reason, elapsed = "gap", 0
        elif not self.reading and now >= self.last_activity + IDLE_SECONDS:
            reason, elapsed = "idle", max(0, self.last_activity + IDLE_SECONDS - self.last_tick)
        else:
            elapsed = gap
        stop = stopping or reason is not None
        with self.db:
            update = self.db.execute(
                """UPDATE reviews SET human=CASE WHEN ready=1 THEN human ELSE human+? END,owner=?,lease_until=?
                   WHERE answer=? AND route=? AND version=? AND owner=?""",
                (
                    elapsed,
                    None if stop else self.owner,
                    None if stop else self.wall() + LEASE_SECONDS,
                    *self.key,
                    self.owner,
                ),
            )
            if update.rowcount:
                self.db.execute(
                    """UPDATE review_parts SET measured=measured+?,reading=reading+?
                       WHERE answer=? AND route=? AND version=?""",
                    (elapsed, elapsed if self.reading else 0, *self.key),
                )
                if reason:
                    self.db.execute(
                        """INSERT INTO review_stops VALUES(?,?,?,?,1)
                           ON CONFLICT(answer,route,version,reason) DO UPDATE SET count=count+1""",
                        (*self.key, reason),
                    )
        self.last_wall = wall_now
        self.last_tick = None if stop or not update.rowcount else now
        if reason == "gap":
            self.reading = False

    def _stop(self, reason=None):
        self._checkpoint(reason, stopping=True)

    def heartbeat(self):
        self._checkpoint()

    def activity(self):
        now = self.clock()
        if self.running and (
            now - self.last_tick > MAX_HEARTBEAT_GAP
            or (not self.reading and now - self.last_activity >= IDLE_SECONDS)
        ):
            self._checkpoint()
        if not self.running:
            self._resume_if_armed()
        if self.running:
            self.last_activity = now

    def pause(self):
        self._stop("manual")
        self.armed = self.reading = False

    def set_foreground(self, focused):
        if self.foreground == focused:
            return
        self.foreground = focused
        if focused:
            self._resume_if_armed()
        else:
            self._stop("away")

    def set_busy(self, busy):
        if self.busy == busy:
            return
        self.busy = busy
        if busy:
            self._stop("model")
        else:
            self._resume_if_armed()

    def set_reading(self, reading):
        # Selecting reading mode is explicit. An unstarted clock stays unstarted.
        self.activity()
        self._checkpoint()
        self.reading = bool(reading) and self.running
        if self.running:
            self.last_activity = self.clock()

    def opt_out(self):
        self._stop("off")
        if (
            self.trial
            and (self.armed or not self.record()["ready"])
            and self._totals()["human"] is not None
        ):
            with self.db:
                self.db.execute("INSERT OR IGNORE INTO measurement_gaps VALUES(?)", (self.trial,))
        self.armed = self.reading = False

    def _totals(self):
        sums = self.db.execute(
            "SELECT sum(measured), sum(reading), max(legacy) FROM review_parts WHERE trial=?",
            (self.trial,),
        ).fetchone()
        stops = dict(
            self.db.execute(
                """SELECT reason,sum(count) FROM review_stops JOIN review_parts USING(answer,route,version)
               WHERE trial=? GROUP BY reason ORDER BY reason""",
                (self.trial,),
            )
        )
        totals = {
            "human": sums[0],
            "reading": sums[1] if sums[0] is not None else None,
            "legacy": bool(sums[2]),
            "stops": stops,
        }
        if self.db.execute(
            "SELECT 1 FROM measurement_gaps WHERE trial=?", (self.trial,)
        ).fetchone():
            totals["off"] = True
        return totals

    def mark_returnable(self, *, teacher_edited=None):
        if teacher_edited is not None and type(teacher_edited) is not bool:
            raise ValueError("편집 여부에는 참·거짓 또는 미확인만 기록할 수 있습니다.")
        if self.busy:
            raise ValueError("모델 작업이 끝난 뒤 확정하세요.")
        self._stop()
        with self.db:
            # First take the write lock and verify no other reviewer is timing this trial.
            claim = self.db.execute(
                """UPDATE reviews SET owner=NULL,lease_until=NULL WHERE
                   answer=? AND route=? AND version=?
                   AND (owner IS NULL OR owner=? OR lease_until<=?)
                   AND NOT EXISTS(SELECT 1 FROM reviews r JOIN review_parts p USING(answer,route,version)
                       WHERE p.trial=? AND r.owner<>? AND r.lease_until>?)""",
                (*self.key, self.owner, self.wall(), self.trial, self.owner, self.wall()),
            )
            if not claim.rowcount:
                raise ValueError("다른 창의 시간 측정을 일시정지한 후 확정하세요.")
            previous = self.db.execute(
                "SELECT route,version,snapshot FROM review_returns WHERE trial=? ORDER BY seq DESC LIMIT 1",
                (self.trial,),
            ).fetchone()
            totals = self._totals()
            if teacher_edited is None:
                # An older caller cannot erase an observed flag for this same result.
                prior_snapshot = self.db.execute(
                    "SELECT return_snapshot FROM review_parts WHERE answer=? AND route=? AND version=?",
                    self.key,
                ).fetchone()[0]
                if prior_snapshot:
                    teacher_edited = json.loads(prior_snapshot).get("teacher_edited")
            if teacher_edited is not None:
                totals["teacher_edited"] = teacher_edited
            payload = json.dumps(totals)
            first_return = not self.record()["ready"]
            is_new_decision = not previous or tuple(previous) != (*self.key[1:], payload)
            # Reopening an old database cannot reconstruct a past return decision.
            if first_return or (
                is_new_decision
                and (previous or totals["human"] is not None or teacher_edited is not None)
            ):
                self.db.execute(
                    "UPDATE reviews SET ready=1 WHERE answer=? AND route=? AND version=?", self.key
                )
                self.db.execute(
                    "INSERT INTO review_returns(trial,route,version,snapshot) VALUES(?,?,?,?)",
                    (self.trial, *self.key[1:], payload),
                )
                self.db.execute(
                    "UPDATE review_parts SET return_snapshot=? WHERE answer=? AND route=? AND version=?",
                    (payload, *self.key),
                )
        self.armed = self.reading = False

    def total(self):
        saved = self.db.execute(
            "SELECT return_snapshot FROM review_parts WHERE answer=? AND route=? AND version=?",
            self.key,
        ).fetchone()[0]
        if self.armed:
            return self._totals()["human"]
        if saved is not None:
            return json.loads(saved)["human"]
        return None if self.record()["ready"] else self._totals()["human"]

    def export(self, destination):
        if Path(destination).resolve() == self.storage:
            raise ValueError("기록 데이터베이스와 다른 CSV 파일을 선택하세요.")
        self.heartbeat()
        stream = io.StringIO(newline="")
        writer = csv.writer(stream)
        writer.writerow(CSV_COLUMNS)
        history = {}
        latest = {}
        order = {}
        positions = {}
        for decision in self.db.execute("SELECT * FROM review_returns ORDER BY seq"):
            key = decision["trial"], decision["route"], decision["version"]
            history.setdefault(key, []).append(json.loads(decision["snapshot"])["human"])
            latest[decision["trial"]] = key
            positions[key[0]] = positions.get(key[0], 0) + 1
            order.setdefault(key, []).append(str(positions[key[0]]))
        for row in self.db.execute(
            """SELECT reviews.*, generation,trial,measured,legacy,return_snapshot FROM reviews
               LEFT JOIN machine_snapshots USING(answer,route,version)
               LEFT JOIN review_parts USING(answer,route,version)
               WHERE human IS NOT NULL OR machine IS NOT NULL OR ready=1 ORDER BY answer,route,version"""
        ):

            def seconds(value):
                return "" if value is None else round(value, 3)

            snapshot = json.loads(row["return_snapshot"]) if row["return_snapshot"] else {}
            count = reasons = ""
            if not snapshot:
                coverage = "이전 판 · 누적 미기록" if row["ready"] else "미확정"
            elif snapshot["human"] is None:
                coverage = "미측정"
            else:
                coverage = "관측 구간 합계"
                if snapshot["legacy"]:
                    coverage += " · 이전 판 시간 제외"
                if snapshot.get("off"):
                    coverage += " · 측정 끔 구간 제외"
                if row["measured"] is None:
                    coverage += " · 최종 판 미측정"
                stops = snapshot["stops"]
                count = sum(stops.values())
                reasons = ", ".join(f"{STOP_LABELS[key]} {n}" for key, n in stops.items())
            key = row["trial"], row["route"], row["version"]
            earlier = history.get(key, [])[:-1]
            writer.writerow(
                [
                    row["answer"],
                    row["route"],
                    row["version"],
                    row["generation"],
                    seconds(row["machine"]),
                    seconds(row["human"]),
                    "반환 가능" if row["ready"] else "미확정",
                    row["trial"],
                    seconds(snapshot.get("human")),
                    seconds(snapshot.get("reading")),
                    coverage,
                    count,
                    reasons,
                    ("예" if latest.get(row["trial"]) == key else "이전 선택")
                    if key in history
                    else "",
                    ", ".join("미측정" if v is None else str(seconds(v)) for v in earlier),
                    ", ".join(order.get(key, ())),
                    {True: "예", False: "아니요"}.get(snapshot.get("teacher_edited"), "미확인"),
                ]
            )
        _atomic_write(Path(destination), "\ufeff" + stream.getvalue(), overwrite=True)

    @classmethod
    def export_existing(cls, storage, destination):
        """Export an existing log without starting a clock or changing the source database."""
        source = Path(storage).resolve()
        if not source.is_file() or source == Path(destination).resolve():
            raise ValueError("기존 검수시간 기록과 다른 CSV 파일을 선택하세요.")
        # A consistent read-only backup includes committed WAL data. Older schemas
        # are upgraded on the temporary copy, never on the teacher's original.
        with TemporaryDirectory() as folder:
            snapshot = Path(folder) / "review.sqlite3"
            with contextlib.closing(
                sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)
            ) as stored:
                with contextlib.closing(sqlite3.connect(snapshot)) as copied:
                    stored.backup(copied)
            with contextlib.closing(cls(snapshot)) as clock:
                clock.export(destination)

    def close(self):
        self._stop("close")
        self.armed = self.reading = False
        self.db.close()
