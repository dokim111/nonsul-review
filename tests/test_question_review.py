from copy import deepcopy

import pytest

from nonsul_review.grading import question_review as audit
from nonsul_review.grading.common import digest
from nonsul_review.grading.exam import demo_exam


def test_counts_follow_stored_rubric_exclude_unscored_and_keep_boundary():
    exam, result = demo_exam()
    exams, results = {}, {}
    for name in (
        "경고 0점",
        "경계",
        "보류",
        "확률 없음",
        "공란",
        "호출 오류",
        "형식 오류",
        "강사 변경",
    ):
        exams[name], results[name] = deepcopy(exam), deepcopy(result)
        row = results[name]["questions"][0]
        item = row["score"]["items"][0]
        if name == "경고 0점":
            item.update(points=0, raw_probability=0.6499)
        if name == "경계":
            item.update(raw_probability=0.65)
        if name == "보류":
            item.update(points=None, raw_probability=0.55, review_reasons=["below_raw_threshold"])
            row["score"]["total"] = None
        if name == "확률 없음":
            item.update(raw_probability=None)
        if name == "공란":
            row["answer"] = "---\nexample: synthetic\n---\n"
        if name == "호출 오류":
            row.update(score=None, error="synthetic error")
        if name == "형식 오류":
            item.update(
                points=None, review_reasons=["malformed_or_missing_item: missing_or_refused"]
            )
        if name == "강사 변경":
            item.update(reviewer_reason="오기를 확인함", raw_probability=None)
            row["score"]["status"] = "expert_final"

    before = digest([exams, results])
    (group,) = audit.question_groups(exams, results, "Q1")
    assert group.per_rule["R1"] == {
        audit.LOW: 1,
        audit.SCORED: 1,
        audit.HELD: 1,
        audit.NO_PROBABILITY: 1,
        audit.BLANK: 1,
        audit.ERROR: 2,
        audit.EDITED: 1,
    }
    assert len(group.answers) == 8
    assert group.problem in audit.audit_text(group)
    assert exams["경계"]["questions"][0]["teacher"] in audit.audit_text(group)
    assert "900원을 구함" in audit.audit_text(group)
    assert digest([exams, results]) == before


def test_same_qid_with_different_rubrics_or_unrecorded_version_is_never_pooled():
    exam, result = demo_exam()
    older = deepcopy(result)
    rubric = older["questions"][0]["rubric"]
    rubric["items"][0]["levels"]["full"]["description"] += " (이전 판)"
    older["questions"][0]["score"]["rubric_hash"] = digest(rubric)
    failure = deepcopy(result)
    failure["questions"][0].update(score=None, rubric=None, error="기준 처리 실패")
    exams = dict.fromkeys(("미채점 학생", "첫 학생", "둘째 학생", "기준 오류 학생"), exam)
    groups = audit.question_groups(
        exams, {"첫 학생": result, "둘째 학생": older, "기준 오류 학생": failure}, "Q1"
    )
    assert len(groups) == 3
    assert [len(g.answers) for g in groups] == [1, 1, 2]
    assert len({g.version for g in groups}) == 3
    assert groups[-1].per_rule == {}
    assert "미채점 1명" in audit.audit_text(groups[-1])
    assert "처리 오류 1명" in audit.audit_text(groups[-1])
    all_answers = audit.answers_text(groups)
    assert all(name in all_answers for name in exams)
    assert all_answers.count("300×3=900원이 든다.") >= 4


def test_open_from_class_queue_even_without_warnings_and_switch_question():
    import tkinter as tk
    from tkinter import ttk
    from types import SimpleNamespace

    from nonsul_review.grading.class_review import open_class_review
    from nonsul_review.grading.exam_ui import ExamWorkspace

    try:
        root = tk.Tk()
    except tk.TclError as error:
        pytest.skip(str(error))
    try:
        root.withdraw()
        exam, result = demo_exam()
        parent = SimpleNamespace(
            root=root,
            current=lambda: exam,
            exams={"연습 학생": exam},
            results={"연습 학생": result},
            edits={},
            table=lambda *a: ExamWorkspace.table(None, *a),
        )
        open_class_review(parent)
        root.update()
        queue = next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel))

        def descendants(widget):
            for child in widget.winfo_children():
                yield child
                yield from descendants(child)

        next(
            w
            for w in descendants(queue)
            if isinstance(w, ttk.Button) and w.cget("text") == "문항별 기준 점검"
        ).invoke()
        win = next(w for w in queue.winfo_children() if isinstance(w, tk.Toplevel))
        picker = next(
            w for w in descendants(win) if isinstance(w, ttk.Combobox) and "Q2" in w.cget("values")
        )
        version = next(
            w for w in descendants(win) if isinstance(w, ttk.Combobox) and w is not picker
        )
        assert version.current() == 0 and "기준" in version.get()
        picker.set("Q2")
        picker.event_generate("<<ComboboxSelected>>")
        root.update()
        texts = [w.get("1.0", "end") for w in descendants(win) if isinstance(w, tk.Text)]
        assert any("120 km" in s and "60 km/h" in s for s in texts)
        assert any("연습 학생" in s and "120÷2=60" in s for s in texts)
        assert all(
            w.cget("state") == "disabled" for w in descendants(win) if isinstance(w, tk.Text)
        )
        next(
            w for w in descendants(win) if isinstance(w, ttk.Button) and w.cget("text") == "닫기"
        ).invoke()
        assert queue.grab_current() == queue
    finally:
        root.destroy()
