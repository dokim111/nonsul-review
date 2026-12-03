"""Source-free exam-page fixtures. No student files and no remote model calls."""

import io

import pytest

from nonsul_review.grading.exam_input import (
    document_text,
    preview_png,
    read_exam_file,
    transcribe_exam_page,
)


def small_pdf():
    """Three local pages: readable text, a drawn diagram, text with a diagram."""
    commands = [
        b"BT /F1 12 Tf 12 84 Td (Question 1. Describe a cube.) Tj ET",
        b"0 0 0 rg 15 18 45 20 re f",
        b"BT /F1 12 Tf 12 84 Td (Question 2. Read the diagram.) Tj ET 5 5 34 40 re S",
    ]
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Count 3 /Kids [4 0 R 6 0 R 8 0 R] >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for stream in commands:
        sid = len(objects) + 2
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 110] "
            b"/Resources << /Font << /F1 3 0 R >> >> /Contents %d 0 R >>" % sid
        )
        objects.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    data = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for n, obj in enumerate(objects, 1):
        offsets.append(len(data))
        data.extend(f"{n} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = len(data)
    data.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    for off in offsets[1:]:
        data.extend(f"{off:010} 00000 n \n".encode())
    data.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return bytes(data)


def test_unicode_mixed_text_and_explicit_page_exclusion(tmp_path):
    p = tmp_path / "문제.md"
    p.write_text("공통 지문\f깨진 수식 \ue0a5\f", encoding="utf-8-sig")
    doc = read_exam_file(p)
    assert doc["name"] == "문제.md"
    assert [x["status"] for x in doc["pages"]] == ["ready", "review", "review"]
    with pytest.raises(ValueError, match="확인하지"):
        document_text(doc)
    doc["pages"][1].update(text="고친 수식", status="ready")
    doc["pages"][2]["status"] = "excluded"
    assert document_text(doc) == "공통 지문\n\n고친 수식"


def test_mixed_pdf_only_authorized_page_sent_and_source_checked(tmp_path):
    pytest.importorskip("pypdfium2")
    Image = pytest.importorskip("PIL.Image")
    path = tmp_path / "exam.pdf"
    path.write_bytes(small_pdf())
    doc = read_exam_file(path)
    assert [p["status"] for p in doc["pages"]] == ["ready", "needs_transcription", "review"]
    assert preview_png(path, doc, 2).startswith(b"\x89PNG")
    calls = []

    def mock(provider, task, details, image):
        calls.append((provider, details))
        assert image[0] == "image/png"
        with Image.open(io.BytesIO(image[1])) as im:
            assert im.width in (666, 667) and im.height in (366, 367)
        return {"blocks": [{"text": "판독된 줄", "bbox": [0, 0, 1, 1]}]}, {
            "requested_model": "test",
            "response_model": "actual",
        }

    with pytest.raises(ValueError, match="승인"):
        transcribe_exam_page(path, doc, 2, "openai", generate_fn=mock)
    new = transcribe_exam_page(path, doc, 2, "openai", consent=True, generate_fn=mock)
    assert calls == [("openai", {"page": 2})]
    assert new["status"] == "review" and new["render_dpi"] == 240
    assert new["blocks"][0]["page"] == 2
    assert new["text"].strip() == "판독된 줄"
    assert doc["pages"][1]["status"] == "needs_transcription"
    path.write_bytes(path.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="다릅니다"):
        transcribe_exam_page(path, doc, 2, "openai", consent=True, generate_fn=mock)
    assert len(calls) == 1


def test_page_review_requires_confirmation_and_preserves_manual_revisions(tmp_path, monkeypatch):
    tk = pytest.importorskip("tkinter")
    pytest.importorskip("pypdfium2")
    pytest.importorskip("PIL.Image")
    from nonsul_review.grading import exam_sources

    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("needs an interactive or virtual display")
    root.withdraw()
    path = tmp_path / "review.pdf"
    path.write_bytes(small_pdf())
    calls = []
    received = []

    class Desk:
        busy = False

        def provider(self):
            return "gemini"

        def start(self, label, provider, work, done):
            done(work())

    desk = Desk()
    desk.root = root
    doc = read_exam_file(path)

    def mock(p, document, number, provider, *, consent):
        assert p == path and consent and provider == "gemini"
        calls.append(number)
        return dict(
            document["pages"][number - 1],
            text="draft",
            status="review",
            source="api_transcription",
            blocks=[{"page": number}],
        )

    monkeypatch.setattr(exam_sources, "transcribe_exam_page", mock)
    try:
        w = exam_sources.PageReview(desk, [path], [doc], received.append)
        w.finish()
        assert not received and w.active == 1
        monkeypatch.setattr(exam_sources.messagebox, "askyesno", lambda *a, **kw: False)
        w.ocr(True)
        assert calls == []
        monkeypatch.setattr(exam_sources.messagebox, "askyesno", lambda *a, **kw: True)
        w.ocr(True)
        assert calls == [2] and doc["pages"][1]["status"] == "review"
        w.text.delete("1.0", "end")
        w.text.insert("1.0", "corrected")
        w.finish()
        assert not received and w.active == 1
        w.approve()
        assert w.active == 2
        w.exclude()
        w.finish()
        assert len(received) == 1
        page2 = doc["pages"][1]
        assert page2["source_before_edit"] == "api_transcription"
        assert page2["blocks_before_edit"] == [{"page": 2}]
        assert document_text(doc).endswith("corrected")
        assert set(doc) == {"name", "sha256", "pages"}
    finally:
        root.destroy()


def test_raster_preview_applies_camera_orientation_and_discards_exif(tmp_path):
    pytest.importorskip("pypdfium2")
    image = pytest.importorskip("PIL.Image")
    path = tmp_path / "scan.jpg"
    with image.new("RGB", (50, 35), "white") as im:
        tags = im.getexif()
        tags[274] = 6  # Rotate 90 degrees clockwise.
        tags[315] = "synthetic fixture creator"
        im.save(path, exif=tags)
    doc = read_exam_file(path)
    assert doc["pages"][0]["status"] == "needs_transcription"
    with image.open(io.BytesIO(preview_png(path, doc, 1))) as result:
        assert result.size == (35, 50)
        assert not result.getexif()
