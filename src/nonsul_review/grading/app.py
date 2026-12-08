"""Public desktop front end for the grading engine. Start with nonsul-grade-app."""

from __future__ import annotations

import argparse
import json
import os
import tkinter as tk
from pathlib import Path
from queue import Empty, Queue
from tempfile import NamedTemporaryFile
from threading import Thread
from tkinter import filedialog, messagebox, simpledialog, ttk
from tkinter.scrolledtext import ScrolledText

from .cli import feedback_draft
from .common import digest
from .desk_layout import ACCENT, INK, LINE, TINT, DeskLayout, show_accounts, style_desk
from .exam import build_rubric
from .example import replay_example
from .providers import JUDGE, KEY, decision
from .scoring import finalize, grade
from .single_generation_ui import SingleGeneration

JUDGES = {"Jev": "jev", "Gemini Decisions": "gemini", "OpenAI Decisions": "openai", "Laya": "laya"}
GENERATORS = {"OpenAI": "openai", "Gemini": "gemini", "Claude": "anthropic"}
FIELDS = {
    "problem": "문제",
    "answer": "학생 답안",
    "teacher": "교사 기준·배점표",
    "lecture": "강의자료",
    "policy": "채점 지침",
}
TEXT_TYPES = [("텍스트 · Markdown", "*.md *.txt"), ("모든 파일", "*")]
NOTICE = 0.65


def as_table(rubric):
    rows = ["| id | criterion | level | points | descriptor |", "|---|---|---|---|---|"]
    for item in rubric["items"]:
        for level, value in item["levels"].items():
            rows.append(
                f"| {item['id']} | {item['criterion']} | {level} | "
                f"{value['points']:g} | {value['description']} |"
            )
    return "\n".join(rows)


def score_text(item):
    p = item.get("raw_probability")
    probability = "—" if p is None else f"{p:.4f}"
    points = "보류" if item["points"] is None else f"{item['points']:g} / {item['maximum']:g}"
    review = ", ".join(item["review_reasons"])
    if not review and p is not None and p < NOTICE:
        review = "재검토 권장"
    return points, probability, review


