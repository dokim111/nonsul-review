"""Review imported pages and optional paid transcriptions before applying the entire exam."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import messagebox, simpledialog, ttk
from tkinter.scrolledtext import ScrolledText

from .exam_input import (
    TEXT_EXTENSIONS,
    document_text,
    preview_png,
    read_exam_file,
    transcribe_exam_page,
)
from .exam_ranges import format_ranges, parse_ranges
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
        self.range_excluded = {}
        self.coordinates = [(i, j) for i, doc in enumerate(docs) for j in range(len(doc["pages"]))]
        self.caption = tk.StringVar()
        self.notice = tk.StringVar()
        self.progress = tk.StringVar()
        self.provider = tk.StringVar(value=desk.provider())
        shell = ttk.Frame(win, padding=12)
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text="문항·답안 원본 확인", style="Summary.TLabel").pack(anchor="w")
        ttk.Label(
            shell,
            text="원본과 수식 및 문항 번호를 대조하세요. 첨삭본은 학생 원문과 조교가 덧쓴 점수·설명을 구분해 주세요.",
            wraplength=870,
        ).pack(anchor="w", pady=(3, 1))
        ttk.Label(shell, textvariable=self.progress, style="Hint.TLabel", wraplength=870).pack(
            anchor="w", pady=(0, 6)
        )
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
            ("사용할 쪽 지정…", self.select_range),
            ("이 쪽 확인", self.approve),
            ("이 쪽 제외", self.exclude),
        ]:
            ttk.Button(tools, text=label, command=fn).pack(side="left", padx=2)
        cloud = ttk.Frame(shell)
        cloud.pack(fill="x", pady=8)
        ttk.Button(
            cloud, text="구독으로 전사", style="Primary.TButton", command=self.subscription_ocr
        ).pack(side="left", padx=(0, 8))
        ttk.Label(cloud, text="개발자 API").pack(side="left")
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
        self._draw(self._next_review(0))
        win.transient(desk.root)

    def _page(self, index):
        i, j = self.coordinates[index]
        return self.docs[i]["pages"][j]

    def _needs_review(self, k):
        return k in self.pending_changes or self._page(k)["status"] not in ("ready", "excluded")

    def _next_review(self, start):
        count = len(self.coordinates)
        for step in range(count):
            k = (start + step) % count
            if self._needs_review(k):
                return k
        return min(start, count - 1)

    def _draw(self, index):
        self.active = None
        self.pages.delete(0, "end")
        for k, (fi, _) in enumerate(self.coordinates):
            page = self._page(k)
            state = "편집 중" if k in self.pending_changes else _STATUS[page["status"]]
            self.pages.insert("end", f"{self.docs[fi]['name']}  ·  {page['number']}쪽  ·  {state}")
        self._update_progress()
        self.pages.selection_set(index)
        self.pages.see(index)
        self._show(index)

    def _update_progress(self):
        remaining = sum(self._needs_review(k) for k in range(len(self.coordinates)))
        self.progress.set(
            f"전체 {len(self.coordinates)}쪽 · 확인할 쪽 {remaining}개. "
            + (
                "‘사용’으로 표시된 쪽은 한꺼번에 적용됩니다."
                if remaining
                else "‘확인한 파일 사용’을 누르면 함께 적용합니다."
            )
        )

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
        previously_edited = self.active in self.pending_changes
        if content == self._page(self.active)["text"]:
            self.pending_changes.pop(self.active, None)
        else:
            self.pending_changes[self.active] = content
            self.notice.set("수정한 내용을 저장하려면 ‘이 쪽 확인’을 누르세요.")
        if previously_edited != (self.active in self.pending_changes):
            self._update_progress()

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
        self.range_excluded.pop(k, None)
        self._draw(self._next_review(k + 1))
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
        if record["status"] != "excluded":
            self.range_excluded[k] = dict(record)
        record.update(status="excluded", note="사용자가 제외한 쪽", reviewed=True)
        self._draw(self._next_review(k + 1))

    def select_range(self):
        if self.desk.busy:
            return
        self.changed()
        file_index, _ = self.coordinates[self.active]
        doc = self.docs[file_index]
        by_number = {
            self._page(k)["number"]: k
            for k, (fi, _) in enumerate(self.coordinates)
            if fi == file_index
        }
        kept = {n for n, k in by_number.items() if self._page(k)["status"] != "excluded"}
        text = simpledialog.askstring(
            "사용할 쪽 지정",
            f"{doc['name']} · 원본 {len(by_number)}쪽\n사용할 원본 쪽을 입력하세요. 예시  7  또는  1-3, 5",
            initialvalue=format_ranges(kept),
            parent=self.window,
        )
        if text is None:
            return
        try:
            chosen = set(parse_ranges(text, by_number))
        except ValueError as error:
            messagebox.showerror("사용할 쪽 지정", str(error), parent=self.window)
            return
        excluded = by_number.keys() - chosen
        if any(by_number[n] in self.pending_changes for n in excluded):
            self.notice.set("제외하려는 쪽에 편집 중인 내용이 있습니다. 먼저 해당 쪽을 확인하세요.")
            return
        manual = {n for n in chosen - kept if by_number[n] not in self.range_excluded}
        if manual:
            self.notice.set(
                f"{format_ranges(manual)}쪽은 개별 제외한 쪽입니다. 원본을 다시 대조하세요."
            )
            return
        if not messagebox.askokcancel(
            "원본 쪽 범위 확인",
            f"{doc['name']}\n사용할 {len(chosen)}쪽 · {format_ranges(chosen)}\n"
            f"제외할 {len(excluded)}쪽 · {format_ranges(excluded) or '없음'}\n\n"
            "제외한 쪽은 일괄 전사와 시험 입력에서 빠집니다. 이 범위를 사용할까요?",
            parent=self.window,
        ):
            return
        for n in chosen - kept:
            k = by_number[n]
            _, j = self.coordinates[k]
            doc["pages"][j] = self.range_excluded.pop(k)
        for n in kept - chosen:
            k = by_number[n]
            page = self._page(k)
            self.range_excluded[k] = dict(page)
            page.update(status="excluded", note="사용할 쪽 지정에서 제외", reviewed=True)
        target = next(
            (by_number[n] for n in sorted(chosen) if self._needs_review(by_number[n])),
            by_number[min(chosen)],
        )
        self._draw(target)
        self.notice.set(
            f"{doc['name']} · 원본 {format_ranges(chosen)}쪽을 사용합니다. 범위는 다시 지정할 수 있습니다."
        )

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
        if not batch and self._page(self.active)["status"] == "excluded":
            self.notice.set("제외한 쪽입니다. 전사하려면 먼저 사용할 범위에 포함하세요.")
            return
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

    def subscription_ocr(self):
        from .subscription_scan import open_scan_subscription

        if not self.desk.busy:
            self.changed()
            open_scan_subscription(self)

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
