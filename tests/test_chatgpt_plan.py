"""Official plan protocol tests with synthetic tokens, loopback-only traffic and a fake model."""

import base64
import hashlib
import io
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import urlopen

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from nonsul_review.grading import chatgpt_auth as auth
from nonsul_review.grading import chatgpt_plan as plan

GRANT = {
    "scope": "openid resource.invoke chatgpt.tokens.use.direct",
    "token_type": "Bearer",
    "expires_in": 2000,
    "access_token": "access-test",
    "refresh_token": "refresh-test",
}


@pytest.fixture(scope="module")
def key():
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = jwt.algorithms.RSAAlgorithm.to_jwk(k.public_key(), as_dict=True)
    return k, {"keys": [{**public, "kid": "test", "alg": "RS256", "use": "sig"}]}


def issue(k, client, pending_nonce, **more):
    claims = {
        "iss": auth.ISSUER,
        "aud": client,
        "sub": "teacher",
        "nonce": pending_nonce,
        "iat": int(time.time()),
        "exp": int(time.time()) + 300,
    }
    return jwt.encode({**claims, **more}, k, algorithm="RS256", headers={"kid": "test"})


@pytest.mark.parametrize(
    "invalid", ["issuer", "audience", "expiry", "nonce", "key", "algorithm", "authorized party"]
)
def test_invalid_identity_is_rejected(key, invalid):
    k, keys = key
    overrides = {
        "issuer": {"iss": "https://invalid.example"},
        "audience": {"aud": "wrong"},
        "expiry": {"exp": 1},
        "nonce": {"nonce": "other"},
        "authorized party": {"aud": ["client", "other"], "azp": "other"},
    }
    token = issue(k, "client", "nonce", **overrides.get(invalid, {}))
    if invalid == "key":
        keys = {"keys": []}
    if invalid == "algorithm":
        token = jwt.encode({"sub": "teacher"}, "x" * 40, algorithm="HS256", headers={"kid": "test"})
    with pytest.raises(auth.PlanError):
        auth.identity(token, "client", "nonce", keys)


def test_full_registration_and_returning_account(tmp_path, key, monkeypatch):
    k, keys = key
    with ThreadPoolExecutor(max_workers=3) as pool:
        # A stable host ID across processes cannot depend on the current active account.
        config, host, profiles = auth.registrations(tmp_path)
        assert not profiles
        assert all(x[1] == host for x in pool.map(auth.registrations, [tmp_path] * 3))
        pending = {}
        requests = []
        corrupt = [False]
        echo = []
        returning = [False]

        def browser(url):
            u = urlsplit(url)
            p = {key: v[0] for key, v in parse_qs(u.query).items()}
            pending.update(p)
            assert url.startswith(auth.AUTHORIZE + "?") and p["ext_agent_host_id"] == host
            assert p["client_id"] == ("oaiapp_test" if returning[0] else auth.DYNAMIC)
            assert ("agent_name_hint" in p) == (not returning[0])
            redirect = p["redirect_uri"]
            assert redirect.startswith("http://127.0.0.1:") and redirect.endswith("/auth/callback")
            fields = {"state": p["state"], "code": "test-auth-code"}
            if not returning[0]:
                fields["client_id"] = "oaiapp_test"
            echo.append(
                pool.submit(lambda: urlopen(redirect + "?" + urlencode(fields), timeout=4).read())
            )
            return True

        def fake(url, *, form=None, bearer=None):
            requests.append(url)
            if url == auth.JWKS:
                return keys
            assert (
                url == auth.TOKEN
                and form["client_id"] == "oaiapp_test"
                and form["resource"] == auth.RESOURCE
            )
            actual = (
                base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest())
                .decode()
                .rstrip("=")
            )
            assert (
                actual == pending["code_challenge"]
                and form["redirect_uri"] == pending["redirect_uri"]
            )
            return {
                **GRANT,
                "id_token": issue(
                    k,
                    form["client_id"],
                    pending["nonce"],
                    sub="wrong" if corrupt[0] else "teacher",
                    email="sample@example.invalid",
                    email_verified=True,
                ),
            }

        monkeypatch.setattr(auth, "read_json", fake)
        session = auth.login(config, host, cancel=threading.Event(), launch=browser)
        assert session.bearer() == "access-test" and session.label == "sample@example.invalid"
        _, host2, rows = auth.registrations(tmp_path)
        assert rows == [("oaiapp_test", "teacher", "sample@example.invalid")] and host2 == host
        returning[0] = True
        assert (
            auth.login(config, host, rows[0], cancel=threading.Event(), launch=browser).subject
            == "teacher"
        )
        corrupt[0] = True
        with pytest.raises(auth.PlanError, match="계정"):
            auth.login(config, host, rows[0], cancel=threading.Event(), launch=browser)
        assert auth.registrations(tmp_path)[2] == rows
        assert all(
            b"access-test" not in f.read_bytes() and b"refresh-test" not in f.read_bytes()
            for f in tmp_path.iterdir()
            if f.is_file()
        )
        assert all(f.result(timeout=5) for f in echo)


