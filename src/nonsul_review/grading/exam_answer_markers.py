"""Match handwritten parenthesized numbers to a known paper without changing solution text."""

from __future__ import annotations

import re
import unicodedata

# Match a whole label or a label followed by whitespace. "(1)+x" belongs to an equation.
LABEL = re.compile(r"^([ \t]*)([（(][ \t]*[1-9１-９][0-9０-９]{0,2}[ \t]*[)）]|[①-⑳])(?=\s|$)")
OTHER_NUMBER = re.compile(r"^\s*(?:[1-9]\d{0,2}[.)]\s+|[（(]\d+[)）]|[①-⑳])")
GENERIC = set(
    "문제 다음 답안 풀이 설명 계산 구하 보이 보시오 하시오 구하시오 확인 경우 정리 따라서 이를 한다 때의 다음의 값을 에서 이다 대해 대하여 사용 이용 이므로 주어진".split()
)
ENGLISH_GENERIC = set(
    "question problem using find explain calculate from that show the for with you answer then let".split()
)


def _terms(text):
    # Markers, printed maxima and TeX formatting are not evidence of question identity.
    text = re.sub(r"^Q\d+(?:\s*\([\d.]+점\))?\s*$", "", text, flags=re.M)
    text = re.sub(r"\\[A-Za-z]+", " ", unicodedata.normalize("NFKC", text).lower())
    words = re.findall(r"[가-힣]{2,}|[a-z]+|(?<!\d)\d{2,}(?!\d)", text)
    terms = set()
    for word in words:
        if re.fullmatch(r"[가-힣]+", word):
            # Stems also match when the question and answer use different Korean particles.
            for ending in (
                "으로",
                "에서",
                "이면",
                "이다",
                "에는",
                "의",
                "은",
                "는",
                "이",
                "가",
                "을",
                "를",
                "에",
                "와",
                "과",
            ):
                if word.endswith(ending) and len(word) - len(ending) >= 2:
                    word = word[: -len(ending)]
                    break
            if word not in GENERIC:
                terms.add(word)
        elif word not in ENGLISH_GENERIC:
            terms.add(word)
    return terms


def match_answer_headings(lines, questions, explicit_heading):
    """Return parse-only lines and an audit record; raw page text stays intact."""
    expected = [q["id"] for q in questions]
    matches = [
        (i, page, match) for i, (page, line) in enumerate(lines) if (match := LABEL.match(line))
    ]
    if not matches or len(expected) < 2:
        return lines, None
    explicit = {h[0] for _, line in lines if (h := explicit_heading(line))}
    # Within a fully labeled answer, parenthesized numbers are solution content.
    if set(expected) <= explicit:
        return lines, None
    records = []
    for index, page, match in matches:
        raw = match[2]
        qid = "Q" + re.search(r"\d+", unicodedata.normalize("NFKC", raw))[0]
        records.append({"page": page, "label": raw, "candidate": qid})
    audit = {"status": "review", "labels": records}
    order = [r["candidate"] for r in records]
    first_index = next(i for i, (_, line) in enumerate(lines) if line.strip())
    if explicit or order != expected or matches[0][0] != first_index:
        audit["reason"] = (
            "괄호 번호의 시작·순서·개수가 시험지와 다르거나 다른 문항 표기가 섞였습니다."
        )
        return lines, audit
    if len({m[1] for _, _, m in matches}) != 1 or any(
        not LABEL.match(line) and OTHER_NUMBER.match(line) for _, line in lines
    ):
        audit["reason"] = "들여쓰기나 다른 번호가 섞여 풀이 단계와 문항을 구별할 수 없습니다."
        return lines, audit
    if any(any(OTHER_NUMBER.match(s) for s in q["problem"].splitlines()[1:]) for q in questions):
        audit["reason"] = "시험지 문항 안에도 번호가 있어 답안의 괄호 번호를 확인해야 합니다."
        return lines, audit
    vocab = [_terms(q["problem"]) for q in questions]
    distinct = [
        words - set().union(*(v for j, v in enumerate(vocab) if j != i))
        for i, words in enumerate(vocab)
    ]
    converted = list(lines)
    for i, (start, page, marker) in enumerate(matches):
        end = matches[i + 1][0] if i + 1 < len(matches) else len(lines)
        body = lines[start][1][marker.end() :].lstrip(" \t")
        contents = "\n".join([body, *(line for _, line in lines[start + 1 : end])])
        terms = _terms(contents)
        scores = [len(terms & clues) for clues in distinct]
        if not scores[i] or scores[i] <= max(n for j, n in enumerate(scores) if j != i):
            audit["reason"] = (
                "답안 표현을 문항별 고유 용어·변수와 연결하기 어려워 원문 확인이 필요합니다."
            )
            return lines, audit
        converted[start] = (page, expected[i] + (" " + body if body else ""))
    audit.update(
        status="mapped",
        reason="학생의 첫 표제부터 시험지 순서와 일치하고 각 풀이에서 해당 문항의 고유 용어·변수를 확인했습니다.",
    )
    return converted, audit
