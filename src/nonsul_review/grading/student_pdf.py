"""Create a separate set of student return sheets from the current, local class workspace."""

import unicodedata
import uuid
from contextlib import nullcontext
from importlib.resources import as_file, files
from itertools import chain
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import NamedTuple

from .common import digest
from .exam_workspace import check_result
from .feedback_return import adopted_student_text, student_filename


class MissingGlyphError(ValueError):
    """The selected printable TrueType face does not cover a character in this return."""


def _points(value):
    return "미정" if value is None else f"{value:g}"


class ReturnCounts(NamedTuple):
    students: int
    unconfirmed_students: int
    numeric_students: int
    numeric_questions: int


def preliminary_counts(exams, results):
    """Separate all unconfirmed students from those with provisional numbers to disclose."""
    unconfirmed = numeric_students = numeric_questions = 0
    for name, exam in exams.items():
        result = results.get(name)
        if not result or result["status"] != "expert_final":
            unconfirmed += 1
        if not result:
            continue
        check_result(result, exam)
        pending = sum(
            1
            for row in result["questions"]
            if (score := row.get("score"))
            and score["status"] != "expert_final"
            and (score["total"] is not None or any(i["points"] is not None for i in score["items"]))
        )
        numeric_students += int(pending > 0)
        numeric_questions += pending
    return ReturnCounts(len(exams), unconfirmed, numeric_students, numeric_questions)


def return_sections(name, exam, result, *, include_preliminary=False):
    """Allowlist the visible fields. Stored feedback, notes, and drafts stay in the workspace."""
    yield "title", "채점 결과와 첨삭"
    yield "name", str(name)
    if result:
        check_result(result, exam)
        total = result["total"]
        if total is None:
            yield "status", "총점 보류 · 강사 확인 중"
        elif result["status"] == "expert_final":
            yield "status", f"강사 확정 · 총점 {_points(total)} / {_points(result['maximum'])}점"
        elif include_preliminary:
            yield "status", f"잠정 점수 · 총점 {_points(total)} / {_points(result['maximum'])}점"
        else:
            yield "status", "점수 미확정 · 강사 확인 중"
    else:
        yield "status", "미채점 · 점수 대기"
    results = {row["id"]: row for row in result["questions"]} if result else {}
    for question in exam["questions"]:
        qid = question["id"]
        row = results.get(qid, {})
        score = row.get("score")
        confirmed = score is not None and score["status"] == "expert_final"
        disclose = confirmed or include_preliminary
        if not result:
            mark = "미채점"
        elif not score or score["total"] is None:
            mark = "점수 보류"
        elif disclose:
            state = "확정" if confirmed else "잠정 점수"
            mark = f"{state} {_points(score['total'])} / {_points(question['maximum'])}점"
        else:
            mark = "점수 미확정"
        yield "question", f"{qid}   {mark}"
        if disclose and score and any(item["points"] is not None for item in score["items"]):
            marks = []
            for item in score["items"]:
                point = item.get("points")
                marks.append(
                    f"{item['id']} "
                    + (
                        "보류"
                        if point is None
                        else f"{_points(point)} / {_points(item['maximum'])}"
                    )
                )
            prefix = "잠정 항목 점수  " if not confirmed else ""
            yield "items", prefix + "     ".join(marks)
        adopted = adopted_student_text(row.get("feedback_review"), score=score) if score else None
        if adopted:
            yield "caption", "강사 채택 첨삭"
            yield "body", adopted
        else:
            yield "items", "채택된 첨삭 없음"


def _register_font(path):
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFError, TTFont

    key = f"Return-{digest(path.read_bytes())[:16]}"
    if key not in pdfmetrics.getRegisteredFontNames():
        try:
            font = TTFont(key, str(path))
        except (TTFError, OSError, ValueError) as error:
            raise ValueError("인쇄·포함 가능한 TrueType(.ttf) 글꼴을 선택하세요.") from error
        flags = int.from_bytes(font.face.get_table("OS/2")[8:10], "big")
        if flags & (0x0002 | 0x0100 | 0x0200):
            raise ValueError("부분 포함이 허용되는 인쇄용 TrueType(.ttf) 글꼴을 선택하세요.")
        pdfmetrics.registerFont(font)
    return pdfmetrics.getFont(key)


