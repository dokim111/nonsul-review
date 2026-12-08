from concurrent.futures import ThreadPoolExecutor
from pathlib import PurePosixPath, PureWindowsPath

import pytest

from nonsul_review.grading.feedback_return import save_student_file, student_filename


@pytest.mark.parametrize(
    "student", ["../가/나", r"C:\학급\CON:*?", "NUL", "\u202e\\/\x00", "𠀀" * 100]
)
def test_safe_cross_platform_filename(student):
    question = "../1:<2>? " + "𠀀" * 100
    name = student_filename(student, question, "A")
    assert name == PurePosixPath(name).name == PureWindowsPath(name).name
    assert name.startswith("첨삭_") and name.endswith(".md")
    assert 0 < len(name.encode("utf-8")) < 255
    assert not set('<>:"/\\|?*') & set(name)
    assert name != student_filename(student, question, "B")


def test_simultaneous_returns_never_replace_an_existing_file(tmp_path):
    path = tmp_path / "첨삭_학생_문항.md"
    path.write_text("이전 학생", encoding="utf-8")
    with ThreadPoolExecutor(max_workers=4) as workers:
        results = list(workers.map(lambda v: save_student_file(path, f"이번 학생 {v}"), range(8)))
    assert len(set(results)) == 8
    assert path.read_text(encoding="utf-8") == "이전 학생"
    assert {p.read_text(encoding="utf-8") for p in results} == {
        f"이번 학생 {v}\n" for v in range(8)
    }
