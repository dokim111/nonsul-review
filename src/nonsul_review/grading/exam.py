"""Align an entire exam before applying the ordinary rubric and decision engine."""

from __future__ import annotations

import re
import unicodedata
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from .common import blocks, digest, num, validate
from .documents import compile_rubric, import_table
from .providers import decision
from .scoring import finalize, grade

NUMBER = r"(?:[1-9][0-9]{0,2}|X{0,3}(?:IX|IV|V?I{1,3}|V)|X{1,3})"
# Use fullwidth normalization only to recognize labels. Keep the original document and equations.
MARKDOWN = r"^[ \t]*(?:#{1,6}[ \t]*)?"
LABEL = re.compile(
    MARKDOWN + r"(?:[\[【(〈<][ \t]*)?(?:제[ \t]*)?"
    r"(?:대문항|논술\s*문제|논제|문제|문항|답안|해설|question|q)[ \t]*"
    r"(?:제[ \t]*)?(" + NUMBER + r")(?=$|[\s.·:：)\]】〉>번(\[-])",
    re.I,
)
ENCLOSED = re.compile(MARKDOWN + r"(?:[〈<【\[])[ \t]*(" + NUMBER + r")[ \t]*(?:[〉>】\]])", re.I)
PLAIN = re.compile(MARKDOWN + r"([1-9][0-9]{0,2})\.(?=\s|$)")
KOREAN_LABEL = re.compile(
    MARKDOWN + r"(?:제\s*)?([1-9][0-9]{0,2})\s*번(?:\s*(?:문제|답안))?(?=\s|$|[:.])"
)
SUBPART = re.compile(r"^(?:[ \t]*[-–‐][ \t]*(?:\d+|[가나다라마바사])|\.\d+)")
APPENDIX = re.compile(
    MARKDOWN + r"[\[【(〈<]?\s*(?:(?:추가|보충)\s*)?(?:연습\s*문제|추가\s*문제|부록)"
    r"(?:\s+[A-Z0-9])?\s*[\]】)〉>]?\s*$",
    re.I,
)
POINTS = re.compile(
    r"(?:[\[(<]\s*(?:배점\s*[:：]?\s*)?|(?:만점|배점|총)\s*[:：]?\s*)(\d+(?:\.\d+)?)\s*점(?:\s*[\])>]|(?=\s|$))"
)
TABLE_HEADER = re.compile(
    r"^[ \t]*\|\s*id\s*\|\s*criterion\s*\|\s*level\s*\|\s*points\s*\|\s*descriptor\s*\|?\s*$", re.M
)


def _number(value):
    if value.isdecimal():
        return int(value)
    values = {"I": 1, "V": 5, "X": 10}
    total = previous = 0
    for char in reversed(value.upper()):
        current = values[char]
        total += -current if current < previous else current
        previous = max(previous, current)
    return total


def _marker(line, plain=False):
    text = unicodedata.normalize("NFKC", line).strip()
    match = LABEL.match(text) or ENCLOSED.match(text) or KOREAN_LABEL.match(text)
    if not match and plain:
        match = PLAIN.match(text)
    if not match:
        return None
    return f"Q{_number(match[1])}", bool(SUBPART.match(text[match.end() :]))


def _sections(text):
    lines = text.splitlines(keepends=True)
    excluded = ""
    saw_number = False
    for index, line in enumerate(lines):
        if saw_number and APPENDIX.fullmatch(unicodedata.normalize("NFKC", line).strip()):
            excluded = "".join(lines[index:]).strip()
            lines = lines[:index]
            break
        saw_number = saw_number or _marker(line, plain=True) is not None
    explicit = any(_marker(line) for line in lines)
    parts = []
    start = None
    current = ""
    prefix = "".join(lines)
    for index, line in enumerate(lines):
        marker = _marker(line, plain=not explicit)
        if marker:
            key, sub = marker
            if sub and key == current:
                continue
            if start is None:
                prefix = "".join(lines[:index])
            else:
                parts.append((current, "".join(lines[start:index]).strip()))
            current, start = key, index
    if start is not None:
        parts.append((current, "".join(lines[start:]).strip()))

    return prefix.strip(), parts, excluded


