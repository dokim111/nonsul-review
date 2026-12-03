"""Assign a reviewed scan to students without retranscribing or renumbering its pages."""

from __future__ import annotations

import base64
import re
import tkinter as tk
from tkinter import messagebox, ttk

from .exam_input import document_text, preview_png

LABEL = re.compile(
    r"^\s*(성명|이름|학생명|수험번호)\s*[:：]\s*([가-힣A-Za-z0-9._-]+(?:[ \t]+[가-힣A-Za-z.-]+){0,2})\s*$",
    re.M,
)


def allocation_draft(document):
    """Suggest only explicitly labelled pages. Never attribute an unlabelled page to a neighbour."""
    owners = {}
    for page in document["pages"]:
        labels = LABEL.findall(page["text"])
        numbers = {v for k, v in labels if k == "수험번호"}
        names = {v for k, v in labels if k != "수험번호"}
        identity = ""
        if len(names) <= 1 and len(numbers) <= 1 and (numbers or names):
            identity = " ".join(sorted(names | numbers))
        if page["status"] == "excluded":
            identity = "제외"
        if identity:
            owners.setdefault(identity, []).append(str(page["number"]))
    return "\n".join(name + ": " + ", ".join(pages) for name, pages in owners.items())


def split_reviewed(document, allocation):
    pages = {p["number"]: p for p in document["pages"]}
    assigned = {}
    groups = {}
    for i, line in enumerate(allocation.splitlines(), 1):
        if not line.strip():
            continue
        name, sep, ranges = line.replace("：", ":", 1).partition(":")
        name = name.strip()
        if not name or not sep or not ranges.strip() or len(name) > 100:
            raise ValueError(f"{i}행을 ‘학생 이름: 1-3, 5’ 형식으로 입력하세요.")
        target = groups.setdefault(name, [])
        for part in ranges.replace("，", ",").split(","):
            match = re.fullmatch(r"\s*(\d{1,5})(?:\s*[-–~]\s*(\d{1,5}))?\s*", part)
            if not match:
                raise ValueError(f"{i}행의 쪽 범위를 확인하세요.")
            start = int(match[1])
            end = int(match[2] or start)
            if start not in pages or end not in pages or start > end:
                raise ValueError(f"{i}행의 쪽 번호가 원본 범위를 벗어났거나 순서가 바뀌었습니다.")
            for n in range(start, end + 1):
                if n in assigned:
                    raise ValueError(
                        f"{n}쪽이 중복되었습니다. 이미 ‘{assigned[n]}’에 배정했습니다."
                    )
                if pages[n]["status"] == "excluded" and name != "제외":
                    raise ValueError(f"{n}쪽은 원문 확인 때 제외한 쪽입니다. ‘제외’에 넣으세요.")
                if name != "제외" and pages[n]["status"] != "ready":
                    raise ValueError(f"{n}쪽의 전사문을 먼저 확인하세요.")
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
    out = {}
    for name, indices in groups.items():
        selected = sorted(indices)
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


def assign_scan(desk, path, document, on_done):
    from .app import reading_area

    win = tk.Toplevel(desk.root)
    win.title("한 스캔을 학생별로 나누기")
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
        main, text="학생 이름과 원본 쪽을 한 줄씩 입력하세요. 이름 없는 뒷장도 원본과 대조하세요."
    ).pack(anchor="w")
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
    allocation.insert("1.0", allocation_draft(document))

    def show(_event=None):
        n = int(number.get())
        png = preview_png(path, document, n)
        photo = tk.PhotoImage(data=base64.b64encode(png).decode("ascii"), master=win)
        scale = max(1, (max(photo.height(), photo.width()) + 509) // 510)
        rendered = photo.subsample(scale)
        original.configure(image=rendered)
        original.image = rendered
        page = next(p for p in document["pages"] if p["number"] == n)
        hint.configure(text=page["text"][:120] or "확인한 빈 쪽")

    def select_page(_event=None):
        try:
            show()
        except (ValueError, OSError, tk.TclError) as error:
            original.configure(image="", text=str(error))

    picker.bind("<<ComboboxSelected>>", select_page)
    select_page()

    def apply():
        try:
            groups = split_reviewed(document, allocation.get("1.0", "end-1c"))
            if not messagebox.askokcancel(
                "배정 확인",
                f"{len(groups)}명에게 배정합니다. 원본과 학생별 쪽을 대조했습니까?",
                parent=win,
            ):
                return
            on_done(groups)
        except (ValueError, OSError) as error:
            messagebox.showerror("학생별 쪽 배정", str(error), parent=win)
            return
        win.destroy()

    ttk.Button(bottom, text="학생별 배정 적용", style="Primary.TButton", command=apply).pack(
        side="right"
    )
    ttk.Button(bottom, text="취소", command=win.destroy).pack(side="right", padx=4)
