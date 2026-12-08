"""Exercise all three score-disclosure choices through the real class review dialog."""

from contextlib import closing
from types import SimpleNamespace

import pypdfium2 as pdfium
import pytest

tk = pytest.importorskip("tkinter")
from tkinter import ttk  # noqa: E402

from nonsul_review.grading import class_review  # noqa: E402
from nonsul_review.grading.exam import demo_exam  # noqa: E402
from nonsul_review.grading.exam_ui import ExamWorkspace  # noqa: E402


def children(widget):
    for child in widget.winfo_children():
        yield child
        yield from children(child)


def test_return_scope_default_optin_cancel_and_pending_edits(tmp_path, monkeypatch):
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if "display" in str(exc).lower():
            pytest.skip(str(exc))
        raise
    try:
        root.withdraw()
        exam, result = demo_exam()
        returned = []
        folders = []
        desk = SimpleNamespace(
            root=root,
            current=lambda: exam,
            exams={"가람": exam, "나래": exam},
            results={"가람": result},
            edits={},
            desk=SimpleNamespace(status=tk.StringVar(root)),
            table=lambda *args: ExamWorkspace.table(None, *args),
        )
        monkeypatch.setattr(
            class_review.filedialog,
            "askdirectory",
            lambda **k: folders.append(tmp_path) or str(tmp_path),
        )
        monkeypatch.setattr(
            class_review.messagebox, "showinfo", lambda _t, s, **kw: returned.append(s)
        )
        monkeypatch.setattr(
            class_review.messagebox, "showerror", lambda _t, s, **kw: pytest.fail(s)
        )
        class_review.open_class_review(desk)
        root.update()
        save = next(
            w
            for w in children(root)
            if isinstance(w, ttk.Button) and w.cget("text") == "학생 반환용 PDF 저장"
        )
        desk.edits["가람"] = {"Q1": {"R1": "pending"}}
        save.invoke()
        assert "수정 중" in returned.pop() and not folders
        desk.edits.clear()
        checked = []
        for choice in ("취소", "확정 점수만 저장", "잠정 점수도 포함"):
            previous = set(tmp_path.iterdir())

            def choose():
                dialog = next(
                    w
                    for w in children(root)
                    if isinstance(w, tk.Toplevel) and w.title() == "학생에게 공개할 점수"
                )
                labels = [w.cget("text") for w in children(dialog) if isinstance(w, ttk.Label)]
                checked.append(
                    (
                        "반환 대상 2명 중 점수 미확정 2명" in labels,
                        any("1명의 답안 2건" in text for text in labels),
                    )
                )
                next(
                    w
                    for w in children(dialog)
                    if isinstance(w, ttk.Button) and w.cget("text") == choice
                ).invoke()

            root.after(10, choose)
            save.invoke()
            paths = set(tmp_path.iterdir()) - previous
            if choice == "취소":
                assert not folders and not paths
                continue
            (folder,) = paths
            pdf = next(folder.glob("001_*.pdf"))
            with (
                closing(pdfium.PdfDocument(pdf)) as doc,
                closing(doc[0]) as page,
                closing(page.get_textpage()) as tp,
            ):
                text = tp.get_text_bounded()
            assert ("총점 7 / 10" in text) == (choice == "잠정 점수도 포함")
            assert ("잠정 항목 점수" in text) == (choice == "잠정 점수도 포함")
            assert f"잠정 점수를 포함한 학생 {int(choice == '잠정 점수도 포함')}명" in returned[-1]
        assert checked == [(True, True)] * 3
    finally:
        root.destroy()
