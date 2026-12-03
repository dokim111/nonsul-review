"""Inspect the source transcript alongside the exact response submitted for one question."""

from __future__ import annotations

import re
import tkinter as tk
from tkinter import ttk


class AnswerMappingPane(ttk.Frame):
    def __init__(self, tabs, edit_source):
        super().__init__(tabs, padding=9)
        from .app import reading_area

        self.edit_source = edit_source
        self.entries = {}
        self.current_page = None
        self.page = tk.StringVar(self)
        self.last_question = None
        self.student = tk.StringVar(self)
        self.question = tk.StringVar(self)
        self.status = tk.StringVar(self)
        self.route = tk.StringVar(self)
        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(0, 5))
        ttk.Label(bar, text="학생").pack(side="left")
        self.people = ttk.Combobox(bar, textvariable=self.student, state="readonly", width=17)
        self.people.pack(side="left", padx=(5, 12))
        ttk.Label(bar, text="문항").pack(side="left")
        self.questions = ttk.Combobox(bar, textvariable=self.question, state="readonly", width=7)
        self.questions.pack(side="left", padx=5)
        self.edit = ttk.Button(bar, text="원본 쪽 확인·수정", command=self.edit_page)
        self.edit.pack(side="right")
        self.people.bind("<<ComboboxSelected>>", self.select_student)
        self.questions.bind("<<ComboboxSelected>>", self.render)

        status_bar = ttk.Frame(self)
        status_bar.pack(fill="x", pady=(1, 6))
        self.title = ttk.Label(status_bar, text="", style="Summary.TLabel")
        self.title.pack(anchor="w")
        self.caption = ttk.Label(status_bar, textvariable=self.status, wraplength=600)
        self.caption.pack(anchor="w")
        self.columns = ttk.Panedwindow(self, orient="horizontal")
        self.columns.pack(fill="both", expand=True)
        for heading, field in (("쪽별 전사 원문", "source"), ("이 문항에 연결한 답안", "answer")):
            panel = ttk.Frame(self.columns, padding=(3, 2))
            self.columns.add(panel, weight=1)
            header = ttk.Frame(panel)
            header.pack(fill="x", pady=(0, 4))
            ttk.Label(header, text=heading, style="Summary.TLabel").pack(side="left")
            if field == "source":
                self.pages = ttk.Combobox(header, textvariable=self.page, state="readonly", width=7)
                self.pages.bind("<<ComboboxSelected>>", self.render)
            box = reading_area(panel, 7, width=18)
            box.pack(fill="both", expand=True)
            box.configure(state="disabled")
            setattr(self, field, box)
        ttk.Label(self, textvariable=self.route, style="Hint.TLabel", wraplength=550).pack(
            anchor="w", pady=(3, 0)
        )
        self.bind(
            "<Configure>",
            lambda event: self.caption.configure(wraplength=max(230, event.width - 26)),
        )

    def load(self, workspace):
        self.last_question = None
        self.entries = {r["name"]: r for r in (workspace or {}).get("students", [])}
        self.people.configure(values=list(self.entries))
        self.student.set(next(iter(self.entries), ""))
        self.select_student()
        return bool(self.entries)

    def select_student(self, _event=None):
        entry = self.entries.get(self.student.get(), {})
        ids = [q["id"] for q in entry.get("reviewed_exam", {}).get("questions", [])]
        self.questions.configure(values=ids)
        self.question.set(ids[0] if ids else "")
        self.render()

    @staticmethod
    def _put(widget, text):
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", text)
        widget.configure(state="disabled")

    def render(self, _event=None):
        entry = self.entries.get(self.student.get(), {})
        exam = entry.get("reviewed_exam", {})
        qid = self.question.get()
        question = next((q for q in exam.get("questions", []) if q["id"] == qid), {})
        audit = exam.get("answer_heading_review") or {}
        pages = [p for doc in entry.get("source_documents", []) for p in doc.get("pages", [])]
        labels = [m for m in audit.get("labels", []) if m["candidate"] == qid]
        selected = question.get("answer_pages", []) or [m["page"] for m in labels]
        display = [p for p in pages if not selected or p["number"] in selected]
        options = {f"{p['number']}쪽": p for p in display}
        self.pages.configure(values=list(options))
        key = (self.student.get(), qid)
        if self.last_question != key or self.page.get() not in options:
            self.page.set(next(iter(options), ""))
        self.last_question = key
        if len(options) > 1:
            self.pages.pack(side="right")
        else:
            self.pages.pack_forget()
        current = options.get(self.page.get())
        display = [current] if current else []
        self.current_page = current["number"] if current else None
        self.edit.state(["!disabled"] if display else ["disabled"])
        original = []
        sources = []
        for page in display:
            before = page.get("before_manual", {})
            text = before.get("text") or page.get("text", "")
            shown = before if before.get("text") else page
            model = shown.get("response_model") or shown.get("requested_model")
            label = model or {
                "pdf_text": "PDF 글자",
                "local_text": "텍스트 파일",
                "manual_review": "강사 수정",
                "auto_transcription": "모델 미표기",
            }.get(shown.get("source"), "원자료")
            sources.append(str(label))
            original.append(f"{page['number']}쪽\n{text}")
        self._put(self.source, "\n\n".join(original))
        self._put(self.answer, question.get("answer", "") or "연결된 답안이 없습니다.")
        if audit.get("status") == "mapped" and labels:
            self.title.configure(text=f"{labels[0]['label']}  →  {qid}   ·   시험지와 연결")
        elif audit.get("status") == "review":
            self.title.configure(text="문항 연결 보류")
        else:
            self.title.configure(
                text=f"{qid}   ·   시험지 문항" if question else "문항을 선택하세요"
            )
        self.status.set(audit.get("reason", ""))
        self.route.set("원문 출처  " + ", ".join(dict.fromkeys(sources)) if sources else "")
        if labels:
            self.source.tag_configure("marker", background="#d6ece7", foreground="#174d43")
            for mark in labels:
                if mark["page"] != self.current_page:
                    continue
                start = "1.0"
                # Highlight a heading only when it starts a line, not the same number in math.
                pattern = r"^[ \t]*" + re.escape(mark["label"])
                found = self.source.search(pattern, start, stopindex="end", regexp=True)
                if found:
                    self.source.tag_add("marker", found, f"{found} lineend")
                    self.source.see(found)

    def edit_page(self):
        if self.current_page is not None:
            self.edit_source(self.current_page)
