"""Run a fixed public development set with a real decision provider; record failures in denominators."""

import argparse
from pathlib import Path

from nonsul_review.grading.common import digest, load, write
from nonsul_review.grading.documents import import_table, legacy_rubric
from nonsul_review.grading.evaluation import evaluate
from nonsul_review.grading.providers import JUDGE, ServiceError, decision
from nonsul_review.grading.scoring import grade

ROOT = Path(__file__).resolve().parents[1]
EX = ROOT / "examples/grading"


def inputs(topic):
    if topic == "math":
        folder = ROOT / "examples/ex-003"
        rubric = legacy_rubric(
            folder / "problem.yaml",
            load(EX / "ex003-partial-points.json"),
            load(EX / "ex003-full-points.json"),
        )
        return rubric, sorted((folder / "answers").glob("*.md"))
    if topic == "business":
        return import_table(EX / "problem.md", EX / "teacher-table.md", 10), sorted(
            EX.glob("A0*.md")
        )
    folder = EX / topic
    return import_table(folder / "problem.md", folder / "rubric.md", 3), sorted(
        folder.glob("a0*.md")
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--judge", required=True, choices=JUDGE)
    p.add_argument("--model")
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    model = args.model or JUDGE[args.judge]
    if not model:
        p.error("--model required for Jev")
    labels = load(EX / "benchmark-labels.json")
    rows = []
    errors = []
    settings = {
        "provider": args.judge,
        "model": model,
        "threshold": 0,
        "label_sha256": digest(labels),
    }
    write(args.out / "config.json", settings)
    for topic, reference in labels.items():
        rubric, answers = inputs(topic)
        if len(reference) != len(answers):
            raise ValueError("mismatched answer inventory")
        write(args.out / topic / "rubric.json", rubric)
        for path, levels in zip(answers, reference, strict=True):
            if len(levels) != len(rubric["items"]):
                raise ValueError("reference item count mismatch")
            total = sum(
                item["levels"][level]["points"] for item, level in zip(rubric["items"], levels)
            )
            row = {
                "answer_id": topic + "-" + path.stem,
                "rubric_hash": digest(rubric),
                "levels": dict(zip([i["id"] for i in rubric["items"]], levels)),
                "total": total,
                "score_file": None,
            }
            try:
                score = grade(rubric, path.read_text(encoding="utf8"), args.judge, model, decision)
                dest = f"{topic}/{path.stem}.score.json"
                write(args.out / dest, score)
                row["score_file"] = dest
                print(row["answer_id"], score["total"], score["input_tokens"], flush=True)
            except ServiceError as exc:
                errors.append({"answer": row["answer_id"], "reason": str(exc)})
                print(row["answer_id"], str(exc), flush=True)
            rows.append(row)
    write(args.out / "manifest.json", rows)
    write(args.out / "metrics.json", evaluate(args.out / "manifest.json"))
    write(args.out / "failures.json", errors)
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
