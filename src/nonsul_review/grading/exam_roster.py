"""Assign a reviewed scan to students without retranscribing or renumbering its pages."""

from __future__ import annotations

import base64
import re
import tkinter as tk
from collections import Counter
from pathlib import Path
from shutil import rmtree
from tkinter import filedialog, messagebox, ttk

from .exam_input import document_text, preview_png, read_exam_file
from .exam_pdf_export import save_student_pdfs
from .exam_ranges import format_ranges, parse_ranges

LABEL = re.compile(
    r"^\s*(성명|이름|학생명|수험번호)\s*[:：]\s*([가-힣A-Za-z0-9._-]+(?:[ \t]+[가-힣A-Za-z.-]+){0,2})\s*$",
    re.M,
)
UNRESOLVED = "[확인 필요"


def _labels(pages):
    names, numbers = set(), set()
    for page in pages:
        for kind, value in LABEL.findall(page["text"]):
            (numbers if kind == "수험번호" else names).add(value)
    return names, numbers


def allocation_draft(document):
    """Suggest only explicitly labelled pages. Never attribute an unlabelled page to a neighbour."""
    owners = {}
    for page in document["pages"]:
        names, numbers = _labels([page])
        identity = ""
        if len(names) <= 1 and len(numbers) <= 1 and (numbers or names):
            identity = " ".join(sorted(names | numbers))
        if page["status"] == "excluded":
            identity = "제외"
        elif identity == "제외":
            identity = f"{UNRESOLVED} · 학생 표기가 제외 항목과 같음]"
        if identity:
            owners.setdefault(identity, []).append(str(page["number"]))
    return "\n".join(name + ": " + ", ".join(pages) for name, pages in owners.items())


def grouped_draft(document, size, prefix="학생", first=1):
    """Propose physical page groups; keep incomplete groups and ambiguous labels unresolved."""
    try:
        size, first = int(size), int(first)
    except (TypeError, ValueError) as error:
        raise ValueError("쪽 수와 시작 번호는 1 이상의 정수를 입력하세요.") from error
    if not 1 <= size <= 99999 or not 1 <= first <= 99999:
        raise ValueError("쪽 수와 시작 번호는 1~99999 사이로 입력하세요.")
    prefix = prefix.strip()
    if len(prefix) > 60 or any(c in prefix for c in ":：\r\n") or prefix.startswith(UNRESOLVED):
        raise ValueError("학생 번호 앞말은 콜론 없이 60자 이내로 입력하세요.")

    pages = document["pages"]
    chunks = [pages[start : start + size] for start in range(0, len(pages), size)]
    visible = [[p for p in chunk if p["status"] != "excluded"] for chunk in chunks]
    labels = [_labels(chunk) for chunk in visible]
    occurrences = Counter(label for names, numbers in labels for label in names | numbers)
    lines, unresolved = [], 0
    for i, (chunk, included, (names, numbers)) in enumerate(zip(chunks, visible, labels)):
        if not included:
            continue
        hints = names | numbers
        owner = " ".join(sorted(hints)) if hints else f"{prefix}{first + i:02d}"
        reasons = []
        if len(chunk) != size:
            reasons.append(f"끝에 남은 {len(chunk)}쪽")
        if len(names) > 1 or len(numbers) > 1:
            reasons.append("묶음 안의 이름·번호 불일치")
        if any(occurrences[key] > 1 for key in hints) or (not hints and owner in occurrences):
            reasons.append("다른 묶음과 이름·번호 겹침")
        if owner == "제외":
            reasons.append("학생 표기가 제외 항목과 같음")
        if reasons:
            unresolved += 1
            note = " / ".join(reasons + sorted(hints))
            owner = f"{UNRESOLVED} · {note}]"
        lines.append(f"{owner}: {format_ranges([p['number'] for p in included])}")
    excluded = [p["number"] for p in pages if p["status"] == "excluded"]
    if excluded:
        lines.append("제외: " + format_ranges(excluded))
    return "\n".join(lines), unresolved


