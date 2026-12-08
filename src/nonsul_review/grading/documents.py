"""Compile a rubric without student answers; transcribe images as evidence blocks."""

from __future__ import annotations

import datetime as dt
import mimetypes
from pathlib import Path

from .common import digest, num, source_quote, source_text, validate
from .providers import generate, verified_generation


def compile_rubric(
    problem,
    materials,
    teacher,
    policy,
    maximum,
    provider,
    evidence=None,
    as_of=None,
    generate_fn=generate,
):
    if maximum is not None and num(maximum) <= 0:
        raise ValueError("maximum must be positive")
    if as_of:
        dt.date.fromisoformat(as_of)
    sources = []
    for i, p in enumerate(materials, 1):
        sources.append({"id": f"L{i}", "text": source_text(p), "name": Path(p).name})
    for record in evidence or []:
        published = dt.date.fromisoformat(record["published"])
        if not as_of or published > dt.date.fromisoformat(as_of):
            raise ValueError("source published after cutoff or no --as-of")
        if not record.get("url") or not record.get("excerpt"):
            raise ValueError("dated evidence needs url and excerpt")
        sources.append(
            {
                "id": f"S{len(sources) + 1}",
                "text": record["excerpt"],
                "url": record["url"],
                "published": published.isoformat(),
                **{k: record[k] for k in ("document_sha256", "retrieved") if k in record},
            }
        )
    if teacher:
        sources.append({"id": "T", "text": source_text(teacher), "name": Path(teacher).name})
    data = {
        "problem": source_text(problem),
        "maximum": maximum,
        "materials": sources,
        "policy": source_text(policy) if policy else "발문에 명시된 성취와 동등한 풀이를 인정한다.",
        "as_of": as_of,
    }
    task = (
        "문제와 주어진 자료만으로 한국어 채점표를 작성한다. 교사 루브릭 T에 명시된 배점·부분점수·방법을 보존한다. "
        "T와 지침 또는 총점이 충돌하면 conflicts에 설명한다. 자료 없는 경우에도 발문 근거로 만든다. "
        "각 item은 id(영문), criterion, levels(키마다 points 수치와 description), citations 배열을 가진다. "
        'citations는 {"source":"L1","quote":"해당 문서의 정확한 연속 문자열","locator":"slide 3"} 형태. '
        '자료에 의존하는 항목에는 근거 인용을 붙인다. 문제 자체의 근거는 source="P". '
        "T가 만점 또는 0점만 허용하면 그 두 단계만 사용한다. T가 세부 배점을 위임했거나 "
        "T가 없으면 문제에서 요구한 성취를 기준으로 관찰 가능한 부분점수 단계를 작성한다. "
        "배점 범위나 변경 권한이 모호해 점수를 정할 수 없으면 T의 해당 표현과 확인할 사항을 conflicts에 적는다. "
        "서로 다른 풀이와 하나의 논증으로 여러 결론을 증명하는 별해에도 같은 성취를 인정한다. "
        "같은 근거에 점수를 두 번 주지 않고, 앞선 계산 실수를 일관되게 이어간 단계의 인정 범위를 명시한다. "
        'maximum이 null이면 먼저 발문이나 공식 기준의 총점을 읽고, 모두 없으면 100점으로 정규화한다. Return {"maximum":number,"reference":"정답/가능한 대안","items":[...],"conflicts":[]} as JSON.'
    )

    def verify(raw):
        if not isinstance(raw.get("conflicts"), list):
            raise ValueError("missing conflict review from generator")
        if raw["conflicts"]:
            raise ValueError("rubric conflict: " + str(raw["conflicts"]))
        texts = {"P": data["problem"], **{s["id"]: s["text"] for s in sources}}
        for item in raw["items"]:
            if not item.get("citations"):
                raise ValueError("missing rubric source: " + str(item.get("id")))
            for c in item["citations"]:
                c["quote"] = source_quote(c.get("quote"), texts.get(c["source"], ""))

    raw, meta = verified_generation(generate_fn, provider, task, data, verify)
    maximum = raw.get("maximum", 100) if maximum is None else maximum
    r = {
        "schema_version": 1,
        "problem": data["problem"],
        "reference": raw["reference"],
        "items": raw["items"],
        "maximum": maximum,
        "policy": data["policy"],
        "as_of": as_of,
        "source_context": sources,
        "input_hash": digest(data),
        "generation": meta,
    }
    return validate(r)


