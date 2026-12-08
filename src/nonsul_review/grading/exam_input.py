"""Inspect whole exam files locally; transcribe only a selected, authorized page."""

from __future__ import annotations

import hashlib
import io
import math
import re
import unicodedata
from contextlib import closing
from pathlib import Path
from threading import RLock

from .documents import transcribe_images
from .providers import GEN, generate

TEXT_EXTENSIONS = {".txt", ".md"}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
EXTENSIONS = TEXT_EXTENSIONS | IMAGE_EXTENSIONS | {".pdf"}
_pdf_lock = RLock()  # Calls on independent PDFium documents also need to be serialized.


def _record(number, text, source, status, note=""):
    return {"number": number, "text": text, "source": source, "status": status, "note": note}


def needs_blank_review(page):
    """Recognize a model's empty-page suggestion, including older saved responses."""
    if page.get("reviewed") is True or (page.get("text") or "").strip():
        return False
    return (
        page.get("blank_candidate") is True
        or page.get("confirmed_blank") is True
        or page.get("source") == "auto_transcription"
    )


def _dependencies():
    try:
        import pypdfium2 as pdfium
        from PIL import Image, ImageOps
    except ImportError as error:
        raise ValueError(
            "PDF·이미지 입력에 필요한 구성 요소가 없습니다. 공개 앱 최신판을 사용하세요."
        ) from error
    return pdfium, Image, ImageOps


def _unreadable(text):
    return (
        any(unicodedata.category(c) == "Co" or c == "\ufffd" for c in text)
        or re.search(r"\(cid:\d+\)", text, re.I) is not None
        or "[[판독불가" in text
        or "[[unreadable" in text.lower()
    )


def _text_page(number, raw, pdfium, page):
    text = raw.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return _record(
            number,
            "",
            "pdf_text",
            "needs_transcription",
            "추출된 글자가 없습니다. 스캔·백지를 원본에서 확인하세요.",
        )
    notes = []
    if _unreadable(text):
        notes.append("특수 글꼴·수식이 깨졌거나 판독불가 표기가 있습니다.")
    if len("".join(text.split())) < 8:
        notes.append("추출된 글자가 적어 쪽 번호만 남았을 수 있습니다.")
    if pdfium.raw.FPDFPage_GetAnnotCount(page) > 0:
        notes.append("원본에 주석이 있습니다. 첨삭·필기와 학생 원문을 구분하세요.")
    graphic_types = [pdfium.raw.FPDF_PAGEOBJ_IMAGE, pdfium.raw.FPDF_PAGEOBJ_PATH]
    for obj in page.get_objects(filter=graphic_types):
        if obj.type == pdfium.raw.FPDF_PAGEOBJ_IMAGE or obj.level > 0:
            notes.append("이미지·그림에 포함된 수식과 필기를 확인하세요.")
            break
        left, bottom, right, top = obj.get_bounds()
        if abs(right - left) > 18 and abs(top - bottom) > 18:
            notes.append("벡터 도형과 필기 등 글자 이외의 내용을 확인하세요.")
            break
    return _record(number, text, "pdf_text", "review" if notes else "ready", " ".join(notes))


