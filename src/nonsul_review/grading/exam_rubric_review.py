"""Instructor approves fixed grade descriptions and points next to the original transcription."""

import tkinter as tk
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from .exam_rubric import ai_proposal, local_proposal, skeleton, verify_fixed
from .providers import GEN


def review_teacher_table(desk, paper_text, teacher_text, on_accept):
    if desk.busy:
        return
    if not paper_text.strip() or not teacher_text.strip():
        raise ValueError("문항 번호가 있는 시험 원문과 원본 채점기준을 먼저 입력하세요.")
    template = skeleton(paper_text)
    try:
        proposal = local_proposal(paper_text, teacher_text)
        note = "원본과 대조할 고정표를 준비했습니다. 각 항목의 배점과 총점을 확인하세요."
    except ValueError:
        proposal = template
        note = "원본을 보며 고정표를 입력하거나 ‘원문 배점 AI 정리’를 선택하세요. 누락된 배점은 강사가 직접 정합니다."

    win = tk.Toplevel(desk.root)
    win.title("원본 배점표 확인·적용")
    win.geometry("965x660")
    win.minsize(620, 450)
    win.transient(desk.root)
    # Do not take a grab: the credential dialog may need keyboard focus above this window.
    body = ttk.Frame(win, padding=12)
    body.pack(fill="both", expand=True)
    ttk.Label(body, text="원본 배점표 확인·적용", style="Summary.TLabel").pack(anchor="w")
    summary = tk.StringVar(value=note)
    ttk.Label(body, textvariable=summary, wraplength=570).pack(anchor="w", pady=(3, 7))
    footer = ttk.Frame(body)
    footer.pack(side="bottom", fill="x", pady=(6, 0))
    panes = ttk.Panedwindow(body, orient="vertical")
    panes.pack(fill="both", expand=True)

    def editor(label, value, readonly=False):
        frame = ttk.Frame(panes)
        panes.add(frame, weight=1)
        ttk.Label(frame, text=label).pack(anchor="w")
        box = ScrolledText(frame, height=7, width=38, wrap="word", undo=not readonly)
        box.pack(fill="both", expand=True)
        box.insert("1.0", value)
        if readonly:
            box.configure(state="disabled")
        return box

    editor("원본 채점기준", teacher_text, True)
    target = editor("채점에 적용할 고정표 · 직접 수정 가능", proposal)

    def request_proposal(plan=None):
        if desk.busy:
            return
        provider = "chatgpt-plan" if plan else desk.provider()
        route = (
            f"ChatGPT 구독 / {plan.model}" if plan else f"{provider} / {GEN[provider]} 개발자 API"
        )
        before = target.get("1.0", "end-1c")
        if not messagebox.askokcancel(
            "원문 배점 AI 정리",
            f"원본 배점 문구를 {route}에 보내 초안을 요청합니다(1회). "
            "현재 편집한 표는 응답이 도착하면 초안으로 교체됩니다. 배점·지침·누락을 대조한 뒤 적용하세요.",
            parent=win,
        ):
            return

        def propose():
            try:
                if plan:
                    return ai_proposal(paper_text, teacher_text, provider, generate_fn=plan), ""
                return ai_proposal(paper_text, teacher_text, provider), ""
            except ValueError as e:
                return None, str(e)

        def ready(result):
            if not win.winfo_exists():
                return
            value, error = result
            if error:
                summary.set("자동 정리를 적용할 수 없습니다. 표를 직접 수정하세요. " + error)
                return
            if target.get("1.0", "end-1c") != before:
                summary.set("응답을 기다리는 동안 표가 변경되어 수정을 유지했습니다.")
                return
            target.delete("1.0", "end")
            target.insert("1.0", value)
            summary.set(
                "초안에 등급별 원문 인용을 넣었습니다. 각 문항의 부분점수와 예외 규정을 확인하세요."
            )

        desk.start("원본 배점 AI 정리", None if plan else provider, propose, ready)

    def apply():
        if desk.busy:
            return
        try:
            candidate = verify_fixed(paper_text, teacher_text, target.get("1.0", "end-1c"))
        except (ValueError, TypeError) as error:
            summary.set("적용 전 수정할 항목이 있습니다. " + str(error))
            return
        if not messagebox.askyesno(
            "고정 배점표 확인",
            "모든 문항의 평가 내용·등급 점수·합계 및 예외 규정을 원본과 대조했습니까? "
            "승인한 표를 모든 학생에게 공통 적용합니다.",
            parent=win,
        ):
            return
        win.destroy()
        on_accept(candidate)

    def use_plan():
        from .chatgpt_plan_ui import with_chatgpt_plan

        with_chatgpt_plan(desk, win, request_proposal)

    ttk.Button(footer, text="ChatGPT 구독 정리", command=use_plan).pack(side="left")
    ttk.Button(footer, text="원문 배점 AI 정리", command=request_proposal).pack(side="left")
    ttk.Button(footer, text="취소", command=win.destroy).pack(side="right")
    ttk.Button(footer, text="확인한 고정표 적용", command=apply, style="Primary.TButton").pack(
        side="right", padx=5
    )
    return win