def _body(section):
    """For an otherwise empty answer section, the question number is not student work."""
    first, sep, rest = section.partition("\n")
    text = unicodedata.normalize("NFKC", first)
    marker = (
        LABEL.match(text) or ENCLOSED.match(text) or KOREAN_LABEL.match(text) or PLAIN.match(text)
    )
    if marker and not SUBPART.match(text[marker.end() :]):
        trailing = text[marker.end() :].lstrip(" \t:：.·)]】>〉").strip()
        if not trailing or POINTS.fullmatch(trailing):
            return rest.strip() if sep else ""
    return section.strip()


def _align(text, questions):
    prefix, parts, excluded = _sections(text)
    if not parts and len(questions) == 1:
        return {questions[0]: prefix}, "", excluded
    values = {}
    leftovers = [prefix] if prefix else []
    for key, section in parts:
        if key in questions and key not in values:
            values[key] = _body(section)
        else:
            leftovers.append(section)
    return values, "\n\n".join(leftovers), excluded


def _table_maximum(table):
    maxima = {}
    for line in table.splitlines():
        if not line.lstrip().startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if cells[0] == "id" or all(re.fullmatch(r":?-+:?", cell) for cell in cells):
            continue
        if len(cells) != 5:
            raise ValueError(
                "고정 배점표는 id, criterion, level, points, descriptor 다섯 열이 필요합니다."
            )
        amount = num(float(cells[3]))
        maxima[cells[0]] = max(maxima.get(cells[0], amount), amount)
    return float(sum(maxima.values())) if maxima else None


def prepare_exam(paper, answer, tables=""):
    """Use explicit question numbers to align sources; keep ambiguous text for the teacher."""
    context, parts, extra_paper = _sections(paper)
    if not parts:
        raise ValueError(
            "각 대문항 시작 줄에 ‘문제 1’, ‘문제 2’처럼 번호를 표시한 뒤 다시 확인하세요."
        )
    ids = [key for key, _ in parts]
    if len(set(ids)) != len(ids):
        raise ValueError(
            "문제지에서 같은 대문항 번호가 반복됩니다. 범위를 줄이거나 대문항 번호를 정리하세요."
        )
    answers, other_answers, extra_answers = _align(answer, ids)
    teachers, other_teachers, extra_teachers = _align(tables, ids)
    warnings = []
    if other_answers or other_teachers:
        warnings.append(
            "번호가 없거나 중복되거나 문제지에 없는 답안·기준이 있습니다. 미배정 원문을 확인하세요."
        )
    excluded = {"paper": extra_paper, "answer": extra_answers, "teacher": extra_teachers}
    if any(excluded.values()):
        warnings.append(
            "별도 연습문제·부록부터는 시험 합계에서 제외했습니다. 포함하려면 원본의 구간 제목과 대문항 번호를 정리하세요."
        )
    questions = []
    for key, section in parts:
        table = teachers.get(key, "")
        first = unicodedata.normalize("NFKC", section.splitlines()[0])
        tokens = [] if _marker(first, plain=True)[1] else POINTS.findall(first)
        maximum = float(tokens[0]) if len(tokens) == 1 else None
        if TABLE_HEADER.search(table):
            table_max = _table_maximum(table)
            if maximum is None:
                maximum = table_max
            elif table_max != maximum:
                warnings.append(f"{key}의 문항 만점과 배점표 합계가 다릅니다.")
        if not answers.get(key):
            warnings.append(f"{key}는 배정된 답안이 없어 강사 검토로 보류합니다.")
        questions.append(
            {
                "id": key,
                "problem": section,
                "answer": answers.get(key, ""),
                "teacher": table,
                "maximum": maximum,
            }
        )
    return {
        "context": context,
        "questions": questions,
        "warnings": warnings,
        "unassigned": {"answer": other_answers, "teacher": other_teachers},
        "excluded": excluded,
    }


