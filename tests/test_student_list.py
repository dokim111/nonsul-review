"""Scan intake coverage for missing sheets, manual identities, and optional local rosters."""

from __future__ import annotations

import pytest

from nonsul_review.grading.auto_ingest import ingest
from nonsul_review.grading.auto_roster import assign_automatically
from nonsul_review.grading.student_list import read_student_list


def pages(ids, edits=None):
    result = []
    for n, sid in enumerate(ids, 1):
        text = (f"수험번호: {sid}\n" if sid else "") + f"Q1\n풀이 {n}"
        result.append(dict(number=n, text=text, status="ready", **(edits or {}).get(n, {})))
    return {"pages": result}


def test_early_missing_page_disables_fixed_size_until_class_end():
    doc = pages(["A01", "", "", "B02", "", "", "", "C03", "", "", ""])
    r = assign_automatically(doc, 4)
    assert r["groups"] == {"수험번호 A01": [1], "수험번호 B02": [4], "수험번호 C03": [8]}
    assert [h["page"] for h in r["unresolved"]] == [2, 3, 5, 6, 7, 9, 10, 11]
    assert set(r["completion_holds"]) == set(r["groups"])
    assert any("11쪽" in h["reason"] for h in r["warnings"])


def test_identity_first_read_on_second_page_does_not_claim_preceding_sheets():
    doc = pages(["", "A01", "", "", "", "B02", "", ""])
    r = assign_automatically(doc, 4)
    assert r["groups"] == {"수험번호 A01": [2], "수험번호 B02": [6]}
    assert [h["page"] for h in r["unresolved"]] == [1, 3, 4, 5, 7, 8]
    doc = pages(["", "", "", "", "B02", "", ""])
    assert set(assign_automatically(doc, 4)["groups"]) == {"수험번호 B02"}


def test_truncated_end_preserves_healthy_students_and_grades_only_known_questions(tmp_path):
    doc = pages(["A01", "", "", "", "B02", "", "", "", "C03", "", ""])
    overrides = {"answer": {10: {"student": "C03"}, 11: {"student": "C03"}}}
    paper, answers = tmp_path / "paper.md", tmp_path / "answers.md"
    paper.write_text("Q1 (3점)\n논증하시오.", encoding="utf-8")
    answers.write_text("\f".join(p["text"] for p in doc["pages"]), encoding="utf-8")
    out = ingest(paper, answers, pages_per_student=4, overrides=overrides)
    assert out["page_groups"] == {
        "수험번호 A01": [1, 2, 3, 4],
        "수험번호 B02": [5, 6, 7, 8],
        "수험번호 C03": [9, 10, 11],
    }
    assert [n for n, exam in out["exams"].items() if exam["completion_hold_reasons"]] == [
        "수험번호 C03"
    ]
    assert all(
        not q["auto_hold_reasons"] for exam in out["exams"].values() for q in exam["questions"]
    )
    assert any("11쪽" in m["reason"] and m["notice"] for m in out["unresolved"])


@pytest.mark.parametrize("manual", ["C03", "수험번호 C03", "김하늘 (C03)", "김하늘"])
def test_corrected_page_uses_existing_student_identity(manual):
    doc = pages(
        ["C03", ""], {1: {"roster": {"student_name": "김하늘"}}, 2: {"verified_student": manual}}
    )
    assert assign_automatically(doc)["groups"] == {"김하늘 (C03)": [1, 2]}
    doc["pages"][0]["verified_student"] = "C03"
    assert assign_automatically(doc)["groups"] == {"김하늘 (C03)": [1, 2]}


def test_homonyms_cannot_become_one_group_by_editing_both_identified_pages():
    doc = pages(
        ["C03", "D04", ""],
        {
            1: {"roster": {"student_name": "김하늘"}, "verified_student": "김하늘"},
            2: {"roster": {"student_name": "김하늘"}, "verified_student": "김하늘"},
            3: {"verified_student": "C03"},
        },
    )
    r = assign_automatically(doc)
    assert r["groups"] == {"김하늘 (C03)": [3]}
    assert [q["page"] for q in r["unresolved"]] == [1, 2]
    assert all(q["candidates"] == ["김하늘 (C03)", "김하늘 (D04)"] for q in r["unresolved"])


def test_ghost_number_requires_an_independent_boundary_anomaly():
    r = assign_automatically(pages(["20231", "20237", "20232"]), 2)
    assert r["groups"] == {"수험번호 20231": [1], "수험번호 20232": [3]}
    assert [x["page"] for x in r["unresolved"]] == [2]
    assert "한 글자" in r["unresolved"][0]["reason"]
    r = assign_automatically(pages(["20231", "", "20232", ""]), 2)
    assert r["groups"] == {"수험번호 20231": [1, 2], "수험번호 20232": [3, 4]}
    assert not r["warnings"] and not r["unresolved"]
    assert len(assign_automatically(pages(["20231", "20232", "20233"]))["groups"]) == 3


def test_known_roster_with_unknown_duplicate_missing_and_homonym(tmp_path):
    src = tmp_path / "students.csv"
    src.write_text(
        "이름,수험번호\n하늘,C03\n하늘,D04\n바다,0005\n산,G06\n언덕,G06\n", encoding="utf-8-sig"
    )
    roster = read_student_list(src)
    doc = pages(["D04", "000S", "", "G06"], {3: {"verified_student": "하늘"}})
    r = assign_automatically(doc, roster=roster)
    assert r["groups"] == {"하늘 (D04)": [1]}
    assert [h["page"] for h in r["unresolved"]] == [2, 3, 4]
    assert set(r["missing"]) == {"하늘 (C03)", "바다 (0005)"}
    assert set(r["choices"]) == {"하늘 (C03)", "하늘 (D04)", "바다 (0005)"}
    assert {h.get("student") for h in r["warnings"]} == {
        "하늘 (C03)",
        "바다 (0005)",
        "산 (G06)",
        "언덕 (G06)",
    }


@pytest.mark.parametrize(
    "text, encoding,expected",
    [
        ("수험번호\t성명\n0031\t김하늘\n", "cp949", [{"name": "김하늘", "student_id": "0031"}]),
        (
            "C03\n김하늘\n하늘 (D04)\n",
            "utf-8",
            [
                {"name": "", "student_id": "C03"},
                {"name": "김하늘", "student_id": ""},
                {"name": "하늘", "student_id": "D04"},
            ],
        ),
    ],
)
def test_local_roster_file_formats(tmp_path, text, encoding, expected):
    p = tmp_path / "list.txt"
    p.write_text(text, encoding=encoding)
    assert read_student_list(p) == expected


def test_name_only_roster_with_two_distinct_printed_ids_holds_both():
    doc = pages(["C03", "D04"], {n: {"roster": {"student_name": "하늘"}} for n in [1, 2]})
    r = assign_automatically(doc, roster=[{"name": "하늘", "student_id": ""}])
    assert not r["groups"] and r["missing"] == ["하늘"]
    assert [h["page"] for h in r["unresolved"]] == [1, 2]


def test_repeated_explicit_front_per_id_requires_checking_duplicate_scan():
    doc = pages(["C03", "C03"], {i: {"roster": {"role": "start"}} for i in [1, 2]})
    r = assign_automatically(doc, roster=[{"name": "", "student_id": "C03"}])
    assert not r["groups"]
    assert all("두 번" in h["reason"] for h in r["unresolved"])
