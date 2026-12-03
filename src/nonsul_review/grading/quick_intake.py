"""Stage a whole class locally; replace the active exam only after all reviews succeed."""

from __future__ import annotations

import re
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .common import digest
from .exam import prepare_exam
from .exam_input import document_text
from .exam_roster import assign_scan
from .exam_sources import review_files


def preserve_teacher_input(text, docs):
    """Keep an instructor's typed or edited source alongside the original file pages."""
    if docs and text == "\n\n".join(document_text(doc) for doc in docs):
        return docs
    return [
        *docs,
        {
            "name": "교사 입력 배점표 원문",
            "sha256": digest(text.encode("utf-8")),
            "pages": [{"number": 1, "status": "ready", "source": "manual_input", "text": text}],
        },
    ]


def confirmed_excerpt(draft, teacher):
    """Question labels and maxima are supplied by the instructor, text comes from the source."""
    sections = re.split(
        r"(?m)^[ \t]*(Q[1-9][0-9]{0,2}(?:[ \t]*\([0-9]+(?:\.[0-9]+)?점\))?)[ \t]*$", draft.strip()
    )
    source = " ".join(teacher.split())
    if len(sections) < 3 or sections[0].strip():
        raise ValueError("각 대문항의 첫 줄에 Q1 또는 Q1 (8점)처럼 번호를 적어 주세요.")
    for body in sections[2::2]:
        excerpt = " ".join(body.split())
        if not excerpt or excerpt not in source:
            raise ValueError("문항 번호 아래에는 배점표에서 그대로 복사한 문제 문구가 필요합니다.")
    # Includes the ordinary parser's duplicate-question check.
    prepare_exam(draft, "")
    return draft.strip()


def choose_excerpt(desk, teacher, on_accept, on_choose_paper):
    from .app import reading_area

    win = tk.Toplevel(desk.root)
    win.title("배점표에서 문제 문구 확인")
    win.geometry("720x510")
    win.minsize(470, 360)
    win.transient(desk.root)
    main = ttk.Frame(win, padding=12)
    main.pack(fill="both", expand=True)
    footer = ttk.Frame(main)
    footer.pack(side="bottom", fill="x", pady=(6, 0))
    ttk.Label(
        main, text="배점표에 실린 실제 문제 문구를 골라 주세요.", style="Summary.TLabel"
    ).pack(anchor="w")
    ttk.Label(
        main,
        text="원문에서 문제 또는 문항 요약을 선택해 추가하세요. 배점표에 문제 문구가 없으면 문제지를 여세요.",
        wraplength=550,
    ).pack(anchor="w")
    original = reading_area(main, 5)
    original.pack(fill="both", expand=True, pady=3)
    original.insert("1.0", teacher)
    original.configure(state="disabled")
    tools = ttk.Frame(main)
    tools.pack(fill="x")
    tty = reading_area(main, 4, undo=True)
    tty.pack(fill="both", expand=True, pady=3)

    def add_excerpt():
        try:
            text = original.get("sel.first", "sel.last").strip()
        except tk.TclError:
            text = ""
        if not text:
            messagebox.showinfo(
                "문제 문구 선택", "위 배점표에서 문제 문구를 드래그해 주세요.", parent=win
            )
            return
        current = tty.get("1.0", "end-1c").strip()
        index = 1 + len(re.findall(r"(?m)^Q[1-9][0-9]*\b", current))
        tty.insert("end-1c", ("\n\n" if current else "") + f"Q{index}\n{text}")

    ttk.Button(tools, text="선택 문구를 문제에 추가", command=add_excerpt).pack(side="left")
    ttk.Label(tools, text="아래에서 문항 번호·배점을 고칠 수 있습니다.").pack(side="left", padx=4)

    def accept():
        try:
            paper = confirmed_excerpt(tty.get("1.0", "end-1c"), teacher)
            on_accept(paper)
        except ValueError as exc:
            messagebox.showerror("문제 문구 확인", str(exc), parent=win)
            return
        win.destroy()

    def choose_file():
        path = filedialog.askopenfilename(
            parent=win, title="실제 문제지 선택", filetypes=source_types()
        )
        if path:
            win.destroy()
            on_choose_paper(path)

    ttk.Button(
        footer, text="문구 확인 · 배점 확인으로", command=accept, style="Primary.TButton"
    ).pack(side="right")
    ttk.Button(footer, text="문제지 열기", command=choose_file).pack(side="left")
    ttk.Button(footer, text="취소", command=win.destroy).pack(side="right", padx=4)
    win.grab_set()


def source_types():
    from .exam_ui import FILE_TYPES

    return FILE_TYPES


