"""Run a whole class from one confirmation and resolve local exceptions by source page."""

import os
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from queue import Empty, Queue
from threading import Event
from tkinter import filedialog, messagebox, ttk

from .chatgpt_plan import PlanGenerator
from .common import load
from .exam_input import TEXT_EXTENSIONS, preview_png
from .providers import GEN, KEY, generate

PLAN = "ChatGPT 개인 구독"
POLICIES = (
    "자동 (추가 지침 없음)",
    "자신감 증진을 위해 타당한 풀이 과정에 부분점수를 주세요.",
    "상위권 변별을 위해 핵심 논증과 조건을 엄밀히 확인하세요.",
    "직접 입력",
)
ROUTES = {
    PLAN: "chatgpt-plan",
    "Claude Opus 5.5 · API": "anthropic",
    "Gemini Neon · API": "gemini",
    "GPT-6.2 Sol · API": "openai",
}
JUDGES = {
    "Jev · 판단 API": ("jev", "jev-latest"),
    "Gemini Decisions · 판단 API": ("gemini", "gemini-decision-1"),
}
TITLES = {
    "paper": "시험지",
    "answer": "반 전체 답안",
    "guide": "채점 기준표 · 선택",
    "output": "결과 저장 폴더",
}
ROLES = {"paper": "시험지", "answer": "답안", "teacher": "채점 기준표", "guide": "채점 기준표"}


def open_local(path):
    path = str(Path(path).resolve(strict=True))
    if sys.platform == "win32":
        os.startfile(path)
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path])


def open_auto_exam(exam):
    previous = getattr(exam, "_auto_dialog", None)
    if previous and previous.window.winfo_exists():
        previous.window.deiconify()
        previous.window.lift()
        return previous
    exam._auto_dialog = AutoExamDialog(exam)
    return exam._auto_dialog


