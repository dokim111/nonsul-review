"""Time the human work involved in comparable manual and assisted grading sessions."""

from __future__ import annotations

import csv
import math
import os
import re
import time
import tkinter as tk
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from tkinter import filedialog, messagebox, simpledialog, ttk

METHODS = ("수기 첨삭", "앱 보조 첨삭")
TASKS = ("대면 전 서면 첨삭", "순수 서면 첨삭", "첨삭 라벨 완성")
CSV_COLUMNS = (
    "익명 비교 회차",
    "첨삭 범위",
    "학생 수",
    "학생당 대문항 수",
    "기록 순번",
    "첨삭 방식",
    "기록 출처",
    "실측 작업 시간(초)",
    "일시정지 횟수",
    "측정 시작(UTC)",
    "기록 시각(UTC)",
    "회차 절감 시간(초)",
    "회차 절감률(%)",
)


@dataclass(frozen=True)
class Work:
    session: str
    task: str
    students: int
    questions: int

    def __post_init__(self):
        if not re.fullmatch(r"[가-힣A-Za-z0-9][가-힣A-Za-z0-9_ -]{0,39}", self.session):
            raise ValueError("익명 회차는 한글·영문·숫자로 시작하는 1~40자로 입력하세요.")
        if self.task not in TASKS or self.students < 1 or self.questions < 1:
            raise ValueError(
                "첨삭 범위를 고르고 학생 수와 학생당 대문항 수에 양의 정수를 입력하세요."
            )


@dataclass(frozen=True)
class Measurement:
    work: Work
    method: str
    seconds: float
    source: str
    pauses: int | None
    started: str
    recorded: str


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class TimeStudy:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.rows: list[Measurement] = []
        self.current: tuple[Work, str] | None = None
        self.tick: float | None = None
        self.active = 0.0
        self.pauses = 0
        self.started = ""

    def check(self, work, method):
        if self.current or method not in METHODS:
            raise ValueError("진행 중인 측정을 마치고 첨삭 방식을 선택하세요.")
        for row in self.rows:
            if row.work.session != work.session:
                continue
            if row.work != work:
                raise ValueError("같은 회차는 첨삭 범위·학생 수·대문항 수가 같아야 합니다.")
            if row.method == method:
                raise ValueError("이미 기록된 방식입니다. 다른 방식 또는 새 회차를 선택하세요.")

    def start(self, work, method):
        self.check(work, method)
        self.current = (work, method)
        self.tick, self.started = self.clock(), utc_now()
        self.active, self.pauses = 0.0, 0

    def elapsed(self):
        return self.active + (0.0 if self.tick is None else self.clock() - self.tick)

    def pause_or_resume(self):
        if self.current is None:
            raise ValueError("먼저 측정을 시작하세요.")
        if self.tick is None:
            self.tick = self.clock()
        else:
            self.active = self.elapsed()
            self.tick = None
            self.pauses += 1

    def finish(self):
        if self.current is None:
            raise ValueError("먼저 측정을 시작하세요.")
        seconds = self.elapsed()
        if seconds <= 0:
            raise ValueError("측정 시간이 0초입니다. 측정을 이어가세요.")
        self.rows.append(
            Measurement(*self.current, seconds, "앱 타이머", self.pauses, self.started, utc_now())
        )
        self.current = self.tick = None
        self.active = 0.0

    def enter_minutes(self, work, method, minutes):
        self.check(work, method)
        seconds = float(minutes) * 60
        if not math.isfinite(seconds) or seconds <= 0:
            raise ValueError("직접 측정한 양의 시간만 분 단위로 입력하세요.")
        self.rows.append(
            Measurement(work, method, seconds, "기존 실측 직접 입력", None, "", utc_now())
        )

    def comparison(self, work):
        durations = {r.method: r.seconds for r in self.rows if r.work == work}
        if len(durations) != len(METHODS):
            return None
        difference = durations[METHODS[0]] - durations[METHODS[1]]
        return difference, 100 * difference / durations[METHODS[0]]

    def export(self, destination):
        if not self.rows:
            raise ValueError("저장할 실측 기록이 없습니다.")
        target = Path(destination)
        temporary = None
        try:
            with NamedTemporaryFile(
                mode="w", encoding="utf-8-sig", newline="", dir=target.parent, delete=False
            ) as stream:
                temporary = Path(stream.name)
                writer = csv.writer(stream)
                writer.writerow(CSV_COLUMNS)
                for n, row in enumerate(self.rows, 1):
                    work = row.work
                    diff = self.comparison(work)
                    writer.writerow(
                        (
                            work.session,
                            work.task,
                            work.students,
                            work.questions,
                            n,
                            row.method,
                            row.source,
                            round(row.seconds, 6),
                            row.pauses,
                            row.started,
                            row.recorded,
                            *(("", "") if diff is None else (round(v, 6) for v in diff)),
                        )
                    )
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
        finally:
            if temporary:
                temporary.unlink(missing_ok=True)


