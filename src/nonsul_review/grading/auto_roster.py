"""Assign original scan pages locally using verified identities and physical sheet evidence."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass

from .exam_input import _unreadable, needs_blank_review
from .student_list import IdentityIndex, display, split_label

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
    blank_candidate = needs_blank_review(page)
    s = Sheet(page["number"], excluded=page.get("status") == "excluded" and not blank_candidate)
    if s.excluded:
        s.blank = page.get("confirmed_blank") is True and not (page.get("text") or "").strip()
        return s
    meta, text = page.get("roster") or {}, page.get("text") or ""
    verified = page.get("verified_student")
    if isinstance(verified, str) and verified.strip():
        s.verified = verified.strip()
    if blank_candidate:
        s.issue = "백지 후보입니다. 원본에서 풀이 유무를 확인하세요."
        return s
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


def _match_roster(sheets, roster, original_pages):
    detected = [s for s in sheets if not s.verified and s.owner and not s.issue]
    if roster is None:
        evidence = detected
        if any(s.verified for s in sheets):
            # A teacher may enter just a number/name on the only printed identity page.
            # Keep original identities for alias resolution even when that page is being edited.
            evidence = [_sheet(dict(p, verified_student=None)) for p in original_pages]
            _resolve_identities(evidence)
        records = [
            dict(zip(("name", "student_id"), split_label(label)))
            for label in dict.fromkeys(s.owner for s in evidence if s.owner and not s.issue)
        ]
        index = IdentityIndex(records)
    else:
        index = IdentityIndex(roster)
    observed_ids = defaultdict(set)
    for s in detected:
        if s.name and s.sid:
            observed_ids[s.name].add(s.sid.casefold())
    for s in detected:
        hits, error = index.exact(s.name, s.sid)
        if not error:
            label = next(iter(hits))
            if roster is not None and not index.pairs[label][1] and len(observed_ids[s.name]) > 1:
                error = "같은 명단 이름에 서로 다른 수험번호가 있습니다. 명단에 번호를 추가하세요."
            else:
                s.owner = label
        if error and (roster is not None or hits):
            s.issue, s.owner, s.candidates = error, "", tuple(sorted(hits))

    for s in sheets:
        if not s.verified or s.issue:
            continue
        hits, error = index.manual(s.verified)
        if not error:
            s.owner = next(iter(hits))
        elif roster is not None or hits:
            s.issue, s.owner, s.candidates = error, "", tuple(sorted(hits))
        else:
            name, sid = split_label(s.verified)
            if not sid and re.fullmatch(r"(?=[A-Za-z0-9_.-]*\d)[A-Za-z0-9_.-]+", name):
                name, sid = "", name
            s.owner = display(name, sid)
    fronts = Counter(s.owner for s in sheets if s.owner and s.sid and s.pos == 1 and not s.issue)
    for s in sheets:
        if s.owner and not s.verified and fronts[s.owner] > 1:
            s.issue = (
                "같은 수험번호로 답안 첫 쪽이 두 번 시작됩니다. 중복 스캔 또는 학생을 확인하세요."
            )
            s.candidates, s.owner = (s.owner,), ""
    return index


def _close_id(left, right):
    return bool(
        left
        and right
        and len(left) == len(right)
        and len(left) > 1
        and sum(a != b for a, b in zip(left.casefold(), right.casefold())) == 1
    )


def _mixed_identity(sheets, size):
    """Flag a near OCR ID only when sheet order independently contradicts that reading."""
    anchors = [s for s in sheets if s.owner and not s.issue and not s.excluded]
    counts = Counter(s.sid for s in anchors if s.sid)
    for i, s in enumerate(anchors):
        if not i or not s.sid or s.verified or counts[s.sid] != 1:
            continue
        before = anchors[i - 1]
        if not _close_id(s.sid, before.sid):
            continue
        after = anchors[i + 1] if i + 1 < len(anchors) else None
        between = bool(after and after.sid == before.sid)
        inside_sheet = (
            s.role == "continuation"
            and before.total
            and before.pos
            and s.n - before.n < before.total - before.pos + 1
        )
        inside_fixed = bool(
            size
            and (s.n - 1) % size
            and (s.n - 1) // size == (before.n - 1) // size
            and s.role != "start"
        )
        if between or inside_sheet or inside_fixed:
            s.candidates = (before.owner, s.owner)
            s.issue = "한 글자 다른 수험번호가 같은 답안 묶음 안에 나타납니다. 원본에서 학생을 확인하세요."
            s.owner = ""


def _fixed_chunks(sheets, size, *, allow_anonymous):
    """Stop trusting physical offsets from the first contradiction; retain direct sheet evidence."""
    if size is None:
        return {}, [], {}, None
    if type(size) is not int or not 1 <= size <= 999:
        raise ValueError("학생당 원본 쪽 수는 1~999 사이의 정수를 입력하세요.")
    chunks = defaultdict(list)
    for s in sheets:
        chunks[(s.n - 1) // size].append(s)
    fixed, warnings, incomplete = {}, [], {}
    reserved = {s.owner for s in sheets if s.owner}
    last = max(chunks, default=-1)
    unsafe_from = None
    allow_anonymous = allow_anonymous and not reserved and len(sheets) % size == 0
    for i, chunk in chunks.items():
        owners = {s.owner for s in chunk if s.owner}
        shifted = len(owners) > 1 or any(
            (s.pos is not None and s.pos != (s.n - 1) % size + 1)
            or (s.role == "continuation" and (s.n - 1) % size == 0)
            or (s.total and s.total != size)
            or bool(s.issue)
            for s in chunk
            if not s.excluded
        )
        # An identity appearing partway through a block cannot establish ownership of its front.
        if (
            len(owners) == 1
            and not chunk[0].owner
            and any(s.owner and not s.pos for s in chunk[1:])
        ):
            shifted = True
        if shifted and unsafe_from is None:
            warnings.append(
                {
                    "page": chunk[0].n,
                    "reason": "학생 표시나 쪽 번호가 지정한 장수와 맞지 않습니다. 이 묶음부터 고정 장수 배정을 중단했습니다.",
                }
            )
            unsafe_from = chunk[0].n
        if i == last and len(chunk) != size:
            warnings.append(
                {
                    "page": chunk[0].n,
                    "reason": f"원본 {len(sheets)}쪽을 학생당 {size}쪽으로 나누면 마지막 묶음은 {len(chunk)}쪽입니다. 누락 또는 장수 차이를 확인하세요.",
                }
            )
            if unsafe_from is None and len(owners) == 1:
                incomplete[next(iter(owners))] = [
                    f"마지막 묶음이 {len(chunk)}/{size}쪽입니다. 원본 장수를 확인하세요."
                ]
        if (
            unsafe_from is not None
            or len(chunk) != size
            or any(s.excluded and not s.blank for s in chunk)
        ):
            continue
        if owners:
            name = next(iter(owners))
        elif allow_anonymous:
            # Entirely anonymous, complete scans may use the user-declared physical size.
            name = f"익명 학생 {i + 1:02d}"
            while name in reserved:
                name += " (임시)"
            reserved.add(name)
        else:
            continue
        for s in chunk:
            fixed[s.n] = name
    return fixed, warnings, incomplete, unsafe_from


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


def assign_automatically(document, pages_per_student=None, roster=None):
    """Return confirmed groups, held pages with reasons, and explicit exclusions in original order."""
    sheets = [_sheet(page) for page in document["pages"]]
    numbers = [s.n for s in sheets]
    if any(type(n) is not int or n < 1 for n in numbers) or len(set(numbers)) != len(numbers):
        raise ValueError("중복되거나 올바르지 않은 원본 쪽 번호가 있습니다.")
    sheets.sort(key=lambda s: s.n)
    _resolve_identities(sheets)
    if pages_per_student is not None and (
        type(pages_per_student) is not int or not 1 <= pages_per_student <= 999
    ):
        raise ValueError("학생당 원본 쪽 수는 1~999 사이의 정수를 입력하세요.")
    index = _match_roster(sheets, roster, document["pages"])
    _mixed_identity(sheets, pages_per_student)
    fixed, warnings, incomplete, unsafe_from = _fixed_chunks(
        sheets, pages_per_student, allow_anonymous=roster is None
    )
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
    if unsafe_from is not None:
        affected = {s.owner for s in sheets if s.n >= unsafe_from and s.owner and not s.issue}
        for s in sheets:
            if (
                s.n >= unsafe_from
                and s.issue
                and not s.candidates
                and not (s.name or s.sid or s.verified)
            ):
                s.candidates = tuple(sorted(affected))
        if len(sheets) % pages_per_student:
            for owner in affected:
                owned = sum(s.owner == owner and not s.issue for s in sheets)
                if owned < pages_per_student:
                    incomplete.setdefault(owner, []).append(
                        f"학생당 {pages_per_student}쪽 중 {owned}쪽의 귀속만 확인했습니다. 원본 장수를 확인하세요."
                    )
    groups, unresolved, excluded = {}, [], []
    for s in sheets:
        if s.excluded:
            excluded.append(s.n)
        elif s.issue:
            entry = {"page": s.n, "reason": s.issue}
            if s.candidates:
                entry["candidates"] = list(s.candidates)
            elif s.verified:
                entry["candidate"] = s.verified
            unresolved.append(entry)
        elif s.owner:
            groups.setdefault(s.owner, []).append(s.n)
    choices = sorted(set(groups) | (set(index.choices) if roster is not None else set()))
    missing = sorted(set(index.choices) - set(groups)) if roster is not None else []
    if roster is not None:
        warnings.extend(
            {"student": label, "reason": "명단은 있으나 귀속을 확인한 답안이 없습니다."}
            for label in missing
        )
        warnings.extend(
            {
                "student": label,
                "reason": "학생 명단에 중복 이름·수험번호가 있습니다. 명단을 확인하세요.",
            }
            for label in sorted(index.blocked)
        )
    return {
        "groups": groups,
        "unresolved": unresolved,
        "excluded": excluded,
        "warnings": warnings,
        "completion_holds": incomplete,
        "choices": choices,
        "missing": missing,
    }