class AutoExamDialog:
    def __init__(self, exam):
        self.exam, self.desk = exam, exam.desk
        self.window = win = tk.Toplevel(exam.root)
        win.title("시험 자동채점")
        win.geometry("720x510")
        win.minsize(550, 440)
        win.transient(exam.root)
        self.queue, self.cancel = Queue(), Event()
        self.result = None
        self.running = False
        self.last_files = {}
        session = getattr(self.desk, "chatgpt_plan_session", None)
        model = getattr(self.desk, "chatgpt_plan_model", None)
        current = (
            PlanGenerator(session, model)
            if session and getattr(session, "access", None) and model
            else None
        )
        self.plans = {"main": current, "feedback": current}
        default_api = next(
            (name for name, p in ROUTES.items() if p == self.desk.provider()),
            "Claude Opus 5.5 · API",
        )
        self.generation = tk.StringVar(win, PLAN if current else default_api)
        self.judge = tk.StringVar(
            win,
            next(
                (name for name, (p, _) in JUDGES.items() if p == self.desk.judge()),
                next(iter(JUDGES)),
            ),
        )
        self.pages = tk.StringVar(win)
        self.default_maximum = tk.StringVar(win, "10")
        self.policy = tk.StringVar(win, POLICIES[0])
        self.feedback = tk.BooleanVar(win, False)
        self.feedback_route = tk.StringVar(win, "전사·기준과 동일")
        self.files = {k: tk.StringVar(win) for k in TITLES}
        self.files["output"].set(str(Path.home() / "Documents" / "서술형 채점 결과"))
        self.status = tk.StringVar(win)
        self.details = tk.StringVar(win)
        frm = ttk.Frame(win, padding=10)
        frm.pack(fill="both", expand=True)
        footer = ttk.Frame(frm)
        footer.pack(side="bottom", fill="x", pady=(6, 0))
        self.go = ttk.Button(
            footer, text="자동채점 실행", command=self.run, style="Primary.TButton"
        )
        self.go.pack(side="right")
        self.close_button = ttk.Button(footer, text="닫기", command=self.close)
        self.close_button.pack(side="right", padx=4)
        ttk.Label(footer, textvariable=self.status, wraplength=350).pack(
            side="left", fill="x", expand=True
        )
        self.tabs = ttk.Notebook(frm)
        self.tabs.pack(fill="both", expand=True)
        self.form, self.progress = ttk.Frame(self.tabs, padding=7), ttk.Frame(self.tabs, padding=7)
        self.tabs.add(self.form, text="자료와 모델")
        self.tabs.add(self.progress, text="진행과 예외")
        self.build_form()
        self.build_progress()
        for var in (self.generation, self.feedback, self.feedback_route):
            var.trace_add("write", self.show_routes)
        self.show_routes()
        win.protocol("WM_DELETE_WINDOW", self.close)

    def build_form(self):
        from .exam_ui import FILE_TYPES

        f = self.form
        f.columnconfigure(1, weight=1)
        for i, (key, name) in enumerate(TITLES.items()):
            ttk.Label(f, text=name).grid(row=i, column=0, sticky="w")
            ttk.Entry(f, textvariable=self.files[key], width=24).grid(
                row=i, column=1, sticky="ew", padx=4
            )

            def pick(k=key):
                path = (
                    filedialog.askdirectory(parent=self.window, title="결과를 저장할 폴더")
                    if k == "output"
                    else filedialog.askopenfilename(
                        parent=self.window, title=TITLES[k], filetypes=FILE_TYPES
                    )
                )
                if path:
                    self.files[k].set(path)

            ttk.Button(f, text="폴더 선택" if key == "output" else "파일 선택", command=pick).grid(
                row=i, column=2, sticky="ew"
            )
        extra = ttk.Frame(f)
        extra.grid(row=4, column=0, columnspan=3, sticky="ew", pady=6)
        ttk.Label(extra, text="학생당 쪽 수 (빈칸 자동)").pack(side="left")
        ttk.Entry(extra, textvariable=self.pages, width=4).pack(side="left", padx=3)
        ttk.Label(extra, text="미표기 문항 만점 (앱 기준)").pack(side="left")
        ttk.Combobox(extra, textvariable=self.default_maximum, values=("10", "보류"), width=5).pack(
            side="left", padx=3
        )
        for i, (label, var, values) in enumerate(
            (("점수 판단", self.judge, JUDGES), ("전사·기준 생성", self.generation, ROUTES)), 5
        ):
            ttk.Label(f, text=label).grid(row=i, column=0, sticky="w")
            ttk.Combobox(f, textvariable=var, values=list(values), state="readonly").grid(
                row=i, column=1, sticky="ew", padx=4
            )
        ttk.Button(f, text="구독 연결·모델", command=lambda: self.connect("main")).grid(
            row=6, column=2
        )
        ttk.Checkbutton(f, text="서술형 피드백 생성", variable=self.feedback).grid(
            row=7, column=0, sticky="w"
        )
        self.fb_choice = ttk.Combobox(
            f, textvariable=self.feedback_route, values=["전사·기준과 동일", *ROUTES]
        )
        self.fb_choice.grid(row=7, column=1, sticky="ew", padx=4)
        self.fb_connect = ttk.Button(
            f, text="구독 연결·모델", command=lambda: self.connect("feedback")
        )
        self.fb_connect.grid(row=7, column=2)
        ttk.Button(f, text="API 키 등록", command=lambda: self.desk.accounts()).grid(
            row=5, column=2
        )
        ttk.Label(f, text="채점 지침 · 고정표 우선").grid(row=8, column=0, sticky="w")
        self.policy_choice = ttk.Combobox(f, textvariable=self.policy, values=POLICIES, width=24)
        self.policy_choice.grid(row=8, column=1, sticky="ew", padx=4)

        def edit_policy(_event):
            if self.policy.get() == POLICIES[-1]:
                self.policy.set("")
                self.policy_choice.focus_set()

        self.policy_choice.bind("<<ComboboxSelected>>", edit_policy)
        ttk.Button(f, text="구독 채팅 안내", command=self.manual).grid(row=8, column=2)

    def build_progress(self):
        f = self.progress
        self.stage = tk.StringVar(self.window, "실행하면 진행 단계와 확인할 예외가 표시됩니다.")
        ttk.Label(f, textvariable=self.stage, wraplength=520).pack(anchor="w", pady=3)
        bar = ttk.Frame(f)
        bar.pack(side="bottom", fill="x")
        self.fix_button = ttk.Button(bar, text="선택 예외 원본·수정", command=self.fix_issue)
        self.open_button = ttk.Button(
            bar, text="시험 결과·피드백 열기", command=self.open_workspace
        )
        self.folder_button = ttk.Menubutton(bar, text="저장한 파일 열기")
        self.artifacts = tk.Menu(self.folder_button, tearoff=False)
        self.folder_button.configure(menu=self.artifacts)
        for button in (self.fix_button, self.open_button, self.folder_button):
            button.pack(side="left", padx=2)
            button.state(["disabled"])
        self.outputs = tk.StringVar(self.window)
        ttk.Label(f, textvariable=self.outputs, wraplength=515, style="Hint.TLabel").pack(
            side="bottom", anchor="w", pady=4
        )
        self.issues = ttk.Treeview(f, columns=("where", "why"), show="headings", height=4)
        self.issues.heading("where", text="자료 · 쪽 · 학생")
        self.issues.heading("why", text="확인할 내용")
        self.issues.column("where", width=145, minwidth=90)
        self.issues.column("why", width=300, minwidth=110)
        scroll = ttk.Scrollbar(f, command=self.issues.yview)
        scroll.pack(side="right", fill="y")
        self.issues.configure(yscrollcommand=scroll.set)
        self.issues.pack(fill="both", expand=True)
        self.issues.bind("<Double-1>", lambda _e: self.fix_issue())

    def route(self, role):
        shared = role == "main" or self.feedback_route.get() == "전사·기준과 동일"
        code = ROUTES[self.generation.get() if shared else self.feedback_route.get()]
        if code == "chatgpt-plan":
            call = self.plans["main" if shared else "feedback"]
            return code, getattr(call, "model", None), call
        return code, GEN[code], generate

    def show_routes(self, *_args):
        enabled = self.feedback.get()
        self.fb_choice.configure(state="readonly" if enabled else "disabled")
        self.fb_connect.state(
            ["!disabled"] if enabled and self.feedback_route.get() == PLAN else ["disabled"]
        )

        def name(role):
            code, model, _ = self.route(role)
            return (
                ("개인 구독 · " + (model or "계정 연결 후 선택"))
                if code == "chatgpt-plan"
                else "개발자 API · " + model
            )

        self.details.set(
            "전사·기준  "
            + name("main")
            + "\n피드백  "
            + (name("feedback") + " · 채점된 학생·문항별 추가 생성" if enabled else "사용 안 함")
        )

        if not self.running:
            plan_models = [
                model or "계정 연결 필요"
                for role in (("main", "feedback") if enabled else ("main",))
                for code, model, _ in [self.route(role)]
                if code == "chatgpt-plan"
            ]
            if plan_models:
                short = " · ".join(dict.fromkeys(plan_models))
                self.status.set("구독 모델  " + (short if len(short) < 32 else short[:28] + "…"))
            else:
                self.status.set("피드백 · 학생·문항별 추가 생성" if enabled else "")

    def connect(self, role):
        from .chatgpt_plan_ui import with_chatgpt_plan

        if self.running:
            return

        def connected(call):
            self.plans[role] = call
            (self.generation if role == "main" else self.feedback_route).set(PLAN)
            self.show_routes()

        with_chatgpt_plan(self.desk, self.window, connected)

    def manual(self):
        messagebox.showinfo(
            "공식 구독 채팅",
            "Claude 또는 Gemini 구독 계정으로 자료를 직접 주고받으려면 ‘한 반 빠른 채점’을 여세요. 원본 확인에서 ‘구독으로 전사’, 문항 확인에서 ‘구독 채점’을 선택해 공식 채팅에 파일을 첨부합니다.",
            parent=self.window,
        )

    def options(self):
        paths = {
            k: Path(v.get().strip()).expanduser() for k, v in self.files.items() if v.get().strip()
        }
        for k in ("paper", "answer", "output"):
            if k not in paths:
                raise ValueError(TITLES[k] + "를 선택하세요.")
        for k, p in paths.items():
            if k != "output" and (not p.is_file() or not p.stat().st_size):
                raise ValueError(TITLES[k] + " 파일을 열 수 없거나 비어 있습니다.")
        if paths["output"].exists() and not paths["output"].is_dir():
            raise ValueError("결과를 저장할 폴더를 선택하세요.")
        pages = self.pages.get().strip()
        if pages and (not pages.isdecimal() or int(pages) < 1):
            raise ValueError("학생당 쪽 수는 양의 정수입니다.")
        maximum = self.default_maximum.get().strip()
        try:
            points = None if maximum in ("", "보류") else float(maximum)
            if points is not None and not 0 < points < float("inf"):
                raise ValueError
        except ValueError as exc:
            raise ValueError("미표기 문항의 기본 만점은 양수 또는 ‘보류’입니다.") from exc
        judge, model = JUDGES[self.judge.get()]
        gp, gm, gc = self.route("main")
        fp, fm, fc = self.route("feedback") if self.feedback.get() else (None, None, None)
        if (gp == "chatgpt-plan" and gc is None) or (fp == "chatgpt-plan" and fc is None):
            raise ValueError("‘구독 연결·모델’에서 사용할 계정과 모델을 먼저 선택하세요.")
        return paths, dict(
            judge=judge,
            model=model,
            provider=gp,
            gen_model=gm,
            generate_fn=gc,
            feedback_provider=fp,
            feedback_model=fm,
            feedback_generate=fc,
            pages_per_student=int(pages) if pages else None,
            default_maximum=points,
            policy=""
            if self.policy.get().strip() in (POLICIES[0], POLICIES[-1])
            else self.policy.get().strip(),
        )

    def run(self):
        if self.running or self.desk.busy:
            return
        try:
            paths, opts = self.options()
        except (ValueError, OSError) as exc:
            messagebox.showerror("시험 자동채점", str(exc), parent=self.window)
            return
        providers = list(
            dict.fromkeys(
                p for p in (opts["judge"], opts["provider"], opts["feedback_provider"]) if p in KEY
            )
        )
        missing = [p for p in providers if not self.desk.keys.get(p) and not os.getenv(KEY[p])]
        if missing:
            dialog = self.desk.accounts(missing[0])
            if dialog is not None:
                self.window.wait_window(dialog)
            if any(not self.desk.keys.get(p) and not os.getenv(KEY[p]) for p in missing):
                self.status.set("선택한 API 키를 등록한 뒤 실행하세요.")
                return
        msg = (
            f"시험지  {paths['paper'].name}\n답안  {paths['answer'].name}\n기준표  "
            f"{paths['guide'].name if paths.get('guide') else '문제에서 생성'}\n판단 API  {opts['model']}\n"
            f"{self.details.get()}\n채점 지침  {opts['policy'] or '추가 지침 없음'} (고정 배점표 우선)\n저장 위치  {paths['output']}\n\n"
            "예상 기본 판정은 학생 수 × 응답한 문항 수입니다. 피드백을 켜면 대상 학생·문항마다 생성 요청이 추가됩니다. 읽기 어려운 쪽과 새 기준표는 별도 생성 대상입니다. 위 서비스로 원본 쪽과 답안·문제를 보내 시작할까요?"
        )
        if not messagebox.askokcancel("시험 자동채점 실행", msg, parent=self.window):
            return
        from . import auto_pipeline

        self.running = True
        self.result = None
        self.last_files = paths
        self.cancel.clear()
        self.tabs.tab(self.form, state="disabled")
        self.tabs.select(self.progress)
        self.go.state(["disabled"])
        self.close_button.configure(text="중단 요청")
        self.issues.delete(*self.issues.get_children())
        for b in (self.fix_button, self.open_button, self.folder_button):
            b.state(["disabled"])
        self.outputs.set("")
        self.status.set("진행 중")
        self.stage.set("시험 자료를 열고 있습니다.")

        def work():
            try:
                value = auto_pipeline.run_auto_exam(
                    paths["paper"],
                    paths["answer"],
                    paths.get("guide"),
                    paths["output"],
                    **opts,
                    on_progress=self.queue.put,
                    cancelled=self.cancel.is_set,
                )
                return value, None
            except Exception as exc:
                return None, str(exc)

        def ready(pair):
            self.running = False
            self.go.state(["!disabled"])
            self.tabs.tab(self.form, state="normal")
            self.close_button.configure(text="닫기")
            result, error = pair
            if error:
                self.stage.set(error)
                self.status.set("실행 중단" if self.cancel.is_set() else "실행 오류")
            else:
                self.finished(result)

        self.desk.start("시험 자동채점", providers, work, ready)
        self.poll()

    def poll(self):
        if not self.window.winfo_exists():
            return
        try:
            while True:
                item = self.queue.get_nowait()
                if self.running:
                    self.stage.set(item)
        except Empty:
            pass
        if self.running:
            self.window.after(120, self.poll)

    def finished(self, result):
        self.result = result
        s = result["summary"]
        self.stage.set(
            f"학생 {s.get('students', 0)}명 · 문항 {s.get('questions', 0)}개 · 총점 완결 {s.get('complete', 0)} · 피드백 {s.get('feedback', 0)}"
        )
        for i, issue in enumerate(result["issues"]):
            r = issue.get("role")
            location = [
                ROLES.get(r, r),
                f"{issue['page']}쪽" if issue.get("page") else "",
                issue.get("student"),
                issue.get("question"),
            ]
            text = issue.get("message") or issue.get("reason") or issue.get("kind") or "확인 필요"
            self.issues.insert(
                "", "end", iid=str(i), values=(" · ".join(str(x) for x in location if x), text)
            )
        if result["issues"]:
            self.issues.selection_set("0")
            self.fix_button.state(["!disabled"])
        if result.get("workspace_path"):
            self.open_button.state(["!disabled"])
        self.artifacts.delete(0, "end")
        for key, name in (
            ("rubric_path", "문항별 채점 기준"),
            ("csv_path", "반 성적표 CSV"),
            ("feedback_dir", "학생별 피드백"),
            ("pdf_dir", "학생별 답안 PDF"),
            ("issues_path", "이번 회차 검토목록"),
            ("run_dir", "실행 폴더"),
        ):
            if result.get(key):
                self.artifacts.add_command(label=name, command=lambda k=key: self.reveal(k))
        if result.get("run_dir"):
            self.folder_button.state(["!disabled"])
        state = "중단 · 저장된 결과" if s.get("cancelled") else "종료"
        self.status.set(f"{state} · 확인할 예외 {len(result['issues'])}개")
        self.outputs.set(
            " · ".join(
                label + " " + Path(result[key]).name
                for key, label in (
                    ("workspace_path", "결과"),
                    ("csv_path", "성적표"),
                    ("pdf_dir", "학생별 PDF"),
                    ("issues_path", "예외 기록"),
                )
                if result.get(key)
            )
            + "\n"
            + str(result.get("run_dir", ""))
        )
        if result.get("workspace_path"):
            self.outputs.set(
                "이번 회차는 채점 초안입니다. 강사 확정본은 별도 이름으로 저장하세요.\n"
                + self.outputs.get()
            )
        self.go.configure(text="현재 설정으로 다시 실행")

    def reveal(self, key):
        if self.result and self.result.get(key):
            try:
                open_local(self.result[key])
            except OSError as exc:
                messagebox.showerror("파일 열기", str(exc), parent=self.window)

    def open_workspace(self):
        if self.result and self.result.get("workspace_path"):
            try:
                if self.exam.open_snapshot(self.result["workspace_path"]):
                    self.close()
            except (OSError, ValueError) as exc:
                messagebox.showerror("시험 결과 열기", str(exc), parent=self.window)

    def fix_issue(self):
        selection = self.issues.selection()
        if not selection or not self.result:
            return
        issue = self.result["issues"][int(selection[0])]
        r = issue.get("role")
        role = "teacher" if r == "guide" else r
        path = self.last_files.get("guide" if role == "teacher" else role)
        if path and isinstance(issue.get("page"), int):
            try:
                edit_page(self, role, issue["page"], path)
            except (OSError, ValueError, KeyError, IndexError, tk.TclError) as exc:
                messagebox.showerror("원본 쪽 확인", str(exc), parent=self.window)
        elif self.result.get("workspace_path"):
            self.open_workspace()
            student = issue.get("student")
            if not self.window.winfo_exists() and student in self.exam.students:
                self.exam.change_student(student)
                qid = issue.get("question") or issue.get("qid")
                if qid and self.exam.grades.exists(qid):
                    self.exam.grades.selection_set(qid)
        else:
            self.reveal("issues_path")

    def close(self):
        if self.running:
            self.cancel.set()
            self.status.set("진행 중인 요청 종료 후 중단")
        else:
            self.window.destroy()