def _write_pdf(path, sections, font):
    from reportlab.lib.colors import HexColor
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen.canvas import Canvas

    width, height = A4
    canvas = Canvas(str(path), pagesize=A4, pageCompression=1)
    canvas.setCreator("서술형 채점실")
    canvas.setTitle("채점 결과와 첨삭")
    x, y = 48, height - 60
    page = 1
    styles = {
        "title": (23, 0, "#132b39"),
        "name": (15, 9, "#132b39"),
        "status": (12, 7, "#215d64"),
        "question": (14, 17, "#153e48"),
        "caption": (10.5, 7, "#2b5961"),
        "body": (11, 2, "#202e34"),
        "items": (9.5, 3, "#465960"),
    }

    def end_page():
        canvas.setFillColor(HexColor("#63727a"))
        canvas.setFont(font.fontName, 9)
        canvas.drawRightString(width - x, 28, f"{page}")
        canvas.showPage()

    for kind, text in sections:
        size, gap, color = styles[kind]
        line_height = size * 1.58
        if kind in {"question", "caption"} and y - gap < 95:
            end_page()
            page += 1
            y = height - 56
        y -= gap
        text = unicodedata.normalize("NFC", text.replace("\r\n", "\n").replace("\r", "\n"))
        bad = {ch for ch in text if ch not in "\n\t" and ord(ch) not in font.face.charToGlyph}
        if bad:
            sample = " ".join(f"{ch} (U+{ord(ch):04X})" for ch in sorted(bad)[:5])
            raise MissingGlyphError(
                f"PDF 글꼴에 {sample} 글자가 없습니다. 해당 글자를 지원하는 TrueType 글꼴을 선택하세요."
            )
        for paragraph in text.expandtabs(4).split("\n"):
            line, used = "", 0.0
            # Character wrapping handles Korean text, long expressions, and unspaced Latin input.
            for char in chain(paragraph, (None,)):
                advance = font.face.charWidths.get(ord(char), 0) * size / 1000 if char else 0
                if char is None or (line and used + advance > width - 2 * x):
                    if y < 52:
                        end_page()
                        page += 1
                        y = height - 56
                    canvas.setFillColor(HexColor(color))
                    canvas.setFont(font.fontName, size)
                    canvas.drawString(x, y, line)
                    y -= line_height
                    line, used = "", 0.0
                if char is not None:
                    line += char
                    used += advance
    end_page()
    canvas.save()


def save_return_pdfs(destination, exams, results, *, font_path=None, include_preliminary=False):
    """Build one student-only PDF per roster entry, publishing the folder after every file succeeds."""
    if type(include_preliminary) is not bool:
        raise ValueError("잠정 점수 공개 여부를 선택하세요.")
    if not exams or set(results) - set(exams):
        raise ValueError("시험과 학생별 결과의 명단을 확인하세요.")
    destination = Path(destination)
    font_file = files(__package__).joinpath("fonts").joinpath("grading-desk-sans.ttf")
    context = nullcontext(Path(font_path)) if font_path else as_file(font_file)
    with context as path, TemporaryDirectory(prefix=".return-", dir=destination) as tmp:
        font = _register_font(path)
        folder = Path(tmp) / "students"
        folder.mkdir(mode=0o700)
        for index, (name, exam) in enumerate(exams.items(), 1):
            basename = Path(student_filename(name, "성적과첨삭", name)).stem
            target = folder / f"{index:03}_{basename}.pdf"
            _write_pdf(
                target,
                return_sections(
                    name, exam, results.get(name), include_preliminary=include_preliminary
                ),
                font,
            )
        final = destination / f"학생_반환용_PDF-{uuid.uuid4().hex[:12]}"
        folder.rename(final)
    return final
