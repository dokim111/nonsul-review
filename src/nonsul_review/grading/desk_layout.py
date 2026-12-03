"""Navigation, visual style and local account settings for the public grading desk."""

from __future__ import annotations

import os
import tkinter as tk
from tkinter import font, ttk

from PIL import Image, ImageDraw, ImageTk

from .providers import KEY

PAPER = "#fbfaf7"
RAIL = "#f1f2ea"
INK = "#24392e"
ACCENT = "#245c42"
MUTED = "#5e6e60"
LINE = "#d7ddd1"
TINT = "#e0e9da"

# Paths remain legible at small sizes on systems with different emoji fonts.
ICONS = {
    "brand": [
        [
            (3, 4),
            (5, 3),
            (8, 4),
            (11, 3),
            (13, 4),
            (13, 12),
            (10, 11),
            (8, 12),
            (5, 11),
            (3, 12),
            (3, 4),
        ],
        [(8, 4), (8, 12)],
    ],
    "exam": [[(2, 4), (12, 4), (12, 14), (2, 14), (2, 4)], [(5, 1), (15, 1), (15, 11)]],
    "answer": [
        [(3, 1), (10, 1), (14, 5), (14, 15), (3, 15), (3, 1)],
        [(6, 8), (11, 8)],
        [(6, 11), (10, 11)],
    ],
    "rubric": [
        [(2, 4), (14, 4)],
        [(2, 8), (14, 8)],
        [(2, 12), (14, 12)],
        [(6, 2), (6, 6)],
        [(11, 6), (11, 10)],
        [(6, 10), (6, 14)],
    ],
    "review": [[(2, 8), (6, 12), (14, 4)]],
    "account": [
        [(3, 3), (13, 3), (14, 4), (14, 12), (13, 13), (3, 13), (2, 12), (2, 4), (3, 3)],
        [(2, 6), (14, 6)],
        [(5, 10), (8, 10)],
    ],
}


def nav_icon(root, name):
    image = Image.new("RGBA", (64, 64))
    draw = ImageDraw.Draw(image)
    brand = name == "brand"
    if brand:
        draw.rounded_rectangle((0, 0, 63, 63), radius=13, fill=ACCENT)
    for path in ICONS[name]:
        draw.line(
            [(x * 4, y * 4) for x, y in path],
            fill="white" if brand else ACCENT,
            width=4 if brand else 5,
            joint="curve",
        )
    size = max(15, round(root.winfo_fpixels("0.25i" if brand else "0.15i")))
    padded = Image.new("RGBA", (size + 6, size))
    padded.paste(image.resize((size, size), Image.Resampling.LANCZOS), (0, 0))
    return ImageTk.PhotoImage(padded, master=root)


