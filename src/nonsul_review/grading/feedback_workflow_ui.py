"""Teacher selection and return of cited feedback for one frozen answer."""

import re
import tkinter as tk
from copy import deepcopy
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText
from uuid import uuid4

from .common import digest
from .feedback_return import (
    adopted_student_text,
    approval_id,
    load_versions,
    save_student_file,
    student_filename,
    student_text,
)
from .feedback_workflow import (
    FAMILIES,
    is_offline_example,
    new_workflow,
    run_stage,
    validate_workflow,
)
from .generation_preferences import ASTRA_MODEL, CLAUDE_MODEL, CLAUDE_PLAN_MODELS, FABLE_MODEL
from .plan_connections_ui import connected_plan
from .providers import GEN
from .readable_math import readable_math
from .review_time_ui import ReviewTimeBar
from .single_generation_ui import SingleGeneration

ROUTES = {
    "ChatGPT 개인 구독": "chatgpt-plan",
    "Claude Desktop 개인 구독": "claude-plan",
    "Google AI 개인 구독": "google-plan",
    "OpenAI API": "openai",
    "Anthropic API": "anthropic",
    "Gemini API": "gemini",
}
STEPS = {1: "단독 초안", 2: "교차 검토", 3: "추가 검토"}
ACTIONS = {"draft": "새 초안", "keep": "이전 문안 유지", "revise": "수정 제안"}


def preferred_provider(stages):
    if not stages:
        return "claude-plan"
    first = stages[0]["provider"]
    if len(stages) == 1:
        via_key = first in GEN
        if FAMILIES[first] == "chatgpt":
            return "anthropic" if via_key else "claude-plan"
        return "openai" if via_key else "chatgpt-plan"
    return first


def _area(parent):
    text = ScrolledText(
        parent,
        wrap="word",
        font="TkDefaultFont",
        padx=11,
        pady=10,
        width=28,
        height=8,
        relief="flat",
        state="disabled",
    )
    text.pack(fill="both", expand=True)
    return text


def _put(area, text):
    area.configure(state="normal")
    area.delete("1.0", "end")
    area.insert("1.0", text)
    area.configure(state="disabled")


def open_feedback_review(
    desk,
    rubric,
    answer,
    score,
    saved,
    existing,
    *,
    current,
    save,
    caption,
    case_key,
    roster_names,
    student=None,
    question=None,
):
    previous = getattr(desk, "feedback_window", None)
    if previous is not None and previous.winfo_exists():
        if previous.case_key == case_key and previous.current():
            previous.lift()
            return previous
        if not previous.request_close():
            return previous

    history = list(saved.get("prior_versions", ())) if saved else []
    archived = False
    if saved and saved["workflow"].get("score_hash") != digest(score):
        history.append({key: val for key, val in saved.items() if key != "prior_versions"})
        saved, archived = None, True
    if existing and existing.get("score_hash") != digest(score):
        if not history:
            history.append({"legacy": existing})
        existing, archived = None, True
    state = (
        validate_workflow(saved["workflow"], rubric, answer, score, roster_names=roster_names)
        if saved
        else new_workflow(rubric, answer, score, existing=existing, roster_names=roster_names)
    )
    selected = saved.get("adopted_stage") if saved else None
    edited = saved.get("teacher_text") if saved else None
    edits, records = load_versions(saved, state)
    desk.feedback_window = FeedbackReview(
        desk,
        (rubric, answer, score),
        state,
        selected,
        edited,
        edits,
        records,
        history,
        dict(saved.get("edit_versions", {})) if saved else {},
        saved.get("next_selection") if saved else None,
        current,
        save,
        caption,
        case_key,
        roster_names,
        student_filename(student, question, case_key),
    )
    if archived:
        desk.feedback_window.ribbon.set(
            "현재 채점이 이전 첨삭과 달라 새 초안을 작성합니다. 이전 기록은 채점 자료에 보존됩니다."
        )
    return desk.feedback_window


