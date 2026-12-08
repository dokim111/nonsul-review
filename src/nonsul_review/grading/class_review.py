"""Find the items a teaching assistant should review and export a class gradebook."""

import csv
import os
import sqlite3
import tempfile
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .question_review import REVIEW_NOTICE, open_question_review


def review_items(results):
    """Return unresolved items first, then low-confidence proposals, in roster order."""
    held, low = [], []
    for name, result in results.items():
        if result["status"] == "expert_final":
            continue
        for reason in result.get("completion_hold_reasons", []):
            held.append((name, "", "", "총점 보류 · " + reason, None))
        for row in result["questions"]:
            qid = row["id"]
            score = row["score"]
            if not score:
                held.append((name, qid, "", "채점 오류", None))
                continue
            for item in score["items"]:
                p = item["raw_probability"]
                ref = (name, qid, item["id"])
                if item["points"] is None:
                    held.append((*ref, "점수 보류", p))
                elif p is not None and p < REVIEW_NOTICE:
                    low.append((*ref, "낮은 확신", p))
    return held + low


def spreadsheet_text(value):
    """Keep a user-supplied student identifier readable as text in a spreadsheet."""
    if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")):
        return "'" + value
    return value


def save_gradebook(path, exams, results):
    """Write current totals (including a genuine zero), with empty cells for missing scores."""
    question_ids = list(dict.fromkeys(q["id"] for e in exams.values() for q in e["questions"]))
    statuses = {"expert_final": "강사 확정", "review_required": "보류", "proposed": "채점 제안"}
    path = Path(path)
    with tempfile.NamedTemporaryFile(
        dir=path.parent, mode="w", encoding="utf-8-sig", newline="", delete=False
    ) as stream:
        tmp = Path(stream.name)
        try:
            writer = csv.writer(stream)
            writer.writerow(["학생", "상태", "총점", "만점", *question_ids])
            for name, exam in exams.items():
                result = results.get(name)
                if not result:
                    bounds = [q["maximum"] for q in exam["questions"]]
                    maximum = sum(bounds) if bounds and None not in bounds else None
                    writer.writerow(
                        [
                            spreadsheet_text(name),
                            "미채점",
                            None,
                            maximum,
                            *[None for _ in question_ids],
                        ]
                    )
                    continue
                scores = {r["id"]: (r["score"] or {}).get("total") for r in result["questions"]}
                writer.writerow(
                    [
                        spreadsheet_text(name),
                        statuses[result["status"]],
                        result["total"],
                        result["maximum"],
                        *[scores.get(q) for q in question_ids],
                    ]
                )
        except BaseException:
            stream.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def open_class_review(exam):
    exam.current()
    if not exam.results:
        raise ValueError("학생을 채점하거나 저장한 결과 JSON을 먼저 여세요.")
    rows = review_items(exam.results)
    win = tk.Toplevel(exam.root)
    win.title("반 전체 검수·성적표")
    win.transient(exam.root)
    win.grab_set()
    panel = ttk.Frame(win, padding=14)
    panel.pack(fill="both", expand=True)
    final = sum(r["status"] == "expert_final" for r in exam.results.values())
    ttk.Label(
        panel,
        text=f"채점 {len(exam.results)}/{len(exam.exams)}명  ·  강사 확정 {final}명  ·  우선 확인 {len(rows)}건",
        style="Summary.TLabel",
    ).pack(anchor="w", pady=(0, 6))
    table = exam.table(
        panel, (("학생", 95), ("문항", 55), ("항목", 55), ("검수 이유", 105), ("확률", 65))
    )
    for i, (name, qid, rid, reason, p) in enumerate(rows):
        table.insert(
            "",
            "end",
            iid=str(i),
            values=(name, qid, rid or "—", reason, "—" if p is None else f"{p:.4f}"),
        )
    buttons = ttk.Frame(panel)
    buttons.pack(fill="x", pady=(8, 0))

    def save_pilot_schedule():
        from .review_pilot import save_route_schedule

        path = filedialog.asksaveasfilename(
            parent=win,
            title="학생 이름이 포함된 검수 경로 사전 배정표 저장",
            defaultextension=".csv",
            filetypes=[("CSV", "*.csv")],
            initialfile="검수_사전배정.csv",
        )
        if not path:
            return
        storage = getattr(
            exam.desk, "review_time_storage", Path.home() / ".nonsul-review" / "review-time.sqlite3"
        )
        try:
            n = save_route_schedule(path, exam.results, storage, include_third=third.get())
        except (ValueError, OSError, sqlite3.Error) as error:
            messagebox.showerror("사전 배정표 저장", str(error), parent=win)
            return
        exam.desk.status.set(f"문항별 검수 경로 {n}자리를 {Path(path).name}에 저장했습니다.")

    pilot = ttk.Frame(panel)
    pilot.pack(fill="x", pady=(5, 0))
    ttk.Button(pilot, text="검수 경로 사전 배정표", command=save_pilot_schedule).pack(side="left")
    third = tk.BooleanVar(pilot, value=False)
    ttk.Checkbutton(pilot, text="3단계도 비교", variable=third).pack(side="left", padx=5)

    def inspect():
        picked = table.selection()
        if not picked:
            return
        name, qid, rid, reason, _ = rows[int(picked[0])]
        if not qid:
            messagebox.showinfo("시험지 원본 확인", f"{name} · {reason}", parent=win)
            return
        win.destroy()
        exam.change_student(name)
        exam.phase.select(2)
        key = f"{qid}:{rid}" if rid else qid
        exam.grades.selection_set(key)
        exam.grades.see(key)
        exam.show_evidence()

    def inspect_question():
        picked = table.selection()
        qid = rows[int(picked[0])][1] if picked else None
        open_question_review(win, exam.exams, exam.results, qid)

    def export_returns():
        from .student_pdf import MissingGlyphError, save_return_pdfs

        if any(exam.edits.values()):
            messagebox.showinfo(
                "학생 반환용 PDF", "수정 중인 점수를 확정하거나 취소한 뒤 저장하세요.", parent=win
            )
            return
        destination = filedialog.askdirectory(parent=win, title="학생 반환용 PDF를 저장할 폴더")
        if not destination:
            return
        font = None
        while True:
            try:
                folder = save_return_pdfs(destination, exam.exams, exam.results, font_path=font)
            except MissingGlyphError as error:
                if not messagebox.askyesno(
                    "다른 글꼴 선택", f"{error}\n글꼴을 선택할까요?", parent=win
                ):
                    return
                font = filedialog.askopenfilename(
                    parent=win,
                    title="인쇄에 사용할 TrueType 글꼴",
                    filetypes=[("TrueType", "*.ttf")],
                )
                if not font:
                    return
            except (OSError, ValueError) as error:
                messagebox.showerror("학생 반환용 PDF", str(error), parent=win)
                return
            else:
                exam.desk.status.set(
                    f"학생 반환용 PDF {len(exam.exams)}개를 {folder}에 저장했습니다."
                )
                messagebox.showinfo(
                    "학생 반환용 PDF",
                    f"{len(exam.exams)}명의 파일을 저장했습니다.\n{folder}",
                    parent=win,
                )
                return

    def export():
        if any(exam.edits.values()):
            messagebox.showinfo(
                "성적표 저장", "수정 중인 학생의 총점을 확정한 뒤 성적표를 저장하세요.", parent=win
            )
            return
        dest = filedialog.asksaveasfilename(
            parent=win,
            title="반 성적표 CSV 저장",
            defaultextension=".csv",
            filetypes=[("CSV", "*.csv")],
            initialfile="class-grades.csv",
        )
        if dest:
            try:
                save_gradebook(dest, exam.exams, exam.results)
            except OSError as error:
                messagebox.showerror("성적표 저장", str(error), parent=win)
                return
            exam.desk.status.set(f"학생별 총점과 문항 점수를 {Path(dest).name}에 저장했습니다.")

    link = ttk.Button(buttons, text="근거 열기", command=inspect)
    link.pack(side="left")
    if rows:
        table.selection_set("0")
    else:
        link.state(["disabled"])
        ttk.Label(buttons, text="우선 확인할 항목이 없습니다.").pack(side="left", padx=5)
    table.bind("<Double-1>", lambda _event: inspect())
    table.bind("<Return>", lambda _event: inspect())
    ttk.Button(buttons, text="문항별 기준 점검", command=inspect_question).pack(side="left", padx=5)
    ttk.Button(buttons, text="학생 반환용 PDF 저장", command=export_returns).pack(
        side="right", padx=4
    )
    ttk.Button(buttons, text="반 성적표 CSV 저장", command=export).pack(side="right")