class QuickIntake:
    def __init__(self, work):
        self.work, self.desk = work, work.desk
        self.base = work.students
        self.before = work.signature()
        self.paper, self.teacher, _ = self.before
        self.paper_docs, self.teacher_docs = work.docs["paper"], work.docs["teacher"]
        self.groups = {k: {"raw": v["raw"], "docs": v["docs"]} for k, v in work.students.items()}
        self.paths = {}
        self.scan_doc = None

    def pick(self):
        win = tk.Toplevel(self.work.root)
        win.title("문제지 없이 배점표로 시작")
        win.transient(self.work.root)
        win.geometry("580x350")
        win.minsize(425, 310)
        main = ttk.Frame(win, padding=15)
        main.pack(fill="both", expand=True)
        ttk.Label(main, text="한 반의 채점 자료", style="Summary.TLabel").pack(anchor="w")
        ttk.Label(main, text="원본 쪽 확인 → 배점 확인 → 학생별 배정 → 채점").pack(
            anchor="w", pady=(2, 10)
        )
        footer = ttk.Frame(main)
        footer.pack(side="bottom", fill="x", pady=(6, 0))
        choices = ttk.Frame(main)
        choices.pack(fill="x")
        choices.columnconfigure(1, weight=1)
        existing = {
            "teacher": bool(self.teacher.strip()),
            "scan": any(g["raw"].strip() for g in self.groups.values()),
            "paper": bool(self.paper.strip()),
        }
        labels = (
            ("teacher", "채점 기준표", "채점 기준표를 선택하세요"),
            ("scan", "반 전체 답안", "학생 답안 합본 PDF를 선택하세요"),
            ("paper", "문제지 · 선택", "문제지 없이 배점표의 문제 문구 확인"),
        )
        for i, (key, name, hint) in enumerate(labels):
            label = tk.StringVar(value="현재 시험 자료 사용" if existing[key] else hint)
            ttk.Label(choices, text=name).grid(row=i, column=0, sticky="w", pady=6)
            state = ttk.Label(choices, textvariable=label, justify="left", wraplength=220)
            state.grid(row=i, column=1, sticky="ew", padx=8)
            state.bind("<Configure>", lambda e: e.widget.configure(wraplength=max(1, e.width - 2)))

            def select(k=key, title=name, var=label):
                selected = filedialog.askopenfilename(
                    parent=win,
                    title=title + " 선택",
                    filetypes=[("합본 PDF", "*.pdf")] if k == "scan" else source_types(),
                )
                if selected:
                    self.paths[k] = selected
                    filename = Path(selected).name
                    var.set(
                        filename if len(filename) <= 22 else filename[:11] + "…" + filename[-9:]
                    )

            ttk.Button(choices, text="파일 선택", width=7, command=select).grid(
                row=i, column=2, padx=2
            )
            # The paper is optional, even if a previous exam is already open.
            if key == "paper":

                def omit(var=label):
                    self.paths.pop("paper", None)
                    self.paper, self.paper_docs = "", []
                    var.set("배점표에서 문제 문구 확인")

                ttk.Button(choices, text="생략", width=4, command=omit).grid(row=i, column=3)

        def start():
            if not (existing["teacher"] or self.paths.get("teacher")) or not (
                existing["scan"] or self.paths.get("scan")
            ):
                messagebox.showinfo(
                    "문제지 없이 배점표로 시작",
                    "채점 기준표와 반 전체 답안을 선택해 주세요.",
                    parent=win,
                )
                return
            win.destroy()
            self.review()

        ttk.Button(footer, text="원본 확인 시작", style="Primary.TButton", command=start).pack(
            side="right"
        )
        ttk.Button(footer, text="취소", command=win.destroy).pack(side="right", padx=5)
        win.grab_set()

    def review(self):
        keys = tuple(self.paths)
        if not keys:
            self.review_paper()
            return

        def reviewed(docs):
            for key, doc in zip(keys, docs, strict=True):
                if key == "scan":
                    self.scan_doc = doc
                elif key == "paper":
                    self.paper, self.paper_docs = document_text(doc), [doc]
                else:
                    self.teacher, self.teacher_docs = document_text(doc), [doc]
            self.review_paper()

        review_files(self.desk, [self.paths[k] for k in keys], reviewed)

    def review_paper(self):
        if self.paper.strip():
            self.review_rubric()
            return

        def excerpt(text):
            self.paper = text
            self.paper_docs = [
                dict(d, source_role="teacher_confirmed_question_excerpt")
                for d in preserve_teacher_input(self.teacher, self.teacher_docs)
            ]
            self.review_rubric()

        def separate(path):
            def reviewed(docs):
                self.paper, self.paper_docs = document_text(docs[0]), docs
                self.review_rubric()

            review_files(self.desk, [path], reviewed)

        choose_excerpt(self.desk, self.teacher, excerpt, separate)

    def review_rubric(self):
        from .exam_rubric_review import review_teacher_table

        def accepted(markdown):
            if self.teacher != markdown:
                self.teacher_docs = preserve_teacher_input(self.teacher, self.teacher_docs)
            self.teacher = markdown
            if self.scan_doc is not None:
                assign_scan(self.desk, self.paths["scan"], self.scan_doc, self.apply)
            else:
                self.apply(self.groups)

        review_teacher_table(self.desk, self.paper, self.teacher, accepted)

    def apply(self, groups):
        work = self.work
        if work.students is not self.base or work.signature() != self.before:
            raise ValueError(
                "처음 선택한 뒤 현재 시험 자료가 바뀌었습니다. ‘문제지 없이 배점표로 시작’을 다시 여세요."
            )
        if not groups:
            raise ValueError("학생별 답안 배정을 확인하세요.")
        # Preflight every answer with the same parser as the manual route, before touching Tk.
        for student in groups.values():
            prepare_exam(self.paper, student["raw"], self.teacher)
        if (work.results or any(work.edits.values())) and not messagebox.askyesno(
            "빠른 채점 자료 적용",
            "현재 시험에 새 자료를 적용할까요? 입력이 달라진 학생의 기존 채점·검수 결과가 초기화됩니다.",
            parent=work.root,
        ):
            return
        work.docs = {"paper": self.paper_docs, "teacher": self.teacher_docs}
        work.students = groups
        work.active = next(iter(groups))
        for key, text, docs in (
            ("paper", self.paper, self.paper_docs),
            ("teacher", self.teacher, self.teacher_docs),
            ("answer", groups[work.active]["raw"], groups[work.active]["docs"]),
        ):
            work.replace(work.sources[key], text)
            work.sources[key].edit_reset()
            work.describe(key, docs)
        work.refresh_pickers()
        work.prepare()
        work.draw_questions()
        work.draw_scores()
        self.desk.status.set(
            f"{len(groups)}명 배정 완료 · ‘구독 채점’ 또는 API의 ‘모든 학생 시험 채점’을 선택하세요."
        )