def page_assignments(document, allocation):
    pages = {p["number"]: p for p in document["pages"]}
    assigned = {}
    groups = {}
    for i, line in enumerate(allocation.splitlines(), 1):
        if not line.strip():
            continue
        name, sep, ranges = line.replace("：", ":", 1).partition(":")
        name = name.strip()
        if name.startswith(UNRESOLVED):
            raise ValueError(
                f"{i}행의 {ranges.strip()}쪽을 대조한 뒤 [확인 필요 …]를 학생 이름이나 ‘제외’로 바꾸세요."
            )
        if not name or not sep or not ranges.strip() or len(name) > 100:
            raise ValueError(f"{i}행을 ‘학생 이름: 1-3, 5’ 형식으로 입력하세요.")
        target = groups.setdefault(name, [])
        try:
            selected = parse_ranges(ranges, pages)
        except ValueError as error:
            raise ValueError(f"{i}행 · {error}") from error
        for n in selected:
            if n in assigned:
                raise ValueError(f"{n}쪽이 중복되었습니다. 이미 ‘{assigned[n]}’에 배정했습니다.")
            if pages[n]["status"] == "excluded" and name != "제외":
                raise ValueError(f"{n}쪽은 원문 확인 때 제외한 쪽입니다. ‘제외’에 넣으세요.")
            assigned[n] = name
            target.append(n)
    missing = sorted(set(pages) - set(assigned))
    if missing:
        raise ValueError(
            "미배정 쪽 · "
            + ", ".join(map(str, missing))
            + "\n학생에게 배정하거나 ‘제외: 쪽 번호’를 명시하세요."
        )
    excluded = sorted(groups.pop("제외", []))
    if not groups:
        raise ValueError("한 명 이상에게 답안을 배정하세요.")
    return groups, excluded


def reviewed_students(document, groups, excluded):
    pages = {p["number"]: p for p in document["pages"]}
    out = {}
    for name, indices in groups.items():
        selected = sorted(indices)
        for n in selected:
            if pages[n]["status"] != "ready":
                raise ValueError(f"{n}쪽의 전사문을 먼저 확인하세요.")
        source = {
            "name": document["name"],
            "sha256": document["sha256"],
            "source_pages": len(document["pages"]),
            "assigned_pages": selected,
            "excluded_pages": excluded,
            "pages": [dict(pages[n]) for n in selected],
        }
        # Keep named originals for the instructor. Remove leading student labels from the
        # grading input to avoid treating the cover name as part of a mathematical answer.
        for_grading = []
        for original in source["pages"]:
            lines = original["text"].splitlines()
            while lines and (not lines[0].strip() or LABEL.fullmatch(lines[0])):
                lines.pop(0)
            if lines:
                for_grading.append({**original, "text": "\n".join(lines)})
        raw = document_text({"name": source["name"], "pages": for_grading}) if for_grading else ""
        out[name] = {"raw": raw, "docs": [source]}
    return out


def split_reviewed(document, allocation):
    return reviewed_students(document, *page_assignments(document, allocation))


def export_class_scan(desk):
    if desk.busy:
        return
    source = filedialog.askopenfilename(
        title="학생들 답안이 들어 있는 원본 PDF", filetypes=[("PDF", "*.pdf")], parent=desk.root
    )
    if source:
        path = Path(source)
        desk.start(
            "원본 PDF 열기",
            None,
            lambda: read_exam_file(path),
            lambda doc: assign_scan(desk, path, doc, None),
        )