def legacy_rubric(path, partial_points, maxima=None):
    try:
        import yaml
    except ImportError as e:
        raise ValueError("install .[documents] for legacy YAML") from e
    old = yaml.safe_load(Path(path).read_text(encoding="utf-8-sig"))
    items = []
    known = {i["id"] for i in old["rubric"] if i.get("partial")}
    if set(partial_points) != known:
        raise ValueError("provide explicit partial points for each legacy partial descriptor")
    maxima = maxima or {}
    missing = {item["id"] for item in old["rubric"] if item.get("points") is None}
    if set(maxima) != missing:
        raise ValueError(f"explicit full points required for unscored items: {sorted(missing)}")
    for item in old["rubric"]:
        pts = item.get("points") if item.get("points") is not None else maxima[item["id"]]
        if pts is None or num(pts) <= 0:
            raise ValueError(f"specify original maximum for {item['id']} first")
        levels = {"none": {"points": 0, "description": "필요한 성취가 없음"}}
        if item.get("partial"):
            part = partial_points[item["id"]]
            if not 0 < num(part) < num(pts):
                raise ValueError("partial points must lie between zero and full credit")
            levels["partial"] = {"points": part, "description": item["partial"]}
        levels["full"] = {"points": pts, "description": item["criteria"]}
        items.append({"id": item["id"], "criterion": item["step"], "levels": levels})
    return validate(
        {
            "schema_version": 1,
            "problem": old["prompt"],
            "reference": old["model_answer"],
            "policy": old.get("alternatives") or "동등한 별해 인정",
            "items": items,
            "maximum": float(
                sum(max(num(x["points"]) for x in i["levels"].values()) for i in items)
            ),
            "original_id": old["id"],
        }
    )


def _images(path):
    if path.suffix.lower() == ".pdf":
        try:
            import fitz
        except ImportError as e:
            raise ValueError("install .[documents] for PDF") from e
        with fitz.open(path) as pdf:
            for page in pdf:
                yield "image/png", page.get_pixmap(dpi=240, alpha=False).tobytes("png")
    else:
        mime = mimetypes.guess_type(path)[0]
        if mime not in ("image/png", "image/jpeg", "image/webp"):
            raise ValueError("use JPEG, PNG, WebP, or PDF")
        yield mime, path.read_bytes()


def transcribe(path, provider, generate_fn=generate):
    path = Path(path)
    records = []
    if path.suffix.lower() in {".md", ".txt"}:
        text = source_text(path)
        for n, line in enumerate(text.splitlines(), 1):
            if line.strip():
                records.append({"page": None, "bbox": None, "md_lines": [n, n]})
        return text, {
            "source_sha256": digest(path.read_bytes()),
            "md_sha256": digest((text.rstrip() + "\n").encode()),
            "digital_source": True,
            "blocks": records,
        }
    text, records, traces = transcribe_images(enumerate(_images(path), 1), provider, generate_fn)
    return text, {
        "source_sha256": digest(path.read_bytes()),
        "md_sha256": digest(text.encode()),
        "render_dpi": 240 if path.suffix.lower() == ".pdf" else None,
        "coordinate_system": "normalized top-left xyxy",
        "blocks": records,
        "generation": traces,
    }


def transcribe_images(numbered_images, provider, generate_fn=generate):
    """Transcribe selected source pages, preserving original page numbers and validated bounds."""
    records = []
    markdown = []
    traces = []
    task = (
        "원본을 읽는 순서대로 전사한다. 틀린 식도 그대로 두며 풀이 보충 금지. 수식은 LaTeX. "
        "그림은 명시된 표기만 기술한다. 불명확한 부호나 단어는 [[판독불가]]로 쓴다. "
        "확인된 백지도 [[백지 확인 필요]]로 표시한다. "
        'Return JSON {"blocks":[{"text":"...","bbox":[left,top,right,bottom]}]}. '
        "bbox는 왼쪽 위 원점 0~1 좌표. 블록 하나는 하나 이상의 본문 줄이다."
    )
    for page, image in numbered_images:
        result, meta = generate_fn(provider, task, {"page": page}, image=image)
        traces.append(meta)
        if not isinstance(result.get("blocks"), list) or not result["blocks"]:
            raise ValueError(f"no readable blocks on page {page}")
        for b in result["blocks"]:
            x, y, x2, y2 = b["bbox"]
            if not (0 <= num(x) < num(x2) <= 1 and 0 <= num(y) < num(y2) <= 1):
                raise ValueError("invalid bounding box")
            t = b["text"].strip().replace("[[백지 확인 필요]]", "[[판독불가:백지 확인 필요]]")
            if not t:
                raise ValueError("empty text block")
            n = len(markdown) + 1
            markdown.extend(t.splitlines())
            records.append(
                {
                    "id": f"r{len(records) + 1:03d}",
                    "page": page,
                    "bbox": b["bbox"],
                    "md_lines": [n, len(markdown)],
                }
            )
            markdown.append("")
    text = "\n".join(markdown).rstrip() + "\n"
    return text, records, traces


def import_table(problem_path, rubric_path, maximum, policy_path=None):
    """Strict long-form MD table: id | criterion | level | points | descriptor."""
    import re

    text = source_text(rubric_path)
    found = {}
    for line in text.splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [s.strip() for s in line.strip().strip("|").split("|")]
        if cells[0] == "id" or all(re.fullmatch(r":?-+:?", s) for s in cells):
            continue
        if len(cells) != 5:
            raise ValueError("expected 5 columns in rubric table")
        rid, title, level, points, description = cells
        item = found.setdefault(rid, {"id": rid, "criterion": title, "levels": {}})
        if item["criterion"] != title or level in item["levels"]:
            raise ValueError("duplicate level or conflicting criterion title")
        item["levels"][level] = {"points": float(points), "description": description}
    return validate(
        {
            "schema_version": 1,
            "mode": "teacher_table",
            "problem": source_text(problem_path),
            "maximum": maximum,
            "items": list(found.values()),
            "policy": source_text(policy_path) if policy_path else "",
            "source_rubric_hash": digest(text),
        }
    )
