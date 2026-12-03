"""Exercise signed-in-plan transcription, partial failures, and original-page exclusion offline."""

import importlib
import time

import pytest

from nonsul_review.grading.exam_input import read_exam_file

tk = pytest.importorskip("tkinter")
app = importlib.import_module("nonsul_review.grading.app")
auth_ui = importlib.import_module("nonsul_review.grading.chatgpt_plan_ui")
source_ui = importlib.import_module("nonsul_review.grading.exam_sources")
scan_ui = importlib.import_module("nonsul_review.grading.subscription_scan")


def descendants(parent):
    for widget in parent.winfo_children():
        yield widget
        yield from descendants(widget)


def click(parent, text):
    next(
        w for w in descendants(parent) if w.winfo_class() == "TButton" and w.cget("text") == text
    ).invoke()


def test_plan_scan_preserves_success_on_retry_and_requires_blank_review(monkeypatch, tmp_path):
    import pypdfium2 as pdfium

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if "display" in str(exc).lower():
            pytest.skip(str(exc))
        raise
    try:
        path = tmp_path / "synthetic.pdf"
        pdf = pdfium.PdfDocument.new()
        for number in range(4):
            pdf.new_page(200 + number, 300).close()
        pdf.save(str(path))
        pdf.close()
        doc = read_exam_file(path)
        doc["pages"][0]["status"] = "excluded"
        desk = app.GradingDesk(root)
        desk.keys.clear()
        review = source_ui.PageReview(desk, [path], [doc], lambda _: None)
        calls = []

        def generate(provider, instruction, request, *, image):
            assert provider == "chatgpt-plan"
            assert image[0] == "image/png" and image[1].startswith(b"\x89PNG")
            [n] = request["file_pages"]
            calls.append(n)
            if calls == [2, 3]:
                raise RuntimeError("fixture quota interruption")
            text = "" if n == 4 else f"Q1\nstudent on page {n}"
            return {
                "request_id": request["request_id"],
                "pages": [{"page": n, "blank": not text, "text": text}],
            }, {"requested_model": "selected", "response_model": "stub"}

        monkeypatch.setattr(auth_ui, "with_chatgpt_plan", lambda desk, win, cb: cb(generate))
        monkeypatch.setattr(scan_ui.messagebox, "askokcancel", lambda *a, **kw: True)
        monkeypatch.setattr(scan_ui.messagebox, "askyesno", lambda *a, **kw: True)
        monkeypatch.setattr(desk, "accounts", lambda *a: pytest.fail("requested a developer key"))
        for expected in ([2, 3], [2, 3, 3, 4]):
            click(review.window, "구독으로 전사")
            click(review.window, "ChatGPT 구독으로 자동 전사")
            limit = time.monotonic() + 5
            while desk.busy and time.monotonic() < limit:
                root.update()
                time.sleep(0.01)
            assert not desk.busy and calls == expected
        assert [p["status"] for p in doc["pages"]] == ["excluded", "review", "review", "review"]
        assert doc["pages"][1]["text"] == "Q1\nstudent on page 2"
        assert doc["pages"][2]["response_model"] == "stub"
        assert doc["pages"][3]["text"] == ""
        review._draw(3)
        review.approve()
        assert doc["pages"][3]["status"] == "review"
        review.exclude()
        assert doc["pages"][3]["status"] == "excluded"
    finally:
        root.destroy()
