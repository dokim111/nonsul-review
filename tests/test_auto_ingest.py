import io
from copy import deepcopy

import pytest
from PIL import Image, ImageDraw

from nonsul_review.grading.auto_ingest import ingest, inspect_files

PAPER = "공통 제시문\n소득 x=3이다.\nQ1 (2점)\n2+2를 계산하라.\nQ2 (3점)\nx+3을 계산하라.\fQ3\nx+1을 계산하라."
ANS = "이름: A\nQ1\n4\nQ2\nx+\f이름: A\n3=6\nQ3\n4\f이름: B\nQ1\n2\nQ2\n3\nQ3\n1"


def files(tmp_path, paper=PAPER, answers=ANS, teacher=None):
    out = []
    for name, text in zip(("paper", "answer", "teacher"), (paper, answers, teacher)):
        if text is None:
            out.append(None)
            continue
        path = tmp_path / (name + ".md")
        path.write_text(text, encoding="utf8")
        out.append(path)
    return out


def test_three_items_annotated_maximum_continuation_and_local_only(tmp_path):
    args = files(tmp_path, teacher="Q1\n정답은 4\nQ2\nx의 값을 대입\nQ3 (5점)\n절차를 설명")
    r = ingest(*args)
    assert r["holds"] == {"A": {}, "B": {}} and not r["unresolved"]
    assert r["page_groups"] == {"A": [1, 2], "B": [3]}
    assert [(q["id"], q["maximum"], q["maximum_source"], q["pages"]) for q in r["questions"]] == [
        ("Q1", 2, "paper", [1]),
        ("Q2", 3, "paper", [1]),
        ("Q3", 5, "teacher", [2]),
    ]
    a = r["exams"]["A"]
    assert a["context"] == "공통 제시문\n소득 x=3이다."
    assert a["questions"][1]["answer"] == "x+\n3=6" and a["questions"][1]["answer_pages"] == [1, 2]
    assert a["questions"][1]["teacher"] == "x의 값을 대입"
    assert r["groups"]["A"]["docs"][0]["pages"][1]["number"] == 2


def test_explicit_single_global_guide_and_unmarked_or_conflicting_total(tmp_path):
    args = files(tmp_path, teacher="모든 문항에서 논리 전개를 확인한다.")
    r = ingest(*args, default_maximum=10)
    assert all(e["policy"].startswith("모든 문항") for e in r["exams"].values())
    assert r["questions"][-1]["maximum_source"] == "normalized" and not r["unresolved"]
    args[0].write_text("시험 총점 40점\n" + PAPER, encoding="utf8")
    r = ingest(*args, default_maximum=10)
    assert all(all(q["auto_hold_reasons"] for q in e["questions"]) for e in r["exams"].values())
    r = ingest(*args)
    assert r["questions"][-1]["maximum"] is None and "Q3" in r["holds"]["A"]


def test_image_only_pdf_mock_single_consent_caching_and_corrections(tmp_path):
    paper, _, guide = files(tmp_path, paper="문제 1 (2점)\nA?\n문제 2 (3점)\nB?")
    path = tmp_path / "class.pdf"
    frames = [Image.new("RGB", (240, 320), "white") for _ in range(3)]
    for i, im in enumerate(frames):
        ImageDraw.Draw(im).text((20, 30), f"page {i}", fill="black")
    frames[0].save(path, "PDF", save_all=True, append_images=frames[1:], resolution=100)
    calls = []

    def fake(p, task, req, image):
        n = req["page"]
        calls.append(n)
        assert image[0] == "image/png" and Image.open(io.BytesIO(image[1])).width > 500
        name = ["Alice", "Alice", "Bob"][n - 1]
        text = [
            "이름: Alice\n문제 1\nA1",
            "이름: Alice\n문제 2\n[[판독불가]]",
            "이름: Bob\n문제 1\nB1\n문제 2\nB2",
        ][n - 1]
        return {
            **req,
            "text": text,
            "blank": False,
            "uncertain": n == 2,
            "written_final_value": 345 if n == 3 else True,
            "roster": {
                "student_name": name,
                "student_id": None,
                "sheet_page": 2 if n == 2 else 1,
                "sheet_total": 1 if n == 3 else 2,
                "role": "continuation" if n == 2 else "start",
                "uncertain": False,
            },
        }, {"response_model": "fixture"}

    cache = {}
    a = ingest(paper, path, guide, generate_fn=fake, model="mock", cache=cache)
    assert calls == [1, 2, 3] and a["holds"]["Alice"] and not a["holds"]["Bob"]
    assert a["documents"]["answer"]["pages"][1]["response_model"] == "fixture"
    assert "written_final_value" not in a["documents"]["answer"]["pages"][0]
    checked = a["documents"]["answer"]["pages"][2]
    assert checked["status"] == "ready" and "345" in checked["transcription_notice"]
    assert "345" not in checked["text"] and checked["written_final_value"] == "345"
    r = ingest(
        paper,
        path,
        guide,
        generate_fn=fake,
        model="mock",
        cache=cache,
        overrides={"answer": {"2": {"student": "Alice", "text": "문제 2\n0"}}},
    )
    assert calls == [1, 2, 3] and r["holds"] == {"Alice": {}, "Bob": {}} and not r["unresolved"]
    assert r["exams"]["Alice"]["questions"][1]["answer"] == "0"