def style_desk(root):
    style = ttk.Style(root)
    if "clam" in style.theme_names():
        style.theme_use("clam")
    default = font.nametofont("TkDefaultFont", root=root)
    families = set(font.families(root))
    family = next(
        (f for f in ("Apple SD Gothic Neo", "Malgun Gothic", "Noto Sans CJK KR") if f in families),
        default.actual("family"),
    )
    default.configure(family=family, size=10)
    root.configure(background=PAPER)
    style.configure(".", background=PAPER, foreground=INK, font="TkDefaultFont", bordercolor=LINE)
    style.configure("Title.TLabel", font=(family, 19, "bold"))
    style.configure("Summary.TLabel", font=(family, 12, "bold"), padding=(0, 2))
    style.configure("Hint.TLabel", foreground=MUTED)
    style.configure("Rail.TFrame", background=RAIL)
    style.configure("Brand.TLabel", background=RAIL, font=(family, 14, "bold"))
    style.configure("Rail.TLabel", background=RAIL, foreground=MUTED)
    style.configure("Rail.TButton", background=RAIL, borderwidth=0, anchor="w", padding=(12, 10))
    style.map("Rail.TButton", background=[("active", "#e7ebdf")])
    style.configure(
        "Active.Rail.TButton", background=TINT, foreground=ACCENT, font=(family, 10, "bold")
    )
    style.map("Active.Rail.TButton", background=[("active", "#d8e4d3")])
    style.configure("TSeparator", background=LINE)
    style.configure(
        "TNotebook",
        borderwidth=0,
        bordercolor=PAPER,
        lightcolor=PAPER,
        darkcolor=PAPER,
        tabmargins=(0, 0, 0, 6),
    )
    style.configure(
        "TNotebook.Tab", padding=(12, 6), background=RAIL, foreground=MUTED, borderwidth=0
    )
    style.map("TNotebook.Tab", background=[("selected", TINT)], foreground=[("selected", ACCENT)])
    style.layout("Workspace.TNotebook.Tab", [])
    style.configure(
        "TButton",
        padding=(9, 4),
        background="white",
        bordercolor=LINE,
        lightcolor="white",
        darkcolor="white",
        focuscolor=ACCENT,
    )
    style.map("TButton", background=[("pressed", TINT), ("active", "#f1f5ed")])
    style.configure(
        "Primary.TButton",
        background=ACCENT,
        foreground="white",
        bordercolor=ACCENT,
        lightcolor=ACCENT,
        darkcolor=ACCENT,
        focuscolor="#c4d7bd",
    )
    style.map("Primary.TButton", background=[("pressed", "#194832"), ("active", "#316b4f")])
    style.configure(
        "Treeview",
        fieldbackground="white",
        background="white",
        rowheight=max(30, default.metrics("linespace") + 9),
        borderwidth=0,
    )
    style.configure("Treeview.Heading", background=RAIL, foreground=INK, padding=(6, 6))
    style.map("Treeview", background=[("selected", TINT)], foreground=[("selected", INK)])
    style.configure("TEntry", padding=4, fieldbackground="white")
    style.configure("TCombobox", padding=3, fieldbackground="white")


