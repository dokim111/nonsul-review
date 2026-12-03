"""Exercise the ACP protocol using a local subprocess; no consumer account or external request."""

import base64
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from nonsul_review.grading import google_plan as google
from nonsul_review.grading.providers import GeneratedFormatError

FAKE = r"""
import json, os, sys, time
from pathlib import Path
# ACP packets use UTF-8 on every platform, including Windows redirected pipes.
sys.stdin.reconfigure(encoding="utf-8")
sys.stdout.reconfigure(encoding="utf-8")
mode = sys.argv[1]
def write(obj):
    print(json.dumps({"jsonrpc":"2.0", **obj}), flush=True)
def update(sid, chunk):
    write({"method":"session/update","params":{
      "sessionId":sid, "update":{"sessionUpdate":"agent_message_chunk","content":{"type":"text","text":chunk}}}})
def config(model):
    return [{"type":"select","id":"choice_model","category":"model","currentValue":model,
       "options":[{"group":"Models","name":"Available","options":[{"value":x,"name":x.upper()} for x in ("base","neon-high")]}]}]
sessions = 0
ids = {}
assert 'send_message' in Path('.agents/agents/nonsul-classroom.md').read_text(encoding='utf-8')
assert not any(k in os.environ for k in ('GEMINI_API_KEY','GOOGLE_APPLICATION_CREDENTIALS','OPENAI_API_KEY','ANTHROPIC_API_KEY'))
print("Antigravity starting", flush=True)
for line in sys.stdin:
    msg = json.loads(line)
    rid = msg['id']; method = msg['method']; data = msg['params']
    if method == 'initialize':
        if mode == 'bad-packet':
            print("student secret STARTUP", flush=True); continue
        if mode == 'hanging':
            time.sleep(10)
        result = {'protocolVersion':1,'authMethods':[{'id':'gemini-api-key' if mode == 'api-only' else 'oauth-personal'}],
                  'agentCapabilities':{'promptCapabilities':{'image':mode != 'text-only'},'sessionCapabilities':{'close':{}}}}
    elif method == 'authenticate':
        assert data == {'methodId':'oauth-personal'}
        if mode == 'auth-failure':
            write({'id':rid,'error':{'code':-32000,'message':'Authentication required, private@example.com, student secret'}});continue
        result = {}
    elif method == 'session/new':
        assert data['mcpServers'] == []
        sessions += 1; sid = str(sessions);ids[sid]="base"
        result={'sessionId':sid,'configOptions':config('base')}
    elif method == 'session/set_config_option':
        assert data['value']=='neon-high' and data['configId']=='choice_model'
        ids[data['sessionId']] = data['value']
        result={'configOptions':config("base" if mode=='bad-model' else "neon-high")}
    elif method == 'session/prompt':
        sid = data['sessionId']
        assert mode != 'text-only' and ids[sid]=='neon-high'
        prompt=data['prompt']
        assert '시험 자료' in prompt[0]['text']
        # A tool request is denied, and text from any other session is ignored.
        write({'id':'p','method':'session/request_permission','params':{'options':[{'optionId':'no','kind':'reject_once'}]}})
        denied=json.loads(sys.stdin.readline())
        assert denied['id']=='p' and denied['result']['outcome']=={'outcome':'selected','optionId':'no'}
        update("another-user","student secret")
        if mode=='broken-json':
            update(sid, '{"result":1,"result":2}')
        elif mode=='quota':
            write({'id':rid,'error':{'code':429,'message':'quota student secret'}});continue
        else:
            update(sid,'```json\n')
            update(sid,json.dumps({'source':sid,'image':prompt[1]['data'] if len(prompt)>1 else None})+'\n```')
        result={'stopReason':'cancelled' if mode=='cancelled' else 'end_turn'}
    elif method == 'session/close':
        ids.pop(data['sessionId']);result={}
    else: raise AssertionError(method)
    write({'id':rid,'result':result})
"""


