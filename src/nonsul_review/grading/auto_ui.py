"""Run a whole class from one confirmation and resolve local exceptions by source page."""

import os
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from queue import Empty, Queue
from threading import Event
from tkinter import filedialog, messagebox, ttk

from . import plan_connections_ui
from .answer_mapping_ui import AnswerMappingPane
from .common import load
from .exam_input import TEXT_EXTENSIONS, needs_blank_review, preview_png
from .generation_preferences import CLAUDE_MODEL, DEFAULT_PLAN, SOL_MODEL
from .providers import GEN, KEY, generate

PLAN = "ChatGPT 개인 구독"
CLAUDE = "Claude Desktop 개인 구독 · Opus 5.5 권장"
PLANS = {
    PLAN: DEFAULT_PLAN,
    CLAUDE: "claude-plan",
    "Google AI 개인 구독 · Antigravity": "google-plan",
}
SAME = "기본 생성 경로와 동일"
PLAN_JUDGE = "선택한 구독으로 채점 · 확률 미제공"
POLICIES = (
    "자동 (추가 지침 없음)",
    "자신감 증진을 위해 타당한 풀이 과정에 부분점수를 주세요.",
    "상위권 변별을 위해 핵심 논증과 조건을 엄밀히 확인하세요.",
    "직접 입력",
)
ROUTES = {
    **PLANS,
    "GPT-6.2 Sol · API": "openai",
    "Claude Opus 5.5 · API": "anthropic",
    "Gemini Neon · API": "gemini",
}
JUDGES = {
    "Jev · 판단 API (권장)": ("jev", "jev-latest"),
    "Gemini Decisions · 판단 API (권장)": ("gemini", "gemini-decision-1"),
    PLAN_JUDGE: ("plan", None),
}
TITLES = {
    "paper": "시험지",
    "answer": "반 전체 답안",
    "guide": "채점 기준표 · 선택",
    "output": "결과 저장 폴더",
}
ROLES = {"paper": "시험지", "answer": "답안", "teacher": "채점 기준표", "guide": "채점 기준표"}


