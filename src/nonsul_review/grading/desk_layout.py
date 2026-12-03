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
    for path in ICONS[name]:
        draw.line([(x * 4, y * 4) for x, y in path], fill=ACCENT, width=5, joint="curve")
    size = max(15, round(root.winfo_fpixels("0.15i")))
    return ImageTk.PhotoImage(image.resize((size, size), Image.Resampling.LANCZOS), master=root)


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
    style.configure("TNotebook", borderwidth=0, tabmargins=(0, 0, 0, 6))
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

        ttk.Label(self.rail, text="서술형 채점실", style="Brand.TLabel").pack(anchor="w", padx=8)
        self.navigation = ttk.Frame(self.rail, style="Rail.TFrame")
        self.navigation.pack(fill="x", pady=(26, 0))
        self.icons = {name: nav_icon(root, name) for name in ICONS}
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
        self.small_account = ttk.Button(self.top, text="계정 연결", command=desk.accounts)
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


def show_accounts(desk):
    if desk.busy:
        desk.status.set("진행 중인 요청이 끝나면 계정 연결을 열 수 있습니다.")
        return
    layout = desk.layout
    if layout.account_window is not None and layout.account_window.winfo_exists():
        layout.account_window.lift()
        return
    parent = desk.root
    win = layout.account_window = tk.Toplevel(parent)
    win.title("계정 연결")
    win.transient(parent)
    win.resizable(False, False)
    body = ttk.Frame(win, padding=20)
    body.pack(fill="both", expand=True)
    ttk.Label(body, text="계정 연결", style="Title.TLabel").pack(anchor="w")
    ttk.Label(
        body,
        text="개발자 API 키로 연결합니다. 호출은 해당 공급자의 API 사용량에 반영됩니다.\n이 창에 입력한 키는 앱을 종료하면 지워집니다.",
        style="Hint.TLabel",
        justify="left",
    ).pack(anchor="w", pady=(4, 10))
    rows = ttk.Frame(body)
    rows.pack(fill="x")
    rows.grid_columnconfigure(0, weight=1)
    for i, (provider, name, role) in enumerate(
        [
            ("jev", "Jev", "채점 판단"),
            ("gemini", "Gemini", "채점 판단 · 생성"),
            ("openai", "OpenAI", "채점 판단 · 생성"),
            ("anthropic", "Claude", "루브릭 · 피드백 생성"),
        ]
    ):
        ttk.Label(rows, text=name, style="Summary.TLabel").grid(row=i, column=0, sticky="w", pady=4)
        ttk.Label(rows, text=role, style="Hint.TLabel").grid(row=i, column=1, sticky="w", padx=12)
        state = tk.StringVar(win)
        ttk.Label(rows, textvariable=state).grid(row=i, column=2, sticky="w", padx=(0, 10))

        def refresh(p=provider, s=state):
            s.set("키 설정됨" if desk.keys.get(p) or os.getenv(KEY[p]) else "키 미입력")

        def edit(p=provider, update=refresh):
            desk.set_key(p, parent=win)
            update()

        refresh()
        ttk.Button(rows, text="키 입력", command=edit).grid(row=i, column=3, sticky="e", pady=2)
    ttk.Button(body, text="닫기", command=win.destroy).pack(anchor="e", pady=(14, 0))
    win.bind("<Escape>", lambda _e: win.destroy())
    win.grab_set()
