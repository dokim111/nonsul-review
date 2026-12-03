import base64
import io
import json
import os
from concurrent.futures import ThreadPoolExecutor

import pytest

from nonsul_review.grading.claude_host import (
    PROVIDER,
    ClaudeHostSession,
    HostError,
    next_item,
    run_stdio,
    submit,
)


def task_content(session):
    result = next_item(session.code, root=session.root)
    task = json.loads(result[0]["text"])
    return task, result[1:]


def test_two_workers_return_to_the_correct_source_and_retries_are_idempotent(tmp_path):
    with ThreadPoolExecutor(2) as workers:
        session = ClaudeHostSession(root=tmp_path, timeout=6)
        try:
            gen = session.generator("Opus, 강사 선택")
            futures = {
                i: workers.submit(
                    gen, PROVIDER, "이 이미지의 문구를 전사", {"page": i}, ("image/png", bytes([i]))
                )
                for i in (1, 2)
            }
            assert session.code in session.prompt and len(session.code) == 32
            if os.name != "nt":
                assert session.path.stat().st_mode & 0o077 == 0
            for _ in futures:
                task, images = task_content(session)
                page = task["input"]["page"]
                assert base64.b64decode(images[0]["data"]) == bytes([page])
                assert task_content(session)[0] == task
                ids = dict(
                    code=session.code, task_id=task["task_id"], claim=task["claim"], root=tmp_path
                )
                with pytest.raises(HostError):
                    submit(**{**ids, "claim": "0" * 32}, result={})
                result = {"page": page, "text": str(page)}
                submit(**ids, result=result)
                response, meta = futures[page].result(timeout=2)
                assert response == result
                assert meta == {
                    "provider": PROVIDER,
                    "requested_model": "Opus, 강사 선택",
                    "response_model": None,
                    "route": "claude-desktop-mcp",
                }
                submit(**ids, result={"text": str(page), "page": page})
                with pytest.raises(HostError):
                    submit(**ids, result={"page": 0})
            assert "waiting" in next_item(session.code, root=tmp_path, wait=0)[0]["text"]
        finally:
            session.close()
        assert not session.path.exists()
        assert json.loads(next_item(session.code, root=tmp_path)[0]["text"])["status"] == "closed"


def test_other_connection_cannot_access_a_task_and_close_releases_worker(tmp_path):
    first = ClaudeHostSession(root=tmp_path, timeout=6)
    second = ClaudeHostSession(root=tmp_path, timeout=6)
    try:
        with ThreadPoolExecutor(1) as workers:
            worker = workers.submit(first.generator(), PROVIDER, "루브릭", {})
            job, _ = task_content(first)
            assert "waiting" in next_item(second.code, root=tmp_path, wait=0)[0]["text"]
            with pytest.raises(HostError):
                submit(second.code, job["task_id"], job["claim"], {}, root=tmp_path)
            first.close()
            with pytest.raises(HostError):
                worker.result(timeout=2)
        with pytest.raises(HostError):
            next_item("../../file", root=tmp_path, wait=0)
    finally:
        first.close()
        second.close()


def test_timeout_and_model_validation(tmp_path):
    session = ClaudeHostSession(root=tmp_path, timeout=0.05)
    try:
        with pytest.raises(HostError, match="지났습니다"):
            session.generator()(PROVIDER, "test", {})
        assert "waiting" in next_item(session.code, root=tmp_path, wait=0)[0]["text"]
        with pytest.raises(HostError):
            session.generator()("anthropic", "test", {})
    finally:
        session.close()


def test_mcp_initialize_list_and_submit_over_actual_wire(tmp_path):
    session = ClaudeHostSession(root=tmp_path, timeout=6)

    def communicate(methods):
        lines = []
        for index, (method, params) in enumerate(methods):
            req = {"jsonrpc": "2.0", "id": index, "method": method, "params": params}
            if method == "notifications/initialized":
                del req["id"]
            lines.append(json.dumps(req).encode() + b"\n")
        inp = io.BytesIO(b"".join(lines))
        out = io.BytesIO()
        assert run_stdio(inp, out, root=tmp_path) == 0
        return [json.loads(line) for line in out.getvalue().splitlines()]

    init = ("initialize", {"protocolVersion": "2025-11-25"})
    try:
        with ThreadPoolExecutor(1) as workers:
            worker = workers.submit(session.generator(), PROVIDER, "피드백", {"criterion": "R1"})
            replies = communicate(
                [
                    init,
                    ("notifications/initialized", {}),
                    ("tools/list", {}),
                    ("tools/call", {"name": "nonsul_next", "arguments": {"code": session.code}}),
                ]
            )
            assert len(replies) == 3
            assert replies[0]["result"]["protocolVersion"] == "2025-11-25"
            assert [t["name"] for t in replies[1]["result"]["tools"]] == [
                "nonsul_next",
                "nonsul_submit",
            ]
            task = json.loads(replies[2]["result"]["content"][0]["text"])
            args = {
                "code": session.code,
                "task_id": task["task_id"],
                "claim": task["claim"],
                "result": {"comments": []},
            }
            res = communicate(
                [
                    init,
                    ("tools/call", {"name": "nonsul_submit", "arguments": args}),
                    ("tools/call", {"name": "open_file", "arguments": {"path": "/"}}),
                ]
            )
            assert "isError" not in res[1]["result"]
            assert res[2]["result"]["isError"] is True
            assert worker.result(timeout=2)[0] == {"comments": []}
    finally:
        session.close()
