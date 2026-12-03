import json
import struct
from pathlib import Path

import pytest

from nonsul_review.grading.common import CitationError, source_quote
from nonsul_review.grading.documents import _images, legacy_rubric
from nonsul_review.grading.providers import GeneratedFormatError, generate, verified_generation


def anthropic_reply(block, payloads):
    def send(p, route, payload):
        payloads.append(payload)
        return {"content": [block], "usage": {"input_tokens": 12}}, 0.1

    return send


def test_escaped_latex_and_supported_anthropic_tool():
    sent = []
    text = r"$\times\frac{1}{2}$"
    obj, _ = generate(
        "anthropic",
        "transcribe",
        {},
        transport=anthropic_reply(
            {"type": "tool_use", "name": "submit_result", "input": {"math": text}}, sent
        ),
    )
    assert obj["math"] == text
    assert sent[0]["tool_choice"] == {"type": "auto"}


@pytest.mark.parametrize("provider", ["anthropic", "openai"])
def test_page_requests_use_closed_structured_output_without_forced_tool(provider):
    sent = []
    page = {"page": 1, "document_role": "answer", "request_id": "demo"}
    sample = {"text": "x=4", "written_final_value": "4", "request_id": "demo"}

    def capture(_provider, _route, payload):
        sent.append(payload)
        reply = json.dumps(sample)
        if provider == "anthropic":
            return {"content": [{"type": "text", "text": reply}]}, 0.1
        return {"output": [{"content": [{"type": "output_text", "text": reply}]}]}, 0.2

    obj, _ = generate(
        provider, "transcribe", page, image=("image/png", b"example"), transport=capture
    )
    payload = sent[0]
    fmt = (
        payload["output_config"]["format"] if provider == "anthropic" else payload["text"]["format"]
    )
    assert fmt["type"] == "json_schema"
    assert fmt["schema"]["additionalProperties"] is False
    assert fmt["schema"]["properties"]["roster"]["additionalProperties"] is False
    assert "written_final_value" in fmt["schema"]["required"]
    assert "tool_choice" not in payload
    assert obj == sample


@pytest.mark.parametrize("bad", [r'{"s":"\times"}', r'{"s":"\frac{x}{y}"}', r'{"s":"a\neq b"}'])
def test_single_backslash_is_not_silently_scored(bad):
    with pytest.raises(GeneratedFormatError):
        generate(
            "anthropic", "read", {}, transport=anthropic_reply({"type": "text", "text": bad}, [])
        )


def test_exact_fence_and_literal_source():
    obj, _ = generate(
        "anthropic",
        "read",
        {},
        transport=anthropic_reply({"type": "text", "text": '```json\n{"x":1}\n```'}, []),
    )
    assert obj == {"x": 1}
    assert source_quote("이익은 0원", "이익은\n  0원이었다") == "이익은\n  0원"
    with pytest.raises(CitationError):
        source_quote("이익은 1원", "이익은 0원")


def test_citation_retry_once_then_fail_closed():
    seen = []

    def model(p, t, data):
        seen.append(t)
        return {"quote": "오류" if len(seen) == 1 else "승인"}, {}

    result, meta = verified_generation(
        model, "anthropic", "task", {}, lambda r: source_quote(r["quote"], "승인")
    )
    assert result["quote"] == "승인" and len(meta["repair_history"]) == 1 and len(seen) == 2


def test_public_math_weights():
    p = Path(__file__).resolve().parents[1] / "examples"
    rubric = legacy_rubric(
        p / "ex-003/problem.yaml",
        json.loads((p / "grading/ex003-partial-points.json").read_text(encoding="utf-8")),
        json.loads((p / "grading/ex003-full-points.json").read_text(encoding="utf-8")),
    )
    assert rubric["maximum"] == 8
    assert [it["levels"]["partial"]["points"] for it in rubric["items"]] == [1] * 4


def test_pdf_transcription_resolution(tmp_path):
    fitz = pytest.importorskip("fitz")
    f = tmp_path / "formula.pdf"
    with fitz.open() as d:
        d.new_page(width=72, height=72)
        d.save(f)
    _, png = next(_images(f))
    assert struct.unpack(">II", png[16:24]) == (240, 240)


def test_reference_diagnostics_include_missing_and_compare_the_same_items(tmp_path):
    from nonsul_review.grading.evaluation import evaluate

    rows = [
        {
            "answer_id": "a",
            "levels": {"R1": "full", "R2": "partial", "R3": "none"},
            "score_file": "a.json",
            "total": 3,
        },
        {"answer_id": "b", "levels": {"R1": "full"}, "score_file": None},
    ]
    score = {
        "status": "review_required",
        "total": None,
        "items": [
            {"id": "R1", "level": "partial", "points": 1, "raw_probability": 0.7},
            {"id": "R2", "level": "review", "points": None},
            {"id": "R3", "level": "full", "points": 2, "raw_probability": 0.91},
        ],
    }
    (tmp_path / "manifest.json").write_text(json.dumps(rows))
    (tmp_path / "a.json").write_text(json.dumps(score))
    stats = evaluate(tmp_path / "manifest.json")["ordinal_diagnostics"]
    assert stats["always_full_correct_all"] == 2
    assert stats["always_full_correct_among_scored"] == 1
    assert stats["undergraded"] == stats["overgraded"] == 1
    assert stats["withheld_or_missing_by_reference"] == {"full": 1, "partial": 1, "none": 0}
