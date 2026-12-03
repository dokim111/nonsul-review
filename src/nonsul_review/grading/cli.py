"""python -m nonsul_review.grading --help"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

from .common import blocks, digest, load, source_quote, validate, write
from .documents import compile_rubric, import_table, legacy_rubric, transcribe
from .providers import GEN, JUDGE, ServiceError, decision, generate, request, verified_generation
from .scoring import finalize, grade


def add(p, name, **kw):
    p.add_argument("--" + name, **kw)


def generator(p):
    add(p, "gen", choices=GEN, default="openai")


def compilation_options(p):
    add(p, "problem", required=True)
    add(p, "teacher-rubric")
    add(p, "lecture", action="append", default=[])
    add(p, "policy")
    add(p, "evidence")
    add(p, "as-of")
    add(p, "maximum", type=float, help="default: infer stated total, otherwise 100")
    generator(p)


def compiler(a):
    return compile_rubric(
        a.problem,
        a.lecture,
        a.teacher_rubric,
        a.policy,
        a.maximum,
        a.gen,
        load(a.evidence) if a.evidence else None,
        a.as_of,
    )


def scoring_options(p):
    add(p, "answers", nargs="+", required=True)
    add(p, "judge", choices=JUDGE, default="openai")
    add(p, "model", help="Explicit model ID override; required for Jev")
    add(p, "threshold", type=float, default=0)
    add(
        p,
        "impact-map",
        help="JSON: output answer stem -> unreadable block id -> impacted rubric ids",
    )


def batch(a, rubric):
    validate(rubric)
    model = a.model or JUDGE[a.judge]
    if not model:
        raise ValueError("--model is required for Jev; discover via models")
    paths = [Path(x) for x in a.answers]
    names = [
        p.parent.name + "-" + p.stem if p.stem == "answer" and p.parent.name else p.stem
        for p in paths
    ]
    if len({name.casefold() for name in names}) != len(paths):
        raise ValueError("unique answer filenames required in a batch")
    for p in paths:
        if p.suffix.lower() not in (".md", ".txt"):
            raise ValueError("grade accepts .md/.txt; transcribe PDF/images first")
    maps = load(a.impact_map) if a.impact_map else {}
    if set(maps) - set(names):
        raise ValueError("impact map includes unknown answers")
    base = Path(a.out)
    base.mkdir(parents=True, exist_ok=True)
    lock = base / ".grading.lock"
    with lock.open("x") as f:
        f.write(str(os.getpid()))
    try:
        failures = []
        for path, name in zip(paths, names):
            dest = base / (name + ".score.json")
            answer = path.read_text(encoding="utf-8-sig")
            inputs = {
                "rubric": digest(rubric),
                "body": digest(blocks(answer)),
                "judge": a.judge,
                "model": model,
                "threshold": a.threshold,
                "impacts": maps.get(name),
                "implementation": "0.2.0",
                "local_endpoint": os.getenv("LAYA_BASE_URL") if a.judge == "laya" else None,
                "laya_token_limit": os.getenv("LAYA_REQUEST_MAX_LEN")
                if a.judge == "laya"
                else None,
            }
            run_key = digest(inputs)
            if dest.exists():
                if load(dest).get("run_key") != run_key:
                    raise ValueError(
                        f"changed input/config for {dest.name}; use another output folder"
                    )
                print("cached", dest)
                continue
            try:
                result = grade(
                    rubric,
                    answer,
                    a.judge,
                    model,
                    decision,
                    threshold=a.threshold,
                    impacts=maps.get(name),
                )
            except ServiceError as exc:
                failures.append({"answer": path.name, "error": str(exc)})
                print("failed", path.name, str(exc), file=sys.stderr)
                continue
            result.update(run_key=run_key, answer_name=path.name)
            write(dest, result)
            print(result["status"], dest)
        if failures:
            with tempfile.NamedTemporaryFile(
                dir=base,
                prefix="failures-",
                suffix=".json",
                mode="w",
                encoding="utf8",
                delete=False,
            ) as f:
                json.dump(failures, f, ensure_ascii=False, indent=2)
            raise ValueError(f"{len(failures)} provider failures; successful outputs are reusable")
    finally:
        lock.unlink(missing_ok=True)


def feedback_draft(r, answer, result, provider, tone, *, generate_fn=None):
    validate(r)
    if result["rubric_hash"] != digest(r) or result["status"] == "review_required":
        raise ValueError("rubric mismatch or unresolved criteria; finalize before feedback")
    body = blocks(answer)
    if result["answer_hash"] != digest(body):
        raise ValueError("answer changed after grading")
    data = {
        "problem": r["problem"],
        "reference": r.get("reference", ""),
        "criteria": r["items"],
        "verdicts": result["items"],
        "answer_blocks": body,
        "tone": tone,
    }
    task = (
        "학생용 한국어 피드백 초안 작성. 판정 또는 점수를 변경하지 말 것. 새 점수나 수치 등급을 쓰지 말 것. "
        "원문으로 뒷받침되는 강점 또는 보완점과 다음 행동을 제시한다. "
        'Return {"comments":[{"criterion_id":"...","block_id":"...","quote":"exact substring","text":"..."}]}. '
        "누락 지적도 관찰된 문단과 연결한다."
    )

    def verify(raw):
        valid_ids = {i["id"] for i in r["items"]}
        comments = raw.get("comments")
        if not isinstance(comments, list) or not comments:
            raise ValueError("empty feedback")
        for c in comments:
            if (
                c.get("criterion_id") not in valid_ids
                or c.get("block_id") not in body
                or not c.get("quote")
                or not str(c.get("text", "")).strip()
            ):
                raise ValueError("feedback lacks verifiable evidence")
            c["quote"] = source_quote(c["quote"], body[c["block_id"]])

    raw, meta = verified_generation(generate_fn or generate, provider, task, data, verify)
    return {
        "status": "feedback_draft_for_teacher",
        "fixed_total": result["total"],
        "score_hash": digest(result),
        "comments": raw["comments"],
        "generation": meta,
    }


def feedback(a):
    answer = Path(a.answer).read_text(encoding="utf-8-sig")
    write(a.out, feedback_draft(load(a.rubric), answer, load(a.score), a.gen, a.tone))


def parser():
    p = argparse.ArgumentParser(prog="nonsul-grade")
    sub = p.add_subparsers(dest="command", required=True)
    for name in (
        "rubric",
        "run",
        "grade",
        "transcribe",
        "legacy",
        "review-template",
        "finalize",
        "feedback",
        "demo",
        "evaluate",
        "import-md",
        "calibrate",
        "apply-calibration",
        "snapshot",
    ):
        sub.add_parser(name)
    pars = sub.choices
    for v in pars.values():
        add(v, "out", required=True)
    compilation_options(pars["rubric"])
    compilation_options(pars["run"])
    scoring_options(pars["run"])
    scoring_options(pars["grade"])
    add(pars["grade"], "rubric", required=True)
    add(pars["transcribe"], "input", required=True)
    generator(pars["transcribe"])
    add(pars["legacy"], "input", required=True)
    add(pars["legacy"], "partial", required=True)
    add(pars["legacy"], "maxima", help="JSON full points for original items that have no points")
    for cmd in ("review-template", "finalize", "feedback"):
        add(pars[cmd], "score", required=True)
    for cmd in ("finalize", "feedback"):
        add(pars[cmd], "rubric", required=True)
    add(pars["finalize"], "edits", required=True)
    add(pars["finalize"], "reviewer", required=True)
    add(pars["feedback"], "answer", required=True)
    generator(pars["feedback"])
    add(pars["feedback"], "tone", choices=["neutral", "encouraging", "rewrite"], default="rewrite")
    add(pars["evaluate"], "manifest", required=True)
    add(pars["import-md"], "problem", required=True)
    add(pars["import-md"], "teacher-rubric", required=True)
    add(pars["import-md"], "maximum", type=float, required=True)
    add(pars["import-md"], "policy")
    add(pars["calibrate"], "manifest", required=True)
    add(pars["calibrate"], "tolerance", type=float, default=0.1)
    add(pars["calibrate"], "min-support", type=int, default=20)
    add(pars["apply-calibration"], "calibration", required=True)
    add(pars["apply-calibration"], "score", required=True)
    add(pars["snapshot"], "sources", required=True)
    add(pars["snapshot"], "as-of", required=True)
    sub.add_parser("models", help="list Jev models available under the current TypeSafe key")
    return p


def main(argv=None):
    a = parser().parse_args(argv)
    try:
        if a.command == "models":
            print(
                json.dumps(
                    request("jev", "/v1/models", None, method="GET")[0],
                    ensure_ascii=False,
                    indent=2,
                )
            )
        elif a.command == "snapshot":
            from .snapshots import snapshot

            write(a.out, snapshot(load(a.sources), a.as_of))
        elif a.command == "rubric":
            write(a.out, compiler(a))
        elif a.command == "import-md":
            write(a.out, import_table(a.problem, a.teacher_rubric, a.maximum, a.policy))
        elif a.command == "grade":
            batch(a, load(a.rubric))
        elif a.command == "run":
            folder = Path(a.out)
            target = folder / "rubric.json"
            sourcefiles = [
                a.problem,
                *a.lecture,
                *[p for p in (a.teacher_rubric, a.policy, a.evidence) if p],
            ]
            signature = digest(
                {
                    "inputs": [(str(p), digest(Path(p).read_bytes())) for p in sourcefiles],
                    "generator": a.gen,
                    "maximum": a.maximum,
                    "as_of": a.as_of,
                }
            )
            if target.exists():
                r = load(target)
                if r.get("compilation_key") != signature:
                    raise ValueError("changed rubric inputs; start a new output folder")
            else:
                r = compiler(a)
                r["compilation_key"] = signature
                write(target, r)
            batch(a, r)
        elif a.command == "transcribe":
            folder = Path(a.out)
            # Stage both files as one directory, so an interrupted OCR never publishes half a pair.
            if folder.exists():
                raise FileExistsError(folder)
            text, sidecar = transcribe(a.input, a.gen)
            folder.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
                stage = Path(tmp) / "pages"
                stage.mkdir()
                write(stage / "answer.md", text)
                write(stage / "answer.map.json", sidecar)
                stage.rename(folder)
        elif a.command == "legacy":
            write(
                a.out, legacy_rubric(a.input, load(a.partial), load(a.maxima) if a.maxima else None)
            )
        elif a.command == "review-template":
            prop = load(a.score)
            write(
                a.out,
                {
                    "proposal_hash": digest(prop),
                    "items": {},
                    "pending": [i["id"] for i in prop["items"] if i["points"] is None],
                },
            )
        elif a.command == "finalize":
            write(a.out, finalize(load(a.rubric), load(a.score), load(a.edits), a.reviewer))
        elif a.command == "feedback":
            feedback(a)
        elif a.command == "demo":
            from .example import demo

            demo(a.out)
        elif a.command == "calibrate":
            from .calibration import fit

            write(a.out, fit(a.manifest, a.tolerance, a.min_support))
        elif a.command == "apply-calibration":
            from .calibration import apply

            write(a.out, apply(load(a.calibration), load(a.score)))
        elif a.command == "evaluate":
            from .evaluation import evaluate

            write(a.out, evaluate(a.manifest))
        return 0
    except (ValueError, KeyError, TypeError, OSError, ImportError, ServiceError) as exc:
        print("error:", exc, file=sys.stderr)
        return 2
