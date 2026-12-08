"""Read the whole-exam JSON that the desktop exports, before replacing an open exam."""

from __future__ import annotations

from .common import blocks, clean_id, digest, load, num, validate
from .exam import _report, completion_holds
from .scoring import totals


def require(condition):
    if not condition:
        raise ValueError


def texts(record, *keys):
    require(all(isinstance(record[k], str) for k in keys))


def documents(docs):
    require(isinstance(docs, list))
    for doc in docs:
        texts(doc, "name")
        require(isinstance(doc["pages"], list))


def question_ids(rows):
    require(isinstance(rows, list) and rows)
    ids = [clean_id(q["id"]) for q in rows]
    require(len(set(ids)) == len(ids))
    return ids


def check_result(result, exam):
    questions = exam["questions"]
    rows = result["questions"]
    require(result["type"] == "exam_grade" and result["schema_version"] == 1)
    require(question_ids(rows) == [q["id"] for q in questions])
    for row, question in zip(rows, questions):
        problem = "\n\n".join(
            t.strip() for t in (exam["context"], question["problem"]) if t.strip()
        )
        require(row["answer"] == question["answer"] and row["problem"] == problem)
        if row["maximum"] is None:
            require(
                question["maximum"] is None
                and row["score"] is None
                and row["rubric"] is None
                and row["status"] == "error"
                and result["maximum"] is None
                and result["total"] is None
            )
        else:
            require(num(row["maximum"]) == num(question["maximum"]))
        require(row.get("error") is None or isinstance(row["error"], str))
        rubric, score = row["rubric"], row["score"]
        if rubric is not None:
            validate(rubric)
            require(rubric["maximum"] == row["maximum"] and rubric["problem"] == problem)
        if question.get("auto_hold_reasons"):
            require(score is None and row["status"] == "error")
        if score is None:
            require(row["status"] == "error")
            continue
        require(row["status"] == score["status"])
        require(
            score["rubric_hash"] == digest(rubric)
            and score["answer_hash"] == digest(blocks(row["answer"]))
        )
        require(score["maximum"] == row["maximum"])
        require(question_ids(score["items"]) == [rule["id"] for rule in rubric["items"]])
        for item, rule in zip(score["items"], rubric["items"]):
            levels = rule["levels"]
            require(num(item["maximum"]) == max(num(level["points"]) for level in levels.values()))
            require(item["level"] in (None, "review") or item["level"] in levels)
            if item["points"] is not None:
                require(num(item["points"]) == num(levels[item["level"]]["points"]))
            p = item["raw_probability"]
            require(p is None or 0 <= num(p) <= 1)
            require(
                isinstance(item["review_reasons"], list)
                and all(isinstance(r, str) for r in item["review_reasons"])
            )
        expected = totals(score["items"])
        require(score["total"] == expected["total"])
        if score["status"] == "expert_final":
            require(
                score["total"] is not None
                and isinstance(score["reviewer"], str)
                and score["reviewer"].strip()
            )
        else:
            require(score["status"] == expected["status"])
    holds = completion_holds(exam)
    require(completion_holds(result) == holds)
    summary = _report(rows, completion_hold_reasons=holds)
    require(all(result[k] == summary[k] for k in ("status", "total", "maximum", "complete")))


def read_workspace(path):
    try:
        data = load(path)
        require(
            data["type"] == "whole_exam_workspace"
            and type(data["schema_version"]) is int
            and data["schema_version"] == 1
        )
        texts(data, "input_paper", "input_teacher")
        for group in ("paper", "teacher"):
            documents(data["source_documents"][group])
        entries = data["students"]
        require(isinstance(entries, list) and entries)
        names = set()
        expected_ids = None
        for student in entries:
            texts(student, "name", "input_answer")
            name = student["name"]
            require(name.strip() and name not in names)
            names.add(name)
            documents(student["source_documents"])
            exam = student["reviewed_exam"]
            texts(exam, "context")
            completion_holds(exam)
            require(
                all(isinstance(w, str) for w in exam["warnings"])
                and isinstance(exam["warnings"], list)
            )
            for field in ("unassigned", "excluded"):
                require(all(isinstance(s, str) for s in exam[field].values()))
            ids = question_ids(exam["questions"])
            require(expected_ids is None or ids == expected_ids)
            expected_ids = ids
            for q in exam["questions"]:
                texts(q, "problem", "teacher", "answer")
                require(q["maximum"] is None or num(q["maximum"]) > 0)
            if student["result"] is not None:
                check_result(student["result"], exam)
        require(any(s["result"] is not None for s in entries))
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError, RecursionError) as exc:
        raise ValueError(
            "시험지 전체 채점의 ‘시험 결과 JSON 저장’으로 만든 유효한 결과 파일을 선택하세요."
        ) from exc
    return data
