"""Inspect the saved decisions for one question across the class, without regrading."""

import tkinter as tk
from collections import Counter
from dataclasses import dataclass, field
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText

from .common import blocks, digest

REVIEW_NOTICE = 0.65
LOW = "확률 경고"
SCORED = "확률 기준 이상"
NO_PROBABILITY = "확률 미제공"
HELD = "판정 보류"
ERROR = "처리 오류"
BLANK = "공란·전사 없음"
UNGRADED = "미채점"
EDITED = "강사 변경"


def item_state(item):
    """Keep zero points, withheld decisions and a missing probability distinct."""
    if item is None or any(
        reason.startswith("malformed_or_missing_item") for reason in item.get("review_reasons", [])
    ):
        return ERROR
    if "reviewer_reason" in item:
        return EDITED
    if item.get("points") is None:
        return HELD
    probability = item.get("raw_probability")
    if probability is None:
        return NO_PROBABILITY
    return LOW if probability < REVIEW_NOTICE else SCORED


@dataclass
class CriterionGroup:
    version: str
    problem: str
    teacher: str
    rubric: dict
    per_rule: dict = field(default_factory=dict)
    answers: list = field(default_factory=list)

    def add(self, student, text, row, has_result):
        score = (row or {}).get("score")
        items = {item["id"]: item for item in (score or {}).get("items", [])}
        # Front matter alone is also an empty answer in the grading engine.
        try:
            empty = not blocks(text)
        except ValueError:
            empty = False
        if not row:
            state = ERROR if has_result else UNGRADED
        elif not score:
            state = ERROR
        elif empty:
            state = BLANK
        else:
            state = None

        details = []
        for rule in self.rubric.get("items", []):
            rid = rule["id"]
            item = items.get(rid)
            status = state or item_state(item)
            self.per_rule.setdefault(rid, Counter())[status] += 1
            value = f"{rid} · {status}"
            if item:
                if item["points"] is not None:
                    value += f" · {item['points']:g}점"
                if item.get("raw_probability") is not None:
                    value += f" · 미보정 확률 {item['raw_probability']:.4f}"
                if item.get("evidence_text"):
                    value += f"\n  인용: {item['evidence_text']}"
            details.append(value)
        if not state:
            if score.get("status") == "expert_final":
                state = "강사 확정"
            elif score.get("total") is None:
                state = HELD
            else:
                state = "점수 제안"
        error = (row or {}).get("error")
        if error:
            details.append(f"오류 기록: {error}")
        self.answers.append((student, text, state, details))


def question_groups(exams, results, question_id):
    """Group only identical question/rubric inputs; never guess an unrecorded version."""
    groups = {}
    for student, exam in exams.items():
        question = next((q for q in exam["questions"] if q["id"] == question_id), None)
        if question is None:
            continue
        result = results.get(student)
        row = next((r for r in (result or {}).get("questions", []) if r["id"] == question_id), None)
        rubric = (row or {}).get("rubric") or {}
        version = digest(rubric) if rubric else ""
        problem = (
            row["problem"]
            if row
            else "\n\n".join(
                part.strip()
                for part in (exam.get("context", ""), question["problem"])
                if part.strip()
            )
        )
        teacher = question.get("teacher", "")
        key = version, problem, teacher
        if key not in groups:
            groups[key] = CriterionGroup(version, problem, teacher, rubric)
        answer = row["answer"] if row else question.get("answer", "")
        groups[key].add(student, answer, row, result is not None)
    return sorted(groups.values(), key=lambda group: not group.version)


def group_title(group):
    version = f"기준 {group.version[:12]}" if group.version else "적용 기준 미기록"
    return f"{version} · {len(group.answers)}명"


def audit_text(group):
    states = Counter(status for _, _, status, _ in group.answers)
    parts = [
        " · ".join(f"{status} {count}명" for status, count in states.items()),
        "",
        "문제 원문",
        group.problem,
        "",
        "입력한 채점 기준",
        group.teacher or "제공된 채점 기준 없음",
        "",
        "채점에 적용한 세부 기준",
    ]
    if not group.rubric:
        parts.append("이 답안에는 적용한 기준이 기록되지 않았습니다.")
    for rule in group.rubric.get("items", []):
        parts.append(f"{rule['id']} · {rule['criterion']}")
        for level in rule["levels"].values():
            parts.append(f"  {level['points']:g}점  {level['description']}")
        for citation in rule.get("citations") or []:
            if isinstance(citation, dict) and citation.get("quote"):
                parts.append(f"  출처 {citation.get('source', '')} · {citation['quote']}")
        parts.append("")
    return "\n".join(parts)