def edit_page(dialog, role, page, path):
    from . import auto_pipeline
    from .app import reading_area

    result = dialog.result
    doc = load(result.get("transcripts_path") or Path(result["run_dir"], "transcripts.json"))[role]
    original = next((p for p in doc["pages"] if p["number"] == page), None)
    if original is None:
        raise ValueError("해당 원본 쪽을 찾을 수 없습니다.")
    win = tk.Toplevel(dialog.window)
    win.title(f"{ROLES[role]} {page}쪽 · 확인과 수정")
    win.transient(dialog.window)
    win.geometry("660x455")
    f = ttk.Frame(win, padding=10)
    f.pack(fill="both", expand=True)
    header = ttk.Frame(f)
    header.pack(fill="x")
    ttk.Label(header, text=f"{Path(path).name} · 원본 {page}쪽", style="Summary.TLabel").pack(
        side="left"
    )

    def show():
        try:
            if Path(path).suffix.lower() in TEXT_EXTENSIONS:
                open_local(path)
                return
            photo = tk.PhotoImage(master=win, data=preview_png(path, doc, page))
            pic = tk.Toplevel(win)
            pic.title(f"{Path(path).name} · {page}쪽")
            rendered = photo.subsample(max(1, (max(photo.width(), photo.height()) + 849) // 850))
            lab = ttk.Label(pic, image=rendered)
            lab.image = rendered
            lab.pack()
        except (ValueError, OSError, tk.TclError) as exc:
            messagebox.showerror("원본 보기", str(exc), parent=win)

    ttk.Button(header, text="원본 보기", command=show).pack(side="right")
    ttk.Label(
        f,
        text="필요한 부분만 수정하세요. 같은 자료와 설정으로 다시 실행하면 이전 기록을 재사용합니다.",
        wraplength=510,
    ).pack(anchor="w", pady=4)
    bar = ttk.Frame(f)
    bar.pack(fill="x")
    student = tk.StringVar(win)
    if role == "answer":
        ttk.Label(bar, text="이 쪽을 배정할 학생").pack(side="left")
        ttk.Entry(bar, textvariable=student, width=20).pack(side="left", padx=4)
    exclude = tk.BooleanVar(win, False)
    ttk.Checkbutton(bar, text="이 쪽 제외", variable=exclude).pack(side="right")
    footer = ttk.Frame(f)
    footer.pack(side="bottom", fill="x", pady=4)
    ttk.Label(f, text="인식한 원문 · 수정 가능").pack(anchor="w", pady=3)
    editor = reading_area(f, 6)
    editor.pack(fill="both", expand=True)
    source = original.get("text", "")
    editor.insert("1.0", source)

    def save():
        text = editor.get("1.0", "end-1c")
        replacement = text if text.strip() and text != source else None
        name = student.get().strip() or None
        if not (replacement or name or exclude.get()):
            messagebox.showinfo(
                "쪽 수정", "수정할 문구나 학생 배정을 입력하거나 쪽 제외를 선택하세요.", parent=win
            )
            return
        try:
            auto_pipeline.save_page_override(
                result["run_dir"], role, page, text=replacement, student=name, exclude=exclude.get()
            )
        except (ValueError, OSError) as exc:
            messagebox.showerror("쪽 수정", str(exc), parent=win)
            return
        win.destroy()
        dialog.status.set(f"{ROLES[role]} {page}쪽 수정 저장 · 현재 설정으로 다시 실행하세요.")

    ttk.Button(footer, text="쪽 수정 저장", command=save, style="Primary.TButton").pack(
        side="right"
    )
    ttk.Button(footer, text="취소", command=win.destroy).pack(side="right", padx=4)
    win.grab_set()
