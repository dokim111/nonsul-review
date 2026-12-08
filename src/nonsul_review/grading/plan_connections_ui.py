"""Connect official user accounts and hand a grading session to Claude Desktop."""

import subprocess
import tkinter as tk
import webbrowser
from tkinter import messagebox, ttk

from . import plan_connections as settings
from .generation_preferences import CLAUDE_MODEL, CLAUDE_PLAN_MODELS

LABELS = {"chatgpt-plan": "ChatGPT", "google-plan": "Google AI", "claude-plan": "Claude Desktop"}


def connected_plan(desk, provider):
    if provider == "chatgpt-plan":
        from .chatgpt_plan import PlanGenerator

        session = getattr(desk, "chatgpt_plan_session", None)
        model = getattr(desk, "chatgpt_plan_model", None)
        if session and session.access and model in session.catalog:
            return PlanGenerator(session, model)
        return None
    if provider == "google-plan":
        from .google_plan import GoogleGenerator

        session = getattr(desk, "google_plan_session", None)
        model = getattr(desk, "google_plan_model", None)
        if session and session.connected and model in session.catalog:
            return GoogleGenerator(session, model)
        return None
    if provider == "claude-plan":
        session = getattr(desk, "claude_plan_session", None)
        return session.generator() if session and not session.closed else None
    raise ValueError("사용할 개인 구독을 선택하세요.")


def connect_plan(desk, parent, provider, on_ready):
    if desk.busy:
        desk.status.set("진행 중인 작업이 끝난 뒤 계정을 연결하세요.")
        return None
    if provider == "chatgpt-plan":
        from .chatgpt_plan_ui import with_chatgpt_plan

        return with_chatgpt_plan(desk, parent, on_ready)
    if provider == "google-plan":
        return _google(desk, parent, on_ready)
    if provider == "claude-plan":
        return _claude(desk, parent, on_ready)
    raise ValueError("사용할 개인 구독을 선택하세요.")


def _window(parent, title):
    previous = parent.grab_current()
    win = tk.Toplevel(parent)
    win.title(title)
    win.transient(parent)
    body = ttk.Frame(win, padding=16)
    body.pack(fill="both", expand=True)
    ttk.Label(body, text=title, style="Summary.TLabel").pack(anchor="w")

    def close():
        win.destroy()
        if previous and previous.winfo_exists():
            previous.grab_set()

    win.protocol("WM_DELETE_WINDOW", close)
    win.grab_set()
    return win, body, close


def _explain(body, message):
    ttk.Label(body, text=message, wraplength=436, justify="left").pack(anchor="w", pady=(4, 8))


