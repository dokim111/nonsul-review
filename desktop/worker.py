"""One local grading operation. Network requests go to the desktop main process."""

from __future__ import annotations

import base64
import contextlib
import io
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

# Use the very same core as the CLI, including when launched from an unpacked source ZIP.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from nonsul_review.grading.cli import feedback
from nonsul_review.grading.common import digest, load, validate, write
from nonsul_review.grading.documents import compile_rubric, import_table, transcribe
from nonsul_review.grading.example import demo
from nonsul_review.grading.providers import GEN, JUDGE, ServiceError, decision, generate
from nonsul_review.grading.scoring import finalize, grade

FIXTURES = Path(__file__).resolve().parents[1] / "src/nonsul_review/grading/fixtures"


def emit(packet):
    print(json.dumps(packet, ensure_ascii=False, allow_nan=False), flush=True)


def transport(provider, route, payload):
    emit({"type": "remote", "provider": provider, "route": route, "body": payload})
    reply = json.loads(input())
    if "error" in reply:
        raise ServiceError(reply["error"])
    return reply["data"], reply["seconds"]


def generator(provider, task, data, image=None):
    return generate(provider, task, data, image=image, transport=transport)


def preserve(value):
    """Keep the exact Python number representation across the JavaScript UI."""
    return {**value, "_core_json": json.dumps(value, ensure_ascii=False, allow_nan=False)}


def restore(display):
    if "_core_json" not in display:
        return display
    fields = dict(display)
    original = json.loads(fields.pop("_core_json"))
    if fields != original:
        raise ValueError("표시된 데이터와 원본이 다릅니다.")
    return original


def run(job, folder):
    action = job["action"]
    for name in ("rubric", "score"):
        if name in job:
            job[name] = restore(job[name])
    if action == "export":
        return (
            json.dumps(
                {k: job.get(k) for k in ("rubric", "answer", "score", "feedback", "transcription")},
                ensure_ascii=False,
                allow_nan=False,
                indent=2,
            )
            + "\n"
        )
    if action == "example":
        rubric = load(FIXTURES / "rubric.json")
        answer = (FIXTURES / "answer.md").read_text(encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            demo(folder)
        score = load(folder / "example.score.json")
        return {"rubric": preserve(rubric), "answer": answer, "score": preserve(score)}

    def local_file(name, value):
        path = folder / name
        path.write_text(value, encoding="utf-8")
        return path

    if action == "transcribe":
        suffix = job["suffix"].lower()
        if suffix not in (".png", ".jpg", ".jpeg", ".webp", ".pdf"):
            raise ValueError("지원하지 않는 파일 형식입니다.")
        path = folder / ("scan" + suffix)
        path.write_bytes(base64.b64decode(job["bytes"], validate=True))
        text, mapping = transcribe(path, job["gen"], generator)
        return {"text": text, "mapping": mapping}

    if action in ("compile", "import"):
        if not job["problem"].strip():
            raise ValueError("문제를 입력하세요.")
        problem = local_file("problem.md", job["problem"])
        policy = local_file("policy.md", job["policy"]) if job.get("policy") else None
        maximum = job.get("maximum")
        if action == "import":
            return import_table(problem, local_file("rubric.md", job["teacher"]), maximum, policy)
        lecture = [local_file("lecture.md", job["lecture"])] if job.get("lecture") else []
        teacher = local_file("teacher.md", job["teacher"]) if job.get("teacher") else None
        return compile_rubric(
            problem, lecture, teacher, policy, maximum, job["gen"], generate_fn=generator
        )
    rubric = validate(job["rubric"])
    if action == "grade":
        provider = job["judge"]
        if provider not in ("openai", "gemini", "jev", "laya"):
            raise ValueError("지원하지 않는 판단 모델입니다.")
        return grade(
            rubric,
            job["answer"],
            provider,
            JUDGE[provider] or "jev-latest",
            lambda p, m, s, q: decision(p, m, s, q, transport),
            threshold=job.get("threshold", 0),
        )
    if action == "finalize":
        return finalize(
            rubric,
            job["score"],
            {"items": job["edits"], "proposal_hash": digest(job["score"])},
            job["reviewer"],
        )
    if action == "feedback" and job["gen"] in GEN:
        write(folder / "rubric.json", rubric)
        write(folder / "score.json", job["score"])
        feedback(
            SimpleNamespace(
                rubric=folder / "rubric.json",
                score=folder / "score.json",
                answer=local_file("answer.md", job["answer"]),
                gen=job["gen"],
                tone="구체적이고 격려하는",
                out=folder / "feedback.json",
            ),
            generator,
        )
        return load(folder / "feedback.json")
    raise ValueError("지원하지 않는 작업입니다.")


if __name__ == "__main__":
    try:
        with TemporaryDirectory() as tmp:
            job = json.loads(input())
            value = run(job, Path(tmp))
            if job["action"] in ("compile", "import", "grade", "finalize"):
                value = preserve(value)
            emit({"type": "result", "value": value})
    except (ValueError, OSError, ServiceError, KeyError, TypeError) as exc:
        emit({"type": "error", "message": str(exc)})
