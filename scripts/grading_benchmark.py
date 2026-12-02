"""Run a fixed public development set with a real decision provider; record failures in denominators."""

import argparse
import os
from pathlib import Path

from nonsul_review.grading.common import digest, load, write
from nonsul_review.grading.documents import import_table, legacy_rubric
from nonsul_review.grading.evaluation import evaluate
from nonsul_review.grading.providers import JUDGE, KEY, ServiceError, decision
from nonsul_review.grading.scoring import grade

ROOT = Path(__file__).resolve().parents[1]
EX = ROOT / "examples/grading"


PRIMARY = ("jev", "gemini", "openai")


def inputs(topic):
    if topic in {"ex-001", "ex-002"}:
        folder = ROOT / "examples" / topic
        weights = load(EX / "math-supplement-points.json")[topic]
        rubric = legacy_rubric(folder / "problem.yaml", weights["partial"], weights["maxima"])
        return rubric, sorted((folder / "answers").glob("*.md"))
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


def run(provider, model, destination, labels, suite):
    rows = []
    errors = []
    settings = {
        "provider": provider,
        "suite": suite,
        "model": model,
        "threshold": 0,
        "label_sha256": digest(labels),
    }
    write(destination / "config.json", settings)
    for topic, reference in labels.items():
        rubric, answers = inputs(topic)
        if len(reference) != len(answers):
            raise ValueError("mismatched answer inventory")
        write(destination / topic / "rubric.json", rubric)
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
                score = grade(rubric, path.read_text(encoding="utf8"), provider, model, decision)
                dest = f"{topic}/{path.stem}.score.json"
                write(destination / dest, score)
                row["score_file"] = dest
                print(row["answer_id"], score["total"], score["input_tokens"], flush=True)
            except ServiceError as exc:
                errors.append({"answer": row["answer_id"], "reason": str(exc)})
                print(row["answer_id"], str(exc), flush=True)
            rows.append(row)
    write(destination / "manifest.json", rows)
    write(destination / "metrics.json", evaluate(destination / "manifest.json"))
    write(destination / "failures.json", errors)
    return int(bool(errors))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--judge",
        choices=["primary", *JUDGE],
        default="primary",
        help="primary runs Jev, Gemini Decisions and OpenAI Decisions",
    )
    parser.add_argument("--model", help="override the model for a single judge")
    parser.add_argument(
        "--jev-model",
        default=os.getenv("JEV_MODEL"),
        help="available Jev ID for a primary comparison, or set JEV_MODEL",
    )
    parser.add_argument("--suite", choices=["core", "math-extra"], default="core")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.judge == "primary" and args.model:
        parser.error("--model applies to a single judge; use --jev-model for primary")
    if args.out.exists() and (not args.out.is_dir() or any(args.out.iterdir())):
        parser.error("choose a fresh output directory so previous results are preserved")
    label_file = "benchmark-labels.json" if args.suite == "core" else "math-supplement-labels.json"
    labels = load(EX / label_file)
    if args.judge != "primary":
        model = args.model or (args.jev_model if args.judge == "jev" else JUDGE[args.judge])
        if not model:
            parser.error("select an available Jev model via --model, --jev-model or JEV_MODEL")
        if args.judge != "laya" and not os.getenv(KEY[args.judge]):
            parser.error(f"set {KEY[args.judge]} before running {args.judge}")
        return run(args.judge, model, args.out, labels, args.suite)

    comparison = {}
    for provider in PRIMARY:
        model = args.jev_model if provider == "jev" else JUDGE[provider]
        if not model or not os.getenv(KEY[provider]):
            comparison[provider] = {"status": "not_run", "model": model}
            print(f"{provider}: not run; configure {KEY[provider]} and its model ID", flush=True)
            continue
        code = run(provider, model, args.out / provider, labels, args.suite)
        comparison[provider] = {
            "status": "incomplete" if code else "complete",
            "model": model,
            "metrics_file": f"{provider}/metrics.json",
        }
    write(
        args.out / "comparison.json",
        {"suite": args.suite, "label_sha256": digest(labels), "providers": comparison},
    )
    return int(any(entry["status"] != "complete" for entry in comparison.values()))


if __name__ == "__main__":
    raise SystemExit(main())