def _google(desk, parent, on_ready):
    from .google_plan import GoogleGenerator, GoogleSession, discover

    win, body, close = _window(parent, "Google AI 구독 연결")
    _explain(
        body,
        "공식 Antigravity가 개인 Google 계정을 확인합니다. 로그인한 뒤 사용할 모델을 고르세요.",
    )
    session = [getattr(desk, "google_plan_session", None)]
    notice = tk.StringVar(win)
    model = tk.StringVar(win)
    catalog = {}

    def ready_models(active):
        session[0] = active
        desk.google_plan_session = active
        catalog.clear()
        catalog.update(
            {
                f"{label} · {id_}" if label and label != id_ else id_: id_
                for id_, label in active.catalog.items()
            }
        )
        picker.configure(values=list(catalog))
        preferred = getattr(desk, "google_plan_model", "")
        choices = list(catalog.values())
        if preferred not in choices:
            preferred = next((v for k, v in catalog.items() if "neon" in k.lower()), active.current)
        first = next((k for k, v in catalog.items() if v == preferred), next(iter(catalog), ""))
        model.set(first)
        image = "이미지·텍스트" if active.supports_images else "텍스트"
        notice.set(f"연결됨 · {image} 지원 · 모델 {len(catalog)}개")
        apply.configure(state="normal" if first else "disabled")

    def go():
        if desk.busy:
            return
        if not discover():
            messagebox.showinfo(
                "Google AI 구독 연결", "먼저 아래의 Google CLI 설치를 누르세요.", parent=win
            )
            return
        notice.set("공식 로그인 창을 확인하세요. 가입 계정의 모델 목록을 확인하고 있습니다.")

        def work():
            fresh = GoogleSession()
            try:
                fresh.connect()
                return fresh, ""
            except Exception as e:
                fresh.close()
                return None, str(e)

        def finish(pair):
            active, error = pair
            if not win.winfo_exists():
                if active:
                    active.close()
                return
            if error or not active:
                notice.set(error or "공식 로그인 결과를 확인할 수 없습니다.")
                return
            old = session[0]
            if old is not None and old is not active:
                old.close()
            ready_models(active)

        desk.start("Google AI 개인 계정 연결", None, work, finish)

    def install():
        if desk.busy:
            return
        try:
            _, loc = settings.agy_target()
        except ValueError as e:
            notice.set(str(e))
            return
        if not messagebox.askokcancel(
            "Google CLI 설치",
            f"Google 공식 배포 서버에서 Antigravity CLI를 내려받아 검증한 뒤 다음 위치에 설치할까요?\n\n{loc}",
            parent=win,
        ):
            return
        notice.set("Google 공식 CLI를 내려받아 SHA-512를 확인하고 있습니다.")

        def work():
            try:
                settings.install_google_cli()
                return "설치 완료 · Google 로그인·모델 조회를 누르세요."
            except (OSError, ValueError, KeyError, TypeError) as e:
                return "설치하지 못했습니다. " + str(e)

        desk.start(
            "Google CLI 설치",
            None,
            work,
            lambda value: notice.set(value) if win.winfo_exists() else None,
        )

    def use():
        active = session[0]
        choice = catalog.get(model.get())
        if active is None or not active.connected or not choice:
            notice.set("Google 로그인과 모델 선택을 먼저 완료하세요.")
            return
        desk.google_plan_session, desk.google_plan_model = active, choice
        gen = GoogleGenerator(active, choice)
        close()
        desk.status.set("Google AI 구독 · " + choice)
        on_ready(gen)

    row = ttk.Frame(body)
    row.pack(fill="x", pady=(2, 4))
    ttk.Button(row, text="Google CLI 설치", name="install_google_cli", command=install).pack(
        side="left"
    )
    ttk.Button(row, text="Google 로그인·모델 조회", name="login_google_plan", command=go).pack(
        side="left", padx=4
    )
    ttk.Button(
        row, text="공식 다운로드", command=lambda: webbrowser.open(settings.GOOGLE_DOWNLOAD)
    ).pack(side="left")
    ttk.Label(body, text="이 계정에서 사용할 모델").pack(anchor="w", pady=(5, 2))
    picker = ttk.Combobox(
        body, textvariable=model, state="readonly", width=47, name="google_plan_models"
    )
    picker.pack(fill="x")
    ttk.Label(body, textvariable=notice, wraplength=430, style="Hint.TLabel").pack(
        anchor="w", pady=6
    )
    row = ttk.Frame(body)
    row.pack(fill="x")
    apply = ttk.Button(
        row,
        text="선택한 모델 사용",
        name="apply_google_plan",
        command=use,
        style="Primary.TButton",
        state="disabled",
    )
    apply.pack(side="right")
    ttk.Button(row, text="닫기", command=close).pack(side="right", padx=4)
    if session[0] and session[0].connected:
        ready_models(session[0])
    else:
        notice.set(
            "공식 CLI가 있습니다. 로그인·모델 조회를 누르세요."
            if discover()
            else "처음 사용하는 경우 Google CLI를 설치하세요."
        )
    return win


def _launch_claude(parent):
    try:
        settings.open_claude_desktop()
    except (OSError, ValueError, subprocess.SubprocessError):
        if messagebox.askokcancel(
            "Claude Desktop 열기",
            "Claude Desktop을 열 수 없습니다. 공식 다운로드 페이지를 열까요?",
            parent=parent,
        ):
            webbrowser.open(settings.CLAUDE_DOWNLOAD)


