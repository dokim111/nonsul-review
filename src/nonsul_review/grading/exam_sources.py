"""Review imported pages and optional paid transcriptions before applying the entire exam."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from .exam_input import (
    TEXT_EXTENSIONS,
    document_text,
    preview_png,
    read_exam_file,
    transcribe_exam_page,
)
from .providers import GEN

_STATUS = {
    "ready": "사용",
    "review": "원본 대조",
    "needs_transcription": "전사 필요",
    "excluded": "제외",
}


def review_files(desk, paths, on_done):
    """Open a local review window, then call on_done only after all pages are resolved."""
    paths = tuple(Path(p) for p in paths)
    if not paths or desk.busy:
        return
    desk.start(
        "원본 파일 확인",
        None,
        lambda: [read_exam_file(p) for p in paths],
        lambda docs: PageReview(desk, paths, docs, on_done),
    )


class PageReview:
    def __init__(self, desk, paths, docs, on_done):
        self.desk, self.paths, self.docs, self.on_done = desk, paths, docs, on_done
        self.window = win = tk.Toplevel(desk.root)
        win.title("시험 원본 · 쪽 확인")
        win.geometry("970x680")
        win.minsize(640, 480)
        self.active = None
        self.pending_changes = {}
        self.coordinates = [(i, j) for i, doc in enumerate(docs) for j in range(len(doc["pages"]))]
        self.caption = tk.StringVar()
        self.notice = tk.StringVar()
        self.provider = tk.StringVar(value=desk.provider())
        shell = ttk.Frame(win, padding=12)
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text="문항·답안 원본 확인", style="Summary.TLabel").pack(anchor="w")
        ttk.Label(
            shell,
            text="원본과 수식 및 문항 번호를 대조하세요. 첨삭본은 학생 원문과 조교가 덧쓴 점수·설명을 구분해 주세요.",
            wraplength=870,
        ).pack(anchor="w", pady=(3, 7))
        panes = ttk.Panedwindow(shell, orient="horizontal")
        panes.pack(fill="both", expand=True)
        sidebar = ttk.Frame(panes)
        editor = ttk.Frame(panes, padding=(8, 0, 0, 0))
        panes.add(sidebar, weight=1)
        panes.add(editor, weight=3)
        self.pages = tk.Listbox(sidebar, width=28, exportselection=False, highlightthickness=0)
        nav = ttk.Scrollbar(sidebar, orient="vertical", command=self.pages.yview)
        self.pages.configure(yscrollcommand=nav.set)
        nav.pack(side="right", fill="y")
        self.pages.pack(fill="both", expand=True)
        self.pages.bind("<<ListboxSelect>>", self.select_page)
        ttk.Label(editor, textvariable=self.caption, wraplength=510).pack(anchor="w")
        self.text = ScrolledText(editor, height=12, width=38, wrap="word")
        self.text.pack(fill="both", expand=True, pady=5)
        self.text.bind("<<Modified>>", self.changed)
        tools = ttk.Frame(editor)
        tools.pack(fill="x")
        for label, fn in [
            ("원본 미리보기", self.preview),
            ("이 쪽 확인", self.approve),
            ("이 쪽 제외", self.exclude),
        ]:
            ttk.Button(tools, text=label, command=fn).pack(side="left", padx=2)
        cloud = ttk.Frame(shell)
        cloud.pack(fill="x", pady=8)
        ttk.Label(cloud, text="전사할 API").pack(side="left")
        ttk.Combobox(
            cloud, width=10, textvariable=self.provider, state="readonly", values=tuple(GEN)
        ).pack(side="left", padx=(3, 6))
        ttk.Button(cloud, text="선택한 쪽 전사", command=lambda: self.ocr(False)).pack(
            side="left", padx=2
        )
        ttk.Button(cloud, text="글자 없는 쪽 일괄 전사", command=lambda: self.ocr(True)).pack(
            side="left", padx=2
        )
        bottom = ttk.Frame(shell)
        bottom.pack(fill="x")
        ttk.Button(bottom, text="취소", command=self.cancel).pack(side="right", padx=2)
        ttk.Button(
            bottom, text="확인한 파일 사용", command=self.finish, style="Primary.TButton"
        ).pack(side="right", padx=2)
        ttk.Label(shell, textvariable=self.notice, wraplength=800).pack(fill="x", pady=(5, 0))
        win.protocol("WM_DELETE_WINDOW", self.cancel)
        self._draw(0)
        win.transient(desk.root)

    def _page(self, index):
        i, j = self.coordinates[index]
        return self.docs[i]["pages"][j]

    def _draw(self, index):
        self.active = None
        self.pages.delete(0, "end")
        for k, (fi, _) in enumerate(self.coordinates):
            page = self._page(k)
            state = "편집 중" if k in self.pending_changes else _STATUS[page["status"]]
            self.pages.insert("end", f"{self.docs[fi]['name']}  ·  {page['number']}쪽  ·  {state}")
        self.pages.selection_set(index)
        self.pages.see(index)
        self._show(index)

    def _show(self, index):
        self.active = index
        page = self._page(index)
        fi, _ = self.coordinates[index]
        self.caption.set(
            f"{self.docs[fi]['name']} · {page['number']}쪽  {_STATUS[page['status']]}\n{page['note']}"
        )
        self.text.delete("1.0", "end")
        self.text.insert("end", self.pending_changes.get(index, page["text"]))
        self.text.edit_modified(False)

    def changed(self, _event=None):
        if self.active is None or not self.text.edit_modified():
            return
        self.text.edit_modified(False)
        content = self.text.get("1.0", "end-1c")
        if content == self._page(self.active)["text"]:
            self.pending_changes.pop(self.active, None)
        else:
            self.pending_changes[self.active] = content
            self.notice.set("수정한 내용을 저장하려면 ‘이 쪽 확인’을 누르세요.")

    def select_page(self, _event=None):
        selection = self.pages.curselection()
        if selection and selection[0] != self.active:
            self.changed()
            self._show(selection[0])

    def approve(self):
        if self.desk.busy:
            return
        self.changed()
        k = self.active
        record = self._page(k)
        text = self.text.get("1.0", "end-1c")
        if not text.strip():
            self.notice.set("전사문을 먼저 입력하세요. 백지는 ‘이 쪽 제외’를 사용하세요.")
            return
        if k in self.pending_changes:
            record["source_before_edit"] = record.get("source_before_edit", record["source"])
            record["source"] = "manual_review"
            if record.get("blocks"):
                record["blocks_before_edit"] = record.pop("blocks")
        record.update(text=text, status="ready", note="원본 대조 완료", reviewed=True)
        self.pending_changes.pop(k, None)
        self._draw(min(k + 1, len(self.coordinates) - 1))
        self.notice.set("확인한 쪽을 저장했습니다.")

    def exclude(self):
        if self.desk.busy:
            return
        k = self.active
        i, _ = self.coordinates[k]
        record = self._page(k)
        if not messagebox.askyesno(
            "쪽 제외",
            f"{self.docs[i]['name']} {record['number']}쪽을 시험 입력에서 제외할까요?",
            parent=self.window,
        ):
            return
        self.pending_changes.pop(k, None)
        record.update(status="excluded", note="사용자가 제외한 쪽", reviewed=True)
        self._draw(min(k + 1, len(self.coordinates) - 1))

    def preview(self):
        index = self.active
        i, j = self.coordinates[index]
        path, doc = self.paths[i], self.docs[i]
        if path.suffix.lower() in TEXT_EXTENSIONS:
            self.notice.set("이 파일의 텍스트는 오른쪽 편집창에 표시됩니다.")
            return
        try:
            data = preview_png(path, doc, j + 1)
            picture = tk.PhotoImage(master=self.window, data=data)
        except Exception as exc:
            self.notice.set(f"원본 미리보기를 열 수 없습니다. {exc}")
            return
        win = tk.Toplevel(self.window)
        win.title(f"{path.name} · {j + 1}쪽")
        frame = ttk.Frame(win)
        frame.pack(fill="both", expand=True)
        canvas = tk.Canvas(
            frame,
            width=min(850, picture.width()),
            height=min(720, picture.height()),
            background="white",
        )
        xbar = ttk.Scrollbar(frame, orient="horizontal", command=canvas.xview)
        ybar = ttk.Scrollbar(frame, orient="vertical", command=canvas.yview)
        canvas.configure(
            xscrollcommand=xbar.set,
            yscrollcommand=ybar.set,
            scrollregion=(0, 0, picture.width(), picture.height()),
        )
        canvas.grid(row=0, column=0, sticky="nsew")
        xbar.grid(row=1, column=0, sticky="ew")
        ybar.grid(row=0, column=1, sticky="ns")
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        canvas.create_image(0, 0, image=picture, anchor="nw")
        canvas.picture = picture

    def ocr(self, batch):
        if self.desk.busy:
            return
        self.changed()
        provider = self.provider.get()
        selected = (
            [
                k
                for k, (i, _) in enumerate(self.coordinates)
                if self._page(k)["status"] == "needs_transcription"
                and self.paths[i].suffix.lower() not in TEXT_EXTENSIONS
            ]
            if batch
            else [self.active]
        )
        if not selected:
            self.notice.set("글자가 없는 미전사 쪽이 없습니다.")
            return
        if any(
            self.paths[self.coordinates[k][0]].suffix.lower() in TEXT_EXTENSIONS for k in selected
        ):
            self.notice.set("텍스트 문서는 직접 읽고 수정할 수 있습니다.")
            return
        if any(k in self.pending_changes for k in selected):
            self.notice.set("전사 전에 편집한 쪽을 확인하여 저장하세요.")
            return
        addresses = {}
        for k in selected:
            i, _ = self.coordinates[k]
            addresses.setdefault(i, []).append(str(self._page(k)["number"]))
        targets = "\n".join(
            f"{self.paths[i].name} · {', '.join(nums)}쪽" for i, nums in addresses.items()
        )
        if not messagebox.askyesno(
            "선택한 원본 쪽을 AI로 전사",
            f"{targets}\n\n{provider} 개발자 API로 원본 이미지 {len(selected)}쪽을 보냅니다. "
            "이름·필기가 함께 전송되며 API 요금이 발생할 수 있습니다. 이 쪽들의 전사를 진행할까요?",
            parent=self.window,
        ):
            return

        def transcribe():
            results = []
            for k in selected:
                i, j = self.coordinates[k]
                try:
                    page = transcribe_exam_page(
                        self.paths[i], self.docs[i], j + 1, provider, consent=True
                    )
                except Exception as exc:
                    return results, f"{self.paths[i].name} {j + 1}쪽에서 중단했습니다. {exc}"
                results.append((k, page))
            return results, ""

        def done(result):
            if not self.window.winfo_exists():
                return
            self.changed()
            results, error = result
            for k, page in results:
                i, j = self.coordinates[k]
                self.docs[i]["pages"][j] = page
            self._draw(selected[0])
            self.notice.set(
                f"{len(results)}쪽 전사 완료. 원본을 대조한 뒤 ‘이 쪽 확인’을 누르세요. " + error
            )

        self.notice.set("선택한 원본 쪽의 API 전사를 준비합니다.")
        self.desk.start("시험 쪽 전사", provider, transcribe, done)

    def finish(self):
        if self.desk.busy:
            return
        self.changed()
        if self.pending_changes:
            self._draw(next(iter(self.pending_changes)))
            self.notice.set("편집한 쪽을 먼저 확인하세요.")
            return
        for k in range(len(self.coordinates)):
            if self._page(k)["status"] not in ("ready", "excluded"):
                self._draw(k)
                self.notice.set("아직 확인하지 않은 쪽입니다. 원문을 대조하거나 백지를 제외하세요.")
                return
        try:
            for doc in self.docs:
                document_text(doc)
            self.on_done(self.docs)
        except Exception as exc:
            self.notice.set(f"파일을 적용하지 못했습니다. {exc}")
            return
        self.window.destroy()

    def cancel(self):
        if self.desk.busy:
            self.notice.set("진행 중인 요청이 끝난 뒤 닫을 수 있습니다.")
            return
        self.window.destroy()
