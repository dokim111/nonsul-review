"""Run the fixed, consented 3-answer field pilot. Output contains no source passages.

Use --live for the 12 paid decisions. A result file is created exclusively, and
every attempted request is checkpointed before transport. A stopped run is not
automatically retried. Input Markdown and provider responses are kept off stdout.
"""

import argparse
import json
import math
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

from nonsul_review.grading.common import digest
from nonsul_review.grading.exam import exam_batch_cost, grade_exam_class, prepare_exam
from nonsul_review.grading.exam_input import document_text, read_exam_file
from nonsul_review.grading.providers import KEY, ServiceError, decision

STUDENTS = ("SA01", "SB02", "SB03")
TABLES = {"standard": "일반_고정배점.md", "generous": "후한_고정배점.md"}
MODELS = {"jev": "jev-latest", "gemini": "gemini-decision-1"}
ORDER = (
    ("jev", "standard"),
    ("jev", "generous"),
    ("gemini", "generous"),
    ("gemini", "standard"),
)
FILE_SHA = {
    "문제.md": "59c4ede259eee5402f2c595a89205813115b74f845f8ca0de0367758192fa15e",
    "일반_고정배점.md": "cf19945ddb939abeb2e5cdbcf1e0f748f6a09a0d2ad1e56a69f34b8b2f422422",
    "후한_고정배점.md": "8b152dbc1ade64d655eea055c87c2d990c0ab3d831979cbb248e699e83b11761",
    "학생답안/SA01.md": "0dc194c8fcb73fe88b1c548759ce3b37e3eacd7a2bb329ed0caafc2296f246b7",
    "학생답안/SB02.md": "1725ae01593e5b858f9d2fe74f7aea405cec69bf3e7c8ebacca00707a5f65ccc",
    "학생답안/SB03.md": "35f674b7bd0be3e74f666a41e86dbb74ee4658c548de2aed9e8add4a367994f1",
}
LEVELS = {"none", "partial", "near", "full", "review"}
FLAGS = {
    "judge_abstained",
    "below_raw_threshold",
    "positive_credit_without_evidence",
    "uncertain_transcription",
    "truncated_input",
    "empty_or_missing_answer",
}
SOFT_THRESHOLD = 0.65
LIMIT = 12


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def checkpoint(path, record):
    with NamedTemporaryFile(mode="w", encoding="utf8", dir=path.parent, delete=False) as f:
        temporary = Path(f.name)
        try:
            json.dump(record, f, ensure_ascii=False, allow_nan=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def inputs(folder):
    files = list(folder.rglob("*"))
    if any(p.is_symlink() for p in files) or {
        p.relative_to(folder).as_posix() for p in files if p.is_file()
    } != set(FILE_SHA):
        raise ValueError("unexpected_file_inventory")
    docs = {}
    texts = {}
    for key, expected in FILE_SHA.items():
        doc = read_exam_file(folder / key)
        if doc["sha256"] != expected:
            raise ValueError("input_digest_mismatch")
        docs[key] = doc
        texts[key] = document_text(doc)
    policies = {}
    for policy, table in TABLES.items():
        work = {}
        for student in STUDENTS:
            exam = prepare_exam(
                texts["문제.md"], texts["학생답안/" + student + ".md"], texts[table]
            )
            questions = exam["questions"]
            if (
                exam["warnings"]
                or len(questions) != 1
                or questions[0]["id"] != "Q1"
                or questions[0]["maximum"] != 8
            ):
                raise ValueError("wrong_exam_shape")
            work[student] = exam
        policies[policy] = work
    return policies, docs


def safe_level(value):
    return value if isinstance(value, str) and value in LEVELS else None


def safe_number(value):
    return value if type(value) in (float, int) and math.isfinite(value) else None


def public_result(score):
    model = score["response_model"]
    model_pattern = (
        r"jev-(?:latest|preview|[0-9]+(?:[.][0-9]+){1,3})"
        if score["provider"] == "jev"
        else r"gemini-decision-[0-9]+(?:[.\-][0-9]+)*"
    )
    result = {
        "response_model": model
        if isinstance(model, str) and re.fullmatch(model_pattern, model)
        else None,
        "total": safe_number(score["total"]),
        "maximum": 8,
        "latency_seconds": safe_number(score["latency_seconds"]),
        "answer_hash": score["answer_hash"],
        "rubric_hash": score["rubric_hash"],
        "items": [],
    }
    if [i["id"] for i in score["items"]] != ["R1", "R2"] or score["maximum"] != 8:
        raise ValueError("unexpected_score_shape")
    for item in score["items"]:
        loc = item["evidence"]
        evidence = (
            loc if isinstance(loc, str) and re.fullmatch(r"b[0-9]{3,5}|whole|absent", loc) else None
        )
        p = safe_number(item["raw_probability"])
        dist = item["distribution"] or {}
        flags = [
            reason if reason in FLAGS else "malformed_or_missing_item"
            for reason in item["review_reasons"]
        ]
        result["items"].append(
            {
                "id": item["id"],
                "level": safe_level(item["level"]),
                "points": safe_number(item["points"]),
                "maximum": 4,
                "raw_probability": p,
                "probabilities": {k: safe_number(v) for k, v in dist.items() if k in LEVELS},
                "evidence_block": evidence,
                "review_flags": flags,
                "below_review_threshold": p is not None and p < SOFT_THRESHOLD,
            }
        )
    return result


def workspace_snapshot(docs, policy, work, results):
    """Reproduce the desktop export in a private, never-public directory."""
    paper, table = docs["문제.md"], docs[TABLES[policy]]
    students = []
    for student in STUDENTS:
        doc = docs["학생답안/" + student + ".md"]
        students.append(
            {
                "name": student,
                "source_documents": [doc],
                "input_answer": document_text(doc),
                "reviewed_exam": work[student],
                "result": results[student],
            }
        )
    return {
        "schema_version": 1,
        "type": "whole_exam_workspace",
        "input_paper": document_text(paper),
        "input_teacher": document_text(table),
        "source_documents": {"paper": [paper], "teacher": [table]},
        "students": students,
    }


def run(folder, output, *, live, transport=None, private_out=None):
    work, docs = inputs(folder)
    cache = {}
    # This constructs both fixed rubrics through the same importer used by the GUI.
    for provider, policy in ORDER:
        cost = exam_batch_cost(work[policy], provider, MODELS[provider], None, cache)
        if cost != {"rubrics": 0, "judgments": 3, "cached": 0}:
            raise ValueError("unexpected_request_budget")
    if len(cache["rubrics"]) != 2:
        raise ValueError("expected_two_fixed_rubrics")
    record = {
        "schema": "s8-field-pilot-1",
        "mode": "live" if live else "preflight",
        "input_manifest_sha256": digest(FILE_SHA),
        "planned_requests": LIMIT,
        "review_notice_threshold": SOFT_THRESHOLD,
        "score_hold_probability_threshold": 0,
        "status": "validated",
        "requests": [],
        "started_at": now(),
    }
    if live and transport is None and not all(os.getenv(KEY[provider]) for provider in MODELS):
        raise ValueError("missing_required_credentials")
    if private_out is not None and live:
        private_out.mkdir(mode=0o700, parents=True, exist_ok=True)
        if any(private_out.iterdir()) or output.resolve().is_relative_to(private_out.resolve()):
            raise ValueError("private_export_directory_must_be_separate_and_empty")
        private_out.chmod(0o700)
    output.parent.mkdir(parents=True, exist_ok=True)
    # Reserve the output name atomically; no paid call can precede the reservation.
    with output.open("x", encoding="utf8") as stream:
        json.dump(record, stream)
    if not live:
        return record
    seen = set()
    record["status"] = "running"
    for index, (provider, policy) in enumerate(ORDER, start=1):
        model = MODELS[provider]
        private_results = {}
        for student in STUDENTS:
            row = {
                "provider": provider,
                "requested_model": model,
                "policy": policy,
                "student": student,
            }
            transport_failure = None

            def counted(p, m, state, questions):
                nonlocal transport_failure
                h = digest({"provider": p, "model": m, "state": state, "questions": questions})
                if (
                    p != provider
                    or m != model
                    or h in seen
                    or len(seen) >= LIMIT
                    or "request_hash" in row
                ):
                    raise ValueError("duplicate_or_unexpected_request")
                seen.add(h)
                row.update(request_hash=h, started_at=now(), state="attempted")
                record["requests"].append(row)
                checkpoint(output, record)
                try:
                    return (transport or decision)(p, m, state, questions)
                except ServiceError as exc:
                    http = re.search(r"\bHTTP ([1-5][0-9]{2})\b", str(exc))
                    transport_failure = "http_" + http.group(1) if http else "transport_error"
                    raise

            try:
                result = grade_exam_class(
                    {student: work[policy][student]},
                    provider,
                    model,
                    None,
                    cache,
                    call=counted,
                )
                score = result[student]["questions"][0]["score"]
                if (
                    not score
                    or not row.get("request_hash")
                    or score["request_hash"] != row["request_hash"]
                ):
                    raise ValueError("missing_or_invalid_response")
                row.update(public_result(score))
                row["state"] = "received"
                if any(
                    "malformed_or_missing_item" in item["review_flags"] for item in row["items"]
                ):
                    row["state"] = "malformed_response"
                    raise ValueError("malformed_response")
            except Exception:
                if row.get("state") != "malformed_response":
                    row["state"] = transport_failure or "grading_error"
                row["finished_at"] = now()
                record["status"] = "stopped"
                record["finished_at"] = now()
                checkpoint(output, record)
                raise RuntimeError(row["state"]) from None
            if private_out is not None:
                private_results[student] = result[student]
            row["finished_at"] = now()
            checkpoint(output, record)
        if private_out is not None:
            label = "general" if policy == "standard" else "generous"
            dest = private_out / f"{index:02d}_{label}_{provider}.json"
            checkpoint(dest, workspace_snapshot(docs, policy, work[policy], private_results))
    if len(seen) != LIMIT:
        raise ValueError("unexpected_final_count")
    record.update(status="complete", finished_at=now())
    checkpoint(output, record)
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--private-out",
        type=Path,
        help="Private full workspace files for recipient-side decryption or local use; never upload publicly.",
    )
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    try:
        result = run(args.input, args.out, live=args.live, private_out=args.private_out)
    except Exception as exc:
        # Stdout and tracebacks must not expose student text or provider error bodies.
        print("Field pilot stopped:", type(exc).__name__)
        return 1
    print("Field pilot", result["status"], "requests:", len(result["requests"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
