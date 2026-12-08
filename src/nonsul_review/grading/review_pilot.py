"""Prepare a local comparison schedule before the instructor reads the drafts."""

import csv
import io
from collections import defaultdict
from pathlib import Path

from nonsul_review.io import _atomic_write

from .common import digest
from .review_time import ReviewClock

PILOT_ROUTES = ("Opus 단독", "Opus → Sol", "Opus → Sol → Opus")


def exam_case_key(student, question):
    return digest([student, question["id"], question["problem"], question["answer"]])


def save_route_schedule(destination, results, storage, *, include_third=False):
    """Block by question; identical eligible rosters on one device reproduce the schedule."""
    from .class_review import spreadsheet_text

    destination = Path(destination)
    if destination.resolve() == Path(storage).resolve():
        raise ValueError("검수시간 기록과 다른 CSV 파일을 선택하세요.")
    blocks = defaultdict(list)
    clock = ReviewClock(storage)
    routes = PILOT_ROUTES if include_third else PILOT_ROUTES[:2]
    try:
        for student, exam in results.items():
            for row in exam.get("questions", []):
                if (
                    not row.get("score")
                    or not row.get("rubric")
                    or not row.get("answer", "").strip()
                ):
                    continue
                qid = row["id"]
                block = digest([qid, row["problem"]])
                rank = clock.answer_id(digest(["pilot-order", block, student]))
                token = clock.answer_id(exam_case_key(student, row))
                blocks[block].append((rank, student, qid, token))
        if not blocks:
            raise ValueError("배정할 문항이 없습니다. 채점된 답안이 있는 시험을 먼저 여세요.")
        stream = io.StringIO(newline="")
        writer = csv.writer(stream)
        writer.writerow(["진행 순번", "학생", "문항", "익명 답안", "사전 배정 경로"])
        position = 0
        for block, rows in sorted(blocks.items()):
            offset = int(clock.answer_id(digest(["pilot-start", block])), 16) % len(routes)
            for i, (_, student, qid, token) in enumerate(sorted(rows)):
                position += 1
                writer.writerow(
                    [
                        position,
                        spreadsheet_text(student),
                        spreadsheet_text(qid),
                        token,
                        routes[(offset + i) % len(routes)],
                    ]
                )
    finally:
        clock.close()
    _atomic_write(destination, "\ufeff" + stream.getvalue(), overwrite=True)
    return sum(map(len, blocks.values()))