def answers_text(groups):
    sections = []
    for group in groups:
        sections.append(group_title(group))
        for name, text, status, details in group.answers:
            sections.append(
                "\n".join([f"{name} · {status}", text or "(답안 텍스트 없음)", *details])
            )
    return "\n\n".join(sections)


def open_question_review(parent, exams, results, initial_question=None):
    ids = list(dict.fromkeys(q["id"] for exam in exams.values() for q in exam["questions"]))
    if not ids:
        return
    win = tk.Toplevel(parent)
    win.title("문항별 기준 점검")
    win.geometry("960x650")
    win.minsize(610, 410)
    win.transient(parent)
    win.grab_set()

    def close():
        win.destroy()
        if parent.winfo_exists():
            parent.grab_set()

    win.protocol("WM_DELETE_WINDOW", close)
    panel = ttk.Frame(win, padding=14)
    panel.pack(fill="both", expand=True)
    bar = ttk.Frame(panel)
    bar.pack(fill="x")
    ttk.Label(bar, text="문항").pack(side="left")
    selected = tk.StringVar(win, value=initial_question if initial_question in ids else ids[0])
    picker = ttk.Combobox(bar, textvariable=selected, values=ids, state="readonly", width=12)
    picker.pack(side="left", padx=(5, 12))
    version = tk.StringVar(win)
    ttk.Label(bar, text="적용 기준").pack(side="left")
    versions = ttk.Combobox(bar, textvariable=version, state="readonly", width=34)
    versions.pack(side="left", padx=5)
    ttk.Button(bar, text="닫기", command=close).pack(side="right")
    book = ttk.Notebook(panel)
    book.pack(fill="both", expand=True, pady=(8, 0))
    criteria, students = ttk.Frame(book, padding=6), ttk.Frame(book, padding=6)
    book.add(criteria, text="기준별 경고와 원문")
    book.add(students, text="문항 전체 학생 풀이")
    ttk.Label(
        criteria,
        wraplength=820,
        text="경고는 확률이 있는 숫자 제안 중 미보정 확률이 0.65 미만인 건수입니다. "
        "경고율로 채점 정확도를 추정할 수 없습니다. 공란·전사 없음은 원본을 확인하세요.",
    ).pack(anchor="w")
    columns = ("기준", "경고/확률 있는 제안", NO_PROBABILITY, HELD, BLANK, ERROR, EDITED)
    table_frame = ttk.Frame(criteria)
    table_frame.pack(fill="x", pady=(5, 0))
    table = ttk.Treeview(table_frame, columns=columns, show="headings", height=4)
    for i, col in enumerate(columns):
        table.heading(col, text=col)
        table.column(col, width=(180 if i < 2 else 85), minwidth=50)
    scrollbar = ttk.Scrollbar(table_frame, orient="vertical", command=table.yview)
    table.configure(yscrollcommand=scrollbar.set)
    scrollbar.pack(side="right", fill="y")
    table.pack(side="left", fill="x", expand=True)
    source_text = ScrolledText(criteria, wrap="word", height=8, state="disabled")
    source_text.pack(fill="both", expand=True, pady=(4, 0))
    all_text = ScrolledText(students, wrap="word", state="disabled")
    all_text.pack(fill="both", expand=True)

    def replace(widget, value):
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", value)
        widget.configure(state="disabled")

    current = []

    def show_version(_event=None):
        index = versions.current()
        if index < 0:
            return
        group = current[index]
        table.delete(*table.get_children())
        for rule in group.rubric.get("items", []):
            counts = group.per_rule[rule["id"]]
            denominator = counts[LOW] + counts[SCORED]
            table.insert(
                "",
                "end",
                values=(
                    f"{rule['id']} · {rule['criterion']}",
                    f"{counts[LOW]} / {denominator}",
                    counts[NO_PROBABILITY],
                    counts[HELD],
                    counts[BLANK],
                    counts[ERROR],
                    counts[EDITED],
                ),
            )
        replace(source_text, audit_text(group))

    def show_question(_event=None):
        current[:] = question_groups(exams, results, selected.get())
        versions.configure(values=[f"{i + 1}. {group_title(g)}" for i, g in enumerate(current)])
        versions.current(0)
        show_version()
        replace(all_text, answers_text(current))

    picker.bind("<<ComboboxSelected>>", show_question)
    versions.bind("<<ComboboxSelected>>", show_version)
    show_question()
    return win