def save_json(path, value):
    """Publish a complete UTF-8 document even when replacing an existing export."""
    destination = Path(path)
    with NamedTemporaryFile(mode="w", dir=destination.parent, delete=False, encoding="utf-8") as f:
        temporary = Path(f.name)
        try:
            json.dump(value, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def reading_area(frame, height, **options):
    area = ScrolledText(
        frame,
        height=height,
        wrap="word",
        font="TkDefaultFont",
        background="white",
        foreground=INK,
        insertbackground=ACCENT,
        selectbackground=TINT,
        selectforeground=INK,
        relief="flat",
        padx=9,
        pady=6,
        highlightthickness=1,
        highlightbackground=LINE,
        highlightcolor=ACCENT,
        **options,
    )
    area.vbar.configure(width=10, borderwidth=0, highlightthickness=0)
    return area


class GradingDesk:
    def __init__(self, root):
        self.root = root
        style_desk(root)
        root.title("서술형 채점실 · Nonsul Grader")
        root.geometry("1120x760")
        root.minsize(660, 540)
        self.variables = {}
        self.fields = {}
        self.keys = {}
        self.rubric = self.score = self.feedback = None
        self.edits = {}
        self.feedback_review = None
        self.binding = self.answer_binding = None
        self.busy = False
        self.messages = Queue()

        self.layout = DeskLayout(self)
        self.book = self.layout.book
        inputs = self.page("문제와 답안")
        criteria = self.page("채점 기준")
        result = self.page("채점과 검수")
        self.button(inputs, "오프라인 예제", self.load_demo, side="bottom")
        self.editor(inputs, "problem", 6)
        self.editor(inputs, "answer", 8)
        self.button(inputs, "채점 기준 작성 →", lambda: self.book.select(criteria), primary=True)
        gens = ttk.Frame(criteria)
        gens.pack(fill="x")
        self.variables["gen"] = tk.StringVar(
            root, "OpenAI"
        )  # Explicit API in the guided exam view.
        self.single = SingleGeneration(self)
        self.scan_generation = SingleGeneration(self)
        self.single.chooser(gens)
        self.entry(gens, "max", "만점", "10", 7)
        for key in ("teacher", "lecture", "policy"):
            self.editor(criteria, key, 3)
        actions = ttk.Frame(criteria)
        actions.pack(fill="x", pady=4)
        self.button(actions, "고정 MD 배점표 적용", lambda: self.prepare_rubric(True), primary=True)
        self.button(actions, "루브릭 생성", lambda: self.prepare_rubric(False))
        self.rubric_summary = tk.StringVar(
            value="고정 배점표를 적용하거나 문제로 루브릭을 생성하세요."
        )
        ttk.Label(criteria, textvariable=self.rubric_summary, wraplength=800).pack(anchor="w")
        self.button(actions, "적용된 기준 보기", self.show_rubric)
        self.button(actions, "채점 화면 →", lambda: self.book.select(result))

        judges = ttk.Frame(result)
        judges.pack(fill="x", pady=(0, 5))
        judge = self.select(judges, "judge", "판단 모델", list(JUDGES), "Jev")
        self.entry(judges, "model", "모델 ID", "jev-latest", 18)
        judge.bind("<<ComboboxSelected>>", self.switch_judge)
        judge_actions = ttk.Frame(result)
        judge_actions.pack(fill="x", pady=1)
        self.button(judge_actions, "판단 API 키", lambda: self.set_key(self.judge()))
        self.button(judge_actions, "답안 채점", self.run_grade, primary=True)
        self.summary = tk.StringVar(
            value="점수를 제안하면 항목을 선택해 근거를 검수할 수 있습니다."
        )
        ttk.Label(result, textvariable=self.summary, style="Summary.TLabel", wraplength=575).pack(
            anchor="w", pady=5
        )
        cols = ("criterion", "points", "level", "probability", "status")
        self.rows = ttk.Treeview(
            result, columns=cols, show="headings", height=3, selectmode="browse"
        )
        for key, label, width in zip(
            cols, ("평가 항목", "점수", "등급", "미보정 확률", "검수 상태"), (240, 72, 80, 90, 170)
        ):
            self.rows.heading(key, text=label)
            self.rows.column(key, width=width, minwidth=50)
        self.rows.pack(fill="both", expand=True, pady=3)
        self.rows.bind("<<TreeviewSelect>>", lambda _evt: self.detail())
        self.details = reading_area(result, 5, state="disabled")
        self.details.pack(fill="both", expand=True)
        review = ttk.Frame(result)
        review.pack(side="bottom", before=self.rows, fill="x", pady=4)
        self.entry(review, "reviewer", "검수자", "", 13)
        self.button(review, "선택 항목 수정", self.edit_item)
        self.button(review, "검수 확정", self.confirm_score, primary=True)
        outputs = ttk.Frame(result)
        outputs.pack(side="bottom", before=review, fill="x")
        self.single.chooser(outputs)
        workflow_bar = ttk.Frame(result)
        workflow_bar.pack(side="bottom", before=outputs, fill="x", pady=3)
        self.button(workflow_bar, "첨삭 비교·반환", self.open_feedback_review, primary=True)
        ttk.Label(workflow_bar, text="단독 초안 · 교차 검토 · 선택한 문안 저장").pack(
            side="left", padx=4
        )
        self.button(outputs, "학생 피드백", self.generate_feedback)
        self.button(outputs, "첨삭 상담", self.single.consultation)
        self.button(outputs, "결과 JSON 저장", self.export)
        self.status = tk.StringVar(value="준비됨")
        for key, field in self.fields.items():
            field.bind("<<Modified>>", lambda _evt, k=key: self.changed(k))
        self.variables["max"].trace_add("write", lambda *_: self.invalidate())
        from .exam_ui import ExamWorkspace

        exam = self.page("시험지 전체 채점")
        self.exam = ExamWorkspace(self, exam)
        self.book.select(exam)
        self.layout.connect(
            [
                ("시험지 전체 채점", exam, "exam"),
                ("문제와 답안", inputs, "answer"),
                ("채점 기준", criteria, "rubric"),
                ("채점과 검수", result, "review"),
            ],
            JUDGES,
        )
        self.root.after(70, self.poll)

    def page(self, title):
        frame = ttk.Frame(self.book, padding=(16, 8))
        self.book.add(frame, text=title)
        return frame

    def button(self, frame, title, callback, *, side="left", primary=False):
        def invoke():
            if self.busy:
                self.status.set("진행 중인 요청을 마친 뒤 다시 시도하세요.")
                return
            try:
                callback()
            except Exception as exc:
                self.status.set(str(exc))
                messagebox.showerror("채점실", str(exc), parent=self.root)

        btn = ttk.Button(
            frame, text=title, command=invoke, style="Primary.TButton" if primary else "TButton"
        )
        btn.pack(side=side, padx=3)
        return btn

    def editor(self, frame, key, height):
        row = ttk.Frame(frame)
        row.pack(fill="x", pady=(2, 0))
        ttk.Label(row, text=FIELDS[key]).pack(side="left")
        self.button(row, "파일 열기", lambda: self.open_file(key), side="right")
        widget = reading_area(frame, height, undo=True)
        widget.pack(fill="both", expand=True, pady=(2, 5))
        self.fields[key] = widget

    def select(self, parent, name, label, options, default):
        var = self.variables[name] = tk.StringVar(value=default)
        ttk.Label(parent, text=label).pack(side="left", padx=4)
        box = ttk.Combobox(parent, values=options, textvariable=var, state="readonly", width=16)
        box.pack(side="left")
        return box

    def entry(self, parent, name, label, default, width):
        ttk.Label(parent, text=label).pack(side="left", padx=4)
        var = self.variables[name] = tk.StringVar(value=default)
        ttk.Entry(parent, textvariable=var, width=width).pack(side="left")

    def text(self, key):
        return self.fields[key].get("1.0", "end-1c")

    def put(self, key, value):
        self.fields[key].delete("1.0", "end")
        self.fields[key].insert("1.0", value)
        self.fields[key].edit_modified(False)

    def open_file(self, key):
        from .exam_input import IMAGE_EXTENSIONS, document_text
        from .exam_sources import review_files

        types = (
            TEXT_TYPES
            if key == "policy"
            else [
                ("문서·스캔", "*.md *.txt *.pdf *.png *.jpg *.jpeg *.webp"),
                ("모든 파일", "*"),
            ]
        )
        name = filedialog.askopenfilename(parent=self.root, title=FIELDS[key], filetypes=types)
        if not name:
            return
        path = Path(name)
        before = self.text(key)

        def apply(text):
            if self.text(key) != before:
                self.status.set("원본을 여는 동안 입력이 바뀌었습니다. 파일을 다시 선택하세요.")
                return
            self.single.reset_chat(force=True)
            self.put(key, text)
            self.invalidate()

        if key != "policy" and path.suffix.lower() in {".pdf", *IMAGE_EXTENSIONS}:
            review_files(self, [path], lambda docs: apply(document_text(docs[0])))
        else:
            apply(path.read_text(encoding="utf-8-sig"))

    def signature(self):
        return tuple(self.text(k) for k in ("problem", "teacher", "lecture", "policy")) + (
            self.variables["max"].get(),
        )

    def changed(self, key):
        field = self.fields[key]
        if field.edit_modified():
            field.edit_modified(False)
            self.invalidate()

    def invalidate(self):
        self.single.reset_chat()
        if self.rubric is not None and self.signature() != self.binding:
            self.rubric = None
            self.rubric_summary.set("입력이 바뀌었습니다. 채점 기준을 다시 적용하세요.")
        if self.score is not None and (
            not self.rubric or self.answer_binding != self.text("answer")
        ):
            self.set_score(None)

    def set_score(self, score):
        same_source = (
            score
            and self.score
            and score.get("rubric_hash") == self.score.get("rubric_hash")
            and score.get("answer_hash") == self.score.get("answer_hash")
        )
        self.score = score
        self.answer_binding = self.text("answer") if score else None
        if not same_source:
            self.feedback = None
            self.feedback_review = None
        self.edits = {}
        self.render()

    def set_rubric(self, rubric):
        self.rubric = rubric
        self.binding = self.signature()
        self.rubric_summary.set(
            f"적용된 채점 기준 · {len(rubric['items'])}항목 · {rubric['maximum']:g}점"
        )
        self.set_score(None)

    def load_demo(self):
        if any(self.text(k).strip() for k in self.fields) and not messagebox.askyesno(
            "예제 열기", "현재 입력과 검수 결과를 예제로 바꿀까요?", parent=self.root
        ):
            return
        rubric, answer, score = replay_example()
        self.put("problem", rubric["problem"])
        self.put("answer", answer)
        self.put("teacher", as_table(rubric))
        self.put("lecture", "")
        self.put("policy", rubric.get("policy", ""))
        self.variables["max"].set(f"{rubric['maximum']:g}")
        self.set_rubric(rubric)
        self.set_score(score)
        self.book.select(2)
        self.status.set("오프라인 예제 · 내장된 응답 재생 · API 호출 0회")

    def provider(self):
        return GENERATORS[self.variables["gen"].get()]

    def judge(self):
        return JUDGES[self.variables["judge"].get()]

    def switch_judge(self, _event):
        self.variables["model"].set(JUDGE[self.judge()] or "jev-latest")

    def accounts(self, provider=None):
        return show_accounts(self, provider)

    def set_key(self, provider):
        return self.accounts(provider)

    def start(self, label, provider, work, then):
        providers = [provider] if isinstance(provider, str) else list(provider or ())
        missing = [
            name
            for name in dict.fromkeys(providers)
            if name != "laya" and not (self.keys.get(name) or os.getenv(KEY[name]))
        ]
        if missing:
            window = self.accounts(missing[0])
            if window is None:
                return
            self.root.wait_window(window)
            if any(not (self.keys.get(name) or os.getenv(KEY[name])) for name in missing):
                self.status.set("요청에 필요한 API 키를 설정한 뒤 다시 시도하세요.")
                return
        # Capture key values on the Tk thread. No widget access from the worker.
        overrides = {KEY[k]: self.keys[k] for k in providers if self.keys.get(k)}
        self.busy = True
        self.status.set(label + " 진행 중…")

        def run():
            value = error = None
            previous = {name: os.getenv(name) for name in overrides}
            try:
                os.environ.update(overrides)
                value = work()
            except Exception as exc:
                error = str(exc)
            finally:
                for name, prior in previous.items():
                    if prior is None:
                        os.environ.pop(name, None)
                    else:
                        os.environ[name] = prior
            self.messages.put((then, value, error))

        Thread(target=run, daemon=True).start()

    def poll(self):
        try:
            callback, value, error = self.messages.get_nowait()
        except Empty:
            pass
        else:
            self.busy = False
            if error is not None:
                self.status.set("요청을 마치지 못했습니다. " + error)
            else:
                callback(value)
        self.root.after(70, self.poll)

    def prepare_rubric(self, fixed):
        fields = {k: self.text(k) for k in ("problem", "teacher", "lecture", "policy")}
        if not fields["problem"].strip():
            raise ValueError("먼저 문제를 입력하세요.")
        maximum = float(self.variables["max"].get())
        if maximum <= 0:
            raise ValueError("만점은 양수로 입력하세요.")
        provider = self.provider()
        signature = self.signature()

        def ready(value):
            if signature != self.signature():
                self.status.set("문항 입력이 바뀌었습니다. 변경된 내용으로 기준을 다시 적용하세요.")
                return
            self.set_rubric(value)
            self.status.set("채점 기준을 확인한 뒤 채점 화면으로 이동하세요.")

        if fixed:
            self.start(
                "고정 배점표 적용",
                None,
                lambda: build_rubric(fields, maximum, provider, True),
                ready,
            )
            return
        self.single.run(
            "루브릭 생성",
            lambda p, gen: build_rubric(fields, maximum, p, False, generate_fn=gen),
            ready,
            valid=lambda: signature == self.signature(),
        )

    def show_rubric(self):
        if not self.rubric:
            raise ValueError("먼저 채점 기준을 적용하세요.")
        window = tk.Toplevel(self.root)
        window.title("적용된 채점 기준")
        text = ScrolledText(window, height=25, width=75, wrap="word")
        text.pack(fill="both", expand=True)
        for item in self.rubric["items"]:
            text.insert("end", f"{item['id']}  {item['criterion']}\n")
            for name, level in item["levels"].items():
                text.insert("end", f"    {name} · {level['points']:g}점   {level['description']}\n")
            text.insert("end", "\n")
        text.configure(state="disabled")

    def run_grade(self):
        self.invalidate()
        rubric, answer = self.rubric, self.text("answer")
        if not rubric or not answer.strip():
            raise ValueError("문제의 채점 기준을 적용하고 학생 답안을 입력하세요.")
        provider, model = self.judge(), self.variables["model"].get().strip()
        if not model:
            raise ValueError("판단 모델 ID를 입력하세요.")

        def ready(value):
            if self.rubric is not rubric or answer != self.text("answer"):
                self.status.set("입력이 바뀌어 이전 요청 결과를 적용하지 않았습니다.")
                return
            self.set_score(value)
            self.status.set(
                f"채점 완료 · {value['response_model'] or model} · 항목별 근거를 확인하세요."
            )

        self.start(
            f"{provider} 채점",
            provider,
            lambda: grade(rubric, answer, provider, model, decision),
            ready,
        )

    def render(self):
        self.rows.delete(*self.rows.get_children())
        if self.score is None:
            self.summary.set("아직 이 입력에 대한 채점 결과가 없습니다.")
        else:
            s = self.score
            total = "보류" if s["total"] is None else f"{s['total']:g}/{s['maximum']:g}점"
            state = "강사 확정" if s["status"] == "expert_final" else "제안"
            src = (
                "오프라인 예제" if s.get("is_demo") else f"{s['provider']} · {s['requested_model']}"
            )
            self.summary.set(f"{src}  |  {state} {total}  |  0.65 미만은 재검토 권장")
            for item, criteria in zip(s["items"], self.rubric["items"]):
                points, probability, review = score_text(item)
                rid = item["id"]
                edited = self.edits.get(rid)
                row = (
                    criteria["criterion"],
                    points,
                    item["level"] or "—",
                    probability,
                    "수정 예정 · " + edited["level"] if edited else review,
                )
                self.rows.insert("", "end", iid=rid, values=row)
            self.rows.selection_set(s["items"][0]["id"])
        self.detail()

    def selected(self):
        selection = self.rows.selection()
        if not selection or not self.score:
            raise ValueError("검토할 항목을 먼저 선택하세요.")
        rid = selection[0]
        item = next(x for x in self.score["items"] if x["id"] == rid)
        rule = next(x for x in self.rubric["items"] if x["id"] == rid)
        return item, rule

    def detail(self):
        self.details.configure(state="normal")
        self.details.delete("1.0", "end")
        if self.rows.selection() and self.score:
            item, rule = self.selected()
            evidence = item.get("evidence_text") or item.get("evidence") or "제공되지 않음"
            self.details.insert("end", f"{rule['criterion']}\n\n판정 근거 · {evidence}\n")
            for level, value in rule["levels"].items():
                self.details.insert(
                    "end", f"\n{level}  {value['points']:g}점 · {value['description']}"
                )
            if item["id"] in self.edits:
                self.details.insert("end", "\n수정 사유 · " + self.edits[item["id"]]["reason"])
            elif item.get("reviewer_reason"):
                self.details.insert("end", "\n검수 사유 · " + item["reviewer_reason"])
            for comment in (self.feedback or {}).get("comments", []):
                if comment["criterion_id"] == item["id"]:
                    self.details.insert(
                        "end", "\n\n학생 피드백 · " + comment["text"] + "\n" + comment["quote"]
                    )
        self.details.configure(state="disabled")

    def edit_item(self):
        item, rule = self.selected()
        if self.score["status"] == "expert_final":
            raise ValueError("이미 확정된 결과입니다.")
        levels = ", ".join(rule["levels"])
        level = simpledialog.askstring(
            "등급 수정",
            f"{rule['criterion']}\n선택 가능한 등급 · {levels}",
            initialvalue=item.get("level") or "",
            parent=self.root,
        )
        if level is None:
            return
        if level.strip() not in rule["levels"]:
            raise ValueError("목록에 있는 등급을 입력하세요.")
        reason = simpledialog.askstring(
            "검수 사유", "원문을 어떻게 판단했는지 적으세요.", parent=self.root
        )
        if reason is None:
            return
        if not reason.strip():
            raise ValueError("등급 수정에는 사유가 필요합니다.")
        self.edits[item["id"]] = {"level": level.strip(), "reason": reason.strip()}
        self.render()
        self.rows.selection_set(item["id"])

    def confirm_score(self):
        self.invalidate()
        if not self.score or self.score["status"] == "expert_final":
            raise ValueError("확정할 채점 제안이 필요합니다.")
        result = finalize(
            self.rubric,
            self.score,
            {"proposal_hash": digest(self.score), "items": self.edits},
            self.variables["reviewer"].get().strip(),
        )
        self.set_score(result)
        self.status.set("강사 검수를 확정했습니다.")

    def open_feedback_review(self):
        from .feedback_workflow_ui import open_feedback_review

        self.invalidate()
        if not self.score or not self.rubric or self.edits:
            raise ValueError("먼저 채점 결과를 열고, 수정 중인 점수를 확정하세요.")
        rubric, answer, score = self.rubric, self.text("answer"), self.score

        def current():
            return (
                self.score is score
                and self.rubric is rubric
                and not self.edits
                and self.text("answer") == answer
                and self.signature() == self.binding
            )

        return open_feedback_review(
            self,
            rubric,
            answer,
            score,
            self.feedback_review,
            self.feedback,
            current=current,
            save=lambda bundle: setattr(self, "feedback_review", bundle),
            caption="한 답안",
            question=rubric.get("id") or rubric["problem"].splitlines()[0],
            case_key=digest([rubric, answer]),
            roster_names=(),
        )

    def generate_feedback(self):
        self.invalidate()
        if not self.score or self.score["status"] != "expert_final":
            raise ValueError("학생 피드백을 만들려면 먼저 강사 검수를 확정하세요.")
        rubric, score, answer = self.rubric, self.score, self.text("answer")

        def ready(value):
            if self.score is not score or answer != self.text("answer"):
                self.status.set("채점 기록이 변경되어 피드백을 적용하지 않았습니다.")
                return
            self.feedback = value
            self.detail()
            self.status.set("항목을 선택해 피드백의 내용과 인용을 확인하세요.")

        self.single.run(
            "학생 피드백",
            lambda p, gen: feedback_draft(rubric, answer, score, p, "rewrite", generate_fn=gen),
            ready,
            valid=lambda: self.score is score and answer == self.text("answer"),
        )

    def export(self):
        self.invalidate()
        if not self.score:
            raise ValueError("저장할 채점 결과가 없습니다.")
        if self.edits:
            raise ValueError("미확정 수정 사항이 있습니다. 검수를 확정한 뒤 저장하세요.")
        name = filedialog.asksaveasfilename(
            parent=self.root, defaultextension=".json", initialfile="grading-result.json"
        )
        if name:
            save_json(
                name,
                {
                    "rubric": self.rubric,
                    "answer": self.text("answer"),
                    "score": self.score,
                    "feedback": self.feedback,
                    "feedback_review": self.feedback_review,
                    "review_threshold": NOTICE,
                },
            )
            self.status.set("결과를 저장했습니다. " + Path(name).name)


def main(argv=None):
    parser = argparse.ArgumentParser(description="범용 서술형 채점실")
    parser.add_argument(
        "--smoke-test", action="store_true", help="open Tk and verify the offline example"
    )
    options = parser.parse_args(argv)
    root = tk.Tk()
    if options.smoke_test:
        root.withdraw()
    desk = GradingDesk(root)
    if options.smoke_test:
        try:
            desk.load_demo()
            root.update()
            if desk.score is None or desk.score["total"] != 6 or desk.score["maximum"] != 10:
                raise RuntimeError("offline GUI fixture did not produce 6/10")
            feedback_window = desk.open_feedback_review()
            root.update()
            if not feedback_window.winfo_exists() or not feedback_window.ribbon.get():
                raise RuntimeError("The feedback review window did not open on the offline example")
            feedback_window.destroy()
            desk.exam.load_demo()
            root.update()
            sample = desk.exam.snapshot()["students"][0]["result"]
            if (sample["total"], sample["maximum"], sample["complete"]) != (7, 10, 2):
                raise RuntimeError("offline exam fixture did not produce 7/10 across two questions")
            # Exercise the PDFium binary and raster backend included in packaged apps.
            from tempfile import TemporaryDirectory

            import pypdfium2 as pdfium
            from jwt.algorithms import get_default_algorithms

            from .auto_pipeline import run_auto_exam
            from .exam import demo_exam
            from .exam_input import preview_png, read_exam_file
            from .exam_pdf_export import save_student_pdfs
            from .student_pdf import save_return_pdfs

            if "RS256" not in get_default_algorithms():
                raise RuntimeError("ChatGPT sign-in requires the bundled RSA verification backend")

            with TemporaryDirectory() as folder:
                pdf_path = Path(folder, "smoke.pdf")
                with pdfium.PdfDocument.new() as pdf:
                    pdf.new_page(200, 200).close()
                    pdf.save(pdf_path)
                pdf_source = read_exam_file(pdf_path)
                if len(pdf_source["pages"]) != 1 or not preview_png(
                    pdf_path, pdf_source, 1
                ).startswith(b"\x89PNG"):
                    raise RuntimeError("PDF preview check failed")
                output = save_student_pdfs(pdf_path, pdf_source, {"S01": [1]}, folder)
                with pdfium.PdfDocument(output / "001_S01.pdf") as student_pdf:
                    if len(student_pdf) != 1:
                        raise RuntimeError("Student PDF export check failed")
                exam, result = demo_exam()
                student = "가상 학생"
                returns = save_return_pdfs(folder, {student: exam}, {student: result})
                (returned_pdf,) = returns.glob("*.pdf")
                pages = read_exam_file(returned_pdf)["pages"]
                text = "".join("".join(page["text"] for page in pages).split())
                if "가상학생" not in text or "점수미확정" not in text or "7/10" in text:
                    raise RuntimeError("Bundled return PDF did not retain its Korean text")
                # Exercise the new bundled workflow without credentials or network calls.
                desk.exam.auto_class()
                root.update()
                paper = Path(folder, "paper.md")
                answers = Path(folder, "unassigned.md")
                paper.write_text("문제 1 (5점)\n평균을 설명하시오.", encoding="utf-8")
                answers.write_text("문제 1\n학생 식별자가 없는 풀이입니다.", encoding="utf-8")

                def offline(*args, **kwargs):
                    raise RuntimeError("Unexpected external request in the desktop smoke test")

                job = run_auto_exam(
                    paper, answers, None, folder, generate_fn=offline, decision_fn=offline
                )
                if (
                    job["summary"]["new_requests"]
                    or not job["issues"]
                    or not Path(job["rubric_path"]).is_file()
                ):
                    raise RuntimeError("Automatic exam intake failed to retain the unassigned page")
        finally:
            root.destroy()
        return 0
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