class NeedsConnection(ValueError):
    def __init__(self, role):
        super().__init__("‘구독 연결·모델’에서 사용할 계정과 모델을 먼저 선택하세요.")
        self.role = role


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
        win.geometry("750x535")
        win.minsize(550, 440)
        win.transient(exam.root)
        self.queue, self.cancel = Queue(), Event()
        self.result = None
        self.running = False
        self.last_files = {}
        self.plans = {}
        self.host_session = None
        self.host_action = None
        # Keep each explicitly selected route when the instructor reopens this dialog.
        selected = getattr(self.desk, "class_generation_routes", {})
        self.desk.class_generation_routes = selected
        self.generation = tk.StringVar(win, selected.get("main", PLAN))
        self.answer_ocr_route = tk.StringVar(win, selected.get("answer", SAME))
        default_judge = next(
            (name for name, (code, _) in JUDGES.items() if code == self.desk.judge()),
            next(iter(JUDGES)),
        )
        self.judge = tk.StringVar(win, selected.get("judge", default_judge))
        self.judge.trace_add("write", lambda *_: selected.update(judge=self.judge.get()))
        self.roster = tk.StringVar(win)
        self.input_summary = tk.StringVar(win)
        self.input_dialog = None
        self.pages = tk.StringVar(win)
        self.default_maximum = tk.StringVar(win, "10")
        self.policy = tk.StringVar(win, POLICIES[0])
        self.feedback = tk.BooleanVar(win, False)
        self.feedback_route = tk.StringVar(win, selected.get("feedback", SAME))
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
        self.mapping = AnswerMappingPane(self.tabs, self.edit_answer_mapping)
        self.tabs.add(self.mapping, text="답안 원문·문항", state="disabled")
        self.build_form()
        self.build_progress()
        for var in (
            self.generation,
            self.answer_ocr_route,
            self.feedback,
            self.feedback_route,
            self.judge,
        ):
            var.trace_add("write", self.show_routes)
        for var in (self.pages, self.roster, self.default_maximum):
            var.trace_add("write", self.show_input_summary)
        self.show_input_summary()
        self.show_routes()
        win.protocol("WM_DELETE_WINDOW", self.close)

    def build_form(self):
        from .exam_ui import FILE_TYPES

        shell = self.form
        shell.columnconfigure(0, weight=1)
        f = ttk.Frame(shell, padding=(7, 3))
        f.grid(row=0, column=0, sticky="ew", pady=(0, 5))
        f.columnconfigure(1, weight=1)
        documents = f
        doc_heading = ttk.Label(f, text="시험 자료", style="Summary.TLabel")
        doc_heading.grid(row=0, column=0, columnspan=3, sticky="w")
        for i, (key, name) in enumerate(TITLES.items(), 1):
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
        ttk.Label(f, text="학생 배정·배점").grid(row=5, column=0, sticky="w", pady=2)
        ttk.Label(f, textvariable=self.input_summary, style="Hint.TLabel").grid(
            row=5, column=1, padx=4, sticky="w"
        )
        ttk.Button(f, text="명단·쪽 수 설정", command=self.input_settings).grid(row=5, column=2)
        f = ttk.Frame(shell, padding=(7, 3))
        f.grid(row=1, column=0, sticky="ew")
        f.columnconfigure(1, weight=1)
        models_heading = ttk.Label(f, text="모델과 채점 방식", style="Summary.TLabel")
        models_heading.grid(row=0, column=0, columnspan=3, sticky="w")
        for i, (label, var, values) in enumerate(
            (
                ("문제·기준 생성", self.generation, ROUTES),
                ("학생 답안 전사", self.answer_ocr_route, [SAME, *ROUTES]),
                ("점수 판단", self.judge, JUDGES),
            ),
            1,
        ):
            ttk.Label(f, text=label).grid(row=i, column=0, sticky="w")
            ttk.Combobox(f, textvariable=var, values=list(values), state="readonly").grid(
                row=i, column=1, sticky="ew", padx=4
            )
        self.main_connect = ttk.Button(
            f, text="구독 연결·모델", command=lambda: self.connect("main")
        )
        self.main_connect.grid(row=1, column=2, sticky="ew")
        self.ocr_connect = ttk.Button(f, command=lambda: self.connect("answer"))
        self.ocr_connect.grid(row=2, column=2, sticky="ew")
        ttk.Checkbutton(f, text="서술형 피드백 생성", variable=self.feedback).grid(
            row=4, column=0, sticky="w"
        )
        self.fb_choice = ttk.Combobox(f, textvariable=self.feedback_route, values=[SAME, *ROUTES])
        self.fb_choice.grid(row=4, column=1, sticky="ew", padx=4)
        self.fb_connect = ttk.Button(
            f, text="구독 연결·모델", command=lambda: self.connect("feedback")
        )
        self.fb_connect.grid(row=4, column=2, sticky="ew")
        self.judge_info = ttk.Button(f)
        self.judge_info.grid(row=3, column=2, sticky="ew")
        ttk.Label(f, text="채점 지침 · 고정표 우선").grid(row=5, column=0, sticky="w")
        self.policy_choice = ttk.Combobox(f, textvariable=self.policy, values=POLICIES, width=24)
        self.policy_choice.grid(row=5, column=1, sticky="ew", padx=4)

        def edit_policy(_event):
            if self.policy.get() == POLICIES[-1]:
                self.policy.set("")
                self.policy_choice.focus_set()

        self.policy_choice.bind("<<ComboboxSelected>>", edit_policy)
        ttk.Button(f, text="사용 경로 안내", command=self.manual).grid(row=5, column=2)

        compact_layout = None

        def fit_form(event):
            nonlocal compact_layout
            if event.widget is not self.window:
                return
            compact = event.height < 505
            if compact == compact_layout:
                return
            # Aqua emits another Configure when widget padding/grid geometry changes.
            # Switch density only when crossing the height boundary.
            compact_layout = compact
            shell.configure(padding=(3, 0) if compact else 7)
            for frame, heading in ((documents, doc_heading), (f, models_heading)):
                frame.configure(padding=(3, 0) if compact else (7, 3))
                if compact:
                    heading.grid_remove()
                else:
                    heading.grid()

        self.window.bind("<Configure>", fit_form, add="+")

    def show_input_summary(self, *_args):
        pages = self.pages.get().strip()
        maximum = self.default_maximum.get().strip()
        parts = [
            "학생당 " + pages + "쪽" if pages else "자동 배정",
            "명단 있음" if self.roster.get() else "명단 없음",
        ]
        parts.append("미표기 " + (maximum + "점" if maximum and maximum != "보류" else "보류"))
        self.input_summary.set(" · ".join(parts))

    def input_settings(self):
        if self.input_dialog and self.input_dialog.winfo_exists():
            self.input_dialog.lift()
            return
        win = self.input_dialog = tk.Toplevel(self.window)
        win.title("학생 명단과 배정 설정")
        win.transient(self.window)
        f = ttk.Frame(win, padding=14)
        f.pack(fill="both", expand=True)
        f.columnconfigure(1, weight=1)
        ttk.Label(f, text="학생 명단 · 선택").grid(row=0, column=0, sticky="w")
        ttk.Entry(f, textvariable=self.roster, width=26).grid(row=0, column=1, sticky="ew", padx=4)

        def pick_roster():
            path = filedialog.askopenfilename(
                parent=win,
                title="학생 명단 선택",
                filetypes=[("학생 명단", ("*.csv", "*.tsv", "*.md", "*.txt"))],
            )
            if path:
                self.roster.set(path)

        ttk.Button(f, text="파일 선택", command=pick_roster).grid(row=0, column=2)
        ttk.Label(
            f, text="수험번호와 이름이 있는 명단을 원본 대조에 사용합니다.", style="Hint.TLabel"
        ).grid(row=1, column=0, columnspan=3, sticky="w", pady=(2, 10))
        ttk.Label(f, text="학생당 쪽 수").grid(row=2, column=0, sticky="w")
        ttk.Entry(f, textvariable=self.pages, width=8).grid(row=2, column=1, sticky="w", padx=4)
        ttk.Label(
            f,
            text="모든 학생의 장수가 같을 때만 입력하세요. 빈칸이면 자동으로 배정합니다.",
            wraplength=380,
            style="Hint.TLabel",
        ).grid(row=3, column=0, columnspan=3, sticky="w", pady=(2, 10))
        ttk.Label(f, text="미표기 문항 만점").grid(row=4, column=0, sticky="w")
        ttk.Combobox(f, textvariable=self.default_maximum, values=("10", "보류"), width=7).grid(
            row=4, column=1, sticky="w", padx=4
        )
        ttk.Button(f, text="적용", command=win.destroy, style="Primary.TButton").grid(
            row=5, column=2, pady=(12, 0)
        )
        win.grab_set()

    def build_progress(self):
        f = self.progress
        self.stage = tk.StringVar(self.window, "실행하면 진행 단계와 확인할 예외가 표시됩니다.")
        ttk.Label(f, textvariable=self.stage, wraplength=520).pack(anchor="w", pady=3)
        self.host_action = ttk.Button(
            f, text="Claude Desktop에서 계속", command=self.claude_handoff
        )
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

    def route_variable(self, role):
        return {
            "main": self.generation,
            "answer": self.answer_ocr_route,
            "feedback": self.feedback_route,
        }[role]

    def route(self, role):
        label = self.route_variable(role).get()
        main = role == "main" or label == SAME
        code = ROUTES[self.generation.get() if main else label]
        if code in PLANS.values():
            call = self.plans.get(("main" if main else role, code))
            if call is None or getattr(getattr(call, "session", None), "closed", False):
                call = plan_connections_ui.connected_plan(self.desk, code)
            return code, getattr(call, "model", None), call
        return code, GEN[code], generate

    def describe(self, role):
        code, model, _ = self.route(role)
        if code == "claude-plan":
            return (
                "Claude Desktop 구독 · "
                + (model or getattr(self.desk, "claude_plan_model", CLAUDE_MODEL))
                + " (공식 대화에서 선택)"
            )
        if code in PLANS.values():
            preferred = "권장 " + SOL_MODEL if code == "chatgpt-plan" else "계정 연결 후 선택"
            return "개인 구독 · " + (model or preferred)
        return "개발자 API · " + model

    def show_routes(self, *_args):
        enabled = self.feedback.get()
        self.fb_choice.configure(state="readonly" if enabled else "disabled")
        main_plan = self.generation.get() in PLANS
        for role, button in (
            ("main", self.main_connect),
            ("answer", self.ocr_connect),
            ("feedback", self.fb_connect),
        ):
            label = self.route_variable(role).get()
            self.desk.class_generation_routes[role] = label
            button.configure(
                text="API 키 등록" if label not in (SAME, *PLANS) else "계정 연결·모델",
                command=lambda r=role: self.configure_route(r),
            )
            button.state(
                ["disabled"]
                if label == SAME or (role == "feedback" and not enabled)
                else ["!disabled"]
            )
        if self.judge.get() == PLAN_JUDGE:
            self.judge_info.configure(text="구독 채점 안내", command=self.manual)
        else:
            self.judge_info.configure(
                text="API 키 등록",
                command=lambda: self.desk.accounts(JUDGES[self.judge.get()][0]),
            )
        self.details.set(
            "문제·기준  "
            + self.describe("main")
            + "\n학생 답안 전사  "
            + self.describe("answer")
            + "\n피드백  "
            + (self.describe("feedback") + " · 학생·문항별 추가 생성" if enabled else "사용 안 함")
        )
        if not self.running:
            if self.judge.get() == PLAN_JUDGE and not main_plan:
                self.status.set("구독 채점은 전사·기준 생성에서 개인 구독을 선택하세요.")
            elif main_plan:
                code, model, _ = self.route("main")
                if model:
                    self.status.set(
                        "구독 모델  " + (model if len(model) < 30 else model[:27] + "…")
                    )
                elif code == DEFAULT_PLAN:
                    self.status.set(f"권장 {SOL_MODEL} · 계정 연결 필요")
                else:
                    self.status.set("구독 모델  계정 연결 필요")
            else:
                self.status.set("개발자 API 사용")

    def configure_route(self, role):
        if self.route_variable(role).get() in PLANS:
            return self.connect(role)
        return self.desk.accounts(self.route(role)[0])

    def connect(self, role, then=None):
        if self.running:
            return
        var = self.route_variable(role)
        label = var.get()
        if label == SAME and role != "main":
            return self.connect("main", then)
        code = PLANS.get(label)
        if not code:
            return

        def connected(call):
            if not self.window.winfo_exists():
                return
            self.plans[role, code] = call
            self.show_routes()
            if then and var.get() == label:
                self.window.after_idle(then)

        plan_connections_ui.connect_plan(self.desk, self.window, code, connected)

    def manual(self):
        messagebox.showinfo(
            "구독과 판단 API",
            "시험지·기준표와 손글씨 답안 전사, 루브릭, 선택한 피드백의 기본은 ChatGPT 개인 구독의 GPT-6.2 Sol입니다. ‘계정 연결·모델’에서 사용할 모델을 확인하세요. 개발자 API를 쓰려면 ‘GPT-6.2 Sol · API’를 고릅니다. 작업별로 Claude Opus 5.5나 Gemini를 선택할 수도 있습니다.\n\n"
            "ChatGPT와 Google AI 구독은 연결한 계정에서 전사·채점 기준·피드백을 생성합니다. Google은 이 컴퓨터의 Antigravity를 사용합니다. Claude 구독은 Claude Desktop에서 한 회차의 시작 문구를 보내고 요청한 도구를 승인하면 같은 시험에 응답을 돌려줍니다.\n\n"
            "점수 판단은 Jev API가 기본입니다. Gemini Decisions로 바꿀 수 있습니다. 선택한 판단 모델의 API 키를 등록하세요. API 키 없이 점수 제안을 받으려면 ‘선택한 구독으로 채점’을 고르세요. 구독 채점에는 판단 확률이 제공되지 않습니다.",
            parent=self.window,
        )

    def claude_handoff(self):
        if self.host_session and not self.host_session.closed:
            plan_connections_ui.show_claude_handoff(self.desk, self.window, self.host_session)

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
        ap, am, ac = (
            self.route("answer")
            if self.answer_ocr_route.get() != SAME
            and paths["answer"].suffix.lower() not in TEXT_EXTENSIONS
            else (None, None, None)
        )
        fp, fm, fc = self.route("feedback") if self.feedback.get() else (None, None, None)
        if judge == "plan":
            if gp not in PLANS.values():
                raise ValueError(
                    "구독으로 채점하려면 전사·기준 생성에서 사용할 개인 구독을 선택하세요."
                )
            model = gm
        for role, code, fn in (("main", gp, gc), ("answer", ap, ac), ("feedback", fp, fc)):
            if code in PLANS.values() and fn is None:
                raise NeedsConnection(role)
        claude_calls = [fn for code, fn in ((gp, gc), (ap, ac), (fp, fc)) if code == "claude-plan"]
        if len({(id(getattr(fn, "session", None)), fn.model) for fn in claude_calls}) > 1:
            raise ValueError("같은 회차의 Claude 작업에 동일한 Desktop 연결과 모델을 선택하세요.")
        roster_name = self.roster.get().strip()
        roster = Path(roster_name).expanduser() if roster_name else None
        if roster and (not roster.is_file() or not roster.stat().st_size):
            raise ValueError("학생 명단 파일을 읽을 수 없거나 비어 있습니다.")
        return paths, dict(
            roster_path=roster,
            judge=judge,
            model=model,
            provider=gp,
            gen_model=gm,
            generate_fn=gc,
            answer_ocr_provider=ap,
            answer_ocr_model=am,
            answer_ocr_generate=ac,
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
        except NeedsConnection as exc:
            self.connect(exc.role, then=self.run)
            return
        except (ValueError, OSError) as exc:
            messagebox.showerror("시험 자동채점", str(exc), parent=self.window)
            return
        providers = list(
            dict.fromkeys(
                p
                for p in (
                    opts["judge"],
                    opts["provider"],
                    opts["answer_ocr_provider"],
                    opts["feedback_provider"],
                )
                if p in KEY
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
        if opts["judge"] == "plan":
            judge_summary = f"구독 등급 제안  {opts['model']} · 확률 미제공"
        else:
            judge_summary = "판단 API  " + opts["model"]
        if providers:
            billing = "개발자 API 사용  " + ", ".join(
                {"jev": "Jev", "gemini": "Google", "openai": "OpenAI", "anthropic": "Anthropic"}[p]
                for p in providers
            )
        else:
            billing = "이번 실행은 개인 구독만 사용합니다."
        host_call = next(
            (
                fn
                for code, fn in (
                    (opts["provider"], opts["generate_fn"]),
                    (opts["answer_ocr_provider"], opts["answer_ocr_generate"]),
                    (opts["feedback_provider"], opts["feedback_generate"]),
                )
                if code == "claude-plan"
            ),
            None,
        )
        host = host_call.session if host_call else None
        roster_summary = f"\n학생 명단  {opts['roster_path'].name}" if opts["roster_path"] else ""
        handoff = "\n승인 후 Claude Desktop에 시작 문구를 보내세요." if host else ""
        msg = (
            f"시험지  {paths['paper'].name}\n답안  {paths['answer'].name}\n기준표  "
            f"{paths['guide'].name if paths.get('guide') else '문제에서 생성'}{roster_summary}\n{judge_summary}\n"
            f"{self.details.get()}\n채점 지침  {opts['policy'] or '추가 지침 없음'} (고정 배점표 우선)\n저장 위치  {paths['output']}\n{billing}{handoff}\n\n"
            "예상 기본 판정은 학생 수 × 응답한 문항 수입니다. 피드백을 켜면 대상 학생·문항마다 생성 요청이 추가됩니다. 읽기 어려운 쪽과 새 기준표는 별도 생성 대상입니다. 위 서비스로 원본 쪽과 답안·문제를 보내 시작할까요?"
        )
        if not messagebox.askokcancel("시험 자동채점 실행", msg, parent=self.window):
            return
        from . import auto_pipeline

        self.running = True
        self.host_session = host
        if host:
            host.preferred_model = host_call.model
            self.host_action.pack(before=self.issues, anchor="w", pady=3)
        self.result = None
        self.last_files = paths
        self.cancel.clear()
        self.tabs.tab(self.form, state="disabled")
        self.tabs.select(self.progress)
        self.mapping.load(None)
        self.tabs.tab(self.mapping, state="disabled")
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
            if self.host_session:
                self.host_session.close()
                self.host_session = None
                self.host_action.pack_forget()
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
        if host:
            self.claude_handoff()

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
        if self.mapping.load(result.get("workspace")):
            self.tabs.tab(self.mapping, state="normal")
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

    def edit_answer_mapping(self, page):
        path = self.last_files.get("answer")
        if not path or not self.result:
            return
        try:
            edit_page(self, "answer", page, path)
        except (OSError, ValueError, KeyError, IndexError, tk.TclError) as exc:
            messagebox.showerror("원본 쪽 확인", str(exc), parent=self.window)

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
            if self.host_session:
                self.host_session.close()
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

    blank_candidate = needs_blank_review(original)
    source_opened = False

    def show():
        nonlocal source_opened
        try:
            if Path(path).suffix.lower() in TEXT_EXTENSIONS:
                open_local(path)
                source_opened = True
                return
            photo = tk.PhotoImage(master=win, data=preview_png(path, doc, page))
            pic = tk.Toplevel(win)
            pic.title(f"{Path(path).name} · {page}쪽")
            rendered = photo.subsample(max(1, (max(photo.width(), photo.height()) + 849) // 850))
            lab = ttk.Label(pic, image=rendered)
            lab.image = rendered
            lab.pack()
            source_opened = True
        except (ValueError, OSError, tk.TclError) as exc:
            messagebox.showerror("원본 보기", str(exc), parent=win)

    ttk.Button(header, text="원본 보기", command=show).pack(side="right")
    if original.get("transcription_notice"):
        ttk.Label(f, text=original["transcription_notice"], wraplength=510).pack(anchor="w")
    ttk.Label(
        f,
        text="필요한 부분만 수정하세요. 같은 자료와 설정으로 다시 실행하면 이전 기록을 재사용합니다.",
        wraplength=510,
    ).pack(anchor="w", pady=4)
    bar = ttk.Frame(f)
    bar.pack(fill="x")
    student = tk.StringVar(win)
    new_student = tk.StringVar(win)
    new_label = "새 학생 직접 추가…"
    if role == "answer":
        names = list(
            dict.fromkeys(
                result.get("known_students", [])
                + [s["name"] for s in (result.get("workspace") or {}).get("students", [])]
            )
        )
        ttk.Label(bar, text="이 쪽의 학생").pack(side="left")
        picker = ttk.Combobox(
            bar, textvariable=student, values=["", *names, new_label], state="readonly", width=23
        )
        picker.pack(side="left", padx=4)
        entry = ttk.Entry(bar, textvariable=new_student, width=17)

        def pick_owner(*_args):
            if student.get() == new_label:
                entry.pack(side="left", padx=2)
                entry.focus_set()
            else:
                entry.pack_forget()

        student.trace_add("write", pick_owner)
        ttk.Label(
            f,
            text="동명이인은 수험번호를 확인하세요. 새 학생은 이름 또는 수험번호를 입력하세요.",
            style="Hint.TLabel",
        ).pack(anchor="w")
    exclude = tk.BooleanVar(win, False)
    exclude_label = "원본에서 백지 확인 · 제외" if blank_candidate else "이 쪽 제외"
    ttk.Checkbutton(bar, text=exclude_label, variable=exclude).pack(side="right")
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
        if name == new_label:
            name = new_student.get().strip()
            if not name:
                messagebox.showinfo(
                    "학생 추가", "추가할 학생 이름 또는 수험번호를 입력하세요.", parent=win
                )
                return
        if not (replacement or name or exclude.get()):
            messagebox.showinfo(
                "쪽 수정", "수정할 문구나 학생 배정을 입력하거나 쪽 제외를 선택하세요.", parent=win
            )
            return
        try:
            auto_pipeline.save_page_override(
                result["run_dir"],
                role,
                page,
                text=replacement,
                student=name,
                exclude=exclude.get(),
                **({"source_checked": source_opened} if blank_candidate else {}),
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