def test_cancelled_login_and_insufficient_grant(tmp_path):
    config, host, _ = auth.registrations(tmp_path)
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(auth.PlanError):
        auth.login(config, host, cancel=cancel, launch=lambda _: True)
    with pytest.raises(auth.PlanError):
        auth.check_grant({**GRANT, "scope": "openid email"})


def test_model_catalog_and_text_image_generation(monkeypatch):
    ses = auth.Session("c", "sub", "sample", GRANT)
    monkeypatch.setattr(
        plan,
        "read_json",
        lambda url, bearer: {
            "models": [
                {"slug": "gpt-6.2-sol", "display_name": "Sol", "visibility": "list"},
                {"slug": "hidden", "display_name": "hidden", "visibility": "hidden"},
            ]
        },
    )
    assert list(plan.models(ses)) == ["gpt-6.2-sol"]
    with pytest.raises(auth.PlanError):
        plan.PlanGenerator(ses, "hidden")
    captured = []

    def fake(req):
        assert (
            req.full_url == auth.RESOURCE + "/responses"
            and req.get_header("Authorization") == "Bearer access-test"
        )
        captured.append(json.loads(req.data))
        return io.BytesIO(
            b'data: {"type":"response.output_text.delta","delta":"{\\"score\\": 1}"}\n\ndata: {"type":"response.completed","response":{"status":"completed","model":"test-actual"}}\n\n'
        )

    monkeypatch.setattr(plan, "http", fake)
    gen = plan.PlanGenerator(ses, "gpt-6.2-sol")
    for image in (None, ("image/png", b"image-test")):
        result, meta = gen("chatgpt-plan", "test", {"source": "question"}, image)
        assert (
            result == {"score": 1}
            and meta["response_model"] == "test-actual"
            and meta["requested_model"] == gen.model
        )
        assert captured[-1]["store"] is False and captured[-1]["stream"] is True
        assert len(captured[-1]["input"][0]["content"]) == int(image is not None) + 1


@pytest.mark.parametrize(
    "lines",
    [
        b'data: {"type":"response.failed","response":{"error":{"code":"subscription_sharing_usage_limit_exceeded"}}}\n\n',
        b'data: {"type":"response.incomplete"}\n\n',
        b'data: {"type":"response.output_text.delta","delta":"{}"}\n\n',
        b'data: {"type":"error"}\n\n',
        b"data: not_json\n\n",
    ],
)
def test_partial_or_error_stream_never_becomes_a_grade(lines):
    with pytest.raises(auth.PlanError):
        plan.receive(io.BytesIO(lines))


