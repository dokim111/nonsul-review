"""Teacher selection and return of cited feedback for one frozen answer."""

import os
import re
import tkinter as tk
from copy import deepcopy
from pathlib import Path
from tempfile import NamedTemporaryFile
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText
from uuid import uuid4

from .common import digest
from .feedback_workflow import (
    FAMILIES,
    is_offline_example,
    new_workflow,
    run_stage,
    validate_workflow,
)
from .plan_connections_ui import connected_plan
from .providers import GEN
from .review_time_ui import ReviewTimeBar
from .single_generation_ui import ROUTES, SingleGeneration

STEPS = {1: "단독 초안", 2: "교차 검토", 3: "초안 모델 재검토"}
ACTIONS = {"draft": "새 초안", "keep": "이전 문안 유지", "revise": "수정 제안"}


def student_text(comments):
    """Only the teacher-selected student comments and their source quotations."""
    return "\n\n".join(f"“{row['quote']}”\n{row['text']}" for row in comments)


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


def _approval_id(stage, score_hash, edited):
    return digest(
        [score_hash, stage["stage"], stage["comments"], stage["instructor_reason"], edited]
    )


def open_feedback_review(
    desk, rubric, answer, score, saved, existing, *, current, save, caption, case_key, roster_names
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
    if edited is not None and (
        selected is None or not isinstance(edited, str) or not edited.strip()
    ):
        raise ValueError("저장된 강사 편집 문안을 확인하세요.")
    if selected is not None and (
        type(selected) is not int
        or not 1 <= selected <= len(state["stages"])
        or saved.get("approval_id")
        != _approval_id(state["stages"][selected - 1], state["score_hash"], edited)
    ):
        raise ValueError("저장된 채택 기록이 해당 문안과 다릅니다. 검수 자료를 확인하세요.")
    desk.feedback_window = FeedbackReview(
        desk,
        (rubric, answer, score),
        state,
        selected,
        edited,
        history,
        dict(saved.get("edit_versions", {})) if saved else {},
        current,
        save,
        caption,
        case_key,
        roster_names,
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
        history,
        edit_versions,
        current,
        save,
        caption,
        case_key,
        names,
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
        self.edit_versions = edit_versions
        self.protocol("WM_DELETE_WINDOW", self.request_close)
        self.selector = SingleGeneration(desk)
        self.choice = tk.IntVar(self, len(state["stages"]))
        self.ribbon = tk.StringVar(self)
        self.model = tk.StringVar(self)
        self.explanation = tk.StringVar(self)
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
        self.model_field = ttk.Entry(line, textvariable=self.model, width=23)
        self.model_field.pack(side="left", fill="x", expand=True, padx=4)
        self.launch = ttk.Button(line, command=self.launch_stage, style="Primary.TButton")
        self.launch.pack(side="right")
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
                text=f"{index}단계 · {label}",
                value=index,
                variable=self.choice,
                command=self.show_choice,
            )
            radio.pack(side="left", padx=(0, 9))
            self.picks.append(radio)
        if self.prior_versions:
            ttk.Button(picks, text="이전 채점 첨삭", command=self.show_history).pack(side="right")
        ttk.Button(picks, text="문제·기준·답안", command=self.show_source).pack(side="right")
        compare = ttk.Panedwindow(body, orient="horizontal")
        compare.pack(fill="both", expand=True, pady=(2, 6))
        self.left = ttk.LabelFrame(compare, padding=5)
        self.right = ttk.LabelFrame(compare, padding=5)
        compare.add(self.left, weight=1)
        compare.add(self.right, weight=1)
        self.left_text, self.right_text = _area(self.left), _area(self.right)
        ttk.Label(body, textvariable=self.explanation, wraplength=680).pack(anchor="w", pady=2)

        bottom = ttk.Frame(body)
        bottom.pack(fill="x", pady=(8, 3))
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
            self.timer = ReviewTimeBar(body, storage=storage, case_key=case_key, route="manual")
            self.timer.pack(fill="x", pady=(5, 0))
        self.trace = desk.status.trace_add("write", self._desk_status)
        self.bind("<Destroy>", self._cleanup, add="+")
        self.refresh()

    def request_close(self):
        if self.editing and not self.discard_edits():
            return False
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
        elif message.startswith("구독 연결"):
            self._show_model()

    def _show_model(self):
        provider = self.selector.provider()
        if provider in GEN:
            self.model.set(GEN[provider])
            self.model_field.configure(state="normal")
        else:
            call = connected_plan(self.desk, provider)
            self.model.set(call.model if call else "연결·모델에서 선택")
            self.model_field.configure(state="readonly")

    def refresh(self):
        stages = self.workflow["stages"]
        provider = preferred_provider(stages)
        if not self.offline_example:
            self.selector.choice.set(
                next(label for label, value in ROUTES.items() if value == provider)
            )
        if len(stages) == 2 and provider in GEN and stages[0].get("requested_model"):
            self.model.set(stages[0]["requested_model"])
        self.choice.set(len(stages))
        for number, button in enumerate(self.picks, 1):
            button.state(["!disabled"] if number <= len(stages) else ["disabled"])
        step = len(stages) + 1
        self.launch.configure(
            text=f"{step}단계 · {STEPS[step]} 요청" if step <= 3 else "3단계 완료"
        )
        self.launch.state(["!disabled"] if step <= 3 else ["disabled"])
        self.ribbon.set(
            {
                1: "권장 경로는 Opus 5.5 초안 → Sol 6.2 교차 검토입니다. 초안 한 번으로 마칠 수 있습니다.",
                2: "필요한 경우 현재 답안의 초안을 다른 모델에 보냅니다.",
                3: "현재 답안만 초안 모델에 새로 요청합니다. 실제 모델 ID를 제공하지 않는 연결은 초안을 작성한 서비스로 새 요청을 보냅니다.",
                4: "세 문안을 비교한 뒤 학생에게 돌려줄 문안을 선택하세요.",
            }[step]
        )
        if self.offline_example:
            self.launch.state(["disabled"])
            self.ribbon.set(
                "1단계와 2단계를 눌러 원문과 첨삭을 비교하세요. 계정 연결과 외부 호출 없이 채택·편집·저장을 연습합니다."
            )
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
        if chosen and chosen == self.adopted_stage and self.teacher_text:
            self.left.configure(text=f"모델 원문 · {chosen}단계")
            _put(self.left_text, student_text(stage["comments"]))
            self.right.configure(text=f"반환 문안 · 강사 편집 · {chosen}단계")
            _put(self.right_text, self.teacher_text)
        reason = ""
        if stage:
            model = (
                stage.get("response_model")
                or f"{stage.get('requested_model') or '미제공'} (요청 모델)"
            )
            if self.offline_example:
                model = "고정 예시 · 실제 모델 호출 없음"
            reason = f"{model} · {ACTIONS[stage['action']]}  /  {stage['reason']}"
            if stage["instructor_review"]:
                reason += f"\n강사 확인 필요 · {stage['instructor_reason']}"
        self.explanation.set(reason)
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
        self.timer.set_context(
            self.case_key,
            route,
            revision=digest([rows, self.edit_versions.get(str(chosen))]),
            machine_revision=digest(rows),
            machine_seconds=sum(times) if times and all(v is not None for v in times) else None,
        )

    def _valid(self):
        return bool(self.winfo_exists() and self.current())

    def _persist(self):
        key = None
        if self.adopted_stage:
            row = self.workflow["stages"][self.adopted_stage - 1]
            key = _approval_id(row, self.workflow["score_hash"], self.teacher_text)
        self.save(
            {
                "workflow": self.workflow,
                "adopted_stage": self.adopted_stage,
                "approval_id": key,
                "teacher_text": self.teacher_text,
                "prior_versions": self.prior_versions,
                "edit_versions": self.edit_versions,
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
            if not valid() or not messagebox.askyesno(
                "현재 답안 한 건",
                f"{route} · {model}\n{step}단계 {STEPS[step]}를 요청할까요?"
                "\n문제·채점기준·해당 답안과 이 단계에 필요한 이전 문안을 보냅니다.",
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
            self.timer.set_busy(False)
            if not valid():
                self.ribbon.set("답안이나 채점 결과가 변경됐습니다. 현재 답안에서 다시 여세요.")
                return
            self.workflow = state
            self._persist()
            self.refresh()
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
            if bundle.get("teacher_text"):
                lines.append("이전 강사 편집\n" + bundle["teacher_text"])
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
        self._persist()
        self.refresh()
        previous = candidate.get("adopted_stage")
        if previous:
            self.choice.set(previous)
            self.show_choice()
            if candidate.get("teacher_text"):
                self.edit_or_cancel()
                self.right_text.delete("1.0", "end")
                self.right_text.insert("1.0", candidate["teacher_text"])
        self.ribbon.set(
            "등급과 배점이 같은 이전 첨삭을 불러왔습니다. 현재 점수에서 다시 검토·채택하세요."
        )
        return True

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

    def edit_or_cancel(self):
        if self.pending or self.desk.busy or not self._valid() or not self.choice.get():
            return
        if self.editing:
            if not self.discard_edits():
                return
            self.editing = False
            if self.old_edit_version is None:
                self.edit_versions.pop(str(self.choice.get()), None)
            else:
                self.edit_versions[str(self.choice.get())] = self.old_edit_version
            self.refresh_selection()
            self.ribbon.set("편집을 취소했습니다.")
            return
        key = str(self.choice.get())
        self.old_edit_version = self.edit_versions.get(key)
        if self.timer is not None and self.timer.clock.record()["ready"]:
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
        for b in [*self.picks, self.export_button, self.launch]:
            b.state(["disabled"])
        self.ribbon.set("오른쪽에서 최종 문안을 고친 뒤 채택하세요. 원래 모델 문안은 보존됩니다.")

    def refresh_selection(self):
        selected = self.choice.get()
        self.refresh()
        self.choice.set(selected)
        self.show_choice()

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
        edited = self.right_text.get("1.0", "end-1c") if self.editing else None
        if self.editing and not edited.strip():
            self.ribbon.set("학생에게 반환할 문안을 입력하세요.")
            return
        if not self.editing and number == self.adopted_stage:
            edited = self.teacher_text
        if edited == student_text(row["comments"]):
            edited = None
        if not self._valid():
            self.ribbon.set("채점 결과가 바뀌었습니다. 해당 답안을 다시 여세요.")
            return
        if self.timer is not None:
            self.timer.mark_returnable()
        self.adopted_stage, self.teacher_text, self.editing = number, edited, False
        self._persist()
        self.refresh_selection()

        self.ribbon.set(f"{number}단계 문안을 채택했습니다. 학생용 파일을 저장할 수 있습니다.")

    def return_markdown(self):
        if not self._valid() or not self.adopted_stage or self.pending or self.editing:
            self.ribbon.set("현재 답안에서 반환할 문안을 먼저 채택하세요.")
            return
        area = self.workflow["stages"][self.adopted_stage - 1]
        name = filedialog.asksaveasfilename(
            parent=self,
            defaultextension=".md",
            initialfile="학생_첨삭.md",
            filetypes=[("Markdown", "*.md"), ("텍스트", "*.txt")],
        )
        if not name or not self._valid():
            return
        path = Path(name)
        temp = None
        try:
            with NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=path.parent, delete=False
            ) as out:
                temp = Path(out.name)
                out.write((self.teacher_text or student_text(area["comments"])) + "\n")
            os.replace(temp, path)
            self.ribbon.set(f"채택한 학생용 문안을 저장했습니다 · {path.name}")
        except OSError as exc:
            messagebox.showerror("저장 실패", str(exc), parent=self)
        finally:
            if temp:
                temp.unlink(missing_ok=True)