def setup_client(tmp_path, monkeypatch, mode="ok"):
    script = tmp_path / "fake_acp.py"
    script.write_text(FAKE, encoding="utf-8")
    popen = subprocess.Popen
    envs = []

    def fake(cmd, **kw):
        assert cmd == ["our-test-cli", "acp", "--agent", "nonsul-classroom", "--sandbox"]
        envs.append(kw["env"])
        return popen([sys.executable, "-u", str(script), mode], **kw)

    monkeypatch.setattr(subprocess, "Popen", fake)
    for key in (
        "GEMINI_API_KEY",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
    ):
        monkeypatch.setenv(key, "not-a-key")
    return google.GoogleSession("our-test-cli")


def test_acp_login_model_picker_isolated_student_sessions_and_image(tmp_path, monkeypatch):
    session = setup_client(tmp_path, monkeypatch)
    try:
        assert session.connect() == {"base": "BASE", "neon-high": "NEON-HIGH"}
        assert session.current == "base" and session.connected and session.supports_images
        generate = google.GoogleGenerator(session, "neon-high")
        b = b"fixture"
        with ThreadPoolExecutor(2) as pool:
            futs = [
                pool.submit(generate, "google-plan", "전사", {"page": i}, image=("image/png", b))
                for i in range(2)
            ]
            rows = [f.result() for f in futs]
        assert {data["source"] for data, _ in rows} == {"1", "2"}
        assert all(data["image"] == base64.b64encode(b).decode("ascii") for data, _ in rows)
        assert rows[0][1]["route"] == "google-antigravity-subscription"
        assert rows[0][1]["session_model"] == "neon-high" and rows[0][1]["response_model"] is None
        with pytest.raises(google.GooglePlanError, match="공급자"):
            generate("openai", "루브릭", {})
        workdir = session._client.cwd
    finally:
        session.close()
    assert not session.connected and not workdir.exists()


@pytest.mark.parametrize(
    ("mode", "hint"),
    [("api-only", "개인 로그인용"), ("auth-failure", "로그인"), ("bad-packet", "공식 Antigravity")],
)
def test_acp_rejects_unsuitable_cli_and_redacts_diagnostics(tmp_path, monkeypatch, mode, hint):
    session = setup_client(tmp_path, monkeypatch, mode)
    with pytest.raises(google.GooglePlanError, match=hint) as error:
        session.connect()
    assert (
        "student secret" not in str(error.value)
        and "@" not in str(error.value)
        and not session.connected
    )


@pytest.mark.parametrize(
    ("mode", "hint"),
    [("text-only", "이미지"), ("bad-model", "모델"), ("quota", "한도"), ("cancelled", "완료")],
)
def test_acp_no_silent_model_or_billing_fallback(tmp_path, monkeypatch, mode, hint):
    session = setup_client(tmp_path, monkeypatch, mode)
    try:
        session.connect()
        generate = google.GoogleGenerator(session, "neon-high")
        with pytest.raises(google.GooglePlanError, match=hint) as error:
            generate("google-plan", "페이지", {}, image=("image/png", b"image"))
        assert "student secret" not in str(error.value)
    finally:
        session.close()


def test_duplicate_json_rejected(tmp_path, monkeypatch):
    session = setup_client(tmp_path, monkeypatch, "broken-json")
    try:
        session.connect()
        with pytest.raises(GeneratedFormatError):
            google.GoogleGenerator(session, "neon-high")("google-plan", "루브릭", {})
    finally:
        session.close()


def test_timeout_stops_cli(tmp_path, monkeypatch):
    setup_client(tmp_path, monkeypatch, "hanging")
    client = google._ACP("our-test-cli")
    with pytest.raises(google.GooglePlanError, match="시간"):
        client.rpc("initialize", {}, 0.12)
    assert client.process.poll() is not None and not client.cwd.exists()


def test_discover_standard_location_without_shell_profile(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "unread"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    target = tmp_path / "Local/agy/bin/agy.exe" if os.name == "nt" else tmp_path / ".local/bin/agy"
    target.parent.mkdir(parents=True)
    if os.name == "nt":
        assert google.discover() is None
    target.write_bytes(b"fixture")
    target.chmod(0o700)
    assert google.discover() == str(target)