def test_manual_overrides_and_non_network_read_failure(tmp_path):
    args = files(tmp_path)
    docs = inspect_files(*args)
    before = deepcopy(docs)
    r = ingest(
        *args, documents=docs, default_maximum=3, overrides={"answer": {"3": {"student": "C"}}}
    )
    assert "C" in r["groups"] and docs == before
    for update in [
        {"answer": {"4": {"exclude": True}}},
        {"paper": {"1": {"student": "C"}}},
        {"answer": {"1": {"text": " "}}},
        {"answer": {"1": {"student": "a:b"}}},
    ]:
        with pytest.raises(ValueError):
            ingest(*args, overrides=update)
    args[0].unlink()
    r = ingest(*args)
    assert r["groups"] and not r["exams"] and r["unresolved"][0]["role"] == "paper"
    with pytest.raises(InterruptedError):
        ingest(*args, cancelled=lambda: True)


def test_continued_subparts_do_not_create_extra_questions_and_missing_score_held(tmp_path):
    paths = files(
        tmp_path,
        "문제 1-1\n평균을 계산하라.\f문제 1-2\n분산을 계산하라.\n문제 2\n결과를 해석하라.",
        "이름: K\n문제 1-1\n3\n문제 1-2\n1\n문제 2\n의미를 적었다.",
    )
    r = ingest(*paths)
    assert [q["id"] for q in r["questions"]] == ["Q1", "Q2"]
    assert r["questions"][0]["pages"] == [1, 2] and "분산" in r["questions"][0]["problem"]
    assert "Q1" in r["holds"]["K"]


def test_orphan_answer_text_is_not_silently_dropped(tmp_path):
    paths = files(tmp_path, "Q1 (3점)\n제시하라.", "이름: A\n앞의 별도 풀이\nQ1\n수를 계산함")
    r = ingest(*paths)
    assert r["holds"]["A"]["Q1"]


def test_two_answer_headings_on_one_sheet_preserve_both_items(tmp_path):
    paths = files(
        tmp_path,
        "문제 1 (2점)\n첫 풀이를 적으시오.\n문제 2 (3점)\n다음 풀이를 적으시오.",
        "성명: 김강사\n답안지 1/1\n답안 1\n정답 A\n답안 2\n정답 B",
    )
    result = ingest(*paths)
    assert result["page_groups"] == {"김강사": [1]}
    assert not result["unresolved"] and not result["holds"]["김강사"]
    assert [(q["id"], q["answer"]) for q in result["exams"]["김강사"]["questions"]] == [
        ("Q1", "정답 A"),
        ("Q2", "정답 B"),
    ]


@pytest.mark.parametrize("marker", ["## 부록", "[부록 A]", "추가 연습문제"])
def test_appendix_excluded_from_grade_and_total_but_kept_in_sources(tmp_path, marker):
    paths = files(
        tmp_path,
        f"시험 총점 5점\n1. (5점)\n부록을 참조하여 설명하시오.\n{marker}\n문제 2 (10점)\n예제.\f문제 3 (10점)\n연습.\n총점 20점",
        f"이름: A\n답안 1\n본문 답안\n{marker}\n답안 2\n추가 풀이",
        f"문제 1\n서술 기준\n{marker}\n문제 2\n연습 기준",
    )
    result = ingest(*paths)
    exam = result["exams"]["A"]
    assert not result["unresolved"] and not result["holds"]["A"]
    assert [(q["id"], q["maximum"], q["answer"]) for q in exam["questions"]] == [
        ("Q1", 5, "본문 답안")
    ]
    assert "부록을 참조하여" in exam["questions"][0]["problem"]
    assert "문제 3 (10점)" in exam["excluded"]["paper"]
    assert "연습 기준" in exam["excluded"]["teacher"]
    assert "추가 풀이" in exam["excluded"]["answer"]
    assert "총점 20점" in result["documents"]["paper"]["pages"][1]["text"]


@pytest.mark.parametrize(
    "body",
    [
        "극댓값을 구하고 그 이유를 서술하시오. (30점)",
        "극댓값을 구하시오.\n[30점]",
        "극댓값을 구하시오.\n배점: 30점",
    ],
)
def test_printed_mark_after_question_body_takes_priority_over_app_default(tmp_path, body):
    output = ingest(
        *files(tmp_path, "논제 1\n" + body, "이름: A\n답안 1\n극댓값은 2"), default_maximum=10
    )
    assert [(q["maximum"], q["maximum_source"]) for q in output["questions"]] == [(30, "paper")]
    assert not output["holds"]["A"]


