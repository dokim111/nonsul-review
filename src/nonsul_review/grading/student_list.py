"""Local class roster and exact aliases; keep leading zeros in exam numbers."""

from __future__ import annotations

import csv
import io
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

NAME_KEYS = {"이름", "성명", "학생명", "학생이름", "name", "studentname"}
ID_KEYS = {"수험번호", "응시번호", "학생번호", "학번", "번호", "id", "studentid", "examid"}


def clean(value):
    return " ".join(unicodedata.normalize("NFKC", value).split())


def display(name, sid):
    return f"{name} ({sid})" if name and sid else (f"수험번호 {sid}" if sid else name)


def _key(value):
    return clean(value).casefold()


def split_label(label):
    """Identify explicit 'name (id)' and '수험번호 id'. A bare token can be either kind."""
    text = clean(label)
    pair = re.fullmatch(r"(.+?)\s*\(([\w.-]+)\)", text)
    if pair:
        return clean(pair[1]), pair[2]
    sid = re.fullmatch(
        r"(?:수험\s*번호|응시\s*번호|학생\s*번호|학번|ID)\s*[:：]?\s+([\w.-]+)", text, re.I
    )
    return ("", sid[1]) if sid else (text, "")


def _looks_id(s):
    return re.fullmatch(r"[A-Za-z0-9_.-]+", s) and any(c.isdigit() for c in s)


def read_student_list(path):
    if path is None:
        return None
    src = Path(path)
    raw = src.read_bytes()
    try:
        txt = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            txt = raw.decode("cp949")
        except UnicodeDecodeError:
            raise ValueError("학생 명단은 UTF-8 또는 CP949 텍스트 파일로 저장하세요.") from None
    delimiter = "\t" if "\t" in txt else ","
    rows = [
        [clean(v) for v in row]
        for row in csv.reader(io.StringIO(txt), delimiter=delimiter)
        if any(v.strip() for v in row)
    ]
    if not rows:
        raise ValueError("학생 명단이 비었습니다.")
    first = [re.sub(r"[\s_-]+", "", v).lower() for v in rows[0]]
    names = [i for i, v in enumerate(first) if v in NAME_KEYS]
    ids = [i for i, v in enumerate(first) if v in ID_KEYS]
    if len(names) > 1 or len(ids) > 1:
        raise ValueError("학생 명단에서 이름·수험번호 열은 각각 하나씩 지정하세요.")
    header = bool(names or ids)
    records = []
    for n, row in enumerate(rows[1:] if header else rows, 2 if header else 1):
        if header:
            if len(row) != len(first):
                raise ValueError(f"학생 명단 {n}행의 열 수를 확인하세요.")
            name, sid = (row[names[0]] if names else ""), (row[ids[0]] if ids else "")
        elif len(row) == 1:
            name, sid = split_label(row[0])
            if not sid and _looks_id(name):
                name, sid = "", name
        elif len(row) == 2 and bool(_looks_id(row[0])) != bool(_looks_id(row[1])):
            name, sid = (row[1], row[0]) if _looks_id(row[0]) else tuple(row)
        else:
            raise ValueError(
                f"학생 명단 {n}행 형식을 확인하세요. CSV에는 이름,수험번호 헤더를 쓸 수 있습니다."
            )
        if (
            not (name or sid)
            or len(name) > 70
            or len(sid) > 48
            or sid
            and not re.fullmatch(r"[\w.-]+", sid)
        ):
            raise ValueError(f"학생 명단 {n}행의 이름·수험번호를 확인하세요.")
        records.append({"name": name, "student_id": sid})
    if not records:
        raise ValueError("학생 명단에 학생 정보를 한 줄 이상 입력하세요.")
    return records


class IdentityIndex:
    """Match exact labels, names and IDs; never choose one of several homonyms."""

    def __init__(self, records):
        self.by_name, self.by_id = defaultdict(set), defaultdict(set)
        self.pairs, counts = {}, Counter()
        for r in records:
            name, sid = clean(r["name"]), clean(r["student_id"])
            if not name and not sid:
                raise ValueError("학생 이름 또는 수험번호가 필요합니다.")
            label = display(name, sid)
            self.pairs[label] = (name, sid)
            counts[label] += 1
            if name:
                self.by_name[_key(name)].add(label)
            if sid:
                self.by_id[_key(sid)].add(label)
        self.blocked = {label for label, c in counts.items() if c > 1}
        for labels in self.by_id.values():
            if len(labels) > 1:
                self.blocked.update(labels)
        self.choices = sorted(set(self.pairs) - self.blocked)

    def exact(self, name, sid):
        """Return all exact candidates and a diagnostic for conflicts or ambiguity."""
        names = self.by_name.get(_key(name), set()) if name else set()
        ids = self.by_id.get(_key(sid), set()) if sid else set()
        if name and sid:
            hits = {
                label
                for label in names | ids
                if all(not a or _key(a) == _key(b) for a, b in zip(self.pairs[label], (name, sid)))
            }
        else:
            hits = names | ids
        if len(hits) == 1 and not hits & self.blocked:
            return hits, ""
        if not hits:
            return names | ids, "명단의 이름·수험번호와 일치하지 않습니다."
        return hits, "동명이인 또는 명단의 중복 수험번호를 확인하세요."

    def manual(self, label):
        name, sid = split_label(label)
        if sid:
            return self.exact(name, sid)
        names = self.by_name.get(_key(name), set())
        ids = self.by_id.get(_key(name), set())
        hits = names | ids
        if len(hits) == 1 and not hits & self.blocked:
            return hits, ""
        if hits:
            return hits, "같은 이름 또는 중복된 번호가 있습니다. 학생을 수험번호로 지정하세요."
        return set(), "명단에 없는 학생 표시명입니다."