def build_rubric(fields, maximum, provider, fixed, *, generate_fn=None):
    """Adapt the in-memory GUI document to the same import/compile functions as the CLI."""
    with TemporaryDirectory() as folder:

        def document(name):
            value = fields.get(name, "")
            if not value.strip():
                return None
            path = Path(folder, name + ".md")
            path.write_text(value, encoding="utf-8")
            return path

        problem = document("problem")
        if not problem:
            raise ValueError("먼저 문제를 입력하세요.")
        teacher, policy = document("teacher"), document("policy")
        if fixed:
            if not teacher:
                raise ValueError("교사 기준 칸에 Markdown 배점표를 입력하세요.")
            return import_table(problem, teacher, maximum, policy)
        lecture = document("lecture")
        return compile_rubric(
            problem,
            [lecture] if lecture else [],
            teacher,
            policy,
            maximum,
            provider,
            **({"generate_fn": generate_fn} if generate_fn is not None else {}),
        )


def _prepared(exam, generator, cache):
    if not 0 <= num(exam.get("threshold", 0.0)) <= 1:
        raise ValueError("보류 기준은 0과 1 사이여야 합니다.")
    if any(str(v).strip() for v in exam.get("unassigned", {}).values()):
        raise ValueError("미배정 원문을 확인한 뒤 답안·기준의 대문항 번호를 수정하세요.")
    rows = []
    seen = set()
    for question in exam["questions"]:
        key = question["id"]
        if not key or key in seen:
            raise ValueError("대문항 번호가 없거나 중복됩니다.")
        seen.add(key)
        reasons = question.get("auto_hold_reasons", [])
        if not isinstance(reasons, list) or not all(
            isinstance(r, str) and r.strip() for r in reasons
        ):
            raise ValueError(f"{key}의 원본 검토 사유를 확인하세요.")
        if reasons:
            raise ValueError(f"{key} 원본 검토 필요 · " + " / ".join(reasons))
        maximum = question.get("maximum")
        if maximum is None or num(maximum) <= 0:
            raise ValueError(f"{key}의 만점을 확인하세요.")
        if not isinstance(question["problem"], str) or not question["problem"].strip():
            raise ValueError(f"{key}의 문제 원문을 확인하세요.")
        if not isinstance(question.get("answer"), str):
            raise ValueError(f"{key}의 답안을 확인하세요.")
        blocks(question["answer"])
        fields = {
            "problem": "\n\n".join(
                v.strip() for v in (exam.get("context", ""), question["problem"]) if v.strip()
            ),
            "teacher": question.get("teacher", ""),
            "policy": exam.get("policy", ""),
            "lecture": exam.get("lecture", ""),
        }
        if any("[[판독불가" in text or "[[unreadable" in text for text in fields.values()):
            raise ValueError(f"{key}의 문제·기준 원문에서 판독불가 표시를 확인하세요.")
        fixed = bool(TABLE_HEADER.search(fields["teacher"]))
        if fixed and _table_maximum(fields["teacher"]) != maximum:
            raise ValueError(f"{key}의 배점표 합계와 만점이 다릅니다.")
        rkey = digest(["exam-rubric-v1", fields, maximum, None if fixed else generator])
        if fixed and rkey not in cache.get("rubrics", {}):
            cache.setdefault("rubrics", {})[rkey] = build_rubric(fields, maximum, generator, True)
        rows.append((question, fields, fixed, rkey))
    if not rows:
        raise ValueError("채점할 대문항이 없습니다.")
    return rows


def _score_key(rubric, answer, judge, model):
    return digest(["exam-score-v1", digest(rubric), blocks(answer), judge, model])


def _class_inputs(exams, generator, cache):
    if not exams:
        raise ValueError("채점할 학생이 없습니다.")
    prepared = {}
    for student, exam in exams.items():
        try:
            prepared[student] = _prepared(exam, generator, cache)
        except ValueError as exc:
            raise ValueError(f"{student}: {exc}") from exc
    return prepared


def exam_batch_cost(exams, judge, model, generator, cache):
    """Count distinct paid jobs across a class. A generator can repair an invalid response once."""
    new_rubrics = set()
    new_scores = set()
    cached = 0
    for prepared in _class_inputs(exams, generator, cache).values():
        for q, _, fixed, rkey in prepared:
            rubric = cache.get("rubrics", {}).get(rkey)
            if rubric is None and not fixed:
                new_rubrics.add(rkey)
            body = blocks(q["answer"])
            if not body:
                continue
            key = (
                _score_key(rubric, q["answer"], judge, model)
                if rubric
                else digest([rkey, body, judge, model])
            )
            if key in cache.get("scores", {}):
                cached += 1
            else:
                new_scores.add(key)
    return {"rubrics": len(new_rubrics), "judgments": len(new_scores), "cached": cached}