def assign_scan(desk, path, document, on_done):
    from .app import reading_area

    win = tk.Toplevel(desk.root)
    win.title("학생별 PDF 먼저 저장" if on_done is None else "한 스캔을 학생별로 나누기")
    win.geometry("800x620")
    win.transient(desk.root)
    win.grab_set()
    main = ttk.Frame(win, padding=12)
    main.pack(fill="both", expand=True)
    bottom = ttk.Frame(main)
    bottom.pack(side="bottom", fill="x", pady=4)
    ttk.Label(
        main, text=f"{document['name']} · 원본 {len(document['pages'])}쪽", style="Summary.TLabel"
    ).pack(anchor="w")
    ttk.Label(
        main,
        text="학생마다 쪽 수가 같으면 배정안을 만들 수 있습니다. 학생 이름과 쪽 범위는 직접 수정할 수 있습니다.",
    ).pack(anchor="w")
    options = ttk.Frame(main)
    options.pack(fill="x", pady=4)
    size = tk.StringVar(win, value="2")
    prefix = tk.StringVar(win, value="학생")
    first = tk.StringVar(win, value="1")
    for label, var, width in (
        ("학생당 원본 쪽 수", size, 5),
        ("번호 앞말", prefix, 8),
        ("시작 번호", first, 5),
    ):
        ttk.Label(options, text=label).pack(side="left")
        ttk.Entry(options, textvariable=var, width=width).pack(side="left", padx=(3, 9))
    ttk.Label(
        main,
        text="예시    S01: 1-2     /     S02: 3, 5     /     제외: 4   (학생·제외 항목마다 줄바꿈)",
        style="Hint.TLabel",
    ).pack(anchor="w", pady=3)
    pane = ttk.Panedwindow(main, orient="horizontal")
    pane.pack(fill="both", expand=True)
    left = ttk.Frame(pane)
    right = ttk.Frame(pane)
    pane.add(left, weight=2)
    pane.add(right, weight=1)
    nav = ttk.Frame(left)
    nav.pack(fill="x")
    number = tk.StringVar(value=str(document["pages"][0]["number"]))
    ttk.Label(nav, text="원본 쪽").pack(side="left")
    picker = ttk.Combobox(
        nav,
        values=[str(p["number"]) for p in document["pages"]],
        textvariable=number,
        state="readonly",
        width=6,
    )
    picker.pack(side="left")
    original = ttk.Label(left, anchor="center")
    original.pack(fill="both", expand=True)
    hint = ttk.Label(left, wraplength=340, style="Hint.TLabel")
    hint.pack(fill="x")
    ttk.Label(right, text="학생별 쪽 배정").pack(anchor="w")
    allocation = reading_area(right, 12)
    allocation.configure(width=24)
    allocation.pack(fill="both", expand=True)
    initial = allocation_draft(document)
    allocation.insert("1.0", initial)
    notice = ttk.Label(
        right, text="표기된 이름·수험번호를 원본과 대조하세요.", style="Hint.TLabel", wraplength=300
    )
    notice.pack(fill="x")

    def propose():
        nonlocal initial
        try:
            proposed, unresolved = grouped_draft(document, size.get(), prefix.get(), first.get())
        except ValueError as error:
            messagebox.showerror("쪽 수로 배정안 만들기", str(error), parent=win)
            return
        if allocation.get("1.0", "end-1c") != initial and not messagebox.askyesno(
            "배정안 변경", "직접 편집한 쪽 배정을 새 배정안으로 바꿀까요?", parent=win
        ):
            return
        allocation.delete("1.0", "end")
        allocation.insert("1.0", proposed)
        initial = proposed
        notice.configure(
            text=(
                f"원본 대조가 필요한 묶음 {unresolved}개. [확인 필요 …]를 학생 이름이나 ‘제외’로 바꾸세요."
                if unresolved
                else "배정안이 준비됐습니다. 이름과 범위를 대조한 후 아래에서 적용하세요."
            )
        )

    ttk.Button(options, text="쪽 수로 배정안 만들기", command=propose).pack(side="left")

    def show(_event=None):
        n = int(number.get())
        png = preview_png(path, document, n)
        photo = tk.PhotoImage(data=base64.b64encode(png).decode("ascii"), master=win)
        scale = max(1, (max(photo.height(), photo.width()) + 509) // 510)
        rendered = photo.subsample(scale)
        original.configure(image=rendered)
        original.image = rendered
        page = next(p for p in document["pages"] if p["number"] == n)
        hint.configure(text=page["text"][:120] or "원본에서 이름과 필기를 확인하세요.")

    def select_page(_event=None):
        try:
            show()
        except (ValueError, OSError, tk.TclError) as error:
            original.configure(image="", text=str(error))

    picker.bind("<<ComboboxSelected>>", select_page)
    select_page()

    save_pdf = tk.BooleanVar(win, value=on_done is None)
    if on_done is not None:
        ttk.Checkbutton(bottom, text="학생별 PDF도 저장", variable=save_pdf).pack(side="left")
    else:
        ttk.Label(bottom, text="원본 쪽을 학생별 PDF로 저장합니다.", style="Hint.TLabel").pack(
            side="left"
        )

    def apply():
        try:
            mapping, excluded = page_assignments(document, allocation.get("1.0", "end-1c"))
            students = reviewed_students(document, mapping, excluded) if on_done else {}
            if not messagebox.askokcancel(
                "배정 확인",
                f"원본 {len(document['pages'])}쪽 중 {len(document['pages']) - len(excluded)}쪽을 "
                f"{len(mapping)}명에게 배정합니다. 제외 {len(excluded)}쪽.\n원본과 학생별 쪽을 대조했습니까?",
                parent=win,
            ):
                return
            output = None
            if save_pdf.get():
                folder = filedialog.askdirectory(
                    parent=win, title="학생별 PDF를 보관할 폴더 선택", mustexist=True
                )
                if not folder:
                    return
                output = save_student_pdfs(path, document, mapping, folder)
            if on_done:
                try:
                    on_done(students)
                except Exception:
                    if output:
                        rmtree(output)
                    raise
            if output:
                messagebox.showinfo(
                    "학생별 PDF 저장 완료",
                    f"{len(mapping)}개 PDF를 저장했습니다.\n{output}",
                    parent=win,
                )
        except (ValueError, OSError) as error:
            messagebox.showerror("학생별 쪽 배정", str(error), parent=win)
            return
        win.destroy()

    ttk.Button(
        bottom,
        text="학생별 배정 적용" if on_done else "학생별 PDF 저장",
        style="Primary.TButton",
        command=apply,
    ).pack(side="right")
    ttk.Button(bottom, text="취소", command=win.destroy).pack(side="right", padx=4)
