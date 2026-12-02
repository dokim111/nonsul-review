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


def test_escaped_latex_and_forced_anthropic_tool():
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
    assert sent[0]["tool_choice"]["name"] == "submit_result"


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