def exam_cost(exam, judge, model, generator, cache):
    return exam_batch_cost({"시험지": exam}, judge, model, generator, cache)


def completion_holds(record):
    holds = record.get("completion_hold_reasons", [])
    if not isinstance(holds, list) or any(not isinstance(s, str) or not s.strip() for s in holds):
        raise ValueError("시험지 완결성 검토 사유를 확인하세요.")
    return list(holds)


def _report(rows, *, demo=False, completion_hold_reasons=()):
    total_max = (
        float(sum(num(row["maximum"]) for row in rows))
        if all(row["maximum"] is not None for row in rows)
        else None
    )
    scores = [
        row["score"]
        for row in rows
        if row["score"] is not None and row["score"]["total"] is not None
    ]
    complete = len(scores) == len(rows) and not completion_hold_reasons
    return {
        "schema_version": 1,
        "type": "exam_grade",
        **(
            {"completion_hold_reasons": list(completion_hold_reasons)}
            if completion_hold_reasons
            else {}
        ),
        "questions": rows,
        "maximum": total_max,
        "complete": len(scores),
        "total": float(sum(num(s["total"]) for s in scores)) if complete else None,
        "status": "review_required"
        if not complete
        else "expert_final"
        if all(s["status"] == "expert_final" for s in scores)
        else "proposed",
        "is_demo": demo,
    }


def grade_exam(
    exam, judge, model, generator, cache, *, call=decision, rubric_builder=None, on_update=None
):
    """Grade one student; retain successful requests in cache for an explicit retry."""
    return _grade_questions(
        _prepared(exam, generator, cache),
        exam.get("threshold", 0.0),
        judge,
        model,
        generator,
        cache,
        call,
        rubric_builder or build_rubric,
        on_update,
        {},
        completion_holds(exam),
    )


def grade_exam_class(
    exams, judge, model, generator, cache, *, call=decision, rubric_builder=None, on_update=None
):
    """Preflight all inputs. Share rubric/answer decisions and avoid repeating a failed job in this run."""
    prepared = _class_inputs(exams, generator, cache)
    failures = {}
    results = {}
    for name, rows in prepared.items():

        def notify(row, name=name):
            if on_update:
                on_update(name, row)

        results[name] = _grade_questions(
            rows,
            exams[name].get("threshold", 0.0),
            judge,
            model,
            generator,
            cache,
            call,
            rubric_builder or build_rubric,
            notify,
            failures,
            completion_holds(exams[name]),
        )
    return results


def _grade_questions(
    prepared,
    threshold,
    judge,
    model,
    generator,
    cache,
    call,
    builder,
    on_update,
    failures,
    completion_hold_reasons,
):
    rubric_cache = cache.setdefault("rubrics", {})
    score_cache = cache.setdefault("scores", {})
    rows = []
    for q, fields, fixed, rkey in prepared:
        rubric, score, error = None, None, None
        request_key = rkey
        try:
            if request_key in failures:
                raise RuntimeError(failures[request_key])
            if rkey not in rubric_cache:
                candidate = validate(builder(fields, q["maximum"], generator, fixed))
                if (
                    candidate["maximum"] != q["maximum"]
                    or candidate["problem"] != fields["problem"]
                ):
                    raise ValueError("문제 원문 또는 만점이 생성 기준과 달라졌습니다.")
                rubric_cache[rkey] = candidate
            rubric = rubric_cache[rkey]
            skey = _score_key(rubric, q["answer"], judge, model)
            request_key = skey
            if request_key in failures:
                raise RuntimeError(failures[request_key])
            if skey not in score_cache:
                score_cache[skey] = grade(
                    rubric, q["answer"], judge, model, call, threshold=threshold
                )
            score = score_cache[skey]
            if score["raw_threshold"] != threshold:
                saved = score["raw_response"], score["latency_seconds"]
                score = grade(
                    rubric, q["answer"], judge, model, lambda *_: saved, threshold=threshold
                )
        except (ValueError, RuntimeError, OSError, KeyError, TypeError) as exc:
            error = str(exc)
            failures[request_key] = error
        row = {
            "id": q["id"],
            "problem": fields["problem"],
            "answer": q["answer"],
            "maximum": q["maximum"],
            "rubric": deepcopy(rubric),
            "score": deepcopy(score),
            "status": score["status"] if score else "error",
            "error": error,
        }
        rows.append(row)
        if on_update:
            on_update(row)
    return _report(rows, completion_hold_reasons=completion_hold_reasons)


