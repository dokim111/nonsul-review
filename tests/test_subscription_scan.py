import json

import pytest

from nonsul_review.grading.exam_input import read_exam_file
from nonsul_review.grading.subscription_scan import export_scan, scan_request, verified_pages


def test_single_pdf_export_contains_only_requested_pages_and_prompt(tmp_path):
    import pypdfium2 as pdfium

    path = tmp_path / "original.pdf"
    doc = pdfium.PdfDocument.new()
    for i in range(4):
        doc.new_page(200 + i, 300).close()
    doc.save(str(path))
    doc.close()
    source = read_exam_file(path)
    request = scan_request(source, [2, 4])
    out = export_scan(tmp_path, path, source, request)
    short = pdfium.PdfDocument(str(out / "선택한_쪽.pdf"))
    assert len(short) == 2
    assert [short.get_page_size(i)[0] for i in range(2)] == [201, 203]
    short.close()
    assert (
        json.loads((out / "전사요청.txt").read_text(encoding="utf-8").splitlines()[-1]) == request
    )
    assert path.exists()
    with pytest.raises(ValueError):
        scan_request(source, [0])
    path.write_bytes(b"replaced")
    with pytest.raises(ValueError):
        export_scan(tmp_path, path, source, request)


def test_chat_transcripts_bound_to_source_and_complete_page_numbers():
    req = scan_request({"sha256": "a" * 64, "pages": [{}, {}]}, [1, 2])
    pages = [
        {"page": 1, "text": "이름: A01\nQ1  x=0", "blank": False},
        {"page": 2, "text": "", "blank": True},
    ]
    assert verified_pages(req, {"request_id": req["request_id"], "pages": pages}) == {
        1: pages[0]["text"],
        2: "",
    }
    for wrong in (
        [pages[0], pages[0]],
        pages[:1],
        [pages[1], {**pages[0], "page": 3}],
        [pages[0], {**pages[1], "blank": False}],
        [pages[1], {**pages[0], "text": "a\tb"}],
    ):
        with pytest.raises(ValueError):
            verified_pages(req, {"request_id": req["request_id"], "pages": wrong})
    with pytest.raises(ValueError):
        verified_pages(req, {"request_id": "other", "pages": pages})
