"""Exercise the reviewed whole-scan allocation using synthetic pages only."""

import importlib

import pytest

tk = pytest.importorskip("tkinter")
exam_roster = importlib.import_module("nonsul_review.grading.exam_roster")
exam_sources = importlib.import_module("nonsul_review.grading.exam_sources")


def document(*texts):
    return {
        "name": "class.pdf",
        "sha256": "digest",
        "pages": [
            {"number": n, "text": t or "", "status": "ready" if t else "excluded", "note": ""}
            for n, t in enumerate(texts, 1)
        ],
    }


def test_group_by_original_pages_with_exclusions_label_hint_and_leftover():
    doc = document("이름: 가람\n첫 답", None, "답", "답", "이름: 마루\n마지막 답")
    draft, unresolved = exam_roster.grouped_draft(doc, "2", "S", "9")
    assert draft.splitlines() == [
        "가람: 1",
        "S10: 3-4",
        "[확인 필요 · 끝에 남은 1쪽 / 마루]: 5",
        "제외: 2",
    ]
    assert unresolved == 1
    with pytest.raises(ValueError, match="5쪽"):
        exam_roster.split_reviewed(doc, draft)
    corrected = draft.replace("[확인 필요 · 끝에 남은 1쪽 / 마루]", "마루")
    assigned = exam_roster.split_reviewed(doc, corrected)
    assert assigned["S10"]["docs"][0]["assigned_pages"] == [3, 4]
    assert assigned["가람"]["docs"][0]["excluded_pages"] == [2]
    assert assigned["마루"]["raw"] == "마지막 답"


def test_duplicate_labels_and_conflicting_names_are_left_for_the_instructor():
    doc = document("이름: 가람", "이름: 마루", "수험번호: A", "답", "수험번호: A", "답")
    draft, count = exam_roster.grouped_draft(doc, 2)
    assert count == 3
    assert "가람 / 마루]: 1-2" in draft and draft.count("이름·번호 겹침") == 2
    with pytest.raises(ValueError, match="1-2쪽"):
        exam_roster.split_reviewed(doc, draft)


def test_collision_with_automatic_number_requires_review_and_excluded_pages_do_not_shift():
    doc = document("답", "답", "수험번호: S01", "답", None, None, "답", "답")
    draft, count = exam_roster.grouped_draft(doc, 2, "S")
    assert count == 1 and "겹침]: 1-2" in draft
    assert "S01: 3-4" in draft and "S04: 7-8" in draft and "제외: 5-6" in draft
    for size, prefix, first in [(0, "S", 1), ("two", "S", 1), (2, "S:", 1), (2, "S", -1)]:
        with pytest.raises(ValueError):
            exam_roster.grouped_draft(doc, size, prefix, first)


def descendants(parent):
    for child in parent.winfo_children():
        yield child
        yield from descendants(child)


def test_new_grouping_remains_editable_and_needs_explicit_confirmation(monkeypatch):
    from types import SimpleNamespace

    try:
        root = tk.Tk()
    except tk.TclError as error:
        if "display" in str(error).lower():
            pytest.skip("Tk needs a display")
        raise
    root.withdraw()
    desk = SimpleNamespace(root=root, busy=False, provider=lambda: "gemini")
    monkeypatch.setattr(exam_roster, "preview_png", lambda *a: b"")
    try:
        doc = document("답", "답", "답", "답")
        groups = []
        exam_roster.assign_scan(desk, None, doc, groups.append)
        widgets = list(descendants(root))
        editor = next(w for w in widgets if w.winfo_class() == "Text")
        buttons = {w.cget("text"): w for w in widgets if w.winfo_class() == "TButton"}
        buttons["쪽 수로 배정안 만들기"].invoke()
        assert editor.get("1.0", "end-1c") == "학생01: 1-2\n학생02: 3-4"
        editor.delete("1.0", "end")
        editor.insert("1.0", "A: 1-2\nB: 3-4")
        monkeypatch.setattr(exam_roster.messagebox, "askyesno", lambda *a, **kw: False)
        buttons["쪽 수로 배정안 만들기"].invoke()
        monkeypatch.setattr(exam_roster.messagebox, "askokcancel", lambda *a, **kw: False)
        buttons["학생별 배정 적용"].invoke()
        assert groups == []
        monkeypatch.setattr(exam_roster.messagebox, "askokcancel", lambda *a, **kw: True)
        buttons["학생별 배정 적용"].invoke()
        assert list(groups[0]) == ["A", "B"]

        received = []
        pages = exam_sources.PageReview(desk, [None], [doc], received.append)
        assert "확인할 쪽 0개" in pages.progress.get()
        assert not received
        pages.finish()
        assert received == [[doc]]
    finally:
        root.destroy()


