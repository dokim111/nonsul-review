"""Choose an account channel, create an anonymous request, and apply a validated class result."""

from __future__ import annotations

import tkinter as tk
import webbrowser
from copy import deepcopy
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .common import write
from .subscription_grading import (
    PROVIDERS,
    RULES,
    format_subscription_request,
    import_subscription_response,
    parse_chat_json,
    pending_students,
    prepare_subscription_request,
    validate_subscription_request,
)

CHAT = {
    "chatgpt": "https://chatgpt.com/",
    "claude": "https://claude.ai/new",
    "gemini": "https://gemini.google.com/app",
}


def open_dialog(exam):
    exam.current()
    win = tk.Toplevel(exam.root)
    win.title("구독 채점")
    win.transient(exam.root)
    body = ttk.Frame(win, padding=14)
    body.pack(fill="both", expand=True)
    ttk.Label(body, text="구독 채점", style="Title.TLabel").pack(anchor="w")
    ttk.Label(
        body,
        text="고정 배점표로 현재 반 전체를 채점합니다. 학생 명단과 파일명은 보내지 않습니다. 답안·문제 본문에 남은 개인정보는 먼저 확인하세요.",
        wraplength=575,
    ).pack(anchor="w", pady=(3, 8))
    header = ttk.Frame(body)
    header.pack(fill="x")
    service = tk.StringVar(win, "ChatGPT")
    model = tk.StringVar(win)
    ttk.Label(header, text="서비스").pack(side="left")
    ttk.Combobox(
        header, textvariable=service, values=list(PROVIDERS.values()), state="readonly", width=10
    ).pack(side="left", padx=5)
    ttk.Label(header, text="공식 채팅에서 선택할 모델(선택)").pack(side="left", padx=(5, 0))
    ttk.Entry(header, textvariable=model, width=18).pack(side="left", padx=5)
    state = tk.StringVar(win)
    pending = getattr(exam, "_subscription_request", None)

    def provider():
        return next(key for key, label in PROVIDERS.items() if label == service.get())

    def remember(packet):
        nonlocal pending
        pending = exam._subscription_request = packet
        service.set(PROVIDERS[packet["service"]])
        model.set(packet["requested_model"])
        state.set(
            f"현재 요청  {PROVIDERS[packet['service']]} · {len(packet['students'])}명 · {packet['run_id'][:12]}"
        )

    def attempt(function):
        def invoke():
            try:
                return function()
            except (OSError, ValueError, KeyError, TypeError) as exc:
                messagebox.showerror("구독 채점", str(exc), parent=win)

        return invoke

    def create():
        exam.current()
        packet = prepare_subscription_request(exam.exams, provider(), model.get().strip())
        name = filedialog.asksaveasfilename(
            parent=win,
            defaultextension=".json",
            filetypes=[("JSON", "*.json")],
            initialfile=f"grading-request-{packet['run_id'][:8]}.json",
        )
        if name:
            write(name, format_subscription_request(packet))
            remember(packet)

    def load_request():
        path = filedialog.askopenfilename(
            parent=win, title="원래 저장한 요청 JSON 열기", filetypes=[("JSON", "*.json")]
        )
        if path:
            req = parse_chat_json(Path(path).read_text("utf-8-sig"))
            exam.current()
            validate_subscription_request(exam.exams, req)
            remember(req)

    def apply(results):
        if any(name in exam.results or exam.edits.get(name) for name in results):
            if not messagebox.askyesno(
                "기존 점수·수정 내역",
                "이번 반의 기존 점수와 수정 내역을 새 구독 채점 제안으로 교체할까요?",
                parent=win if win.winfo_exists() else exam.root,
            ):
                return
        exam.results.update(results)
        for name in results:
            exam.edits.pop(name, None)
        exam.draw_scores()
        exam.phase.select(2)
        exam.desk.status.set(
            f"구독 채점 {len(results)}명 · 확률 미제공 · 근거 확인 후 강사 확정하세요."
        )
        if win.winfo_exists():
            win.destroy()

    ttk.Label(body, text="공식 채팅에서 진행", style="Summary.TLabel").pack(
        anchor="w", pady=(12, 2)
    )
    ttk.Label(
        body,
        text="① 요청을 저장하고 선택한 서비스에 로그인하세요. ② 새 채팅에 파일을 첨부하고 “파일 안의 지시에 따라 JSON으로 답해 줘”라고 보내세요. ③ 받은 JSON을 아래에 붙여넣거나 파일로 여세요.",
        wraplength=575,
    ).pack(anchor="w")
    actions = ttk.Frame(body)
    actions.pack(anchor="w", pady=4)
    ttk.Button(
        actions, text="요청 JSON 저장", command=attempt(create), style="Primary.TButton"
    ).pack(side="left")
    ttk.Button(
        actions, text="공식 채팅 열기", command=lambda: webbrowser.open(CHAT[provider()])
    ).pack(side="left", padx=4)
    ttk.Button(actions, text="기존 요청 열기", command=attempt(load_request)).pack(side="left")
    ttk.Label(body, textvariable=state, style="Hint.TLabel").pack(anchor="w", pady=2)
    if pending is not None:
        remember(pending)
    else:
        state.set("원래 요청 파일은 응답을 적용할 때까지 보관하세요.")
    reply = tk.Text(body, width=64, height=5, wrap="word")
    reply.pack(fill="both", expand=True)

    def import_reply(file=False):
        if pending is None:
            load_request()
        if pending is None:
            return
        exam.current()
        if file:
            name = filedialog.askopenfilename(
                parent=win,
                title="채팅에서 받은 응답 열기",
                filetypes=[("JSON 혹은 텍스트", "*.json *.txt *.md"), ("모든 파일", "*")],
            )
            if not name:
                return
            text = Path(name).read_text("utf-8-sig")
        else:
            text = reply.get("1.0", "end-1c")
        apply(import_subscription_response(exam.exams, pending, text))

    bar = ttk.Frame(body)
    bar.pack(anchor="w", pady=4)
    ttk.Button(bar, text="붙여넣은 응답 적용", command=attempt(import_reply)).pack(side="left")
    ttk.Button(bar, text="응답 파일 열고 적용", command=attempt(lambda: import_reply(True))).pack(
        side="left", padx=4
    )

    running = False
    stopping = False
    regrade = tk.BooleanVar(win, False)
    progress = tk.StringVar(win, "기본으로 미채점 학생과 요청 오류가 있는 학생만 선택합니다.")

    def announce(text):
        exam.desk.status.set(text)
        if win.winfo_exists():
            progress.set(text)

    def stop():
        nonlocal stopping
        if running:
            stopping = True
            announce("현재 학생의 응답을 받은 뒤 멈춥니다.")

    def close():
        stop()
        win.destroy()

    win.protocol("WM_DELETE_WINDOW", close)

    def direct():
        from .chatgpt_plan_ui import with_chatgpt_plan

        if exam.desk.busy or running:
            raise ValueError("진행 중인 작업을 먼저 마쳐 주세요.")
        exam.current()
        names = pending_students(exam.exams, exam.results, exam.edits, regrade=regrade.get())
        if not names:
            announce("채점할 학생이 없습니다. 미확정 결과를 다시 채점하려면 해당 옵션을 켜세요.")
            return
        planned = deepcopy({n: exam.exams[n] for n in names})
        roster = tuple(exam.exams)
        prior = {n: deepcopy((exam.results.get(n), exam.edits.get(n))) for n in names}
        # Complete preflight before the first student can consume an allowance.
        prepare_subscription_request(planned, "chatgpt", roster_names=roster)

        def connected(generate):
            nonlocal running, stopping
            model_name = generate.model
            if not messagebox.askokcancel(
                "ChatGPT 구독 채점",
                f"{model_name} · 대상 {len(names)}명 · 최대 {len(names)}회 요청\n"
                "학생마다 답안과 공통 문제·기준을 한 번씩 보냅니다. 미확정 기존 결과를 다시 채점하면 새 제안으로 교체합니다. 시작할까요?",
                parent=win,
            ):
                return
            running, stopping = True, False
            stop_button.configure(state="normal")

            def finish(text):
                nonlocal running
                running = False
                if win.winfo_exists():
                    stop_button.configure(state="disabled")
                announce(text)

            def unchanged(name):
                try:
                    exam.current()
                except ValueError:
                    return False
                return (
                    tuple(exam.exams) == roster
                    and exam.exams[name] == planned[name]
                    and (exam.results.get(name), exam.edits.get(name)) == prior[name]
                )

            def next_student(index):
                if index == len(names) or stopping:
                    finish(
                        f"구독 채점 {index}/{len(names)}명 반영 · 시험 결과에서 확인하고 JSON으로 저장하세요."
                    )
                    if index and not stopping:
                        exam.phase.select(2)
                        if win.winfo_exists():
                            win.destroy()
                    return
                name = names[index]
                if not unchanged(name):
                    finish(
                        f"시험 또는 검수 내역이 바뀌어 중단했습니다. 앞서 반영한 {index}명 결과는 유지합니다."
                    )
                    return
                subset = {name: planned[name]}
                packet = prepare_subscription_request(
                    subset, "chatgpt", model_name, roster_names=roster
                )
                label = f"ChatGPT 구독 채점 {index + 1}/{len(names)}명"
                announce(label)

                def work():
                    try:
                        raw, metadata = generate("chatgpt-plan", RULES, packet)
                        output = import_subscription_response(
                            subset, packet, raw, sdk_metadata=metadata, roster_names=roster
                        )
                        return output[name], None
                    except Exception as exc:
                        # Return through the ordinary callback; never retry or bill another channel.
                        return None, str(exc)

                def ready(outcome):
                    result, error = outcome
                    if error is not None:
                        finish(
                            f"구독 채점 {index}/{len(names)}명 반영 · {name}에서 중단했습니다. {error}"
                        )
                        return
                    if not unchanged(name):
                        finish(
                            f"시험 또는 검수 내역이 바뀌어 중단했습니다. 앞서 반영한 {index}명 결과는 유지합니다."
                        )
                        return
                    exam.results[name] = result
                    exam.edits.pop(name, None)
                    exam.draw_scores()
                    next_student(index + 1)

                exam.desk.start(label, None, work, ready)

            next_student(0)

        with_chatgpt_plan(exam.desk, win, connected)

    ttk.Separator(body).pack(fill="x", pady=7)
    ttk.Label(
        body,
        text="ChatGPT 계정 연결 후 학생별로 실행합니다. 모델은 연결 화면에서 선택하세요.",
        wraplength=575,
    ).pack(anchor="w")
    ttk.Checkbutton(body, text="미확정 기존 결과도 다시 채점", variable=regrade).pack(anchor="w")
    buttons = ttk.Frame(body)
    buttons.pack(anchor="w", pady=(5, 0))
    ttk.Button(buttons, text="ChatGPT 구독으로 직접 실행", command=attempt(direct)).pack(
        side="left"
    )
    stop_button = ttk.Button(buttons, text="현재 학생 후 중단", state="disabled", command=stop)
    stop_button.pack(side="left", padx=4)
    ttk.Label(body, textvariable=progress, wraplength=575, style="Hint.TLabel").pack(anchor="w")
    return win