def finalize_exam(result, edits, reviewer):
    """Validate all question decisions before returning the new instructor-approved totals."""
    if (
        result.get("type") != "exam_grade"
        or not result.get("questions")
        or result.get("status") == "expert_final"
    ):
        raise ValueError("확정할 시험지 채점 결과가 필요합니다.")
    holds = completion_holds(result)
    if holds:
        raise ValueError("총점 확정 전에 원본을 확인하고 다시 처리하세요. " + " / ".join(holds))
    if not reviewer.strip():
        raise ValueError("검수자 이름을 입력하세요.")
    rows = deepcopy(result["questions"])
    ids = {row["id"] for row in rows}
    if len(ids) != len(rows):
        raise ValueError("대문항 번호가 중복됩니다.")
    if set(edits) - ids:
        raise ValueError("등록되지 않은 대문항 등급 수정입니다.")
    for row in rows:
        proposal = row.get("score")
        if not proposal or not row.get("rubric"):
            raise ValueError(f"{row['id']}의 기준 생성 또는 채점 요청을 다시 실행하세요.")
        if (
            proposal["answer_hash"] != digest(blocks(row["answer"]))
            or row["maximum"] != proposal["maximum"]
            or row["problem"] != row["rubric"]["problem"]
        ):
            raise ValueError(f"{row['id']}의 답안 원문 또는 만점과 채점 결과가 다릅니다.")
        try:
            score = finalize(
                row["rubric"],
                proposal,
                {"proposal_hash": digest(proposal), "items": deepcopy(edits.get(row["id"], {}))},
                reviewer,
            )
        except ValueError as exc:
            raise ValueError(f"{row['id']}: {exc}") from exc
        row.update(score=score, status=score["status"])
    return _report(rows, demo=result.get("is_demo", False))


def demo_exam():
    """Two self-authored items, fixed rubrics, and an illustrative replay without an API."""
    paper = "모든 문항에서 풀이와 단위를 함께 적으시오.\n\n문제 1 (4점)\n사과를 한 개에 300원씩 세 개 샀다. 총액을 구하시오.\n\n문제 2 (6점)\n120 km를 2시간에 달렸다. 평균 속력과 단위를 구하시오."
    answer = "문제 1\n300×3=900원이 든다.\n\n문제 2\n120÷2=60이다."
    head = "| id | criterion | level | points | descriptor |\n|---|---|---|---|---|"
    tables = f"문제 1\n{head}\n| R1 | 총액 | none | 0 | 총액을 구하지 못함 |\n| R1 | 총액 | full | 4 | 900원을 구함 |\n\n문제 2\n{head}\n| R1 | 속력과 단위 | none | 0 | 속력과 단위를 모두 제시하지 못함 |\n| R1 | 속력과 단위 | partial | 3 | 60은 맞으나 단위가 빠짐 |\n| R1 | 속력과 단위 | full | 6 | 60 km/h와 동치인 값을 제시 |"
    exam = prepare_exam(paper, answer, tables)

    def replay(_provider, _model, state, questions):
        level = "partial" if state["answer_blocks"]["b001"] == "120÷2=60이다." else "full"
        answers = {}
        for key, label in (("grade_0", level), ("evidence_0", "b001")):
            answers[key] = {
                "choice": label,
                "probabilities": {k: float(k == label) for k in questions[key]["criteria"]},
            }
        return {"model": "illustrative-handwritten", "answers": answers}, 0

    result = grade_exam(exam, "fixture", "illustrative-handwritten", "", {}, call=replay)
    result["is_demo"] = True
    for row in result["questions"]:
        row["score"]["is_demo"] = True
    from .feedback_workflow import demo_apple_feedback

    example = result["questions"][0]
    example["feedback_review"] = {
        "workflow": demo_apple_feedback(example["rubric"], example["answer"], example["score"]),
        "adopted_stage": None,
        "approval_id": None,
    }
    return exam, result