def _claude(desk, parent, on_ready):
    from .claude_host import ClaudeHostSession

    win, body, close = _window(parent, "Claude Desktop 구독 연결")
    _explain(
        body,
        "공식 Claude Desktop에 채점실 도구를 등록합니다. 실행할 때 Claude 대화에서 한 회차의 작업을 시작하면 결과가 자동으로 채점실에 돌아옵니다.",
    )
    selected = getattr(desk, "claude_plan_model", CLAUDE_MODEL)
    label = next((k for k, v in CLAUDE_PLAN_MODELS.items() if v == selected), CLAUDE_MODEL)
    preferred = tk.StringVar(win, label)
    ttk.Label(body, text="Claude 대화에서 사용할 모델").pack(anchor="w")
    ttk.Combobox(
        body,
        name="claude_model",
        textvariable=preferred,
        state="readonly",
        values=tuple(CLAUDE_PLAN_MODELS),
    ).pack(fill="x")
    _explain(
        body,
        "기본 선택은 Opus 5.5입니다. 공식 Claude Desktop 대화의 모델 메뉴에서 직접 선택하세요. 채점실은 실제 응답 모델 ID를 확인할 수 없습니다.",
    )
    notice = tk.StringVar(win)

    def read():
        path = settings.claude_config_path()
        entry = settings.claude_server_entry()
        raw, data = settings.read_claude_config(path)
        return path, entry, raw, data.get("mcpServers", {}).get(settings.SERVER)

    def refresh():
        try:
            path, entry, _, old = read()
            ok = old == entry
            notice.set(
                "도구 등록됨 · Claude Desktop에서 채점실 도구를 사용할 수 있는지 확인하세요."
                if ok
                else f"등록할 설정 파일 · {path}"
            )
        except (OSError, ValueError) as e:
            ok = False
            notice.set(str(e))
        apply.configure(state="normal" if ok else "disabled")
        return ok

    def register():
        try:
            path, entry, original, old = read()
            if old == entry:
                refresh()
                return
            prompt = "Claude Desktop의 로컬 도구 목록에 채점실을 추가할까요?"
            if old is not None:
                prompt = "기존 nonsul-grader 도구의 실행 경로를 현재 채점실로 바꿀까요?"
            if not messagebox.askokcancel(
                "Claude 도구 등록",
                prompt
                + "\n\n"
                + str(path)
                + "\n실행 파일 · "
                + entry["command"]
                + (
                    "\n기존 설정 파일의 백업을 같은 폴더에 남깁니다."
                    if original is not None
                    else ""
                ),
                parent=win,
            ):
                return
            backup = settings.install_claude_server(path, entry, previous=original)
            if refresh():
                notice.set(
                    "등록했습니다. Claude Desktop을 완전히 종료한 뒤 다시 여세요."
                    + (f" 백업 · {backup.name}" if backup else "")
                )
        except (OSError, ValueError) as e:
            notice.set("설정을 적용할 수 없습니다. " + str(e))

    def use():
        if not refresh():
            return
        try:
            active = getattr(desk, "claude_plan_session", None)
            if active is None or active.closed:
                active = ClaudeHostSession()
            active.preferred_model = desk.claude_plan_model = CLAUDE_PLAN_MODELS[preferred.get()]
            desk.claude_plan_session = active
            gen = active.generator()
        except (OSError, ValueError) as e:
            notice.set(str(e))
            return
        close()
        desk.status.set("Claude Desktop 도구 등록 · 회차 시작은 공식 대화에서 진행합니다.")
        on_ready(gen)

    row = ttk.Frame(body)
    row.pack(fill="x", pady=(4, 5))
    ttk.Button(row, text="채점실 도구 등록", name="register_claude_tool", command=register).pack(
        side="left"
    )
    ttk.Button(row, text="Claude Desktop 열기", command=lambda: _launch_claude(win)).pack(
        side="left", padx=5
    )
    ttk.Button(
        row, text="공식 다운로드", command=lambda: webbrowser.open(settings.CLAUDE_DOWNLOAD)
    ).pack(side="left")
    ttk.Label(body, textvariable=notice, style="Hint.TLabel", wraplength=435).pack(
        anchor="w", pady=7
    )
    row = ttk.Frame(body)
    row.pack(fill="x")
    apply = ttk.Button(
        row, text="이 연결 사용", name="apply_claude_plan", command=use, style="Primary.TButton"
    )
    apply.pack(side="right")
    ttk.Button(row, text="닫기", command=close).pack(side="right", padx=4)
    refresh()
    return win


def copy_prompt(widget, prompt):
    widget.clipboard_clear()
    widget.clipboard_append(prompt)


def show_claude_handoff(desk, parent, session):
    """A modeless window leaves the running exam's progress/cancel controls accessible."""
    old = getattr(desk, "claude_handoff", None)
    if session.closed:
        if old and old[0] is session and old[1].winfo_exists():
            old[1].destroy()
        return None
    if old and old[0] is session and old[1].winfo_exists():
        old[1].deiconify()
        old[1].lift()
        return old[1]
    if old and old[1].winfo_exists():
        old[1].destroy()
    win = tk.Toplevel(parent)
    win.title("Claude에서 이 회차 시작")
    win.transient(parent)
    body = ttk.Frame(win, padding=16)
    body.pack(fill="both", expand=True)
    ttk.Label(body, text="Claude에서 이 회차 시작", style="Summary.TLabel").pack(anchor="w")
    _explain(
        body,
        f"공식 Claude Desktop에서 먼저 모델을 선택하세요 · {getattr(session, 'preferred_model', CLAUDE_MODEL)}. "
        "그 계정에서 제공되는 모델을 선택한 뒤 시작 문구를 보내고 채점실 도구를 허용하세요. 이 창을 닫아도 작업은 계속됩니다.",
    )
    text = tk.Text(body, width=54, height=5, wrap="word", relief="solid", borderwidth=1)
    text.insert("1.0", session.prompt)
    text.configure(state="disabled")
    text.pack(fill="both", expand=True)
    hint = tk.StringVar(win)
    ttk.Label(body, textvariable=hint, style="Hint.TLabel").pack(anchor="w", pady=4)

    def copy():
        if session.closed:
            hint.set("종료한 회차입니다. 다음 실행에서 새 문구를 사용하세요.")
            return
        copy_prompt(win, session.prompt)
        hint.set("복사했습니다. Claude Desktop 새 대화에 붙여넣으세요.")

    row = ttk.Frame(body)
    row.pack(fill="x")
    ttk.Button(
        row, text="시작 문구 복사", name="copy_start", command=copy, style="Primary.TButton"
    ).pack(side="left")
    ttk.Button(row, text="Claude Desktop 열기", command=lambda: _launch_claude(win)).pack(
        side="left", padx=5
    )
    ttk.Button(row, text="닫기", command=win.destroy).pack(side="right")
    desk.claude_handoff = (session, win)
    return win