class DeskLayout:
    """Keep the focused page and model visible as the instructor moves between tasks."""

    def __init__(self, desk):
        self.desk = desk
        root = desk.root
        self.outer = ttk.Frame(root)
        self.outer.pack(fill="both", expand=True)
        self.rail = ttk.Frame(self.outer, style="Rail.TFrame", padding=(12, 18), width=184)
        self.rail.pack(side="left", fill="y")
        self.rail.pack_propagate(False)
        self.divider = ttk.Separator(self.outer, orient="vertical")
        self.divider.pack(side="left", fill="y")
        self.main = ttk.Frame(self.outer)
        self.main.pack(side="left", fill="both", expand=True)

        self.icons = {name: nav_icon(root, name) for name in ICONS}
        ttk.Label(
            self.rail,
            text="서술형 채점실",
            image=self.icons["brand"],
            compound="left",
            style="Brand.TLabel",
        ).pack(anchor="w", padx=4)
        self.navigation = ttk.Frame(self.rail, style="Rail.TFrame")
        self.navigation.pack(fill="x", pady=(26, 0))
        ttk.Button(
            self.rail,
            text="계정 연결",
            image=self.icons["account"],
            compound="left",
            style="Rail.TButton",
            command=desk.accounts,
        ).pack(side="bottom", fill="x")
        ttk.Separator(self.rail).pack(side="bottom", fill="x", pady=8)
        self.heading = tk.StringVar(root)
        self.top = ttk.Frame(self.main, padding=(16, 8))
        self.top.pack(fill="x")
        self.heading_label = ttk.Label(self.top, textvariable=self.heading, style="Title.TLabel")
        self.heading_label.pack(side="left")
        ttk.Separator(self.main).pack(fill="x")
        self.compact = None
        self.book = ttk.Notebook(self.main, style="Workspace.TNotebook")
        self.book.pack(fill="both", expand=True)
        self.account_window = None
        self.timing_window = None
        ttk.Button(self.top, text="첨삭 시간 측정", command=self.open_timer).pack(
            side="right", padx=6
        )

    def open_timer(self):
        from .ta_time import TimingWindow

        if self.timing_window is None or not self.timing_window.winfo_exists():
            self.timing_window = TimingWindow(self.desk.root)
        self.timing_window.deiconify()
        self.timing_window.lift()
        return self.timing_window

    def connect(self, pages, judges):
        desk = self.desk
        self.nav_buttons = {}
        for title, page, icon in pages:
            if icon == "answer":
                ttk.Separator(self.navigation).pack(fill="x", pady=(12, 8))
                ttk.Label(self.navigation, text="한 답안 채점", style="Rail.TLabel").pack(
                    anchor="w", padx=12, pady=(0, 4)
                )
            button = ttk.Button(
                self.navigation,
                text=title,
                image=self.icons[icon],
                compound="left",
                style="Rail.TButton",
                command=lambda p=page: self.book.select(p),
            )
            button.pack(fill="x", pady=1)
            self.nav_buttons[str(page)] = button
        self.small_account = ttk.Menubutton(self.top, text="계정 연결")
        account_menu = tk.Menu(self.small_account, tearoff=False)
        account_menu.add_command(
            label="ChatGPT 구독 연결", command=lambda: self.open_plan(desk.root)
        )
        for label, code in (
            ("Google AI 구독 연결", "google-plan"),
            ("Claude Desktop 구독 연결", "claude-plan"),
        ):
            account_menu.add_command(
                label=label, command=lambda p=code: self.open_subscription(desk.root, p)
            )
        account_menu.add_separator()
        account_menu.add_command(label="개발자 API 키 설정", command=desk.accounts)
        self.small_account.configure(menu=account_menu)
        models = ttk.Frame(self.top)
        models.pack(side="right")
        self.route = ttk.Label(models, style="Hint.TLabel")
        self.route.pack(side="left", padx=(0, 6))
        self.judge_choice = ttk.Combobox(
            models,
            values=list(judges),
            textvariable=desk.variables["judge"],
            state="readonly",
            width=15,
        )
        self.judge_choice.pack(side="left")
        self.judge_choice.bind("<<ComboboxSelected>>", desk.switch_judge)
        desk.variables["judge"].trace_add("write", lambda *_: self.update_route())
        self.update_route()
        self.book.bind("<<NotebookTabChanged>>", self.sync)
        self.sync()
        self.status_line = ttk.Label(
            self.main,
            textvariable=desk.status,
            style="Hint.TLabel",
            padding=(14, 5),
            wraplength=680,
        )
        self.status_line.pack(before=self.book, side="bottom", fill="x")
        self.outer.bind("<Configure>", self.fit)
        self.fit()
        modifier = "Command" if desk.root.tk.call("tk", "windowingsystem") == "aqua" else "Control"
        for n, (_, page, _) in enumerate(pages, start=1):
            desk.root.bind(f"<{modifier}-Key-{n}>", lambda _e, p=page: self.book.select(p))

    def open_plan(self, parent, status=None):
        from .chatgpt_plan_ui import with_chatgpt_plan

        if self.desk.busy:
            self.desk.status.set("진행 중인 요청이 끝나면 계정을 연결할 수 있습니다.")
            return

        def connected(_session):
            message = f"ChatGPT 구독 계정 · {self.desk.chatgpt_plan_model}"
            self.desk.status.set(message)
            if status is not None:
                status.set(message)

        dialog = with_chatgpt_plan(self.desk, parent, connected)
        if dialog is not None and status is not None:

            def refresh_after_close(event):
                if event.widget is dialog and parent.winfo_exists():
                    status.set(self.plan_status())

            dialog.bind("<Destroy>", refresh_after_close, add="+")

    def open_subscription(self, parent, provider, status=None):
        from .plan_connections_ui import connect_plan

        def connected(_generator):
            if status is not None:
                status.set(self.plan_status())

        return connect_plan(self.desk, parent, provider, connected)

    def plan_status(self):
        selected = []
        for name, key in (("ChatGPT", "chatgpt_plan_model"), ("Google AI", "google_plan_model")):
            if model := getattr(self.desk, key, ""):
                selected.append(f"{name} · {model}")
        if (
            getattr(self.desk, "claude_plan_session", None)
            and not self.desk.claude_plan_session.closed
        ):
            selected.append("Claude Desktop · 도구 등록")
        return "  /  ".join(selected) or "생성 작업에 사용할 개인 구독을 선택하세요."

    def sync(self, _event=None):
        selected = self.book.select()
        if selected:
            self.heading.set(self.book.tab(selected, "text"))
            for page, button in self.nav_buttons.items():
                button.configure(
                    style="Active.Rail.TButton" if page == selected else "Rail.TButton"
                )

    def update_route(self):
        self.route.configure(text="로컬 판단" if self.desk.judge() == "laya" else "판단 API")

    def fit(self, event=None):
        width = event.width if event else self.outer.winfo_width()
        if width < 2:
            return
        compact = width < 930
        if compact == self.compact:
            return
        self.compact = compact
        if compact:
            self.rail.pack_forget()
            self.divider.pack_forget()
            self.book.configure(style="TNotebook")
            self.small_account.pack(side="right", padx=(8, 0))
        else:
            self.rail.pack(before=self.main, side="left", fill="y")
            self.divider.pack(before=self.main, side="left", fill="y")
            self.book.configure(style="Workspace.TNotebook")
            self.small_account.pack_forget()


