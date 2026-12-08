"""Whole-paper grading workspace. Source files and session credentials stay local."""

from __future__ import annotations

import tkinter as tk
from copy import deepcopy
from pathlib import Path
from queue import Empty, Queue
from tkinter import filedialog, messagebox, simpledialog, ttk

from .exam import demo_exam, exam_batch_cost, finalize_exam, grade_exam_class, prepare_exam
from .exam_input import document_text

FILE_TYPES = [
    ("문서·스캔", "*.pdf *.md *.txt *.png *.jpg *.jpeg *.webp"),
    ("모든 파일", "*"),
]


class ExamWorkspace:
    def __init__(self, desk, frame):
        from .app import GENERATORS, JUDGES, reading_area

        self.desk = desk
        self.root = desk.root
        self.button = desk.button
        self.area = reading_area
        self.active = "학생 1"
        self.students = {self.active: {"raw": "", "docs": []}}
        self.docs = {"paper": [], "teacher": []}
        self.exams = {}
        self.results = {}
        self.cache = {}
        self.binding = None
        self.edits = {}
        self.sources = {}
        self.viewer = {}
        self.patient = tk.StringVar(value=self.active)
        self.phase = ttk.Notebook(frame)
        self.phase.pack(fill="both", expand=True)
        sources, check, score = (self.stage(n) for n in ("시험 자료", "문항 확인", "시험 결과"))
        self.build_source_workspace(sources)

        top = ttk.Frame(check)
        top.pack(fill="x")
        self.pick_student(top)
        self.button(top, "문항·답안 수정", self.edit_question)
        self.button(top, "공통 지문·미배정 확인", self.show_warnings)
        self.check_info = tk.StringVar(value="시험 자료를 올린 뒤 문항을 나누세요.")
        ttk.Label(check, textvariable=self.check_info, style="Hint.TLabel", wraplength=550).pack(
            anchor="w", pady=4
        )
        bottom = ttk.Frame(check)
        bottom.pack(side="bottom", fill="x", pady=2)
        self.button(bottom, "구독 채점", self.subscription_grading, primary=True)
        self.button(bottom, "API 키 등록", self.keys_dialog)
        self.button(bottom, "이 학생 시험 채점", lambda: self.run(False))
        self.button(bottom, "모든 학생 시험 채점", lambda: self.run(True))
        models = ttk.Frame(check)
        models.pack(side="bottom", fill="x", pady=3)
        ttk.Label(models, text="판단").pack(side="left")
        judge = ttk.Combobox(
            models,
            values=list(JUDGES),
            textvariable=desk.variables["judge"],
            state="readonly",
            width=15,
        )
        judge.pack(side="left", padx=3)
        judge.bind("<<ComboboxSelected>>", desk.switch_judge)
        ttk.Label(models, text="모델 ID").pack(side="left")
        ttk.Entry(models, textvariable=desk.variables["model"], width=15).pack(side="left", padx=3)
        ttk.Label(models, text="생성").pack(side="left")
        ttk.Combobox(
            models,
            values=list(GENERATORS),
            textvariable=desk.variables["gen"],
            state="readonly",
            width=10,
        ).pack(side="left", padx=3)
        self.questions = self.table(
            check, (("번호", 70), ("문제", 245), ("배점", 55), ("답안", 85), ("기준", 80))
        )
        self.questions.bind("<<TreeviewSelect>>", lambda _e: self.show_question())
        self.questions.bind("<Double-1>", lambda _e: self.guarded(self.edit_question))
        self.preview = self.area(check, 3, state="disabled")
        self.preview.pack(fill="both", expand=True, pady=3)

        line = ttk.Frame(score)
        line.pack(fill="x")
        self.pick_student(line)
        self.button(line, "시험 결과 JSON 저장", self.export, side="right")
        self.button(line, "시험 결과 JSON 열기", self.open_result, side="right")
        self.button(line, "새 시험 시작", self.new_exam, side="right")
        self.report = tk.StringVar(
            value="확인한 문항을 채점하면 학생별 총점과 항목 근거가 나타납니다."
        )
        result_summary = ttk.Frame(score)
        result_summary.pack(fill="x")
        self.button(result_summary, "반 전체 검수·성적표", self.review_class, side="right")
        ttk.Label(
            result_summary, textvariable=self.report, style="Summary.TLabel", wraplength=380
        ).pack(anchor="w", pady=4)
        actions = ttk.Frame(score)
        actions.pack(side="bottom", fill="x")
        ttk.Label(actions, text="검수자").pack(side="left")
        ttk.Entry(actions, textvariable=desk.variables["reviewer"], width=12).pack(
            side="left", padx=3
        )
        self.button(actions, "선택 문항 첨삭·반환", self.open_feedback_review)
        self.button(actions, "선택 항목 수정", self.review_item)
        self.button(actions, "학생 총점 확정", self.finalize, primary=True)
        self.grades = self.table(
            score,
            (("문항·평가 항목", 230), ("점수", 85), ("등급", 90), ("미보정 확률", 95)),
            tree=True,
        )
        self.grades.bind("<<TreeviewSelect>>", lambda _e: self.show_evidence())
        self.evidence = self.area(score, 3, state="disabled")
        self.evidence.pack(fill="both", expand=True, pady=4)
        self.refresh_pickers()
        self.phase.bind("<<NotebookTabChanged>>", lambda _evt: self.check_inputs())

    def build_source_workspace(self, sources):
        """Start a whole-paper job or switch to the persistent manual source editors."""
        sources.columnconfigure(0, weight=1)
        sources.rowconfigure(0, weight=1)
        self.source_home = ttk.Frame(sources, padding=(5, 4))
        self.source_editor = ttk.Frame(sources)
        self.source_home.grid(row=0, column=0, sticky="nsew")
        self.build_source_home()
        sources = self.source_editor
        title = ttk.Frame(sources)
        title.pack(fill="x", pady=(2, 8))
        ttk.Label(title, text="시험 자료 편집", style="Summary.TLabel").pack(side="left")
        choices = ttk.Menubutton(title, text="다른 작업")
        choices.pack(side="right")
        menu = tk.Menu(choices, tearoff=False)
        choices.configure(menu=menu)
        for label, callback in (
            ("문제지 없이 배점표로 시작", self.quick_class),
            ("시험지 예제", self.load_demo),
            ("시험 결과 JSON 열기", self.open_result),
            ("새 시험 시작", self.new_exam),
        ):
            menu.add_command(label=label, command=lambda f=callback: self.guarded(f))
        self.button(title, "시작 화면", self.show_source_home, side="right")

        cards = ttk.Frame(sources)
        cards.pack(fill="x", pady=(0, 9))
        panel = ttk.Frame(sources)
        action = ttk.Frame(sources)
        action.pack(side="bottom", fill="x", pady=(8, 0))
        self.prepare_button = self.button(
            action, "직접 편집한 자료 적용", self.prepare, side="right"
        )
        panel.pack(fill="both", expand=True)
        panel.rowconfigure(0, weight=1)
        panel.columnconfigure(0, weight=1)
        self.source_kind = tk.StringVar(value="paper")
        self.source_counts = {}
        self.source_pages = {}
        self.short_source_view = False
        style = ttk.Style(self.root)
        style.configure(
            "ExamSource.Toolbutton",
            anchor="w",
            justify="left",
            background="#f3f4ed",
            foreground="#304338",
            padding=(10, 7),
            borderwidth=1,
            relief="flat",
        )
        style.map(
            "ExamSource.Toolbutton",
            background=[("selected", "#deeadf"), ("active", "#e8eee4")],
            foreground=[("selected", "#164d34")],
        )
        for index, (key, label, opener) in enumerate(
            (
                ("paper", "시험지", "시험지 열기"),
                ("answer", "학생 답안", "여러 학생 추가 · 한 파일씩"),
                ("teacher", "채점 기준·해설", "채점 기준·해설 열기"),
            )
        ):
            cards.columnconfigure(index, weight=1, uniform="sources")
            card = ttk.Frame(cards)
            card.grid(row=0, column=index, sticky="nsew", padx=(0, 5 if index < 2 else 0))
            count = tk.StringVar()
            self.source_counts[key] = count
            ttk.Radiobutton(
                card,
                textvariable=count,
                value=key,
                variable=self.source_kind,
                command=lambda k=key: self.show_source(k),
                style="ExamSource.Toolbutton",
            ).pack(fill="x")
            self.button(
                card,
                opener,
                lambda k=key: self.open_source_card(k),
            ).pack_configure(side="top", fill="x", padx=0, pady=(2, 0))
            page = ttk.Frame(panel)
            page.grid(row=0, column=0, sticky="nsew")
            self.source_pages[key] = page
            if key == "answer":
                controls = ttk.Frame(page)
                controls.pack(fill="x", pady=2)
                self.pick_student(controls)
                self.student_tools = ttk.Frame(controls)
                self.student_tools.pack(side="left")
                self.student_files = ttk.Frame(page)
                self.student_files.pack(fill="x", pady=(0, 3))
                self.student_menu = ttk.Menubutton(controls, text="학생 관리 · 답안 추가")
                menu = tk.Menu(self.student_menu, tearoff=False)
                self.student_menu.configure(menu=menu)
                for parent, label, callback in (
                    (self.student_tools, "학생 추가", self.add_student),
                    (self.student_tools, "이름 변경", self.rename_student),
                    (self.student_tools, "학생 제외", self.remove_student),
                    (
                        self.student_files,
                        "이 학생 답안지 추가",
                        lambda: self.open_sources("answer"),
                    ),
                    (self.student_files, "한 스캔을 학생별로 나누기", self.open_class_scan),
                ):
                    btn = self.button(parent, label, callback)
                    menu.add_command(label=label, command=btn.invoke)
            info = tk.StringVar(value=self.input_hint(key))
            self.viewer[key] = info
            heading = ttk.Frame(page)
            heading.pack(fill="x", pady=(3, 5))
            if key == "teacher":
                self.button(heading, "원본 배점표 확인·적용", self.review_teacher, side="right")
            if key == "answer":
                self.button(heading, "학생별 PDF 먼저 저장", self.export_student_pdfs, side="right")
                self.answer_heading = heading
            ttk.Label(heading, text=label + " 원문", style="Summary.TLabel").pack(
                side="left", padx=(0, 8)
            )
            ttk.Label(heading, textvariable=info, style="Hint.TLabel", wraplength=475).pack(
                anchor="w"
            )
            text = self.area(page, 6, undo=True)
            text.pack(fill="both", expand=True)
            self.sources[key] = text
            text.bind("<<Modified>>", lambda _event, k=key: self.source_changed(k))
        self.show_source("paper", open_editor=False)
        self.refresh_source_counts()
        self.root.bind("<Configure>", self.fit_source_tools, add="+")

    def build_source_home(self):
        from tkinter import font

        from .desk_layout import ACCENT, INK, LINE, MUTED

        style = ttk.Style(self.root)
        family = font.nametofont("TkDefaultFont", root=self.root).actual("family")
        style.configure("ExamHero.TFrame", background="#e6eee5")
        style.configure(
            "ExamHero.Title.TLabel", background="#e6eee5", foreground=INK, font=(family, 20, "bold")
        )
        style.configure("ExamHero.Body.TLabel", background="#e6eee5", foreground="#385340")
        style.configure(
            "ExamStart.TButton",
            anchor="w",
            padding=(12, 6),
            background="white",
            bordercolor=LINE,
            foreground=ACCENT,
        )
        style.configure("ExamStart.Hint.TLabel", foreground=MUTED)
        hero = ttk.Frame(self.source_home, style="ExamHero.TFrame", padding=(22, 13))
        hero.pack(fill="x")
        ttk.Label(hero, text="반 전체 시험 채점", style="ExamHero.Title.TLabel").pack(anchor="w")
        ttk.Label(
            hero,
            text="시험지와 반 전체 답안을 올려 학생별 점수와 검토할 항목을 확인하세요.",
            style="ExamHero.Body.TLabel",
            wraplength=490,
            justify="left",
        ).pack(anchor="w", pady=(1, 9))
        self.home_start = self.button(hero, "시험 자동채점", self.auto_class, primary=True)
        self.home_start.pack_configure(side="top", anchor="w", padx=0)

        choices = ttk.Frame(self.source_home)
        choices.pack(fill="x", pady=(9, 0))
        for col in range(2):
            choices.columnconfigure(col, weight=1, uniform="start")
        actions = (
            (
                "시험 자료 직접 편집",
                "문제와 답안을 입력하거나 파일별로 추가",
                "answer",
                self.edit_sources,
            ),
            ("저장한 결과 열기", "저장한 JSON에서 검수 이어하기", "review", self.open_result),
            (
                "문제지 없이 배점표로 시작",
                "배점표와 답안 합본으로 문항 배정",
                "rubric",
                self.quick_class,
            ),
            ("오프라인 시험지 예제", "예시 답안의 점수와 근거 확인", "exam", self.load_demo),
        )
        for i, (label, detail, icon, callback) in enumerate(actions):
            row, col = divmod(i, 2)
            cell = ttk.Frame(choices)
            cell.grid(
                row=row,
                column=col,
                sticky="ew",
                padx=(0 if not col else 6, 6 if not col else 0),
                pady=3,
            )
            button = self.button(cell, label, callback)
            button.configure(
                style="ExamStart.TButton", image=self.desk.layout.icons[icon], compound="left"
            )
            button.pack_configure(side="top", fill="x", padx=0)
            ttk.Label(cell, text=detail, style="ExamStart.Hint.TLabel").pack(
                anchor="w", padx=3, pady=(1, 2)
            )

    def show_source_home(self):
        self.source_editor.grid_remove()
        self.source_home.grid()
        self.home_start.focus_set()

    def edit_sources(self, *, focus=True):
        self.source_home.grid_remove()
        self.source_editor.grid(row=0, column=0, sticky="nsew")
        if focus:
            self.sources[self.source_kind.get()].focus_set()

    def fit_source_tools(self, event):
        # The toplevel also receives descendant events through their bindtags.
        if event.widget is not self.root:
            return
        short = event.height < 650
        if short == self.short_source_view:
            return
        self.short_source_view = short
        if short:
            self.student_tools.pack_forget()
            self.student_files.pack_forget()
            self.student_menu.pack(side="left", padx=3)
        else:
            self.student_menu.pack_forget()
            self.student_tools.pack(side="left")
            self.student_files.pack(fill="x", pady=(0, 3), before=self.answer_heading)
        self.refresh_source_counts()

    @staticmethod
    def input_hint(key):
        return {
            "paper": "시험지 파일을 열거나 문제를 직접 입력하세요.",
            "answer": "학생별 파일을 열거나 선택한 학생의 답안을 직접 입력하세요.",
            "teacher": "고정 배점표나 해설을 입력하세요. 비워 두면 문항별 채점 기준을 생성합니다.",
        }[key]

    def show_source(self, key, *, open_editor=True):
        if open_editor:
            self.edit_sources(focus=False)
        self.source_kind.set(key)
        for kind, page in self.source_pages.items():
            if kind == key:
                page.grid()
            else:
                page.grid_remove()

    def auto_class(self):
        from .auto_ui import open_auto_exam

        return open_auto_exam(self)

    def quick_class(self):
        from .quick_intake import QuickIntake

        QuickIntake(self).pick()

    def subscription_grading(self):
        from .subscription_grading import open_subscription_grading

        self.current()
        open_subscription_grading(self)

    def review_class(self):
        from .class_review import open_class_review

        open_class_review(self)

    def review_teacher(self):
        from .exam_rubric_review import review_teacher_table
        from .quick_intake import preserve_teacher_input

        paper, teacher, _ = self.signature()
        if not paper.strip() or not teacher.strip():
            raise ValueError("시험지와 원본 배점표를 먼저 입력하세요.")
        current = self.students

        def apply(markdown):
            if self.students is not current or self.signature()[:2] != (paper, teacher):
                raise ValueError("시험 자료가 바뀌었습니다. 배점표를 다시 확인하세요.")
            if teacher != markdown:
                self.docs["teacher"] = preserve_teacher_input(teacher, self.docs["teacher"])
                self.describe("teacher", self.docs["teacher"])
            self.replace(self.sources["teacher"], markdown)
            self.check_inputs()
            self.desk.status.set(
                "강사가 확인한 고정 배점표를 적용했습니다. 문항 배정을 확인하세요."
            )

        review_teacher_table(self.desk, paper, teacher, apply)

    def open_source_card(self, key):
        self.show_source(key)
        self.open_sources("separate" if key == "answer" else key)

    def source_changed(self, key):
        widget = self.sources[key]
        if widget.edit_modified():
            widget.edit_modified(False)
            if self.source_home.winfo_manager() and widget.get("1.0", "end-1c").strip():
                self.edit_sources(focus=False)
            self.refresh_source_counts()

    def refresh_source_counts(self):
        # Use the live editor for the active student; switching students commits its text.
        active_answer = self.sources["answer"].get("1.0", "end-1c")
        filled = sum(
            bool((active_answer if name == self.active else values["raw"]).strip())
            for name, values in self.students.items()
        )
        sep = " · " if self.short_source_view else "\n"
        self.source_counts["answer"].set(f"학생 답안{sep}입력 {filled}명")
        for key, label in (("paper", "시험지"), ("teacher", "채점 기준·해설")):
            text = self.sources[key].get("1.0", "end-1c").strip()
            docs = self.docs[key]
            if docs and text:
                status = f"{len(docs)}개 파일 · {sum(len(doc['pages']) for doc in docs)}쪽"
            elif text:
                status = "내용 입력됨"
            else:
                status = "선택 입력" if key == "teacher" else "자료 없음"
            self.source_counts[key].set(f"{label}{sep}{status}")
            if key == "paper":
                self.prepare_button.state(["!disabled"] if text else ["disabled"])

    def has_work(self):
        paper, teacher, answers = self.signature()
        return (
            paper.strip()
            or teacher.strip()
            or any(raw.strip() for _, raw in answers)
            or len(answers) > 1
            or bool(self.results)
        )

    def new_exam(self):
        if self.has_work() and not messagebox.askyesno(
            "새 시험 시작",
            "현재 시험의 자료와 저장하지 않은 결과를 비우고 새 시험을 시작할까요?",
            parent=self.root,
        ):
            return
        self.active = "학생 1"
        self.students = {self.active: {"raw": "", "docs": []}}
        self.docs = {"paper": [], "teacher": []}
        self.exams.clear()
        self.results.clear()
        self.edits.clear()
        self.cache.clear()
        self.binding = None
        for key, widget in self.sources.items():
            self.replace(widget, "")
            widget.edit_reset()
            self.viewer[key].set(self.input_hint(key))
        self.refresh_pickers()
        self.draw_questions()
        self.draw_scores()
        self.check_info.set("시험 자료를 올린 뒤 문항을 나누세요.")
        self.show_source("paper")
        self.phase.select(0)
        self.show_source_home()
        self.desk.status.set("새 시험을 시작했습니다.")

    def check_inputs(self):
        if self.binding is not None and self.signature() != self.binding:
            self.questions.delete(*self.questions.get_children())
            self.grades.delete(*self.grades.get_children())
            self.check_info.set("시험 자료가 바뀌었습니다. 문항을 다시 나누어 배정을 확인하세요.")
            self.report.set("변경된 시험 자료가 아직 배정되지 않았습니다.")
            self.replace(self.preview, "", True)
            self.replace(self.evidence, "", True)

    def guarded(self, action):
        if self.desk.busy:
            return
        try:
            action()
        except (ValueError, OSError, KeyError) as exc:
            messagebox.showerror("시험지 채점", str(exc), parent=self.root)

    def stage(self, title):
        page = ttk.Frame(self.phase, padding=5)
        self.phase.add(page, text=title)
        return page

    def table(self, parent, columns, tree=False):
        wrapper = ttk.Frame(parent)
        wrapper.pack(fill="both", expand=True)
        headings = [k for k, _ in columns]
        grid = ttk.Treeview(
            wrapper,
            columns=headings[1:] if tree else headings,
            height=3,
            show="tree headings" if tree else "headings",
            selectmode="browse",
        )
        for index, (name, width) in enumerate(columns):
            key = "#0" if tree and index == 0 else name
            grid.heading(key, text=name)
            grid.column(key, width=width, minwidth=35)
        bar = ttk.Scrollbar(wrapper, command=grid.yview)
        bar.pack(side="right", fill="y")
        grid.configure(yscrollcommand=bar.set)
        grid.pack(fill="both", expand=True)
        return grid

    def pick_student(self, parent):
        if not hasattr(self, "pickers"):
            self.pickers = []
        ttk.Label(parent, text="학생").pack(side="left")
        combo = ttk.Combobox(parent, textvariable=self.patient, state="readonly", width=14)
        combo.pack(side="left", padx=3)
        combo.bind("<<ComboboxSelected>>", lambda _event: self.change_student(self.patient.get()))
        self.pickers.append(combo)

    def refresh_pickers(self):
        for combo in self.pickers:
            combo.configure(values=list(self.students))
        self.patient.set(self.active)
        self.refresh_source_counts()

    @staticmethod
    def replace(widget, text, read_only=False):
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", text)
        if read_only:
            widget.configure(state="disabled")

    def sync(self):
        self.students[self.active]["raw"] = self.sources["answer"].get("1.0", "end-1c")

    def signature(self):
        self.sync()
        return (
            self.sources["paper"].get("1.0", "end-1c"),
            self.sources["teacher"].get("1.0", "end-1c"),
            tuple((name, s["raw"]) for name, s in self.students.items()),
        )

    def change_student(self, name):
        self.sync()
        self.active = name
        self.refresh_pickers()
        self.replace(self.sources["answer"], self.students[name]["raw"])
        self.describe("answer", self.students[name]["docs"])
        self.draw_questions()
        self.draw_scores()
        self.check_inputs()

    def add_student(self):
        name = simpledialog.askstring("학생 추가", "이름 또는 익명 번호", parent=self.root)
        if not name or not name.strip():
            return
        name = name.strip()
        if name in self.students:
            raise ValueError("이름이나 식별 번호가 겹칩니다.")
        self.students[name] = {"raw": "", "docs": []}
        self.change_student(name)

    def rename_student(self):
        name = simpledialog.askstring(
            "학생 이름", "새 이름 또는 익명 번호", initialvalue=self.active, parent=self.root
        )
        if not name or not name.strip() or name.strip() == self.active:
            return
        name = name.strip()
        if name in self.students:
            raise ValueError("같은 이름의 학생이 있습니다.")
        fresh = self.binding == self.signature()
        for record in (self.students, self.exams, self.results, self.edits):
            if self.active in record:
                record[name] = record.pop(self.active)
        self.active = name
        if fresh:
            self.binding = self.signature()
        self.refresh_pickers()
        self.draw_scores()
        self.draw_questions()

    def remove_student(self):
        if len(self.students) < 2:
            raise ValueError("빈 새 학생을 추가한 뒤 제외할 수 있습니다.")
        if not messagebox.askyesno(
            "학생 제외", self.active + " 학생을 이번 시험 목록에서 뺄까요?", parent=self.root
        ):
            return
        fresh = self.binding == self.signature()
        for record in (self.students, self.exams, self.results, self.edits):
            record.pop(self.active, None)
        self.active = next(iter(self.students))
        self.replace(self.sources["answer"], self.students[self.active]["raw"])
        self.change_student(self.active)
        if fresh:
            self.binding = self.signature()

    def describe(self, key, docs):
        self.viewer[key].set(
            " · ".join(f"{d['name']} ({len(d['pages'])}쪽)" for d in docs) or self.input_hint(key)
        )

    def add_groups(self, groups, *, disambiguate=False):
        self.sync()
        placeholder = self.active == "학생 1" and not any(self.students[self.active].values())
        taken = set(self.students)
        if placeholder:
            taken.remove(self.active)
        names = []
        for base, values in groups:
            name = base
            number = 2
            while name in taken:
                if not disambiguate:
                    raise ValueError(name + " 학생이 이미 있습니다. 다른 표시명을 쓰세요.")
                name = f"{base} ({number})"
                number += 1
            taken.add(name)
            names.append((name, values))
        if not names:
            return
        if placeholder:
            self.students.pop(self.active)
        self.students.update(names)
        self.active = names[0][0]
        self.replace(self.sources["answer"], self.students[self.active]["raw"])
        self.change_student(self.active)

    def export_student_pdfs(self):
        from .exam_roster import export_class_scan

        export_class_scan(self.desk)

    def open_class_scan(self):
        from .exam_roster import assign_scan
        from .exam_sources import review_files

        path = filedialog.askopenfilename(
            parent=self.root, title="여러 학생이 담긴 원본 PDF 선택", filetypes=[("PDF", "*.pdf")]
        )
        if not path:
            return

        workspace = self.students

        def reviewed(docs):
            if docs and workspace is self.students:
                assign_scan(
                    self.desk, path, docs[0], lambda groups: self.add_groups(groups.items())
                )

        review_files(self.desk, [path], reviewed)

    def open_sources(self, kind):
        from .exam_sources import review_files

        paths = filedialog.askopenfilenames(
            parent=self.root, title="시험 자료 선택", filetypes=FILE_TYPES
        )
        if not paths:
            return
        student = self.active
        workspace = self.students

        def received(docs):
            if not docs or self.students is not workspace:
                return
            if kind == "answer" and student not in self.students:
                self.desk.status.set(
                    "원본을 검토하는 동안 학생 목록이 달라졌습니다. 학생을 다시 선택하세요."
                )
                return
            if kind == "separate":
                self.add_groups(
                    [
                        (Path(d["name"]).stem or "학생", {"raw": document_text(d), "docs": [d]})
                        for d in docs
                    ],
                    disambiguate=True,
                )
                return
            if kind == "answer" and self.active != student:
                self.change_student(student)
            doclist = self.students[student]["docs"] if kind == "answer" else self.docs[kind]
            widget = self.sources[kind]
            existing = widget.get("1.0", "end-1c").strip()
            if (
                kind != "answer"
                and existing
                and not messagebox.askyesno(
                    "시험 자료 교체", "기존 내용을 선택한 파일로 교체할까요?", parent=self.root
                )
            ):
                return
            chunks = [document_text(d) for d in docs]
            if kind == "answer":
                doclist.extend(docs)
                if existing:
                    chunks.insert(0, existing)
            else:
                doclist[:] = docs
            self.replace(widget, "\n\n".join(chunks))
            self.describe(kind, doclist)
            self.sync()

        review_files(self.desk, list(paths), received)

    def prepare(self):
        source = self.signature()
        if source == self.binding and self.exams:
            self.phase.select(1)
            return
        paper, teacher, answers = source
        exams = {name: prepare_exam(paper, answer, teacher) for name, answer in answers}
        if not exams or not all(exam["questions"] for exam in exams.values()):
            raise ValueError(
                "시험지의 문항 번호를 확인하세요. 각 문제를 새 줄의 ‘Q1’, ‘Q2’로 구분할 수 있습니다."
            )
        previous_answers = {}
        if self.binding and self.binding[:2] == source[:2] and self.exams:
            previous_answers = dict(self.binding[2])
            template = {q["id"]: q for q in next(iter(self.exams.values()))["questions"]}
            for name, exam in exams.items():
                if name in self.exams and previous_answers.get(name) == self.students[name]["raw"]:
                    exams[name] = self.exams[name]
                else:
                    for q in exam["questions"]:
                        shared = template.get(q["id"])
                        if shared:
                            q.update(
                                {key: shared[key] for key in ("problem", "teacher", "maximum")}
                            )
        keep = {name for name, answer in answers if previous_answers.get(name) == answer}
        self.results = {name: r for name, r in self.results.items() if name in keep}
        self.edits = {name: e for name, e in self.edits.items() if name in keep}
        self.exams = exams
        self.binding = source
        self.draw_questions()
        self.draw_scores()
        self.phase.select(1)
        self.desk.status.set("문항 경계·배점·답안 배정을 원본과 대조한 뒤 채점하세요.")

    def current(self):
        if self.binding != self.signature() or self.active not in self.exams:
            raise ValueError(
                "시험 자료가 변경됐습니다. ‘직접 편집한 자료 적용’을 다시 눌러 주세요."
            )
        return self.exams[self.active]

    def select_q(self):
        exam = self.current()
        selected = self.questions.selection()
        if not selected:
            raise ValueError("문항을 선택하세요.")
        return next(q for q in exam["questions"] if q["id"] == selected[0])

    def draw_questions(self):
        self.questions.delete(*self.questions.get_children())
        e = self.exams.get(self.active)
        if e:
            missing = sum(not q["answer"].strip() for q in e["questions"])
            warnings = len(e.get("warnings", []))
            self.check_info.set(
                f"{self.active} · {len(e['questions'])}문항 · 답안 비어 있음 {missing} · 확인 알림 {warnings}"
            )
            for q in e["questions"]:
                line = " ".join(q["problem"].split())[:90]
                self.questions.insert(
                    "",
                    "end",
                    iid=q["id"],
                    values=(
                        q["id"],
                        line,
                        q["maximum"] if q["maximum"] is not None else "미정",
                        "배정됨" if q["answer"].strip() else "빈 답안",
                        "첨부" if q["teacher"].strip() else "생성",
                    ),
                )
            self.questions.selection_set(e["questions"][0]["id"])
        self.show_question()

    def show_question(self):
        e = self.exams.get(self.active)
        ids = self.questions.selection()
        q = next((v for v in (e or {}).get("questions", []) if ids and v["id"] == ids[0]), None)
        text = (
            (
                "문제\n"
                + q["problem"]
                + "\n\n학생 답안\n"
                + (q["answer"] or "배정된 답안 없음")
                + "\n\n채점 기준·해설\n"
                + (q["teacher"] or "생성 예정")
            )
            if q
            else ""
        )
        self.replace(self.preview, text, True)

    def show_warnings(self):
        exam = self.current()
        win = tk.Toplevel(self.root)
        win.title("공통 지문과 배정 점검")
        win.geometry("660x510")
        text = self.area(win, 16)
        text.pack(fill="both", expand=True)
        blocks = [exam.get("context") or "공통 지문 없음", *exam.get("warnings", [])]
        for key, label in (("unassigned", "미배정 원문"), ("excluded", "대상에서 제외한 원문")):
            for source, value in exam.get(key, {}).items():
                if value:
                    blocks.append(f"{label} · {source}\n{value}")
        self.replace(text, "\n\n".join(blocks), True)
        ttk.Button(win, text="닫기", command=win.destroy).pack(pady=4)

    def edit_question(self):
        q = self.select_q()
        win = tk.Toplevel(self.root)
        win.title(self.active + " · " + q["id"])
        win.geometry("640x570")
        win.transient(self.root)
        win.grab_set()
        body = ttk.Frame(win, padding=10)
        body.pack(fill="both", expand=True)
        pts = tk.StringVar(value="" if q["maximum"] is None else str(q["maximum"]))
        head = ttk.Frame(body)
        head.pack(fill="x")
        ttk.Label(head, text="문항 배점").pack(side="left")
        ttk.Entry(head, width=8, textvariable=pts).pack(side="left", padx=4)
        ttk.Label(
            head, text="문제·배점·기준은 모든 학생에게 함께 적용됩니다.", style="Hint.TLabel"
        ).pack(side="left")
        edits = {}
        controls = ttk.Frame(body)
        controls.pack(side="bottom", fill="x")
        for key, label in (
            ("problem", "문제"),
            ("answer", "선택한 학생 답안"),
            ("teacher", "교사 배점표·해설"),
        ):
            ttk.Label(body, text=label).pack(anchor="w", pady=(4, 0))
            t = self.area(body, 3)
            t.pack(fill="both", expand=True)
            t.insert("1.0", q[key])
            edits[key] = t

        def save():
            try:
                maximum = float(pts.get())
                if not (0 < maximum < float("inf")):
                    raise ValueError
            except ValueError:
                messagebox.showerror("문항 배점", "배점은 유한한 양수로 입력하세요.", parent=win)
                return
            values = {k: v.get("1.0", "end-1c") for k, v in edits.items()}
            if not values["problem"].strip():
                messagebox.showerror("문제", "문제가 비어 있습니다.", parent=win)
                return
            common_change = (values["problem"], values["teacher"], maximum) != (
                q["problem"],
                q["teacher"],
                q["maximum"],
            )
            if not common_change and values["answer"] == q["answer"]:
                win.destroy()
                return
            for name, exam in self.exams.items():
                row = next(x for x in exam["questions"] if x["id"] == q["id"])
                row.update(problem=values["problem"], teacher=values["teacher"], maximum=maximum)
                if name == self.active:
                    row["answer"] = values["answer"]
                if common_change or name == self.active:
                    self.results.pop(name, None)
                    self.edits.pop(name, None)
            self.draw_questions()
            self.questions.selection_set(q["id"])
            self.draw_scores()
            win.destroy()

        ttk.Button(controls, text="수정 적용", command=save, style="Primary.TButton").pack(
            side="right", pady=4
        )
        ttk.Button(controls, text="취소", command=win.destroy).pack(side="right", pady=4)

    def keys_dialog(self):
        self.desk.accounts(self.desk.judge())

    def run(self, whole_class):
        self.current()
        targets = list(self.exams) if whole_class else [self.active]
        provider = self.desk.judge()
        generator = self.desk.provider()
        model = self.desk.variables["model"].get().strip()
        if not model:
            raise ValueError("판단 모델 ID를 입력하세요.")
        planned = {name: deepcopy(self.exams[name]) for name in targets}
        costs = exam_batch_cost(planned, provider, model, generator, self.cache)
        n_gen, n_judge = costs["rubrics"], costs["judgments"]
        if any(self.results.get(n, {}).get("status") == "expert_final" for n in targets):
            if not messagebox.askyesno(
                "확정 기록",
                "이 범위에 이미 검수를 확정한 학생이 있습니다. 저장했던 결과를 다시 제안 상태로 만들까요?",
                parent=self.root,
            ):
                return
        if not messagebox.askokcancel(
            "시험지 채점 범위",
            f"{len(targets)}명 · 문항별 배점과 원문 배정을 확인했습니까?\n판단 {provider} / {model} · 신규 판정 최대 {n_judge}건\n루브릭 {generator} · 신규 생성 최대 {n_gen}건 (형식 검증 시 재요청 가능)\n같은 기준과 기존 성공분은 이 실행 중 재사용합니다.",
            parent=self.root,
        ):
            return
        signature = self.signature()

        updates = Queue()
        count = sum(len(e["questions"]) for e in planned.values())

        def work():
            return grade_exam_class(
                planned,
                provider,
                model,
                generator,
                self.cache,
                on_update=lambda name, row: updates.put((name, row["id"])),
            )

        def progress(done=0):
            if not self.desk.busy:
                return
            try:
                while True:
                    student, qid = updates.get_nowait()
                    done += 1
                    self.desk.status.set(
                        f"시험지 채점 중 · {done}/{count}문항 처리 · {student} {qid}"
                    )
            except Empty:
                self.root.after(150, lambda: progress(done))

        def ready(out):
            if self.signature() != signature:
                self.desk.status.set(
                    "입력이 바뀌어 결과를 적용하지 않았습니다. 최신 입력을 확인하세요."
                )
                return
            self.results.update(out)
            for name in out:
                self.edits.pop(name, None)
            self.draw_scores()
            self.phase.select(2)
            self.desk.status.set(f"{len(out)}명 시험 처리 완료. 보류 항목과 근거를 확인하세요.")

        providers = ([generator] if n_gen else []) + ([provider] if n_judge else [])
        self.desk.start("시험지 채점", providers, work, ready)
        progress()

    def load_demo(self):
        if (
            any(self.sources[k].get("1.0", "end-1c").strip() for k in self.sources) or self.results
        ) and not messagebox.askyesno(
            "시험지 예제",
            "현재 시험 자료와 결과를 두 문항의 오프라인 예제로 교체할까요?",
            parent=self.root,
        ):
            return
        exam, result = demo_exam()
        name = "예시 학생"
        paper = "\n\n".join([exam["context"]] + [q["problem"] for q in exam["questions"]])

        def joined(key):
            return "\n\n".join(q["id"] + "\n" + q[key] for q in exam["questions"])

        answer = joined("answer")
        self.students = {name: {"raw": answer, "docs": []}}
        self.active = name
        self.docs = {"paper": [], "teacher": []}
        for k, value in (("paper", paper), ("teacher", joined("teacher")), ("answer", answer)):
            self.replace(self.sources[k], value)
            self.viewer[k].set("내장 합성 예제")
        self.binding = self.signature()
        self.exams = {name: exam}
        self.results = {name: result}
        self.edits = {}
        self.cache = {}
        self.refresh_pickers()
        self.draw_questions()
        self.draw_scores()
        self.phase.select(2)
        self.desk.status.set(
            "두 문항의 기록을 재생했습니다. 1번을 선택하고 ‘선택 문항 첨삭·반환’을 누르면 모의 문안 두 개를 비교할 수 있습니다. 외부 API 호출 0회."
        )

    def draw_scores(self):
        self.grades.delete(*self.grades.get_children())
        result = self.results.get(self.active)
        if not result:
            self.report.set("이 학생의 시험 채점 결과가 없습니다.")
        else:
            total = (
                "보류"
                if result["total"] is None
                else f"{result['total']:g}/{result['maximum']:g}점"
            )
            state = "강사 확정" if result["status"] == "expert_final" else "채점 제안"
            source = " · 오프라인 예제" if result.get("is_demo") else ""
            if result.get("grading_route") == "subscription_chat":
                kind = result.get("subscription_source")
                if kind == "automatic_subscription":
                    service = {"chatgpt": "ChatGPT", "gemini": "Google", "claude": "Claude"}.get(
                        result.get("subscription_service"), "구독 모델"
                    )
                    source = f" · {service} 구독 채점 · 확률 미제공"
                elif kind == "official_chatgpt_account_client":
                    source = " · ChatGPT 구독 연결"
                else:
                    source = " · 구독 채팅 (사용자 제출)"
            self.report.set(
                f"{self.active} · {state} {total} · 완결 {result['complete']}/{len(result['questions'])}문항{source}"
            )
            for row in result["questions"]:
                qid = row["id"]
                score = row["score"]
                points = (
                    "보류"
                    if not score or score["total"] is None
                    else f"{score['total']:g}/{row['maximum']:g}"
                )
                self.grades.insert("", "end", iid=qid, text=qid, values=(points, "", ""), open=True)
                if not score:
                    continue
                criteria = {i["id"]: i["criterion"] for i in row["rubric"]["items"]}
                for item in score["items"]:
                    rid = item["id"]
                    p = item["raw_probability"]
                    raw = "—" if p is None else f"{p:.4f}" + (" · 재검토" if p < 0.65 else "")
                    planned = self.edits.get(self.active, {}).get(qid, {}).get(rid)
                    self.grades.insert(
                        qid,
                        "end",
                        iid=qid + ":" + rid,
                        text=criteria[rid],
                        values=(
                            "보류"
                            if item["points"] is None
                            else f"{item['points']:g}/{item['maximum']:g}",
                            "수정 예정 · " + planned["level"] if planned else item["level"] or "—",
                            raw,
                        ),
                    )
            self.grades.selection_set(result["questions"][0]["id"])
        self.show_evidence()

    def selected_item(self):
        ids = self.grades.selection()
        if not ids or self.active not in self.results:
            return None, None, None
        qid, _, rid = ids[0].partition(":")
        row = next((r for r in self.results[self.active]["questions"] if r["id"] == qid), None)
        if not row or not row.get("score") or not rid:
            return row, None, None
        return (
            row,
            next(i for i in row["score"]["items"] if i["id"] == rid),
            next(i for i in row["rubric"]["items"] if i["id"] == rid),
        )

    def show_evidence(self):
        row, item, rule = self.selected_item()
        text = ""
        if row:
            text = row["problem"] + "\n\n학생 답안\n" + (row["answer"] or "배정된 답안 없음")
            if row.get("error"):
                text += "\n\n요청 오류 · " + row["error"]
            if row.get("policy_notice"):
                text += "\n\n채점 지침 · " + str(row["policy_notice"])
            if item:
                details = [
                    "판정 근거 · "
                    + str(item.get("evidence_text") or item.get("evidence") or "제공되지 않음")
                ]
                if item.get("reviewer_reason"):
                    details.append("강사 수정 사유 · " + str(item["reviewer_reason"]))
                if row["score"].get("reviewer"):
                    details.append("검수자 · " + str(row["score"]["reviewer"]))
                if item.get("review_reasons"):
                    details.append("보류 사유 · " + ", ".join(item["review_reasons"]))
                for level, v in rule["levels"].items():
                    details.append(f"{level} · {v['points']:g}점  {v['description']}")
                text = "\n".join(details) + "\n\n" + text
            feedback = row.get("feedback")
            if isinstance(feedback, dict) and feedback.get("status") == "teacher_review_draft":
                from .common import digest

                notes = [
                    f"{c['criterion']} · {c['comment']}\n답안 근거  {c['quote']}"
                    for c in feedback.get("comments", [])
                    if isinstance(c, dict)
                    and all(isinstance(c.get(k), str) for k in ("criterion", "comment", "quote"))
                    and (not item or item["id"] == c["criterion"])
                ]
                if notes:
                    heading = "서술형 피드백 · 강사 검토용 초안"
                    if feedback.get("score_hash") != digest(row["score"]):
                        heading += " (이전 채점 기준, 강사 확정 내용과 대조)"
                    text = heading + "\n" + "\n\n".join(notes) + "\n\n" + text
            if row.get("feedback_error"):
                text += "\n\n피드백 생성 미완료 · " + str(row["feedback_error"])
        self.replace(self.evidence, text, True)

    def open_feedback_review(self):
        from .feedback_workflow_ui import open_feedback_review
        from .review_pilot import exam_case_key

        self.current()
        row, _, _ = self.selected_item()
        student = self.active
        if not row or not row.get("score") or not row.get("rubric"):
            raise ValueError("시험 결과에서 채점된 학생의 문항이나 평가 항목을 먼저 선택하세요.")
        qid = row["id"]
        if self.edits.get(student, {}).get(qid):
            raise ValueError("수정 중인 점수를 확정한 뒤 이 문항의 첨삭을 여세요.")
        score = row["score"]

        def current():
            return (
                self.active == student
                and self.signature() == self.binding
                and any(q is row for q in self.results.get(student, {}).get("questions", []))
                and row.get("score") is score
                and not self.edits.get(student, {}).get(qid)
            )

        return open_feedback_review(
            self.desk,
            row["rubric"],
            row["answer"],
            score,
            row.get("feedback_review"),
            row.get("feedback"),
            current=current,
            save=lambda bundle: row.update(feedback_review=bundle),
            caption=f"{student} · {qid}",
            student=student,
            question=qid,
            case_key=exam_case_key(student, row),
            roster_names=tuple(self.students),
        )

    def review_item(self):
        self.current()
        result = self.results.get(self.active)
        row, item, rule = self.selected_item()
        if not result or not item or result["status"] == "expert_final":
            raise ValueError("검수할 문항 아래의 평가 항목을 선택하세요.")
        win = tk.Toplevel(self.root)
        win.title("항목 등급 수정")
        win.transient(self.root)
        win.grab_set()
        panel = ttk.Frame(win, padding=14)
        panel.pack(fill="both", expand=True)
        ttk.Label(
            panel, text=f"{self.active} · {row['id']} · {rule['criterion']}", style="Summary.TLabel"
        ).pack(anchor="w")
        ttk.Label(
            panel,
            text="\n".join(
                f"{k} ({v['points']:g}점) · {v['description']}" for k, v in rule["levels"].items()
            ),
            wraplength=425,
        ).pack(anchor="w", pady=6)
        selected = tk.StringVar(value=item["level"] if item["level"] in rule["levels"] else "")
        ttk.Combobox(
            panel, values=list(rule["levels"]), textvariable=selected, state="readonly"
        ).pack(anchor="w")
        ttk.Label(panel, text="수정 사유").pack(anchor="w", pady=(6, 0))
        reason = self.area(panel, 3)
        reason.configure(width=45)
        reason.pack(fill="x")

        def save():
            why = reason.get("1.0", "end-1c").strip()
            if not why or selected.get() not in rule["levels"]:
                messagebox.showerror("항목 검수", "등급과 사유를 모두 입력하세요.", parent=win)
                return
            self.edits.setdefault(self.active, {}).setdefault(row["id"], {})[item["id"]] = {
                "level": selected.get(),
                "reason": why,
            }
            self.draw_scores()
            self.grades.selection_set(row["id"] + ":" + item["id"])
            win.destroy()

        ttk.Button(panel, text="수정 적용", command=save).pack(pady=5)

    def finalize(self):
        self.current()
        result = self.results.get(self.active)
        if not result:
            raise ValueError("확정할 시험 채점 결과가 없습니다.")
        self.results[self.active] = finalize_exam(
            result, self.edits.get(self.active, {}), self.desk.variables["reviewer"].get()
        )
        if result.get("grading_route") == "subscription_chat":
            for field in (
                "grading_route",
                "subscription_source",
                "subscription_service",
                "subscription_run_id",
            ):
                if field in result:
                    self.results[self.active][field] = result[field]
        self.edits.pop(self.active, None)
        self.draw_scores()
        self.desk.status.set(f"{self.active}의 전체 시험 점수를 확정했습니다.")

    def snapshot(self):
        self.current()
        if not self.results:
            raise ValueError("저장할 시험 채점 결과가 없습니다.")
        if any(self.edits.values()):
            raise ValueError("미확정 수정 사항이 있습니다. 학생 총점을 확정한 뒤 저장하세요.")
        return {
            "schema_version": 1,
            "type": "whole_exam_workspace",
            "input_paper": self.sources["paper"].get("1.0", "end-1c"),
            "input_teacher": self.sources["teacher"].get("1.0", "end-1c"),
            "source_documents": deepcopy(self.docs),
            "students": [
                {
                    "name": name,
                    "source_documents": deepcopy(values["docs"]),
                    "input_answer": values["raw"],
                    "reviewed_exam": self.exams[name],
                    "result": self.results.get(name),
                }
                for name, values in self.students.items()
            ],
        }

    def open_result(self):
        path = filedialog.askopenfilename(
            parent=self.root, title="시험 결과 JSON 열기", filetypes=[("시험 결과 JSON", "*.json")]
        )
        if path:
            self.open_snapshot(path)

    def open_snapshot(self, path):
        from .exam_workspace import read_workspace

        data = read_workspace(path)
        if self.has_work() and not messagebox.askyesno(
            "시험 결과 JSON 열기",
            "현재 시험 자료와 저장하지 않은 수정을 선택한 결과로 교체할까요?",
            parent=self.root,
        ):
            return
        entries = data["students"]
        self.students = {
            s["name"]: {"raw": s["input_answer"], "docs": s["source_documents"]} for s in entries
        }
        self.docs = data["source_documents"]
        self.exams = {s["name"]: s["reviewed_exam"] for s in entries}
        self.results = {s["name"]: s["result"] for s in entries if s["result"] is not None}
        self.edits.clear()
        self.cache.clear()
        self.active = next(iter(self.results))
        for key, value, docs in (
            ("paper", data["input_paper"], self.docs["paper"]),
            ("teacher", data["input_teacher"], self.docs["teacher"]),
            ("answer", self.students[self.active]["raw"], self.students[self.active]["docs"]),
        ):
            self.replace(self.sources[key], value)
            self.sources[key].edit_reset()
            self.describe(key, docs)
        self.binding = self.signature()
        self.refresh_pickers()
        self.draw_questions()
        self.draw_scores()
        self.phase.select(2)
        self.desk.status.set(f"{Path(path).name} · 저장된 {len(self.results)}명 결과를 열었습니다.")
        return True

    def export(self):
        from .app import save_json

        snapshot = self.snapshot()
        path = filedialog.asksaveasfilename(
            parent=self.root, defaultextension=".json", initialfile="exam-results.json"
        )
        if path:
            save_json(path, snapshot)
            self.desk.status.set("시험 결과와 문항별 검수 기록을 저장했습니다.")