class FeedbackReview(tk.Toplevel):
    def __init__(
        self,
        desk,
        inputs,
        state,
        adopted,
        edited,
        stage_edits,
        adoption_history,
        history,
        edit_versions,
        next_selection,
        current,
        save,
        caption,
        case_key,
        names,
        filename,
    ):
        super().__init__(desk.root)
        self.title("첨삭 비교·반환")
        self.geometry("980x690")
        self.minsize(710, 560)
        self.desk, self.inputs, self.workflow = desk, inputs, state
        self.offline_example = is_offline_example(state)
        self.current, self.save, self.names = current, save, names
        self.case_key, self.adopted_stage, self.pending = case_key, adopted, False
        self.teacher_text, self.prior_versions, self.editing = edited, history, False
        self.views = {n: version for n, version, _ in adoption_history}
        # Old saves had one timer revision per stage; associate it with that stage's adopted text.
        self.edit_versions = {
            (f"{key}:{self.views.get(int(key), 0)}" if key.isdigit() else key): value
            for key, value in edit_versions.items()
        }
        self.stage_edits, self.adoption_history = stage_edits, adoption_history
        self.filename = filename
        self.defaults_step = None
        self.saved_selection = next_selection

        self.protocol("WM_DELETE_WINDOW", self.request_close)
        self.selector = SingleGeneration(desk, routes=ROUTES)
        self.choice = tk.IntVar(self, len(state["stages"]))
        self.ribbon = tk.StringVar(self)
        self.model = tk.StringVar(self)
        self.variant = tk.StringVar(self)
        self.explanation = tk.StringVar(self)
        self.summary_reason = tk.StringVar(self)
        self.approval = tk.StringVar(self)
        body = ttk.Frame(self, padding=12)
        body.pack(fill="both", expand=True)
        heading = ttk.Frame(body)
        heading.pack(fill="x")
        ttk.Label(heading, text="첨삭 비교·반환", style="Title.TLabel").pack(side="left")
        total = state["fixed_total"]
        fixed = (
            "총점 보류" if total is None else f"채점 결과 {total:g} / {inputs[0]['maximum']:g}점"
        )
        ttk.Label(heading, text=f"{caption}   ·   {fixed}").pack(side="right")
        ttk.Label(
            body, text="초안을 그대로 채택하거나 이 답안만 다른 모델에 검토를 요청할 수 있습니다."
        ).pack(anchor="w", pady=(4, 8))
        settings = ttk.LabelFrame(
            body,
            text="오프라인 연습 · 작성자가 만든 모의 문안"
            if self.offline_example
            else "다음 단계에 사용할 경로",
            padding=6,
        )
        settings.pack(fill="x")
        line = ttk.Frame(settings)
        line.pack(fill="x")
        self.selector.chooser(line)
        ttk.Label(line, text="모델").pack(side="left")
        self.model_field = ttk.Combobox(line, textvariable=self.model, width=22)
        self.model_field.bind("<<ComboboxSelected>>", self._choose_plan_model)
        self.model_field.pack(side="left", fill="x", expand=True, padx=4)
        self.launch = ttk.Button(line, command=self.launch_stage, style="Primary.TButton")
        self.launch.pack(side="right", before=self.model_field)
        if self.offline_example:
            line.pack_forget()
        ttk.Label(settings, textvariable=self.ribbon, wraplength=690).pack(anchor="w", pady=(4, 0))
        self.selector.choice.trace_add("write", lambda *_: self._show_model())

        picks = ttk.Frame(body)
        picks.pack(fill="x", pady=(10, 4))
        self.picks = []
        for index, label in STEPS.items():
            radio = ttk.Radiobutton(
                picks,
                text=("3차 검토" if index == 3 else f"{index}단계 · {label}"),
                value=index,
                variable=self.choice,
                command=self.show_choice,
            )
            radio.pack(side="left", padx=(0, 9))
            self.picks.append(radio)
        if self.prior_versions:
            ttk.Button(picks, text="이전 채점 첨삭", command=self.show_history).pack(side="right")
        ttk.Button(picks, text="문제·기준·답안", command=self.show_source).pack(side="right")
        revision_bar = ttk.Frame(body)
        revision_bar.pack(fill="x", pady=(0, 4))
        ttk.Label(revision_bar, text="문안 버전").pack(side="left")
        self.versions = ttk.Combobox(
            revision_bar, textvariable=self.variant, state="readonly", width=23
        )
        self.versions.pack(side="left", padx=5)
        self.versions.bind("<<ComboboxSelected>>", self._pick_version)
        compare = ttk.Panedwindow(body, orient="horizontal")
        compare.pack(fill="both", expand=True, pady=(2, 6))
        self.left = ttk.LabelFrame(compare, padding=5)
        self.right = ttk.LabelFrame(compare, padding=5)
        compare.add(self.left, weight=1)
        compare.add(self.right, weight=1)
        self.left_text, self.right_text = _area(self.left), _area(self.right)
        reason_line = ttk.Frame(body)
        reason_line.pack(side="bottom", before=compare, fill="x", pady=2)
        self.reason_button = ttk.Button(reason_line, text="검토 근거", command=self.show_reason)
        self.reason_button.pack(side="right")
        summary = ttk.Label(reason_line, textvariable=self.summary_reason, wraplength=590)
        summary.pack(fill="x", expand=True, anchor="w")

        bottom = ttk.Frame(body)
        bottom.pack(side="bottom", before=reason_line, fill="x", pady=(8, 3))
        self.adopt_button = ttk.Button(
            bottom, text="선택 문안 채택", command=self.adopt, style="Primary.TButton"
        )
        self.adopt_button.pack(side="left")
        self.edit_button = ttk.Button(bottom, text="강사 문안 편집", command=self.edit_or_cancel)
        self.edit_button.pack(side="left", padx=(5, 0))
        self.export_button = ttk.Button(
            bottom, text="학생용 파일 저장", command=self.return_markdown
        )
        self.export_button.pack(side="left", padx=6)
        ttk.Label(bottom, textvariable=self.approval).pack(side="left")
        storage = getattr(
            desk, "review_time_storage", Path.home() / ".nonsul-review" / "review-time.sqlite3"
        )
        self.timer = None
        if not self.offline_example:
            self.timer = ReviewTimeBar(
                body,
                storage=storage,
                case_key=case_key,
                route="manual",
                workflow_key=state["score_hash"],
            )
            self.timer.pack(side="bottom", before=bottom, fill="x", pady=(5, 0))
        self.trace = desk.status.trace_add("write", self._desk_status)
        self.bind("<Destroy>", self._cleanup, add="+")
        self.refresh()

    def request_close(self):
        if self.editing and not self.discard_edits():
            return False
        if self.current() and not self.offline_example:
            if self.editing:
                self._restore_edit_clock()
            self._persist()
        self.destroy()
        return True

    def _cleanup(self, event):
        if event.widget == self:
            self.desk.status.trace_remove("write", self.trace)

    def _desk_status(self, *_):
        if self.offline_example:
            return
        message = self.desk.status.get()
        if (
            self.pending
            and not self.desk.busy
            and message.startswith(("요청을 마치지", "요청에 필요한"))
        ):
            self.pending = False
            self.timer.set_busy(False)
            self.launch.state(["!disabled"])
            self.ribbon.set(message)
        elif message.startswith("구독 연결") and self.selector.provider() not in GEN:
            self._show_model()

    def _show_model(self):
        provider = self.selector.provider()
        if provider in GEN:
            alternatives = {"openai": (ASTRA_MODEL,), "anthropic": (FABLE_MODEL,)}
            self.model_field.configure(
                state="normal", values=(GEN[provider], *alternatives.get(provider, ()))
            )
            self.model.set(GEN[provider])
            return
        if provider == "claude-plan":
            active = getattr(self.desk, "claude_plan_model", CLAUDE_MODEL)
            self.model_field.configure(state="readonly", values=tuple(CLAUDE_PLAN_MODELS))
            self.model.set(
                next(
                    (label for label, model in CLAUDE_PLAN_MODELS.items() if model == active),
                    CLAUDE_MODEL,
                )
            )
            return
        call = connected_plan(self.desk, provider)
        self.model_field.configure(
            state="readonly", values=tuple(call.session.catalog) if call else ()
        )
        self.model.set(call.model if call else "연결·모델에서 선택")

    def _choose_plan_model(self, _event):
        provider = self.selector.provider()
        if provider in GEN:
            return
        model = self.model.get()
        if provider == "claude-plan":
            self.desk.claude_plan_model = CLAUDE_PLAN_MODELS[model]
            active = getattr(self.desk, "claude_plan_session", None)
            if active and not active.closed:
                active.preferred_model = self.desk.claude_plan_model
            return
        call = connected_plan(self.desk, provider)
        if not call or model not in call.session.catalog:
            self._show_model()
            return
        if provider == "google-plan":
            self.desk.google_plan_model = model
        else:
            self.desk.chatgpt_plan_model = model
            if hasattr(self.desk, "chatgpt_model_by_client"):
                self.desk.chatgpt_model_by_client[call.session.client] = model

    def _restore_model(self, model):
        if not isinstance(model, str) or not model:
            return
        provider = self.selector.provider()
        if provider in GEN:
            self.model.set(model)
            return
        if provider == "claude-plan":
            model = next(
                (label for label, code in CLAUDE_PLAN_MODELS.items() if code == model), model
            )
        if model in tuple(self.model_field.cget("values")):
            self.model.set(model)
            self._choose_plan_model(None)

    def refresh(self, *, latest=True):
        stages = self.workflow["stages"]
        step = len(stages) + 1
        if not self.offline_example and step <= 3 and self.defaults_step != step:
            self.defaults_step = step
            provider = preferred_provider(stages)
            self.selector.choice.set(
                next(label for label, value in ROUTES.items() if value == provider)
            )
            if step == 3:
                self._restore_model(stages[0].get("requested_model"))
            pref = self.saved_selection
            if (
                isinstance(pref, dict)
                and pref.get("step") == step
                and pref.get("provider") in ROUTES.values()
            ):
                self.selector.choice.set(
                    next(label for label, value in ROUTES.items() if value == pref["provider"])
                )
                self._restore_model(pref.get("model"))
            self.saved_selection = None
        if latest:
            self.choice.set(len(stages))
        for number, button in enumerate(self.picks, 1):
            button.state(["!disabled"] if number <= len(stages) else ["disabled"])
        self.launch.configure(
            text=("3차 검토 요청" if step == 3 else f"{step}단계 · {STEPS[step]} 요청")
            if step <= 3
            else "3단계 완료"
        )
        self.launch.state(["!disabled"] if step <= 3 else ["disabled"])
        self.ribbon.set(
            {
                1: "기본 연결은 Claude 개인 구독입니다. 모델과 경로를 선택한 뒤 이 답안의 초안 한 건을 요청하세요.",
                2: "필요한 경우 현재 답안의 초안을 다른 모델에 보냅니다.",
                3: "초안의 연결을 기본으로 표시합니다. 3차를 맡길 다른 모델이나 구독·API 경로를 직접 선택할 수 있습니다.",
                4: "세 문안을 비교한 뒤 학생에게 돌려줄 문안을 선택하세요.",
            }[step]
        )
        if self.offline_example:
            self.launch.state(["disabled"])
            self.ribbon.set(
                "1단계와 2단계를 눌러 원문과 첨삭을 비교하세요. 계정 연결과 외부 호출 없이 채택·편집·저장을 연습합니다."
            )
        self.show_choice()

    def _pick_version(self, _event=None):
        if self.editing or self.versions.current() < 0:
            return
        self.views[self.choice.get()] = self.versions.current()
        self.show_choice()

    def show_choice(self):
        stages = self.workflow["stages"]
        chosen = self.choice.get()
        rows = stages[:chosen]
        prev = stages[chosen - 2] if chosen >= 2 else None
        stage = stages[chosen - 1] if chosen else None
        self.left.configure(text=f"이전 문안 · {chosen - 1}단계" if prev else "학생 답안")
        self.right.configure(text=f"선택 문안 · {chosen}단계" if stage else "첨삭 초안")
        _put(self.left_text, student_text(prev["comments"]) if prev else self.inputs[1])
        _put(
            self.right_text,
            student_text(stage["comments"]) if stage else "단독 초안을 요청하면 이곳에 표시됩니다.",
        )
        edits = self.stage_edits.get(str(chosen), [])
        version = self.views.get(chosen, len(edits))
        self.versions.configure(
            values=["모델 원문", *(f"강사 편집 {i}" for i in range(1, len(edits) + 1))],
            state="readonly" if edits else "disabled",
        )
        self.versions.current(version)
        if stage and version:
            self.left.configure(text=f"모델 원문 · {chosen}단계")
            _put(self.left_text, student_text(stage["comments"]))
            self.right.configure(text=f"강사 편집 {version} · {chosen}단계")
            _put(self.right_text, readable_math(edits[version - 1]))
        reason = ""
        if stage:
            model = (
                stage.get("response_model")
                or f"{stage.get('requested_model') or '미제공'} (요청 모델 · 실제 응답 모델 미확인)"
            )
            if self.offline_example:
                model = "고정 예시 · 실제 모델 호출 없음"
            reason = f"{model} · {ACTIONS[stage['action']]}  /  {stage['reason']}"
            if stage["instructor_review"]:
                reason += f"\n강사 확인 필요 · {stage['instructor_reason']}"
        self.explanation.set(reason)
        self.reason_button.state(["!disabled"] if reason else ["disabled"])
        priority = "강사 확인 필요 · " if stage and stage["instructor_review"] else ""
        snippet = " ".join(reason.split())
        self.summary_reason.set(priority + (snippet[:105] + "…" if len(snippet) > 105 else snippet))
        self.edit_button.state(["!disabled"] if stage else ["disabled"])
        self.edit_button.configure(text="강사 문안 편집")
        self.adopt_button.configure(text="선택 문안 채택")
        self.approval.set(
            (f"채택 · {self.adopted_stage}단계" + (" · 강사 편집" if self.teacher_text else ""))
            if self.adopted_stage
            else "채택 전"
        )
        self.adopt_button.state(["!disabled"] if stage else ["disabled"])
        self.export_button.state(["!disabled"] if self.adopted_stage else ["disabled"])
        if self.timer is None:
            return
        # Use the actual model IDs, including a manually selected model.
        route = "-".join((r.get("requested_model") or r["provider"]) for r in rows) or "manual"

        route = re.sub(r"[^A-Za-z0-9_./>+ -]", "_", route).strip()[:79]
        if not route or not route[0].isalnum():
            route = "route-" + digest([r["provider"] for r in rows])[:12]
        times = [r["elapsed_seconds"] for r in rows]
        # A review of another variant has its own human time but shares its generation ID.
        k = f"{chosen}:{version}"
        machine = sum(times) if times and all(v is not None for v in times) else None

        def select_clock():
            self.timer.set_context(
                self.case_key,
                route,
                revision=digest(
                    [rows, self.edit_versions.get(k, None if not version else f"v{version}")]
                ),
                machine_revision=digest(rows),
                machine_seconds=machine,
            )

        select_clock()
        displayed = edits[version - 1] if version else None
        if self.timer.is_returnable and (
            chosen != self.adopted_stage or displayed != self.teacher_text
        ):
            self.edit_versions[k] = uuid4().hex
            select_clock()

    def _valid(self):
        return bool(self.winfo_exists() and self.current())

    def _persist(self):
        key = None
        if self.adopted_stage:
            row = self.workflow["stages"][self.adopted_stage - 1]
            key = approval_id(row, self.workflow["score_hash"], self.teacher_text)
        pref = {"step": len(self.workflow["stages"]) + 1, "provider": self.selector.provider()}
        pref["model"] = self.model.get().strip()
        self.save(
            {
                "workflow": self.workflow,
                "adopted_stage": self.adopted_stage,
                "approval_id": key,
                "teacher_text": self.teacher_text,
                "prior_versions": self.prior_versions,
                "edit_versions": deepcopy(self.edit_versions),
                "stage_edits": deepcopy(self.stage_edits),
                "adoption_history": deepcopy(self.adoption_history),
                "next_selection": pref if self.defaults_step == pref["step"] else None,
            }
        )

    def launch_stage(self):
        if self.offline_example:
            self.ribbon.set("이 문항은 고정된 두 문안만 비교하는 오프라인 연습입니다.")
            return
        if self.editing or self.pending or self.desk.busy or not self._valid():
            self.ribbon.set("진행 중인 작업이 끝난 뒤 현재 채점 결과를 다시 열어 주세요.")
            return
        snapshot = self.workflow
        step = len(snapshot["stages"]) + 1
        if step > 3:
            return
        provider = self.selector.provider()

        def valid():
            return self._valid() and self.workflow is snapshot

        def confirm(chosen, model):
            route = "개발자 API" if chosen in GEN else "개인 구독"
            retention = (
                "\nFable 5.2 API는 Anthropic의 30일 데이터 보관 조건을 적용합니다."
                if chosen == "anthropic" and model == FABLE_MODEL
                else ""
            )
            if not valid() or not messagebox.askyesno(
                "현재 답안 한 건",
                f"{route} · {model}\n{step}단계 {STEPS[step]}를 요청할까요?"
                "\n문제·채점기준·해당 답안과 이 단계에 필요한 이전 문안을 보냅니다." + retention,
                parent=self,
            ):
                return False
            self.pending = True
            self.launch.state(["disabled"])
            self.timer.set_busy(True)
            self.ribbon.set(f"{step}단계 응답을 기다리는 중입니다.")
            return True

        def ready(state):
            if not self.winfo_exists():
                return
            self.pending = False
            if not valid():
                self.timer.pause()
                self.timer.set_busy(False)

                self.ribbon.set("답안이나 채점 결과가 변경됐습니다. 현재 답안에서 다시 여세요.")
                return
            self.workflow = state
            self._persist()
            self.refresh()
            self.timer.set_busy(False)
            self.desk.status.set(f"{step}단계 첨삭이 준비되었습니다.")

        try:
            self.selector.run(
                STEPS[step],
                lambda selected, call: run_stage(
                    snapshot,
                    *self.inputs,
                    step,
                    selected,
                    generate_fn=call,
                    roster_names=self.names,
                ),
                ready,
                valid=valid,
                parent=self,
                confirm=confirm,
                api_model=self.model.get().strip() if provider in GEN else None,
            )
        finally:
            if self.winfo_exists() and self.pending and not self.desk.busy:
                self.pending = False
                self.timer.set_busy(False)
                self.launch.state(["!disabled"])
                self.ribbon.set("모델 연결을 확인한 뒤 이 단계를 다시 요청하세요.")

    def show_history(self):
        window = tk.Toplevel(self)
        window.title("이전 채점 첨삭 · 열람 전용")
        window.geometry("700x540")
        lines = [
            "이전 점수를 바탕으로 만든 첨삭입니다. 현재 점수로 반환하려면 새 문안을 채택하세요."
        ]
        for version, bundle in enumerate(self.prior_versions, 1):
            lines.append(f"【이전 채점 {version}】")
            if "legacy" in bundle:
                for comment in bundle["legacy"].get("comments", []):
                    lines.append(
                        f"“{comment['quote']}”\n{comment.get('text') or comment.get('comment', '')}"
                    )
                continue
            old = bundle["workflow"]
            lines.append(
                f"고정 점수 · {old['fixed_total'] if old['fixed_total'] is not None else '보류'}"
            )
            for step in old["stages"]:
                name = (
                    "고정 예시 · 실제 모델 호출 없음"
                    if is_offline_example(old)
                    else step["requested_model"] or "모델 미제공"
                )
                lines.append(f"{step['stage']}단계 · {name}\n" + student_text(step["comments"]))
            if bundle.get("adopted_stage"):
                lines.append(f"이전 채택 · {bundle['adopted_stage']}단계")
            versions, _ = load_versions(bundle, old)
            for number, texts in versions.items():
                lines.extend(
                    f"{number}단계 강사 편집 {i}\n{readable_math(text)}"
                    for i, text in enumerate(texts, 1)
                )
        candidate = self.reusable_version()
        if candidate:

            def restore():
                if self.restore_unchanged(candidate):
                    window.destroy()

            ttk.Button(window, text="동일 배점 문안 불러와 다시 검수", command=restore).pack(
                side="bottom", pady=8
            )
        _put(_area(window), "\n\n".join(lines))
        return window

    def reusable_version(self):
        score = self.inputs[2]
        if (
            self.workflow["stages"]
            or score.get("status") != "expert_final"
            or score.get("review_edits") != {}
        ):
            return None
        for bundle in reversed(self.prior_versions):
            old = bundle.get("workflow", {})
            if (
                old.get("stages")
                and not is_offline_example(old)
                and old["score_hash"] == score.get("parent_hash")
                and old["fixed_total"] == score["total"]
            ):
                return bundle
        return None

    def restore_unchanged(self, candidate):
        if not self._valid() or not candidate or candidate is not self.reusable_version():
            return False
        workflow = {**self.workflow, "stages": deepcopy(candidate["workflow"]["stages"])}
        validate_workflow(workflow, *self.inputs, roster_names=self.names)
        self.workflow = workflow
        self.stage_edits, old_changes = load_versions(candidate, candidate["workflow"])
        self.views = {n: index for n, index, _ in old_changes}
        self._persist()
        self.refresh()
        previous = candidate.get("adopted_stage")
        if previous:
            self.choice.set(previous)
            self.show_choice()
            if candidate.get("teacher_text"):
                self.edit_or_cancel()
                self.right_text.delete("1.0", "end")
                self.right_text.insert("1.0", readable_math(candidate["teacher_text"]))
        self.ribbon.set(
            "등급과 배점이 같은 이전 첨삭을 불러왔습니다. 현재 점수에서 다시 검토·채택하세요."
        )
        return True

    def show_reason(self):
        if not self.explanation.get():
            return
        window = tk.Toplevel(self)
        window.title("선택 문안의 검토 근거")
        window.geometry("570x310")
        if self.timer is not None:
            self.timer.include_window(window)
        _put(_area(window), self.explanation.get())
        return window

    def show_source(self):
        rubric, answer, _score = self.inputs
        window = tk.Toplevel(self)
        window.title("문제·채점기준·학생 답안")
        if self.timer is not None:
            self.timer.include_window(window)
        window.geometry("660x500")
        source = _area(window)
        sections = [rubric["problem"]]
        if rubric.get("policy"):
            sections.append("채점 지침\n" + rubric["policy"])
        for rule in rubric["items"]:
            levels = "\n".join(
                f"  {lvl['points']:g}점 · {lvl['description']}" for lvl in rule["levels"].values()
            )
            sections.append(f"{rule['id']} · {rule['criterion']}\n{levels}")
        sections.append("학생 답안\n" + answer)
        _put(source, "\n\n".join(sections))
        return window

    def discard_edits(self):
        if self.right_text.get("1.0", "end-1c") == self.edit_start:
            return True
        return messagebox.askyesno(
            "편집 취소", "작성 중인 강사 수정 내용을 취소할까요?", parent=self
        )

    def _restore_edit_clock(self):
        if self.had_edit_clock:
            self.edit_versions[self.edit_clock_key] = self.old_edit_version
        else:
            self.edit_versions.pop(self.edit_clock_key, None)

    def edit_or_cancel(self):
        if self.pending or self.desk.busy or not self._valid() or not self.choice.get():
            return
        if self.editing:
            if not self.discard_edits():
                return
            self.editing = False
            self._restore_edit_clock()
            self.refresh_selection()
            self.ribbon.set("편집을 취소했습니다.")
            return
        key = self.edit_clock_key = f"{self.choice.get()}:{self.versions.current()}"
        self.had_edit_clock = key in self.edit_versions
        self.old_edit_version = self.edit_versions.get(key)
        self.edit_after_return = self.timer is not None and self.timer.is_returnable
        if self.edit_after_return:
            self.edit_versions[key] = uuid4().hex
            self.show_choice()
        self.edit_start = self.right_text.get("1.0", "end-1c")
        self.editing = True
        self.right.configure(text="학생에게 반환할 문안 · 강사 편집 중")
        self.right_text.configure(state="normal", undo=True)
        self.right_text.edit_reset()
        self.right_text.focus_set()
        self.edit_button.configure(text="편집 취소")
        self.adopt_button.configure(text="편집 문안 채택")
        for b in [*self.picks, self.versions, self.export_button, self.launch]:
            b.state(["disabled"])
        self.ribbon.set("오른쪽에서 최종 문안을 고친 뒤 채택하세요. 원래 모델 문안은 보존됩니다.")

    def refresh_selection(self):
        self.refresh(latest=False)

    def adopt(self):
        if self.pending or self.desk.busy or not self._valid() or not self.choice.get():
            self.ribbon.set("현재 답안과 채점 결과를 먼저 확인하세요.")
            return
        number = self.choice.get()
        row = self.workflow["stages"][number - 1]
        if row["instructor_review"] and not messagebox.askyesno(
            "강사 확인",
            f"{row['instructor_reason']}\n원풀이를 확인했으며 {number}단계 문안을 채택할까요?",
            parent=self,
        ):
            return
        variants = self.stage_edits.get(str(number), [])
        index = self.versions.current()
        old_text = variants[index - 1] if index else None
        edited = self.right_text.get("1.0", "end-1c") if self.editing else old_text
        if self.editing and not edited.strip():
            self.ribbon.set("학생에게 반환할 문안을 입력하세요.")
            return
        if self.editing and edited == self.edit_start:
            edited = old_text
        if edited is not None and readable_math(edited) == student_text(row["comments"]):
            edited = None
        if self.adopted_stage and (number != self.adopted_stage or edited != self.teacher_text):
            former = f"{self.adopted_stage}단계 " + (
                "강사 편집" if self.teacher_text is not None else "모델 원문"
            )
            next_name = f"{number}단계 " + ("강사 편집" if edited is not None else "모델 원문")
            if not messagebox.askyesno(
                "반환 문안 변경",
                f"현재 채택한 {former}에서 {next_name}으로 바꿀까요?"
                "\n이전에 채택한 강사 편집판은 문안 버전에 보관됩니다.",
                parent=self,
            ):
                return
        if not self._valid():
            self.ribbon.set("채점 결과가 바뀌었습니다. 해당 답안을 다시 여세요.")
            return
        if self.timer is not None:
            self.timer.mark_returnable(teacher_edited=edited is not None)
        prior_index = index
        if edited is not None and edited not in variants:
            self.stage_edits.setdefault(str(number), []).append(edited)
        index = self.stage_edits[str(number)].index(edited) + 1 if edited is not None else 0
        if self.editing and self.timer is not None and self.timer.enabled and index != prior_index:
            # Time already spent writing the new variant belongs to its newly confirmed version.
            active = self.edit_versions.get(
                self.edit_clock_key, None if not prior_index else f"v{prior_index}"
            )
            if self.edit_after_return:
                self._restore_edit_clock()
            else:
                self.edit_versions[self.edit_clock_key] = uuid4().hex
            self.edit_versions[f"{number}:{index}"] = active
        self.views[number] = index
        stamp = [number, index, approval_id(row, self.workflow["score_hash"], edited)]
        if not self.adoption_history or self.adoption_history[-1] != stamp:
            self.adoption_history.append(stamp)
        self.adopted_stage, self.teacher_text, self.editing = number, edited, False
        self._persist()
        self.refresh_selection()

        self.ribbon.set(f"{number}단계 문안을 채택했습니다. 학생용 파일을 저장할 수 있습니다.")

    def return_markdown(self):
        if not self._valid() or not self.adopted_stage or self.pending or self.editing:
            self.ribbon.set("현재 답안에서 반환할 문안을 먼저 채택하세요.")
            return
        name = filedialog.asksaveasfilename(
            parent=self,
            defaultextension=".md",
            initialfile=self.filename,
            filetypes=[("Markdown", "*.md"), ("텍스트", "*.txt")],
        )
        if not name or not self._valid():
            return
        bundle = {
            "workflow": self.workflow,
            "adopted_stage": self.adopted_stage,
            "teacher_text": self.teacher_text,
            "approval_id": self.adoption_history[-1][2],
        }
        text = adopted_student_text(bundle, score=self.inputs[2])
        if text is None:
            self.ribbon.set("현재 채점 결과에서 문안을 다시 채택하세요.")
            return
        try:
            path = save_student_file(name, text)
            self.ribbon.set(f"채택한 학생용 문안을 저장했습니다 · {path.name}")
        except (ValueError, OSError) as exc:
            messagebox.showerror("저장 실패", str(exc), parent=self)