@pytest.mark.parametrize(
    "body",
    [
        "(1) 값을 구하라. (3점)\n(2) 도함수를 계산하라. [5점]",
        "문제 1-1\n값을 구하라. (3점)",
        "풀이를 설명하라. (3점)\n검산하라. [5점]",
    ],
)
def test_ambiguous_subpart_marks_do_not_become_app_default_or_whole_maximum(tmp_path, body):
    output = ingest(
        *files(tmp_path, "논제 1\n" + body, "이름: A\n답안 1\n풀이"), default_maximum=10
    )
    assert output["questions"][0]["maximum"] is None
    assert output["holds"]["A"]["Q1"]


@pytest.mark.parametrize(
    ("written", "transcript", "expected_notice"),
    [
        ("345", "마지막 줄에 ③④⑤", True),
        ("345", "이전 계산 1345, 중간 결과 3450, 비율 .345", True),
        ("345", "값은 −345 또는 345.6", True),
        ("345", "정리하면 x=３４５.00개", False),
        ("-12345", r"최종값은 −12{,}345", False),
        ("１２，３４５", "답: 12 345", False),
        ("12345", r"값 = 12\,345", False),
        ("2 또는 5", "최종값을 적지 않음", False),
        (None, "②", False),
    ],
)
def test_transcription_final_number_advisory(written, transcript, expected_notice):
    from nonsul_review.grading.transcript_numbers import final_number_notice

    assert bool(final_number_notice(written, transcript)) == expected_notice


def test_model_blank_stays_on_original_page_until_review_even_from_old_cache(tmp_path):
    import json

    from nonsul_review.grading.auto_pipeline import save_page_override

    paper, _, guide = files(tmp_path, paper="Q1 (2점)\n답을 설명하라.")
    pdf = tmp_path / "scan.pdf"
    pages = [Image.new("RGB", (160, 200), "white") for _ in range(2)]
    ImageDraw.Draw(pages[0]).text((10, 10), "name: A / Q1", fill="black")
    ImageDraw.Draw(pages[1]).text((10, 10), "x = 4", fill="#aaa")
    pages[0].save(pdf, "PDF", save_all=True, append_images=pages[1:])
    calls, cache = [], {}

    def fake(_provider, _task, packet, image):
        n = packet["page"]
        calls.append(n)
        return {
            **packet,
            "blank": n == 2,
            "uncertain": False,
            "text": "이름: A\nQ1\nx를 구한다." if n == 1 else "",
            "roster": {
                "student_name": "A" if n == 1 else None,
                "role": "start" if n == 1 else "unknown",
                "uncertain": False,
            },
        }, {}

    def read(**kwargs):
        return ingest(
            paper,
            pdf,
            guide,
            model="fixture",
            generate_fn=fake,
            cache=cache,
            pages_per_student=2,
            **kwargs,
        )

    def assert_hold(result):
        page = result["documents"]["answer"]["pages"][1]
        assert page["status"] == "review" and not page["confirmed_blank"]
        assert page["number"] == 2 and 2 not in result["excluded"]
        assert result["holds"]["A"]["Q1"]
        assert result["exams"]["A"]["questions"][0]["auto_hold_reasons"]
        return page

    first = read()
    candidate = assert_hold(first)
    assert candidate["blank_candidate"] and calls == [1, 2]
    # v0.1.6 saved a confident blank as an exclusion. Restoring does not resend it.
    previous = cache["auto_pages"][candidate["request_id"]]
    previous.pop("blank_candidate")
    previous.update(status="excluded", confirmed_blank=True, note="전사 모델이 백지로 표시")
    assert_hold(read())
    restored = deepcopy(first["documents"])
    restored["answer"]["pages"][1] = previous
    assert_hold(read(documents=restored))

    (tmp_path / "transcripts.json").write_text(json.dumps(restored), encoding="utf-8")
    with pytest.raises(ValueError, match="원본 쪽"):
        save_page_override(tmp_path, "answer", 2, exclude=True)
    assert not (tmp_path / "overrides.json").exists()

    save_page_override(tmp_path, "answer", 2, source_checked=True, exclude=True)
    accepted = read(overrides=json.loads((tmp_path / "overrides.json").read_text()))
    assert accepted["excluded"] == [2] and not accepted["holds"]["A"]
    confirmed = accepted["documents"]["answer"]["pages"][1]
    assert confirmed["source"] == "manual_review" and confirmed["reviewed"]
    assert (
        confirmed["confirmed_blank"]
        and confirmed["before_manual"]["source"] == "auto_transcription"
    )
    assert read(documents=accepted["documents"])["excluded"] == [2]

    corrected = read(overrides={"answer": {"2": {"student": "A", "text": "Q1\nx=4"}}})
    assert corrected["page_groups"]["A"] == [1, 2] and not corrected["holds"]["A"]
    assert "x=4" in corrected["exams"]["A"]["questions"][0]["answer"]
    assert calls == [1, 2]


def test_empty_question_opens_its_own_page(tmp_path):
    paths = files(
        tmp_path,
        paper="Q1 (1점)\n첫 문항\nQ2 (2점)\n둘째 문항",
        answers="이름: A\nQ1\n풀이\f이름: A\nQ2",
    )
    result = ingest(*paths)
    issues = [i for i in result["unresolved"] if i.get("question") == "Q2"]
    assert [i["page"] for i in issues] == [2]
    assert result["holds"]["A"]["Q2"]