class TimingWindow(tk.Toplevel):
    def __init__(self, root):
        super().__init__(root)
        self.title("첨삭 시간 측정")
        self.protocol("WM_DELETE_WINDOW", self.withdraw)
        self.study = TimeStudy()
        body = ttk.Frame(self, padding=16)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="첨삭 시간 측정", style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            body,
            text="두 방식에서 같은 완료 기준까지 걸린 시간을 재세요. 난이도가 비슷한 답안을 쓰고 다음 회차에는 두 방식의 순서를 바꾸세요.",
            wraplength=550,
        ).pack(anchor="w", pady=(3, 10))
        fields = ttk.Frame(body)
        fields.pack(fill="x")
        self.fields = []
        self.values = []
        for n, (label, initial, choices, width) in enumerate(
            (
                ("익명 비교 회차", "R01", None, 15),
                ("첨삭 범위", TASKS[0], TASKS, 16),
                ("학생 수", "1", None, 10),
                ("학생당 대문항 수", "1", None, 10),
                ("이번 첨삭 방식", METHODS[0], METHODS, 16),
            )
        ):
            r, c = divmod(n, 2)
            ttk.Label(fields, text=label).grid(row=r, column=c * 2, sticky="w", padx=(0, 6), pady=3)
            v = tk.StringVar(self, initial)
            w = (
                ttk.Combobox(fields, values=choices, state="readonly", width=width, textvariable=v)
                if choices
                else ttk.Entry(fields, width=width, textvariable=v)
            )
            w.grid(row=r, column=c * 2 + 1, sticky="w", padx=(0, 14))
            self.values.append(v)
            self.fields.append((w, "readonly" if choices else "normal"))
        controls = ttk.Frame(body)
        controls.pack(anchor="w", pady=(8, 4))
        self.clock_text = tk.StringVar(self)
        ttk.Label(controls, textvariable=self.clock_text, style="Summary.TLabel", width=9).pack(
            side="left"
        )
        self.toggle = ttk.Button(controls, command=self.toggle_timer, style="Primary.TButton")
        self.toggle.pack(side="left")
        self.finish_btn = ttk.Button(controls, text="측정 끝 · 기록", command=self.finish_timer)
        self.finish_btn.pack(side="left", padx=5)
        self.prior = ttk.Button(controls, text="기존 실측 입력(분)", command=self.enter_prior)
        self.prior.pack(side="left")
        ttk.Label(
            body,
            text="다른 업무나 휴식 시간에는 일시정지하세요. 측정창을 닫아도 타이머는 계속됩니다.",
            style="Hint.TLabel",
        ).pack(anchor="w", pady=(0, 7))
        columns = ("회차", "방식", "범위", "학생×문항", "실측(분)")
        self.table = ttk.Treeview(body, show="headings", columns=columns, height=4)
        for column, width in zip(columns, (70, 100, 135, 85, 85)):
            self.table.heading(column, text=column)
            self.table.column(column, width=width, anchor="center")
        self.table.pack(fill="both", expand=True)
        self.table.bind("<<TreeviewSelect>>", self.display_comparison)
        self.result = tk.StringVar(
            self, "같은 회차의 수기·앱 보조 실측이 모이면 절감 시간을 표시합니다."
        )
        ttk.Label(body, textvariable=self.result, wraplength=550, style="Summary.TLabel").pack(
            anchor="w", pady=(7, 5)
        )
        footer = ttk.Frame(body)
        footer.pack(fill="x")
        self.save_btn = ttk.Button(footer, text="원자료 CSV 저장", command=self.save)
        self.save_btn.pack(side="right")
        ttk.Label(footer, text="기록은 앱 종료 전에 CSV로 저장하세요.", style="Hint.TLabel").pack(
            side="left"
        )
        self.sync()
        self.tick_clock()

    def settings(self):
        session, task, students, questions, method = (v.get().strip() for v in self.values)
        try:
            students, questions = int(students), int(questions)
        except ValueError:
            raise ValueError("학생 수와 학생당 대문항 수에는 양의 정수를 입력하세요.") from None
        return Work(session, task, students, questions), method

    def sync(self):
        running = self.study.current is not None
        for widget, default in self.fields:
            widget.configure(state="disabled" if running else default)
        self.toggle.configure(
            text=("다시 시작" if self.study.tick is None else "일시정지")
            if running
            else "측정 시작"
        )
        self.finish_btn.configure(state="normal" if running else "disabled")
        self.prior.configure(state="disabled" if running else "normal")
        self.save_btn.configure(state="normal" if self.study.rows else "disabled")

    def tick_clock(self):
        seconds = int(self.study.elapsed())
        self.clock_text.set(f"{seconds // 60:02d}:{seconds % 60:02d}")
        self.clock_callback = self.after(250, self.tick_clock)

    def destroy(self):
        if getattr(self, "clock_callback", None):
            self.after_cancel(self.clock_callback)
        super().destroy()

    def toggle_timer(self):
        try:
            if self.study.current:
                self.study.pause_or_resume()
            else:
                self.study.start(*self.settings())
            self.sync()
        except ValueError as exc:
            messagebox.showinfo("측정 설정", str(exc), parent=self)

    def finish_timer(self):
        try:
            self.study.finish()
            self.add_row()
        except ValueError as exc:
            messagebox.showinfo("측정 설정", str(exc), parent=self)

    def enter_prior(self):
        try:
            work, method = self.settings()
            self.study.check(work, method)
            minutes = simpledialog.askfloat(
                "기존 실측 입력",
                f"{work.session} · {method}\n이미 측정한 작업 시간(분)을 입력하세요. 예를 들어 1분 30초는 1.5입니다.",
                parent=self,
            )
            if minutes is not None:
                self.study.enter_minutes(work, method, minutes)
                self.add_row()
        except ValueError as exc:
            messagebox.showinfo("측정 설정", str(exc), parent=self)

    def add_row(self):
        row = self.study.rows[-1]
        w = row.work
        key = str(len(self.study.rows) - 1)
        self.table.insert(
            "",
            "end",
            iid=key,
            values=(
                w.session,
                row.method,
                w.task,
                f"{w.students}×{w.questions}",
                f"{row.seconds / 60:.2f}",
            ),
        )
        self.table.selection_set(key)
        self.table.see(key)
        self.display_comparison()
        self.sync()

    def display_comparison(self, _event=None):
        selected = self.table.selection()
        if selected:
            work = self.study.rows[int(selected[0])].work
            diff = self.study.comparison(work)
            if diff is None:
                text = "두 방식 중 한 건만 기록했습니다. 같은 회차에서 다른 방식도 측정하세요."
            else:
                secs, pct = diff
                trend = "감소" if secs > 0 else "증가" if secs < 0 else "차이 없음"
                text = f"수기 대비 앱 보조 작업 시간 {abs(secs) / 60:.2f}분 {trend} ({abs(pct):.1f}%). 학생당 차이 {abs(secs) / 60 / work.students:.2f}분."
            self.result.set(f"{work.session} · {text}")

    def save(self):
        name = filedialog.asksaveasfilename(
            parent=self,
            title="실측 기록 저장",
            defaultextension=".csv",
            initialfile="첨삭시간_실측.csv",
            filetypes=[("CSV", "*.csv")],
        )
        if name:
            try:
                self.study.export(name)
            except OSError as exc:
                messagebox.showerror("저장 실패", str(exc), parent=self)
