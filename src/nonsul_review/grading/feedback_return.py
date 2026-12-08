"""Student-facing text, teacher edit history, and collision-safe local return filenames."""

import re
import unicodedata
from copy import deepcopy
from itertools import count
from pathlib import Path

from nonsul_review.io import _atomic_write

from .common import digest
from .readable_math import readable_math


def student_text(comments):
    return "\n\n".join(
        f"“{readable_math(row['quote'])}”\n{readable_math(row['text'])}" for row in comments
    )


def approval_id(stage, score_hash, edited):
    return digest(
        [score_hash, stage["stage"], stage["comments"], stage["instructor_reason"], edited]
    )


def adopted_student_text(bundle, *, score=None):
    if not bundle:
        return None
    state = bundle["workflow"]
    if score is not None and state["score_hash"] != digest(score):
        return None
    number, edited = bundle.get("adopted_stage"), bundle.get("teacher_text")
    if number is None and edited is None:
        return None
    if (
        type(number) is not int
        or not 1 <= number <= len(state["stages"])
        or (edited is not None and (not isinstance(edited, str) or not edited.strip()))
    ):
        raise ValueError("저장된 강사 채택 문안을 확인하세요.")
    stage = state["stages"][number - 1]
    if bundle.get("approval_id") != approval_id(stage, state["score_hash"], edited):
        raise ValueError("채택 확인 기록이 현재 문안과 다릅니다.")
    return readable_math(edited) if edited is not None else student_text(stage["comments"])


def load_versions(bundle, state):
    """Migrate 0.1.7's sole adopted edit, or verify all recorded 0.1.8 versions."""
    if not bundle:
        return {}, []
    adopted_student_text(bundle)
    number, edited = bundle.get("adopted_stage"), bundle.get("teacher_text")
    if "stage_edits" not in bundle and "adoption_history" not in bundle:
        edits = {str(number): [edited]} if edited is not None else {}
        records = (
            [[number, 1 if edited is not None else 0, bundle["approval_id"]]]
            if number is not None
            else []
        )
        return edits, records
    edits, records = bundle.get("stage_edits"), bundle.get("adoption_history")
    valid_keys = {str(i) for i in range(1, len(state["stages"]) + 1)}
    if (
        not isinstance(edits, dict)
        or not edits.keys() <= valid_keys
        or not isinstance(records, list)
        or any(
            not isinstance(rows, list) or any(not isinstance(s, str) or not s.strip() for s in rows)
            for rows in edits.values()
        )
    ):
        raise ValueError("저장된 단계별 편집 이력을 읽을 수 없습니다.")
    for entry in records:
        if not isinstance(entry, list) or len(entry) != 3:
            raise ValueError("저장된 채택 이력을 확인하세요.")
        n, index, stamp = entry
        if (
            type(n) is not int
            or str(n) not in valid_keys
            or type(index) is not int
            or not 0 <= index <= len(edits.get(str(n), []))
        ):
            raise ValueError("채택된 편집판이 저장된 단계 이력에 없습니다.")
        text = edits[str(n)][index - 1] if index else None
        if stamp != approval_id(state["stages"][n - 1], state["score_hash"], text):
            raise ValueError("채택 기록에 연결된 문안이 바뀌었습니다.")
    if records and (records[-1][0] != number or records[-1][2] != bundle.get("approval_id")):
        raise ValueError("마지막 채택 이력과 반환할 문안이 다릅니다.")
    if number is not None and not records:
        raise ValueError("현재 문안의 채택 이력이 없습니다.")
    return deepcopy(edits), deepcopy(records)


def _filename_part(value, fallback):
    clean = unicodedata.normalize("NFC", str(value or ""))
    # A finite character set also drops path separators, NUL, bidi controls and ADS syntax.
    clean = re.sub(r"[^\w -]", "_", clean, flags=re.UNICODE)
    clean = re.sub(r"[\s_]+", "_", clean).strip(" _-")[:30].rstrip(" _-")
    return clean.encode("utf-8")[:72].decode("utf-8", errors="ignore").rstrip(" _-") or fallback


def student_filename(student, question, case_key):
    """The identity suffix keeps sanitised, abbreviated, or case-folded names distinct."""
    name, qname = _filename_part(student, "학생"), _filename_part(question, "문항")
    return f"첨삭_{name}_{qname}_{digest([student, question, case_key])[:10]}.md"


def save_student_file(path, text):
    """Reserve a fresh filename atomically. Never replace another student's existing return."""
    path = Path(path)
    for index in count(1):
        candidate = path if index == 1 else path.with_name(f"{path.stem} ({index}){path.suffix}")
        try:
            return _atomic_write(candidate, text + "\n")
        except FileExistsError:
            continue