def read_exam_file(path):
    """Return only portable page metadata and text. This operation has no provider calls."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in EXTENSIONS:
        raise ValueError("PDF, MD, TXT, JPG, PNG, WebP 파일을 선택하세요.")
    data = path.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    if suffix in TEXT_EXTENSIONS:
        pages = []
        for number, text in enumerate(data.decode("utf-8-sig").split("\f"), 1):
            text = text.replace("\r\n", "\n").replace("\r", "\n")
            status = "ready" if text.strip() and not _unreadable(text) else "review"
            pages.append(
                _record(
                    number,
                    text,
                    "local_text",
                    status,
                    "원문을 확인하세요." if status == "review" else "",
                )
            )
    elif suffix in IMAGE_EXTENSIONS:
        _, image, _ = _dependencies()
        with image.open(io.BytesIO(data)) as im:
            count = im.n_frames if getattr(im, "is_animated", False) else 1
        pages = [
            _record(
                n,
                "",
                "image",
                "needs_transcription",
                "이미지의 전사문을 입력하거나 해당 쪽을 AI로 전사하세요.",
            )
            for n in range(1, count + 1)
        ]
    else:
        pdfium, _, _ = _dependencies()
        pages = []
        with _pdf_lock, closing(pdfium.PdfDocument(data)) as pdf:
            for number in range(1, len(pdf) + 1):
                with closing(pdf[number - 1]) as page, closing(page.get_textpage()) as tp:
                    pages.append(
                        _text_page(number, tp.get_text_bounded(errors="replace"), pdfium, page)
                    )
    if not pages:
        raise ValueError("읽을 수 있는 쪽이 없습니다.")
    return {"name": path.name, "sha256": sha, "pages": pages}


def _page_bytes(path, document, number, *, preview):
    path = Path(path)
    if type(number) is not int or not 1 <= number <= len(document["pages"]):
        raise ValueError("원본 쪽 번호를 확인하세요.")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != document["sha256"]:
        raise ValueError("처음 연 파일과 현재 원본이 다릅니다. 파일을 다시 여세요.")
    pdfium, image, ops = _dependencies()
    buf = io.BytesIO()
    if path.suffix.lower() in IMAGE_EXTENSIONS:
        with image.open(io.BytesIO(data)) as opened:
            opened.seek(number - 1)
            page = ops.exif_transpose(opened).convert("RGBA")
            page.thumbnail((1000, 1000) if preview else (4200, 4200), image.Resampling.LANCZOS)
            canvas = image.new("RGB", page.size, "white")
            canvas.paste(page, mask=page.getchannel("A"))
            canvas.save(buf, format="PNG")
        return buf.getvalue(), None
    if path.suffix.lower() != ".pdf":
        raise ValueError("텍스트 원문은 편집창에서 확인하세요.")
    with _pdf_lock, closing(pdfium.PdfDocument(data)) as pdf, closing(pdf[number - 1]) as page:
        width, height = page.get_size()
        if not (math.isfinite(width * height) and min(width, height) > 0):
            raise ValueError("PDF 쪽 크기를 읽을 수 없습니다.")
        scale = min((1000 / max(width, height) if preview else 240 / 72), 4200 / max(width, height))
        with closing(page.render(scale=scale, draw_annots=True)) as bitmap:
            bitmap.to_pil().save(buf, format="PNG")
    return buf.getvalue(), round(scale * 72, 2)


def preview_png(path, document, number):
    """Small page preview suitable for Tk PhotoImage. Original stays on this machine."""
    return _page_bytes(path, document, number, preview=True)[0]


def transcribe_exam_page(path, document, number, provider, *, consent=False, generate_fn=generate):
    """Return a single proposed transcription. Do not replace already reviewed pages on failure."""
    if consent is not True:
        raise ValueError("내보낼 쪽과 API 사용량을 확인하고 전송을 승인하세요.")
    if provider not in GEN:
        raise ValueError("이미지 전사를 지원하는 생성 모델을 선택하세요.")
    raster, dpi = _page_bytes(path, document, number, preview=False)
    text, blocks, traces = transcribe_images(
        [(number, ("image/png", raster))], provider, generate_fn
    )
    note = "원본과 수식·필기·문항 번호를 대조하고 적용하세요."
    meta = traces[0] if traces and isinstance(traces[0], dict) else {}
    record = _record(number, text, "api_transcription", "review", note)
    record.update(
        {
            "provider": provider,
            "requested_model": meta.get("requested_model", GEN[provider]),
            "response_model": meta.get("response_model"),
            "render_dpi": dpi,
            "raster_sha256": hashlib.sha256(raster).hexdigest(),
            "blocks": blocks,
        }
    )
    return record


def document_text(document):
    """Only approved or locally clean pages may be sent to the exam parser."""
    pages = document["pages"]
    if any(p["status"] not in {"ready", "excluded"} for p in pages):
        raise ValueError(document["name"] + " · 아직 확인하지 않은 쪽이 있습니다.")
    included = [p["text"].strip() for p in pages if p["status"] != "excluded"]
    if not included or not all(included):
        raise ValueError(
            document["name"] + " · 원문이 비어 있습니다. 백지는 명시적으로 제외하세요."
        )
    return "\n\n".join(included)