def show_accounts(desk, provider=None):
    """Stage masked changes in a single window; an empty row preserves its existing key."""
    if desk.busy:
        desk.status.set("진행 중인 요청이 끝나면 계정 연결을 열 수 있습니다.")
        return None
    layout = desk.layout
    if layout.account_window is not None and layout.account_window.winfo_exists():
        layout.account_window.lift()
        return layout.account_window
    root = desk.root
    previous_grab = root.grab_current()
    parent = previous_grab.winfo_toplevel() if previous_grab is not None else root
    previous_focus = root.focus_get()
    win = layout.account_window = tk.Toplevel(parent)
    win.title("계정 연결")
    win.transient(parent)
    body = ttk.Frame(win, padding=16)
    body.pack(fill="both", expand=True)
    ttk.Label(body, text="계정 연결", style="Title.TLabel").pack(anchor="w")
    plan = ttk.Frame(body)
    plan.pack(fill="x", pady=(8, 8))
    plan_status = tk.StringVar(win, value=layout.plan_status())
    ttk.Label(plan, text="개인 구독", style="Summary.TLabel").grid(
        row=0, column=0, columnspan=3, sticky="w"
    )
    for col, (code, label) in enumerate(
        (
            ("chatgpt-plan", "ChatGPT 구독 연결"),
            ("google-plan", "Google AI 구독 연결"),
            ("claude-plan", "Claude Desktop 연결"),
        )
    ):
        ttk.Button(
            plan,
            text=label,
            name="connect_" + code.split("-")[0] + "_plan",
            command=(
                lambda p=code: (
                    layout.open_plan(win, plan_status)
                    if p == "chatgpt-plan"
                    else layout.open_subscription(win, p, plan_status)
                )
            ),
        ).grid(row=1, column=col, sticky="w", padx=(0, 5), pady=3)
    ttk.Label(plan, textvariable=plan_status, style="Hint.TLabel", wraplength=475).grid(
        row=2, column=0, columnspan=3, sticky="w"
    )
    ttk.Separator(body).pack(fill="x", pady=(0, 8))
    ttk.Label(body, text="개발자 API 키", style="Summary.TLabel").pack(anchor="w")
    ttk.Label(
        body,
        text="사용할 공급자의 키를 입력한 뒤 한 번에 저장하세요. 빈 칸은 기존 설정을 유지합니다.",
        style="Hint.TLabel",
        justify="left",
        wraplength=480,
    ).pack(anchor="w", pady=(4, 10))

    rows = ttk.Frame(body)
    rows.pack(fill="x")
    rows.columnconfigure(1, weight=1)
    notice = tk.StringVar(win)
    entries = {}
    services = [("jev", "Jev"), ("gemini", "Gemini"), ("openai", "OpenAI"), ("anthropic", "Claude")]
    if provider == "laya":
        services.append(("laya", "Laya · 로컬"))

    def paste(entry, name):
        # Read the OS clipboard only in a user-initiated paste handler.
        try:
            value = win.clipboard_get().strip()
        except tk.TclError:
            value = ""
        if not value or "\n" in value or "\r" in value:
            notice.set("키 한 개를 복사한 뒤 붙여넣기를 눌러 주세요.")
        else:
            entry.delete(0, "end")
            entry.insert(0, value)
            entry.icursor("end")
            notice.set(f"{name} 키를 붙여넣었습니다. 입력을 마치면 저장하세요.")
        entry.focus_set()
        return "break"

    for i, (code, name) in enumerate(services):
        ttk.Label(rows, text=name, style="Summary.TLabel").grid(row=i, column=0, sticky="w", pady=4)
        entry = ttk.Entry(rows, name=code + "_key", show="•", exportselection=False, width=22)
        entry.grid(row=i, column=1, sticky="ew", padx=(8, 4), pady=3)
        entries[code] = entry

        def paste_here(_event=None, e=entry, n=name):
            return paste(e, n)

        entry.bind("<<Paste>>", paste_here)
        entry.bind("<Control-v>", paste_here)
        if root.tk.call("tk", "windowingsystem") == "aqua":
            entry.bind("<Command-v>", paste_here)
        ttk.Button(rows, text="붙여넣기", name=code + "_paste", command=paste_here).grid(
            row=i, column=2, sticky="ew", padx=3
        )
        current = "키 설정됨" if desk.keys.get(code) or os.getenv(KEY[code]) else "키 미입력"
        ttk.Label(rows, text=current, style="Hint.TLabel").grid(row=i, column=3, padx=(5, 0))
    ttk.Label(body, textvariable=notice, style="Hint.TLabel", wraplength=480).pack(
        anchor="w", pady=(5, 0)
    )
    ttk.Label(
        body,
        text="각 공급자의 개발자 API 사용량으로 처리되며, 입력한 키는 앱을 종료하면 지워집니다.",
        style="Hint.TLabel",
        wraplength=480,
    ).pack(anchor="w", pady=(4, 8))

    def close():
        win.destroy()
        layout.account_window = None
        if previous_grab is not None and previous_grab.winfo_exists():
            previous_grab.grab_set()
        if previous_focus is not None and previous_focus.winfo_exists():
            previous_focus.focus_set()

    def save():
        changes = {}
        for code, entry in entries.items():
            value = entry.get().strip()
            if "\n" in value or "\r" in value:
                notice.set("한 입력 칸에는 한 줄의 키를 넣어 주세요.")
                entry.focus_set()
                return
            if value:
                changes[code] = value
        desk.keys.update(changes)
        desk.status.set(
            f"API 키 {len(changes)}개를 이번 실행에 저장했습니다."
            if changes
            else "기존 API 키 설정을 유지했습니다."
        )
        close()

    actions = ttk.Frame(body)
    actions.pack(fill="x")
    ttk.Button(
        actions, text="입력한 키 저장", name="save_keys", command=save, style="Primary.TButton"
    ).pack(side="right")
    ttk.Button(actions, text="취소", command=close).pack(side="right", padx=6)
    win.protocol("WM_DELETE_WINDOW", close)
    win.bind("<Escape>", lambda _e: close())
    win.grab_set()
    entries.get(provider, entries["jev"]).focus_set()
    return win
