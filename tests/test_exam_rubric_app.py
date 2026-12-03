from unittest.mock import patch

import pytest

from nonsul_review.grading.exam_rubric import local_proposal

PAPER = "Q1 (2점)\n2+2"
TABLE = "Q1 (2점)\n계산: 누락 0점\n계산: 옳음 2점"


def test_rubric_review_does_not_replace_until_instructor_approval():
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("requires Tk display")
    from types import SimpleNamespace

    from nonsul_review.grading.exam_rubric_review import review_teacher_table
    from nonsul_review.grading.single_generation_ui import SingleGeneration

    got = []
    desk = SimpleNamespace(root=root, busy=False, provider=lambda: "gemini")

    desk.single = SingleGeneration(desk)

    def button(w, label):
        for child in w.winfo_children():
            if child.winfo_class() == "TButton" and child.cget("text") == label:
                return child
            result = button(child, label)
            if result:
                return result

    try:
        w = review_teacher_table(desk, PAPER, TABLE, got.append)
        accept = button(w, "확인한 고정표 적용")
        with patch("tkinter.messagebox.askyesno", return_value=False):
            accept.invoke()
        assert not got
        with patch("tkinter.messagebox.askyesno", return_value=True):
            accept.invoke()
        assert got == [local_proposal(PAPER, TABLE)]
    finally:
        root.destroy()
