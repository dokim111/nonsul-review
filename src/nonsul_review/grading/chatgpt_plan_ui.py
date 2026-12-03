"""Explicit local-account and plan-model selection; no billable inference on sign-in."""

import sqlite3
import tkinter as tk
import webbrowser
from threading import Event
from tkinter import messagebox, ttk

from .chatgpt_auth import ConsentNeeded, PlanError, RetryRegistration, login, registrations
from .chatgpt_plan import PlanGenerator, models
from .generation_preferences import SOL_MODEL


def with_chatgpt_plan(desk, parent, on_ready):
    if desk.busy:
        return
    current = getattr(desk, "chatgpt_plan_session", None)
    if current is not None and not current.access:
        current = None
    sessions = getattr(desk, "chatgpt_plan_sessions", {})
    desk.chatgpt_plan_sessions = sessions
    try:
        config, host, rows = registrations()
    except (OSError, sqlite3.Error):
        messagebox.showerror(
            "ChatGPT 구독 연결",
            "이 장치의 등록 정보를 열 수 없습니다. 개인 폴더의 쓰기 권한을 확인하세요.",
            parent=parent,
        )
        return
    previous = parent.grab_current()
    win = tk.Toplevel(parent)
    win.title("ChatGPT 구독 연결")
    win.transient(parent)
    win.resizable(True, False)
    body = ttk.Frame(win, padding=15)
    body.pack(fill="both", expand=True)
    ttk.Label(body, text="ChatGPT 구독 연결", style="Summary.TLabel").pack(anchor="w")
    ttk.Label(
        body,
        text="개인 계정의 구독 한도를 사용합니다. 로그인은 기본 브라우저에서 진행하며 인증은 이 앱을 닫을 때까지 유지됩니다.",
        wraplength=400,
    ).pack(anchor="w", pady=(5, 8))
    ttk.Label(body, text="ChatGPT 계정·워크스페이스").pack(anchor="w")
    profile_var = tk.StringVar(win)
    accounts = ttk.Combobox(body, state="readonly", textvariable=profile_var, width=45)
    accounts.pack(fill="x", pady=(2, 5))
    account_map = {}
    model_var = tk.StringVar(win)
    model_box = ttk.Combobox(body, state="readonly", textvariable=model_var, width=45)
    model_map = {}
    notice = tk.StringVar(win)
    stop = Event()
    preferred_models = getattr(desk, "chatgpt_model_by_client", {})
    desk.chatgpt_model_by_client = preferred_models
    if current and getattr(desk, "chatgpt_plan_model", None):
        preferred_models[current.client] = desk.chatgpt_plan_model
    selected = [current]
    pending = [None]

    def reload_profiles(client_id=None, rows=None):
        if rows is None:
            try:
                _, _, rows = registrations(config.parent)
            except (OSError, sqlite3.Error):
                notice.set("이 장치의 등록 내역을 새로 읽을 수 없습니다.")
                return
        account_map.clear()
        for client, sub, label in rows:
            short = f"{label} · {client[-8:]}"
            account_map[short if short not in account_map else f"{label} · {client}"] = (
                client,
                sub,
                label,
            )
        account_map["새 계정 또는 워크스페이스"] = None
        accounts.configure(values=list(account_map))
        label = next((k for k, v in account_map.items() if v and v[0] == client_id), None)
        accounts.set(label or (next(iter(account_map)) if rows else "새 계정 또는 워크스페이스"))

    def fill_catalog(session):
        selected[0] = session
        model_map.clear()
        model_map.update({f"{name} · {slug}": slug for slug, name in session.catalog.items()})
        model_box.configure(values=list(model_map))
        preferred = preferred_models.get(session.client, SOL_MODEL)
        slug = preferred if preferred in session.catalog else None
        model_var.set(next((k for k, v in model_map.items() if v == slug), ""))
        notice.set(
            "연결됨 · 전사·생성 권장 모델은 GPT-6.2 Sol입니다. 사용할 모델을 확인하세요."
            if slug
            else "추천 모델 또는 이전 선택이 계정 목록에 없습니다. 사용할 모델을 직접 선택하세요."
        )

    def choose(_event=None):
        if _event is not None:
            pending[0] = None
        profile = account_map.get(profile_var.get())
        consent_button.configure(state="normal" if profile else "disabled")
        active = sessions.get(profile[0]) if profile else None
        if active and active.access and active.catalog:
            fill_catalog(active)
        else:
            selected[0] = None
            model_map.clear()
            model_var.set("")
            model_box.configure(values=())
            notice.set("브라우저에서 계정을 연결하세요.")

    def connect(consent=False):
        if desk.busy:
            return
        profile = account_map.get(profile_var.get())
        pending_client = pending[0]
        notice.set("브라우저에서 로그인한 뒤 채점실로 돌아오세요.")

        def work():
            try:
                session = login(
                    config,
                    host,
                    profile,
                    cancel=stop,
                    pending_client=pending_client,
                    prompt_consent=consent,
                )
                models(session)
                return session, ""
            except PlanError as error:
                return None, error
            except (OSError, sqlite3.Error):
                return None, "계정 연결을 완료할 수 없습니다."

        def ready(result):
            if not win.winfo_exists():
                return
            session, error = result
            if error:
                if isinstance(error, RetryRegistration):
                    pending[0] = error.client
                if isinstance(error, ConsentNeeded):
                    pending[0] = None
                    reload_profiles(error.client)
                    choose()
                notice.set(str(error))
                return
            old = sessions.get(session.client)
            if old:
                # Reauthentication supersedes bindings for the prior session on this host.
                old.clear()
            sessions[session.client] = session
            pending[0] = None
            reload_profiles(session.client)
            fill_catalog(session)

        desk.start("ChatGPT 브라우저 연결", None, work, ready)

    def signout():
        session = selected[0]
        if not session or desk.busy:
            return
        if getattr(desk, "chatgpt_plan_session", None) is session:
            desk.chatgpt_plan_session = None
            desk.chatgpt_plan_model = ""
        sessions.pop(session.client, None)
        choose()

        def work():
            try:
                session.disconnect()
                return "구독 연결을 해제했습니다."
            except PlanError:
                return "현재 앱에서 해제했습니다. 원격 연결은 ChatGPT 설정에서 확인하세요."

        desk.start(
            "ChatGPT 연결 해제",
            None,
            work,
            lambda msg: notice.set(msg) if win.winfo_exists() else None,
        )

    def close():
        stop.set()
        win.destroy()
        if previous and previous.winfo_exists():
            previous.grab_set()

    def apply():
        session = selected[0]
        slug = model_map.get(model_var.get())
        if desk.busy or not session or not slug:
            return
        call = PlanGenerator(session, slug)
        desk.chatgpt_plan_session = session
        desk.chatgpt_plan_model = preferred_models[session.client] = slug
        close()
        desk.status.set(f"ChatGPT 구독 연결 · {slug}")
        on_ready(call)

    accounts.bind("<<ComboboxSelected>>", choose)
    buttons = ttk.Frame(body)
    buttons.pack(fill="x")
    ttk.Button(buttons, text="Continue with ChatGPT", command=connect).pack(side="left")
    consent_button = ttk.Button(buttons, text="구독 권한 다시 승인", command=lambda: connect(True))
    consent_button.pack(side="left", padx=3)
    ttk.Button(buttons, text="연결 해제", command=signout).pack(side="left", padx=5)
    ttk.Label(body, text="이 계정에서 사용 가능한 모델").pack(anchor="w", pady=(11, 2))
    model_box.pack(fill="x")
    ttk.Label(body, textvariable=notice, wraplength=400).pack(anchor="w", pady=7)
    buttons = ttk.Frame(body)
    buttons.pack(fill="x")
    ttk.Button(
        buttons,
        text="구독 사용량 관리",
        command=lambda: webbrowser.open("https://chatgpt.com/settings/usage"),
    ).pack(side="left")
    ttk.Button(buttons, text="닫기", command=close).pack(side="right", padx=4)
    ttk.Button(buttons, text="선택한 모델 사용", command=apply, style="Primary.TButton").pack(
        side="right"
    )
    reload_profiles(current.client if current else None, rows)
    choose()
    win.protocol("WM_DELETE_WINDOW", close)
    win.grab_set()
    return win
