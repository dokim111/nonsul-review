"""Keep a local, resumable record of active human review per answer and result version."""

from __future__ import annotations

import csv
import hashlib
import hmac
import io
import math
import re
import sqlite3
import time
import uuid
from pathlib import Path

from nonsul_review.io import _atomic_write

# A foreground window receives a heartbeat every two seconds. A longer gap can be
# a sleeping machine or a blocked event loop; its duration is never reconstructed.
MAX_HEARTBEAT_GAP = 8
IDLE_SECONDS = 60
LEASE_SECONDS = 12


class ReviewClock:
    def __init__(self, storage, *, monotonic=time.monotonic, wall=time.time):
        self.storage = Path(storage).resolve()
        self.storage.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.storage)
        self.db.row_factory = sqlite3.Row
        self.clock, self.wall = monotonic, wall
        self.owner = uuid.uuid4().hex
        self.key = ()
        self.last_tick = self.last_activity = None
        self.busy = False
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
            """
        )
        self.salt = self.db.execute("SELECT salt FROM settings WHERE id=1").fetchone()[0]

    def _token(self, kind, source):
        return hmac.new(self.salt, f"{kind}|{source}".encode(), hashlib.sha256).hexdigest()[:32]

    def set_context(
        self, case_key, route, *, revision="", machine_seconds=None, machine_revision=None
    ):
        if not case_key or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./>+ -]{0,79}", route):
            raise ValueError("검수할 답안과 경로를 확인하세요.")
        if machine_seconds is not None and (
            not math.isfinite(machine_seconds) or machine_seconds < 0
        ):
            raise ValueError("모델 처리 시간은 0 이상의 유한한 초로 입력하세요.")
        key = self._token("answer", case_key), route, self._token("version", revision)
        if key != self.key:
            self.pause()
        with self.db:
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
        self.key = key

    def record(self):
        return self.db.execute(
            "SELECT * FROM reviews WHERE answer=? AND route=? AND version=?", self.key
        ).fetchone()

    @property
    def running(self):
        return self.last_tick is not None

    def start(self):
        if self.busy:
            raise ValueError("모델 작업이 끝난 뒤 검수를 재개하세요.")
        if self.running:
            return
        now = self.wall()
        with self.db:
            claim = self.db.execute(
                """UPDATE reviews SET owner=?,lease_until=?,human=coalesce(human,0)
                   WHERE answer=? AND route=? AND version=? AND ready=0
                   AND (owner IS NULL OR owner=? OR lease_until<=?)""",
                (self.owner, now + LEASE_SECONDS, *self.key, self.owner, now),
            )
            if not claim.rowcount:
                raise ValueError("이미 확정했거나 다른 창에서 측정 중인 답안입니다.")
        self.last_tick = self.last_activity = self.clock()

    def _heartbeat(self, *, stopping=False):
        if not self.running:
            return
        now = self.clock()
        gap = now - self.last_tick
        idle_limit = self.last_activity + IDLE_SECONDS
        good_gap = 0 <= gap <= MAX_HEARTBEAT_GAP
        elapsed = max(0, min(now, idle_limit) - self.last_tick) if good_gap else 0
        stop = stopping or not good_gap or now >= idle_limit
        with self.db:
            update = self.db.execute(
                """UPDATE reviews SET human=human+?,owner=?,lease_until=?
                   WHERE answer=? AND route=? AND version=? AND ready=0 AND owner=?""",
                (
                    elapsed,
                    None if stop else self.owner,
                    None if stop else self.wall() + LEASE_SECONDS,
                    *self.key,
                    self.owner,
                ),
            )
        self.last_tick = None if stop or not update.rowcount else now

    def heartbeat(self):
        self._heartbeat()

    def activity(self):
        if self.running:
            now = self.clock()
            if now - self.last_activity >= IDLE_SECONDS or now - self.last_tick > MAX_HEARTBEAT_GAP:
                self._heartbeat()
            if self.running:
                self.last_activity = now

    def pause(self):
        self._heartbeat(stopping=True)

    def set_busy(self, busy):
        self.busy = busy
        if busy:
            self.pause()

    def mark_returnable(self):
        if self.busy:
            raise ValueError("모델 작업이 끝난 뒤 확정하세요.")
        self.pause()
        with self.db:
            update = self.db.execute(
                """UPDATE reviews SET ready=1,owner=NULL,lease_until=NULL
                   WHERE answer=? AND route=? AND version=?
                   AND (owner IS NULL OR owner=? OR lease_until<=?)""",
                (*self.key, self.owner, self.wall()),
            )
            if not update.rowcount:
                raise ValueError("다른 창의 시간 측정을 일시정지한 후 확정하세요.")

    def export(self, destination):
        if Path(destination).resolve() == self.storage:
            raise ValueError("기록 데이터베이스와 다른 CSV 파일을 선택하세요.")
        self.heartbeat()
        stream = io.StringIO(newline="")
        writer = csv.writer(stream)
        writer.writerow(
            [
                "익명 답안",
                "경로",
                "익명 결과 버전",
                "익명 생성 기록",
                "모델 처리(초)",
                "강사 검수(초)",
                "반환 상태",
            ]
        )
        for row in self.db.execute(
            """SELECT reviews.*, generation FROM reviews LEFT JOIN machine_snapshots USING(answer,route,version)
               WHERE human IS NOT NULL OR machine IS NOT NULL OR ready=1
               ORDER BY answer,route,version"""
        ):

            def seconds(name):
                return "" if row[name] is None else round(row[name], 3)

            writer.writerow(
                [
                    row["answer"],
                    row["route"],
                    row["version"],
                    row["generation"],
                    seconds("machine"),
                    seconds("human"),
                    "반환 가능" if row["ready"] else "미확정",
                ]
            )
        _atomic_write(Path(destination), "\ufeff" + stream.getvalue(), overwrite=True)

    def close(self):
        self.pause()
        self.db.close()
