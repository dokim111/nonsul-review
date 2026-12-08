"""Run one local class job. The chosen providers see only the task being performed."""

import hashlib
import json
import os
import tempfile
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .class_review import review_items, save_gradebook
from .common import digest
from .exam_input import needs_blank_review
from .exam_pdf_export import save_student_pdfs
from .providers import GEN, decision, generate
from .subscription_grading import PLAN_SERVICES

ROLES = ("paper", "answer", "teacher")


def _write(path, value):
    path = Path(path)
    with tempfile.NamedTemporaryFile(
        dir=path.parent, mode="w", encoding="utf-8", delete=False
    ) as f:
        tmp = Path(f.name)
        try:
            json.dump(value, f, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _read(path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeError, ValueError) as error:
        raise ValueError(
            f"저장된 {path.name}을 읽을 수 없습니다. 원래 기록을 확인하세요."
        ) from error


@contextmanager
def _job_lock(folder):
    """OS releases the lock if the app exits, including after a crash."""
    lock = (folder / "run.lock").open("a+b")
    try:
        if os.name == "nt":
            import msvcrt

            if lock.seek(0, 2) == 0:
                lock.write(b"x")
                lock.flush()
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        lock.close()
        raise ValueError(
            "이 시험을 처리하는 창이 열려 있습니다. 완료된 뒤 다시 시도하세요."
        ) from error
    try:
        yield
    finally:
        lock.close()


def save_page_override(
    run_dir, role, page, *, text=None, student=None, exclude=False, source_checked=False
):
    """Keep local instructor corrections separate from original scans and generated text."""
    root = Path(run_dir)
    if role not in ROLES or type(page) is not int or page < 1:
        raise ValueError("원본 파일과 쪽 번호를 확인하세요.")
    with _job_lock(root):
        doc = _read(root / "transcripts.json", {}).get(role)
        if not doc or page > len(doc["pages"]):
            raise ValueError("이 작업의 원본에 해당 쪽이 없습니다.")
        if exclude and needs_blank_review(doc["pages"][page - 1]) and source_checked is not True:
            raise ValueError("백지 후보를 제외하려면 해당 원본 쪽을 먼저 확인하세요.")
        if type(exclude) is not bool or (
            student is not None
            and (role != "answer" or not isinstance(student, str) or not student.strip())
        ):
            raise ValueError("학생 배정 정보가 올바르지 않습니다.")
        if text is not None and not isinstance(text, str):
            raise ValueError("전사문은 텍스트로 입력하세요.")
        if not exclude and not (student or (text and text.strip())):
            raise ValueError("전사문 또는 학생 식별자를 입력하거나 쪽 제외를 선택하세요.")
        fname = root / "overrides.json"
        values = _read(fname, {})
        prev = values.setdefault(role, {}).get(str(page), {})
        entry = {} if prev.get("exclude") else dict(prev)
        if text is not None:
            entry["text"] = text
        if student is not None:
            entry["student"] = student.strip()
        values[role][str(page)] = {"exclude": True} if exclude else entry
        _write(fname, values)


class _Calls:
    """Count actual provider requests, including unsuccessful ones, across question workers."""

    def __init__(self):
        self.lock = threading.Lock()
        self.calls = {}

    def count(self, route):
        with self.lock:
            self.calls[route] = self.calls.get(route, 0) + 1

    def generator(self, label, model, fn):
        def run(provider, task, data, image=None):
            self.count(
                "구독 등급 제안"
                if data.get("type") == "subscription_question_grading_v1"
                else label
            )
            if image is None:
                return fn(provider, task, data)
            return fn(provider, task, data, image=image)

        run.model = model
        return run


def _file_hash(path):
    if path is None:
        return None
    hasher = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            hasher.update(block)
    return hasher.hexdigest()


def run_auto_exam(
    paper_path,
    answer_path,
    guide_path,
    output_dir,
    *,
    judge="jev",
    model=None,
    provider="openai",
    gen_model=None,
    generate_fn=generate,
    answer_ocr_provider=None,
    answer_ocr_model=None,
    answer_ocr_generate=None,
    feedback_provider=None,
    feedback_model=None,
    feedback_generate=None,
    decision_fn=decision,
    pages_per_student=None,
    roster_path=None,
    default_maximum=10,
    workers=2,
    on_progress=None,
    cancelled=None,
    policy="",
):
    from .auto_exports import save_teacher_outputs
    from .auto_ingest import ingest
    from .auto_workers import auto_grade_class

    if judge not in ("jev", "gemini", "plan"):
        raise ValueError("판단 API 또는 개인 구독의 등급 제안을 선택하세요.")
    if judge == "plan" and provider not in PLAN_SERVICES:
        raise ValueError("구독 등급 제안을 사용하려면 생성 경로에 개인 구독을 선택하세요.")
    if not paper_path or not answer_path:
        raise ValueError("시험지와 반 전체 답안 파일을 선택하세요.")
    if type(workers) is not int or not 1 <= workers <= 4:
        raise ValueError("대문항 동시 작업 수는 1~4 사이로 설정하세요.")
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    if provider in PLAN_SERVICES and generate_fn is generate:
        raise ValueError("선택한 구독 계정을 먼저 연결하세요.")
    if (
        feedback_provider in PLAN_SERVICES
        and feedback_generate is None
        and provider != feedback_provider
    ):
        raise ValueError("피드백에 사용할 구독 모델을 먼저 연결하세요.")
    if feedback_generate is None:
        feedback_generate = generate_fn if feedback_provider == provider else generate
    if feedback_provider in PLAN_SERVICES and feedback_generate is generate:
        raise ValueError("피드백 구독 계정을 먼저 연결하세요.")
    paths = dict(zip(ROLES, (paper_path, answer_path, guide_path)))
    files = {k: _file_hash(v) for k, v in paths.items()}
    student_list = None
    if roster_path is not None:
        from .student_list import read_student_list

        files["roster"] = _file_hash(roster_path)
        student_list = read_student_list(roster_path)
        if _file_hash(roster_path) != files["roster"]:
            raise ValueError("읽는 동안 학생 명단이 변경되었습니다. 다시 실행하세요.")
    gen_model = gen_model or getattr(generate_fn, "model", None) or GEN.get(provider)
    if answer_ocr_provider:
        if answer_ocr_provider not in (*PLAN_SERVICES, *GEN):
            raise ValueError("학생 답안 전사에 사용할 경로를 확인하세요.")
        if answer_ocr_generate is None:
            answer_ocr_generate = generate_fn if provider == answer_ocr_provider else generate
        if answer_ocr_provider in PLAN_SERVICES and answer_ocr_generate is generate:
            raise ValueError("학생 답안 전사에 사용할 구독을 연결하세요.")
        answer_ocr_model = (
            answer_ocr_model
            or getattr(answer_ocr_generate, "model", None)
            or GEN.get(answer_ocr_provider)
        )
        if not answer_ocr_model:
            raise ValueError("학생 답안 전사에 사용할 모델을 선택하세요.")
    if judge == "plan":
        if not gen_model or model not in (None, gen_model):
            raise ValueError("등급을 제안할 구독 모델을 다시 확인하세요.")
        judge_model = gen_model
    else:
        judge_model = model or ("jev-latest" if judge == "jev" else "gemini-decision-1")
    feedback_model = (
        feedback_model or getattr(feedback_generate, "model", None) or GEN.get(feedback_provider)
    )
    settings = dict(
        judge=judge,
        judge_model=judge_model,
        generator=provider,
        gen_model=gen_model,
        feedback=feedback_provider,
        feedback_model=feedback_model if feedback_provider else None,
        pages_per_student=pages_per_student,
        default_maximum=default_maximum,
        policy=policy,
    )
    if answer_ocr_provider and (answer_ocr_provider, answer_ocr_model) != (provider, gen_model):
        settings.update(answer_ocr_provider=answer_ocr_provider, answer_ocr_model=answer_ocr_model)
    grading_settings = {
        k: v for k, v in settings.items() if k not in {"feedback", "feedback_model"}
    }
    ident = digest(["class-auto-v1", files, grading_settings])
    root = output / ("자동채점_" + ident[:16])
    root.mkdir(mode=0o700, exist_ok=True)
    notify = on_progress or (lambda _text: None)
    with _job_lock(root):
        state = {
            "type": "auto_exam_job",
            "schema_version": 1,
            "id": ident,
            "files": files,
            "settings": grading_settings,
        }
        manifest = root / "job.json"
        if _read(manifest, state) != state:
            raise ValueError("저장된 시험의 입력 정보가 다릅니다. 다른 폴더를 선택하세요.")
        _write(manifest, state)
        calls = _Calls()
        ingest_cache = _read(root / "page-cache.json", {})
        work_cache = _read(root / "grading-cache.json", {})
        persisted_before = sum(len(v) for v in work_cache.values() if isinstance(v, dict))
        rubric_call = calls.generator("전사·기준", gen_model, generate_fn)
        answer_call = (
            calls.generator("학생 답안 전사", answer_ocr_model, answer_ocr_generate)
            if answer_ocr_provider
            else None
        )
        feedback_call = calls.generator("피드백", feedback_model, feedback_generate)

        def judge_call(p, m, s, q):
            calls.count("채점")
            return decision_fn(p, m, s, q)

        notify("시험지와 답안 페이지를 읽고 학생과 문항을 분류하고 있습니다.")
        prepared = ingest(
            paper_path,
            answer_path,
            guide_path,
            provider=provider,
            model=gen_model,
            generate_fn=rubric_call,
            answer_ocr_provider=answer_ocr_provider,
            answer_ocr_model=answer_ocr_model,
            answer_ocr_generate=answer_call,
            pages_per_student=pages_per_student,
            roster=student_list,
            default_maximum=default_maximum,
            on_progress=notify,
            cancelled=cancelled,
            overrides=_read(root / "overrides.json", {}),
            cache=ingest_cache,
            on_checkpoint=lambda: _write(root / "page-cache.json", ingest_cache),
        )
        _write(root / "page-cache.json", ingest_cache)
        docs = prepared["documents"]
        if any(
            doc is not None and doc["sha256"] != files[role]
            for role, doc in docs.items()
            if role in files
        ):
            raise ValueError("처리 중 원본 파일이 변경되었습니다. 파일을 다시 선택하세요.")
        _write(root / "transcripts.json", docs)
        issues = list(prepared["unresolved"])
        for page in (docs.get("answer") or {}).get("pages", []):
            if page.get("transcription_notice"):
                issues.append(
                    {
                        "role": "answer",
                        "page": page["number"],
                        "kind": "transcription_advisory",
                        "reason": page["transcription_notice"],
                    }
                )
        groups = prepared["page_groups"]
        pdf_dir = None
        if groups and Path(answer_path).suffix.lower() == ".pdf":
            pdf_index = _read(root / "pdf-index.json", {})
            map_id = digest(groups)
            folder_name = pdf_index.get(map_id, "")
            if (
                folder_name
                and Path(folder_name).name == folder_name
                and (root / folder_name).is_dir()
            ):
                pdf_dir = root / folder_name
            else:
                pdf_dir = save_student_pdfs(answer_path, docs["answer"], groups, root)
                pdf_index[map_id] = pdf_dir.name
                _write(root / "pdf-index.json", pdf_index)
        exams = prepared["exams"]
        stamped = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6]
        dest = root / ("결과_" + stamped)
        dest.mkdir(mode=0o700)
        results = {}
        workspace_path = csv_path = workspace = None
        if exams:

            def progress(done, total, name, qid):
                notify(f"문항 처리 {done}/{total} · {name} {qid}")

            results = auto_grade_class(
                exams,
                judge=judge,
                model=judge_model,
                rubric_provider=provider,
                feedback_provider=feedback_provider,
                rubric_model=gen_model,
                feedback_model=feedback_model,
                workers=workers,
                cache=work_cache,
                on_checkpoint=lambda snapshot: _write(root / "grading-cache.json", snapshot),
                decision_fn=judge_call,
                rubric_generate=rubric_call,
                feedback_generate=feedback_call,
                on_progress=progress,
                cancelled=cancelled,
                policy=policy,
            )
            for student, result in results.items():
                for row in result["questions"]:
                    if row.get("error") or row.get("feedback_error"):
                        issues.append(
                            {
                                "role": "grading",
                                "student": student,
                                "question": row["id"],
                                "reason": row.get("error") or row["feedback_error"],
                            }
                        )
            if results:
                workspace = {
                    "schema_version": 1,
                    "type": "whole_exam_workspace",
                    "roster_verification": 2,
                    "input_paper": prepared["paper"],
                    "input_teacher": prepared["teacher"],
                    "source_documents": {
                        "paper": [docs["paper"]],
                        "teacher": [docs["teacher"]] if docs.get("teacher") else [],
                    },
                    "students": [
                        {
                            "name": n,
                            "source_documents": prepared["groups"][n]["docs"],
                            "input_answer": prepared["groups"][n]["raw"],
                            "reviewed_exam": e,
                            "result": results.get(n),
                        }
                        for n, e in exams.items()
                    ],
                }
                workspace_path = dest / "시험결과.json"
                _write(workspace_path, workspace)
                csv_path = dest / "반성적표.csv"
                save_gradebook(csv_path, exams, results)
        for name, qid, rid, why, p in review_items(results):
            if why != "채점 오류":
                issues.append(
                    {
                        "role": "grading",
                        "student": name,
                        "question": qid,
                        "criterion": rid,
                        "reason": why,
                        "probability": p,
                    }
                )
        summary = {
            "students": len(exams),
            "questions": len(prepared["questions"]),
            "complete": sum(r["total"] is not None for r in results.values()),
            "feedback": sum(
                bool(q.get("feedback")) for r in results.values() for q in r["questions"]
            ),
            "review": len(issues),
            "workers": min(workers, len(prepared["questions"])),
            "confirmed_pdf_students": len(groups),
            "new_requests": calls.calls,
            "cached_grading_entries_before": persisted_before,
            "cancelled": bool(cancelled and cancelled()),
        }
        fb_folder = save_teacher_outputs(dest, prepared, results)
        _write(dest / "사용경로.json", settings)
        _write(dest / "검토목록.json", issues)
        _write(dest / "실행요약.json", summary)
        notify(f"완료 · 총점 {summary['complete']}명 · 확인할 항목 {len(issues)}건")
        return {
            "run_dir": str(root),
            "known_students": prepared.get("student_choices", list(exams)),
            "workspace_path": str(workspace_path) if workspace_path else None,
            "workspace": workspace,
            "rubric_path": str(dest / "문항별_채점기준.md"),
            "feedback_dir": str(fb_folder) if fb_folder else None,
            "issues": issues,
            "summary": summary,
            "pdf_dir": str(pdf_dir) if pdf_dir else None,
            "csv_path": str(csv_path) if csv_path else None,
            "issues_path": str(dest / "검토목록.json"),
            "transcripts_path": str(root / "transcripts.json"),
        }