@pytest.mark.parametrize(
    "end",
    [
        {"type": "response.refusal.delta", "delta": "Declined"},
        {"type": "response.refusal.done", "refusal": "Declined"},
        {
            "type": "response.completed",
            "response": {
                "status": "completed",
                "output": [{"content": [{"type": "refusal", "refusal": "Declined"}]}],
            },
        },
    ],
)
def test_refusal_after_output_text_is_never_accepted_as_a_completed_response(end):
    events = [{"type": "response.output_text.delta", "delta": "{}"}, end]
    stream = io.BytesIO("".join("data: " + json.dumps(e) + "\n\n" for e in events).encode())
    with pytest.raises(auth.PlanError, match="거절"):
        plan.receive(stream)


def test_rotation_and_account_session_isolation(monkeypatch):
    s = auth.Session("one", "sub1", "s1", GRANT)
    second = auth.Session("two", "sub2", "s2", {**GRANT, "access_token": "second"})
    s.expires = 0
    calls = []

    def change(url, form):
        calls.append(form.copy())
        return {**GRANT, "access_token": "updated", "refresh_token": "rotated"}

    monkeypatch.setattr(auth, "read_json", change)
    assert s.bearer() == "updated" and s.refresh == "rotated" and len(calls) == 1
    assert calls[0]["client_id"] == "one" and "scope" not in calls[0]
    assert second.bearer() == "second"


def test_revoked_refresh_cleared_but_network_error_preserves_session(monkeypatch):
    session = auth.Session("client", "teacher", "sample", GRANT)
    session.expires = 0

    def fail(code, status):
        def request(*a, **kw):
            raise auth.service_error(code, status)

        return request

    for code, status, retained in [
        ("temporarily_unavailable", 503, True),
        ("refresh_token_expired", 400, False),
    ]:
        monkeypatch.setattr(auth, "read_json", fail(code, status))
        with pytest.raises(auth.PlanError):
            session.bearer()
        assert bool(session.access) is retained and bool(session.refresh) is retained


def test_no_credentials_in_validation_errors():
    for k, v in [("access_token", "private\nvalue"), ("refresh_token", ["bogus"])]:
        with pytest.raises(auth.PlanError) as e:
            auth.check_grant({**GRANT, k: v})
        assert "private" not in str(e.value) and "bogus" not in str(e.value)


def test_revocation_is_pinned_and_temporary_outage_retried(monkeypatch):
    session = auth.Session("client", "teacher", "label", GRANT)
    monkeypatch.setattr(auth.time, "sleep", lambda sec: None)
    attempts = []

    def discovery(url):
        attempts.append(url)
        if len(attempts) == 1:
            raise auth.service_error("temporarily_unavailable", 503)
        return {"issuer": auth.ISSUER, "revocation_endpoint": auth.ISSUER + "/test-revoke"}

    monkeypatch.setattr(auth, "read_json", discovery)
    sent = []

    def transport(req):
        sent.append(req.full_url)
        return io.BytesIO()

    monkeypatch.setattr(auth, "http", transport)
    session.disconnect()
    assert attempts == [auth.DISCOVERY, auth.DISCOVERY] and sent == [auth.ISSUER + "/test-revoke"]
    monkeypatch.setattr(
        auth,
        "read_json",
        lambda _: {"issuer": auth.ISSUER, "revocation_endpoint": "https://other.invalid/token"},
    )
    with pytest.raises(auth.PlanError):
        auth.Session("c", "s", "l", GRANT).disconnect()
    assert len(sent) == 1


def test_duplicate_json_keys_in_subscription_responses_rejected(monkeypatch):
    session = auth.Session("c", "s", "label", GRANT)
    session.catalog = {"model": "M"}
    record = {"type": "response.output_text.delta", "delta": '{"score":1,"score":2}'}
    stream = (
        "data: " + json.dumps(record) + '\n\ndata: {"type":"response.completed","response":{}}\n\n'
    )
    monkeypatch.setattr(plan, "http", lambda _: io.BytesIO(stream.encode()))
    from nonsul_review.grading.providers import GeneratedFormatError

    with pytest.raises(GeneratedFormatError):
        plan.PlanGenerator(session, "model")("chatgpt-plan", "score", {})
