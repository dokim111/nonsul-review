"""Write separate local PDFs from the original pages after roster confirmation."""

import hashlib
import re
import uuid
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from .exam_input import _dependencies, _pdf_lock


def save_student_pdfs(path, document, groups, destination):
    pdfium, _, _ = _dependencies()
    data = Path(path).read_bytes()
    if hashlib.sha256(data).hexdigest() != document["sha256"]:
        raise ValueError("처음 연 PDF와 현재 파일이 다릅니다. 원본을 다시 선택하세요.")
    destination = Path(destination)
    with TemporaryDirectory(prefix=".nonsul-pdf-", dir=destination) as staging:
        draft = Path(staging) / "students"
        draft.mkdir(mode=0o700)
        with _pdf_lock, closing(pdfium.PdfDocument(data)) as original:
            for index, (student, pages) in enumerate(groups.items(), 1):
                name = re.sub(r"[^\w가-힣. ()-]", "_", student).strip(" .")[:48] or "학생"
                filename = draft / f"{index:03}_{name}.pdf"
                try:
                    with closing(pdfium.PdfDocument.new()) as single:
                        single.import_pages(original, pages=[n - 1 for n in sorted(pages)])
                        single.save(filename)
                except pdfium.PdfiumError as error:
                    raise ValueError(f"{index}번째 학생의 PDF를 저장할 수 없습니다.") from error
        output = destination / f"학생별_PDF-{uuid.uuid4().hex[:16]}"
        if output.exists() or output.is_symlink():
            raise FileExistsError("저장 폴더 이름이 겹칩니다. 다시 시도하세요.")
        draft.rename(output)
    return output