def test_range_confirmed_per_file_before_ocr_keeps_page_numbers_and_restores_status(
    monkeypatch, tmp_path
):
    from types import SimpleNamespace

    try:
        root = tk.Tk()
    except tk.TclError as error:
        if "display" in str(error).lower():
            pytest.skip("Tk needs a display")
        raise
    root.withdraw()
    doc = document(*("raw" for _ in range(28)))
    for p in doc["pages"]:
        p.update(status="needs_transcription", text="", source="image")
    other = document("other")
    desk = SimpleNamespace(
        root=root,
        busy=False,
        provider=lambda: "gemini",
        start=lambda _l, _p, work, done: done(work()),
    )
    calls, received = [], []
    primary = tmp_path / "class.pdf"
    monkeypatch.setattr(exam_sources.simpledialog, "askstring", lambda *a, **kw: "7")
    try:
        w = exam_sources.PageReview(
            desk, [primary, tmp_path / "other.md"], [doc, other], received.append
        )
        monkeypatch.setattr(exam_sources.messagebox, "askokcancel", lambda *a, **kw: False)
        w.select_range()
        assert sum(p["status"] == "needs_transcription" for p in doc["pages"]) == 28
        monkeypatch.setattr(exam_sources.messagebox, "askokcancel", lambda *a, **kw: True)
        w.select_range()
        assert w.active == 6 and doc["pages"][6]["status"] == "needs_transcription"
        assert sum(p["status"] == "excluded" for p in doc["pages"]) == 27
        w.finish()
        assert not received
        monkeypatch.setattr(exam_sources.simpledialog, "askstring", lambda *a, **kw: "2-3, 7")
        w.select_range()
        assert [p["number"] for p in doc["pages"] if p["status"] == "needs_transcription"] == [
            2,
            3,
            7,
        ]
        assert "reviewed" not in doc["pages"][1] and other["pages"][0]["status"] == "ready"

        def ocr(path, doc, number, provider, *, consent):
            calls.append(number)
            assert path == primary and consent
            return {**doc["pages"][number - 1], "status": "review", "text": "draft"}

        monkeypatch.setattr(exam_sources, "transcribe_exam_page", ocr)
        monkeypatch.setattr(exam_sources.messagebox, "askyesno", lambda *a, **kw: True)
        monkeypatch.setattr(exam_sources.simpledialog, "askstring", lambda *a, **kw: "7")
        w.select_range()
        w.ocr(True)
        assert calls == [7]
        w.finish()
        assert not received and w.active == 6
        w.approve()
        w.finish()
        assert len(received) == 1 and received[0][0]["pages"][6]["number"] == 7
    finally:
        root.destroy()


def test_real_student_pdfs_preserve_original_pixels_text_order_and_separate_retries(
    tmp_path, monkeypatch
):
    from test_exam_input import small_pdf

    pdfium = pytest.importorskip("pypdfium2")
    pytest.importorskip("PIL.Image")
    from nonsul_review.grading import exam_input, exam_pdf_export

    source = tmp_path / "class.pdf"
    source.write_bytes(small_pdf())
    ref = exam_input.read_exam_file(source)
    mapping, excluded = exam_roster.page_assignments(ref, "../A: 3, 1\n.._A: 2")
    assert not excluded
    with pytest.raises(ValueError, match="전사문을 먼저"):
        exam_roster.reviewed_students(ref, mapping, excluded)
    output = exam_pdf_export.save_student_pdfs(source, ref, mapping, tmp_path)
    children = sorted(output.iterdir())
    assert len(children) == 2 and children[0].stem != children[1].stem
    for file, original_numbers in zip(children, ([1, 3], [2])):
        assert file.parent == output
        saved = exam_input.read_exam_file(file)
        assert [p["text"] for p in saved["pages"]] == [
            ref["pages"][n - 1]["text"] for n in original_numbers
        ]
        for idx, number in enumerate(original_numbers, 1):
            assert exam_input.preview_png(file, saved, idx) == exam_input.preview_png(
                source, ref, number
            )
    assert exam_pdf_export.save_student_pdfs(source, ref, mapping, tmp_path) != output
    previous = sorted(tmp_path.iterdir())
    old = pdfium.PdfDocument.import_pages

    def fail_second(self, pdf, pages=None, index=None):
        if pages == [1]:
            raise OSError("disk error fixture")
        return old(self, pdf, pages=pages, index=index)

    monkeypatch.setattr(pdfium.PdfDocument, "import_pages", fail_second)
    with pytest.raises(OSError):
        exam_pdf_export.save_student_pdfs(source, ref, mapping, tmp_path)
    assert sorted(tmp_path.iterdir()) == previous
    source.write_bytes(source.read_bytes() + b" ")
    with pytest.raises(ValueError, match="파일이 다릅니다"):
        exam_pdf_export.save_student_pdfs(source, ref, mapping, tmp_path)
    assert sorted(tmp_path.iterdir()) == previous


def test_export_only_window_accepts_untranscribed_pages_without_model_access(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from test_exam_input import small_pdf

    pytest.importorskip("pypdfium2")
    pytest.importorskip("PIL.Image")
    try:
        root = tk.Tk()
    except tk.TclError as error:
        if "display" in str(error).lower():
            pytest.skip("Tk needs a display")
        raise
    root.withdraw()
    source = tmp_path / "synthetic.pdf"
    source.write_bytes(small_pdf())
    started, finished = [], []

    def run(label, provider, work, done):
        started.append(provider)
        done(work())

    desk = SimpleNamespace(root=root, busy=False, start=run)
    monkeypatch.setattr(exam_roster.filedialog, "askopenfilename", lambda **kw: str(source))
    monkeypatch.setattr(exam_roster.filedialog, "askdirectory", lambda **kw: str(tmp_path))
    monkeypatch.setattr(exam_roster.messagebox, "askokcancel", lambda *a, **kw: True)
    monkeypatch.setattr(
        exam_roster.messagebox, "showinfo", lambda title, message, **kw: finished.append(message)
    )
    try:
        exam_roster.export_class_scan(desk)
        widgets = list(descendants(root))
        editor = next(w for w in widgets if w.winfo_class() == "Text")
        editor.insert("1.0", "A: 1-2\nB: 3")
        button = next(
            w
            for w in widgets
            if w.winfo_class() == "TButton" and w.cget("text") == "학생별 PDF 저장"
        )
        button.invoke()
        assert started == [None] and len(finished) == 1
        assert [p.name for p in sorted(tmp_path.glob("학생별_PDF-*/*.pdf"))] == [
            "001_A.pdf",
            "002_B.pdf",
        ]
    finally:
        root.destroy()
