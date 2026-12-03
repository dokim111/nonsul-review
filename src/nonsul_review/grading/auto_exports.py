"""Write the class rubric and each student's reviewable feedback in the current run folder."""

from pathlib import Path


def save_teacher_outputs(destination, prepared, results):
    dest = Path(destination)
    questions = prepared["questions"]
    by_id = {}
    for result in results.values():
        for q in result["questions"]:
            if q.get("rubric"):
                by_id.setdefault(q["id"], q["rubric"])
    guide = ["# 이번 회차의 문항별 채점기준", ""]
    origins = {
        "normalized": "미표기 문항에 적용한 앱 기준",
        "paper": "시험지 표기",
        "teacher": "강사 기준표",
    }
    for q in questions:
        qid = q["id"]
        mx = q.get("maximum")
        kind = q.get("maximum_source")
        guide += [
            f"## {qid} · {mx:g}점" if mx is not None else f"## {qid} · 배점 확인 필요",
            "",
            f"배점 출처 · {origins.get(kind, kind or '확인 필요')}",
            "",
        ]
        rubric = by_id.get(qid)
        if not rubric:
            guide += ["확인할 원문 또는 생성 결과가 남아 있습니다.", ""]
            continue
        for item in rubric["items"]:
            guide += [f"### {item['id']} · {item['criterion']}", ""]
            for name, level in item["levels"].items():
                guide.append(f"- {level['points']:g}점 ({name}) · {level['description']}")
            guide.append("")
    (dest / "문항별_채점기준.md").write_text("\n".join(guide), encoding="utf-8")
    fb_folder = dest / "학생별_피드백_초안"
    for idx, (name, result) in enumerate(results.items(), 1):
        if not any(q.get("feedback") for q in result["questions"]):
            continue
        fb_folder.mkdir(mode=0o700, exist_ok=True)
        lines = [
            f"# {name} · 강사 검수용 피드백 초안",
            "",
            "학생에게 전달하기 전에 원문과 대조해 주세요.",
            "",
        ]
        for q in result["questions"]:
            lines += [f"## {q['id']}", ""]
            fb = q.get("feedback")
            if not fb:
                lines += ["작성된 피드백이 없습니다.", ""]
                continue
            for c in fb["comments"]:
                lines += [
                    f"- {c['criterion']} · {c['comment']}",
                    f"  - 답안 근거 ({c['block']}) · {c['quote']}",
                    "",
                ]
        # A numerical filename separates duplicate names and prevents unsafe path characters.
        (fb_folder / f"{idx:03}.md").write_text("\n".join(lines), encoding="utf-8")
    return fb_folder if fb_folder.exists() else None
