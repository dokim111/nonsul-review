"""Assign original scan pages locally using verified identities and physical sheet evidence."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass

from .exam_input import _unreadable

LABEL = re.compile(
    r"(학생\s*이름|이\s*름|성\s*명|학생명|수험\s*번호|응시\s*번호|학번|학생\s*번호)\s*[:：]\s*"
)
PAGE = re.compile(
    # A bare '답안 1' heads a question. Require a sheet unit or fraction after '답안'.
    r"^(?:(?:답안지|페이지|page|쪽|답안(?=\s*[:：]?\s*\d{1,3}\s*(?:[/／]|쪽|페이지)))"
    r"\s*[:：]?\s*(\d{1,3})(?:\s*[/／]\s*(\d{1,3}))?\s*(?:쪽|페이지)?|"
    r"(\d{1,3})\s*(?:쪽|페이지)?\s*[/／]\s*(\d{1,3})\s*(?:쪽|페이지))$",
    re.I,
)
UNKNOWN = {"미상", "없음", "판독불가", "불명", "unknown", "이름", "성명", "수험번호", "제외"}


@dataclass
class Sheet:
    n: int
    name: str = ""
    sid: str = ""
    role: str = "unknown"
    pos: int | None = None
    total: int | None = None
    verified: str = ""
    issue: str = ""
    excluded: bool = False
    blank: bool = False
    owner: str = ""
    candidates: tuple[str, ...] = ()


def _identity(value, numeric=False):
    if value is None or value == "":
        return ""
    if not isinstance(value, str):
        raise ValueError
    value = " ".join(unicodedata.normalize("NFC", value).split())
    allowed = r"[\w.-]{1,48}" if numeric else r"[\w가-힣.-]+(?: [\w가-힣.-]+){0,3}"
    if (
        not re.fullmatch(allowed, value)
        or len(value) > 70
        or value.lower() in UNKNOWN
        or not any(c.isalnum() for c in value)
    ):
        raise ValueError
    return value


def _fields(text):
    names, ids, positions, totals, roles = set(), set(), set(), set(), set()
    for line in text.splitlines():
        line = line.strip().strip("|#* \t")
        if LABEL.match(line):
            matches = list(LABEL.finditer(line))
            for i, match in enumerate(matches):
                last = matches[i + 1].start() if i + 1 < len(matches) else len(line)
                numeric = re.sub(r"\s", "", match[1]) in {
                    "수험번호",
                    "응시번호",
                    "학번",
                    "학생번호",
                }
                value = _identity(line[match.end() : last].strip(" |,;·"), numeric)
                if value:
                    (ids if numeric else names).add(value)
        match = PAGE.fullmatch(line)
        if match:
            positions.add(int(match[1] or match[3]))
            if match[2] or match[4]:
                totals.add(int(match[2] or match[4]))
        if re.fullmatch(r"(?:답안지\s*)?(?:뒷면|앞쪽에서\s*이어짐|앞면에서\s*계속)", line):
            roles.add("continuation")
    return names, ids, positions, totals, roles


def _sheet(page):
    s = Sheet(page["number"], excluded=page.get("status") == "excluded")
    if s.excluded:
        s.blank = page.get("confirmed_blank") is True and not (page.get("text") or "").strip()
        return s
    meta, text = page.get("roster") or {}, page.get("text") or ""
    verified = page.get("verified_student")
    if isinstance(verified, str) and verified.strip():
        s.verified = verified.strip()
    if not isinstance(meta, dict) or not isinstance(text, str):
        s.issue = "쪽 인식 자료를 확인하세요."
        return s
    # A manually confirmed owner can resolve disputed identity. A transcription hold persists.
    if (
        page.get("unresolved")
        or page.get("status") in {"needs_transcription", "review"}
        or _unreadable(text)
    ):
        s.issue = "전사 내용이나 판독할 수 없는 부분을 확인하세요."
        return s
    if s.verified:
        if (
            s.verified == "제외"
            or ":" in s.verified
            or "：" in s.verified
            or "\n" in s.verified
            or len(s.verified) > 100
        ):
            s.issue = "확인한 학생 표시명을 수정하세요."
        else:
            s.owner = s.verified
        return s
    if meta.get("uncertain") not in (False, None) or any(
        isinstance(c, (int, float)) and not isinstance(c, bool) and c < 0.65
        for c in (meta.get("confidence"), page.get("ocr_confidence"))
    ):
        s.issue = "이름·쪽 경계의 판독이 불확실합니다."
        return s
    try:
        names, ids, pos, total, roles = _fields(text)
        for key, values, numeric in (("student_name", names, False), ("student_id", ids, True)):
            value = _identity(meta.get(key), numeric)
            if value:
                values.add(value)
        for key, values in (("sheet_page", pos), ("sheet_total", total)):
            value = meta.get(key)
            if value is not None:
                if type(value) is not int or not 1 <= value <= 999:
                    raise ValueError
                values.add(value)
        role = meta.get("role", "unknown")
        if role not in {"start", "continuation", "unknown"}:
            raise ValueError
        if role != "unknown":
            roles.add(role)
        if pos:
            roles.add("start" if 1 in pos else "continuation")
        if any(len(values) > 1 for values in (names, ids, pos, total, roles)):
            raise ValueError
        s.name, s.sid = next(iter(names), ""), next(iter(ids), "")
        s.role, s.pos, s.total = (
            next(iter(roles), "unknown"),
            next(iter(pos), None),
            next(iter(total), None),
        )
        if s.role == "start":
            s.pos = 1
        if s.pos is not None and (s.pos < 1 or (s.total is not None and s.pos > s.total)):
            raise ValueError
    except ValueError:
        s.issue = "원본의 이름·번호 또는 답안지 쪽 표기가 서로 다르거나 불분명합니다."
    return s


def _resolve_identities(sheets):
    by_name, by_id = defaultdict(set), defaultdict(set)
    for s in sheets:
        if not s.issue and s.name and s.sid:
            by_name[s.name].add(s.sid)
            by_id[s.sid].add(s.name)
    starts = Counter(
        s.name
        for s in sheets
        if not s.issue and s.name and not s.sid and not by_name[s.name] and s.pos == 1
    )
    for s in sheets:
        if s.issue or s.excluded or s.verified:
            continue
        ids = by_name[s.name]
        sid = s.sid or (next(iter(ids)) if len(ids) == 1 else "")
        if sid and len(by_id[sid]) > 1:
            s.issue = "같은 수험번호에 서로 다른 이름이 있습니다."
            s.candidates = tuple(sorted(by_id[sid]))
        elif not sid and (len(ids) > 1 or starts[s.name] > 1):
            s.issue = "같은 이름으로 여러 답안지가 시작되거나 서로 다른 수험번호가 있습니다."
            s.candidates = tuple(f"{s.name} ({i})" for i in sorted(ids)) or (s.name,)
        elif sid:
            name = s.name or next(iter(by_id[sid]), "")
            s.owner = f"{name} ({sid})" if name else f"수험번호 {sid}"
        else:
            s.owner = s.name
    # The same name after a different student is insufficient to join two physical runs.
    runs, previous = Counter(), None
    for s in sheets:
        if s.owner and s.owner != previous:
            runs[s.owner] += 1
            previous = s.owner
    for s in sheets:
        if s.owner and s.owner == s.name and not by_name[s.name] and runs[s.owner] > 1:
            s.owner = ""
            s.issue = "다른 학생 뒤에 같은 이름이 다시 나옵니다. 수험번호를 확인하세요."
            s.candidates = (s.name,)


def _fixed_chunks(sheets, size):
    """Use a user-supplied sheet size only where every physical page agrees with it."""
    if size is None:
        return {}
    if type(size) is not int or not 1 <= size <= 999:
        raise ValueError("학생당 원본 쪽 수는 1~999 사이의 정수를 입력하세요.")
    chunks = defaultdict(list)
    for s in sheets:
        index, offset = divmod(s.n - 1, size)
        # A shifted first page invalidates the assumed alignment of the scan.
        if not s.issue and (
            s.pos is not None and s.pos != offset + 1 or s.role == "continuation" and offset == 0
        ):
            return {}
        chunks[index].append(s)
    reserved = {s.owner for s in sheets if s.owner}
    fixed = {}
    for i, chunk in chunks.items():
        owners = {s.owner for s in chunk if s.owner}
        if (
            len(chunk) != size
            or len(owners) > 1
            or any(
                s.issue or (s.excluded and not s.blank) or (s.total and s.total != size)
                for s in chunk
            )
        ):
            continue
        if owners:
            name = next(iter(owners))
        else:
            name = f"익명 학생 {i + 1:02d}"
            while name in reserved:
                name += " (임시)"
            reserved.add(name)
        for s in chunk:
            fixed[s.n] = name
    return fixed


def _components(sheets):
    """Link consecutive pages only with an incoming continuation or a printed sheet length."""
    run, pos, total = [], None, None
    for s in sheets:
        if s.issue or s.excluded:
            if run:
                yield run
            run, pos, total = [], None, None
            continue
        adjacent = bool(run) and run[-1].n + 1 == s.n
        compatible = (total is None or s.total is None or s.total == total) and (
            s.pos is None or pos is None or s.pos == pos + 1
        )
        known_remaining = pos is not None and total is not None and pos < total
        end = pos is not None and total is not None and pos >= total
        continuation = s.role == "continuation" or known_remaining
        previous_sheet_evidence = bool(
            run and (run[-1].owner or run[-1].role != "unknown" or pos is not None)
        )
        if not (
            adjacent
            and previous_sheet_evidence
            and compatible
            and not end
            and s.role != "start"
            and continuation
        ):
            if run:
                yield run
            run, pos, total = [], None, None
        run.append(s)
        pos = s.pos if s.pos is not None else (pos + 1 if pos is not None else None)
        total = s.total if s.total is not None else total
    if run:
        yield run


def assign_automatically(document, pages_per_student=None):
    """Return confirmed groups, held pages with reasons, and explicit exclusions in original order."""
    sheets = [_sheet(page) for page in document["pages"]]
    numbers = [s.n for s in sheets]
    if any(type(n) is not int or n < 1 for n in numbers) or len(set(numbers)) != len(numbers):
        raise ValueError("중복되거나 올바르지 않은 원본 쪽 번호가 있습니다.")
    sheets.sort(key=lambda s: s.n)
    _resolve_identities(sheets)
    fixed = _fixed_chunks(sheets, pages_per_student)
    for run in _components(sheets):
        candidates = {s.owner or fixed.get(s.n) for s in run} - {None, ""}
        for s in run:
            if s.owner:
                continue
            if len(candidates) == 1:
                s.owner = next(iter(candidates))
            else:
                s.candidates = tuple(sorted(candidates))
                s.issue = (
                    "이어지는 쪽에 서로 다른 학생이 표시됩니다."
                    if candidates
                    else "이름·수험번호와 확인 가능한 답안지 연결 단서가 없습니다."
                )
    groups, unresolved, excluded = {}, [], []
    for s in sheets:
        if s.excluded:
            excluded.append(s.n)
        elif s.issue:
            entry = {"page": s.n, "reason": s.issue}
            if s.verified:
                entry["candidate"] = s.verified
            elif s.candidates:
                entry["candidates"] = list(s.candidates)
            unresolved.append(entry)
        elif s.owner:
            groups.setdefault(s.owner, []).append(s.n)
    return {"groups": groups, "unresolved": unresolved, "excluded": excluded}
