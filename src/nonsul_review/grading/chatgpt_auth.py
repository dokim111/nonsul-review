"""OpenAI public-client OAuth for this desktop application. Tokens live only in memory."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import time
import uuid
import webbrowser
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Lock
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import jwt

ISSUER = "https://auth.openai.com"
AUTHORIZE = ISSUER + "/api/accounts/authorize"
TOKEN = ISSUER + "/api/accounts/oauth/token"
RESOURCE = "https://api.openai.com/v1"
JWKS = ISSUER + "/.well-known/jwks.json"
DISCOVERY = ISSUER + "/.well-known/openid-configuration"
DIRECT = "chatgpt.tokens.use.direct"
SCOPES = "openid profile email offline_access resource.invoke " + DIRECT
DYNAMIC = "dynamic_agent_client"
APP_NAME = "Nonsul Grading Desk"


class PlanError(ValueError):
    """Safe for display, without tokens, raw server messages, request bodies or student text."""

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        self.code, self.status = code, status


class RetryRegistration(PlanError):
    def __init__(self, client):
        super().__init__("인증 코드가 만료되었습니다. 같은 창에서 다시 연결하세요.")
        self.client = client


class ConsentNeeded(PlanError):
    def __init__(self, client):
        super().__init__(
            "계정 등록을 확인했습니다. 구독 권한을 허용하려면 ‘구독 권한 다시 승인’을 누르세요."
        )
        self.client = client


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def service_error(code, status):
    messages = {
        "access_denied": "사용자가 연결을 취소했습니다.",
        "invalid_grant": "인증이 만료되었습니다. 계정을 다시 연결하세요.",
        "subscription_sharing_usage_limit_exceeded": "ChatGPT 구독 사용 한도에 도달했습니다. ChatGPT 사용량을 확인하세요.",
        "subscription_sharing_unsupported_capability": "이 계정 모델은 요청한 입력 또는 기능을 지원하지 않습니다.",
        "subscription_sharing_user_not_eligible": "이 사용자 또는 워크스페이스에는 구독 사용 권한이 없습니다.",
        "subscription_sharing_usage_unavailable": "구독 사용량을 확인할 수 없습니다. 잠시 후 다시 시도하세요.",
    }
    code = code if isinstance(code, str) else None
    return PlanError(
        messages.get(code, f"ChatGPT 요청에 실패했습니다 (상태 {status})."),
        code=code,
        status=status,
    )


def http(req):
    try:
        return build_opener(NoRedirect()).open(req, timeout=90)
    except HTTPError as error:
        with error:
            try:
                body = json.loads(error.read(16384))
                detail = body.get("error")
                code = detail.get("code") if isinstance(detail, dict) else detail
            except (ValueError, TypeError, AttributeError):
                code = None
        raise service_error(code if isinstance(code, str) else None, error.code) from None
    except (OSError, URLError):
        raise PlanError("ChatGPT 서버에 연결할 수 없습니다.", status=503) from None


def read_json(url, *, form=None, bearer=None):
    headers = {"Accept": "application/json"}
    if form is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    if bearer:
        headers["Authorization"] = "Bearer " + bearer
    req = Request(url, data=urlencode(form).encode() if form is not None else None, headers=headers)
    with http(req) as reply:
        try:
            value = json.loads(reply.read(2_000_001))
        except (ValueError, OSError):
            raise PlanError("ChatGPT 서버 응답 형식을 확인할 수 없습니다.") from None
    if not isinstance(value, dict):
        raise PlanError("ChatGPT 서버 응답이 올바르지 않습니다.")
    return value


def registrations(directory=None):
    folder = Path(directory or Path.home() / ".nonsul-review" / "chatgpt")
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = folder / "registrations.sqlite"
    # This store is transactional across app instances. Never store bearer credentials here.
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    os.close(fd)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS host (id INTEGER PRIMARY KEY, value TEXT NOT NULL)")
        db.execute("INSERT OR IGNORE INTO host VALUES (1, ?)", ("urn:uuid:" + str(uuid.uuid4()),))
        db.execute(
            "CREATE TABLE IF NOT EXISTS profiles (client TEXT PRIMARY KEY, sub TEXT NOT NULL, label TEXT NOT NULL)"
        )
        host = db.execute("SELECT value FROM host WHERE id=1").fetchone()[0]
        profiles = db.execute(
            "SELECT client,sub,label FROM profiles ORDER BY label,client"
        ).fetchall()
    return path, host, profiles


def remember(path, client, sub, label):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("INSERT OR IGNORE INTO profiles VALUES (?,?,?)", (client, sub, label))
        row = db.execute("SELECT sub FROM profiles WHERE client=?", (client,)).fetchone()
        if row != (sub,):
            raise PlanError("등록된 계정과 인증한 계정이 일치하지 않습니다.")
        db.execute("UPDATE profiles SET label=? WHERE client=?", (label, client))


def identity(token, client, nonce, keys):
    try:
        header = jwt.get_unverified_header(token)
        kid = header["kid"]
        if header.get("alg") != "RS256" or not isinstance(kid, str) or not kid:
            raise ValueError
        matched = [
            j
            for j in keys["keys"]
            if j.get("kid") == kid
            and j.get("kty") == "RSA"
            and j.get("alg", "RS256") == "RS256"
            and j.get("use", "sig") == "sig"
        ]
        if len(matched) != 1:
            raise ValueError
        key = jwt.PyJWK.from_dict(matched[0], algorithm="RS256").key
        claims = jwt.decode(
            token,
            key,
            algorithms=["RS256"],
            issuer=ISSUER,
            audience=client,
            options={"require": ["iss", "aud", "exp", "sub", "nonce", "iat"]},
        )
        audience = claims["aud"]
        if ((isinstance(audience, list) and len(audience) > 1) or "azp" in claims) and claims.get(
            "azp"
        ) != client:
            raise ValueError
        if (
            not claims["sub"]
            or not isinstance(claims["sub"], str)
            or not hmac.compare_digest(claims["nonce"], nonce)
        ):
            raise ValueError
        return claims
    except (jwt.PyJWTError, KeyError, ValueError, TypeError, AttributeError):
        raise PlanError("ChatGPT 로그인 응답의 서명 또는 계정 정보를 확인할 수 없습니다.") from None


def check_grant(data, previous=None):
    scope = data.get("scope", previous)
    if not isinstance(scope, str) or DIRECT not in set(scope.split()):
        raise PlanError("구독 모델 호출 권한이 승인되지 않았습니다.")
    if (
        str(data.get("token_type", "")).lower() != "bearer"
        or not isinstance(data.get("access_token"), str)
        or not re.fullmatch(r"[!-~]+", data["access_token"])
        or (
            "refresh_token" in data
            and (
                not isinstance(data["refresh_token"], str)
                or not re.fullmatch(r"[!-~]+", data["refresh_token"])
            )
        )
    ):
        raise PlanError("유효한 ChatGPT 구독 인증이 필요합니다.")
    ttl = data.get("expires_in")
    if type(ttl) is not int or not 0 < ttl <= 31_536_000:
        raise PlanError("구독 인증 만료 시각이 올바르지 않습니다.")
    return scope, time.monotonic() + ttl


class Session:
    def __init__(self, client, subject, label, data):
        self.scope, self.expires = check_grant(data)
        self.client, self.subject, self.label = client, subject, label
        self.access = data["access_token"]
        self.refresh = data.get("refresh_token")
        self.lock = Lock()
        self.catalog = {}

    def clear(self):
        self.access = self.refresh = None
        self.catalog = {}

    def bearer(self):
        with self.lock:
            if not self.access:
                raise PlanError("이 계정은 연결이 해제되었습니다.")
            if time.monotonic() + 30 >= self.expires:
                if not self.refresh:
                    raise PlanError("로그인이 만료되었습니다. 다시 연결하세요.")
                try:
                    data = read_json(
                        TOKEN,
                        form={
                            "grant_type": "refresh_token",
                            "client_id": self.client,
                            "resource": RESOURCE,
                            "refresh_token": self.refresh,
                        },
                    )
                    self.scope, self.expires = check_grant(data, self.scope)
                except PlanError as exc:
                    if exc.code in {
                        "invalid_grant",
                        "invalid_refresh_token",
                        "token_expired",
                        "refresh_token_expired",
                        "refresh_token_invalidated",
                        "refresh_token_reused",
                    }:
                        self.clear()
                    raise
                self.access = data["access_token"]
                self.refresh = data.get("refresh_token") or self.refresh
            return self.access

    def disconnect(self):
        with self.lock:
            token = self.refresh
            self.clear()
        if not token:
            return
        for attempt in range(2):
            try:
                self._revoke(token)
                return
            except PlanError as exc:
                if attempt == 0 and isinstance(exc.status, int) and exc.status >= 500:
                    time.sleep(0.35)
                    continue
                raise PlanError(
                    "현재 앱에서 해제했습니다. 원격 해제 여부는 ChatGPT 설정에서 확인하세요."
                ) from None

    def _revoke(self, token):
        meta = read_json(DISCOVERY)
        endpoint = meta.get("revocation_endpoint", "")
        parts = urlsplit(endpoint)
        if (
            meta.get("issuer") != ISSUER
            or parts.scheme != "https"
            or parts.netloc != "auth.openai.com"
            or not parts.path.startswith("/")
            or parts.query
            or parts.fragment
        ):
            raise PlanError(
                "현재 장치에서 연결을 해제했습니다. 원격 해제 확인은 ChatGPT 설정에서 할 수 있습니다."
            )
        req = Request(
            endpoint,
            data=urlencode(
                {"token": token, "token_type_hint": "refresh_token", "client_id": self.client}
            ).encode(),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        with http(req) as reply:
            reply.read(64)


def callback_listener(state, result):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def setup(self):
            super().setup()
            self.connection.settimeout(2)

        def do_GET(self):
            parsed = urlsplit(self.path)
            try:
                query = parse_qs(parsed.query, max_num_fields=16)
            except ValueError:
                query = {}
            valid = (
                self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"
                and parsed.path == "/auth/callback"
                and not parsed.netloc
                and all(len(v) == 1 for v in query.values())
                and query.get("state") == [state]
            )
            if valid:
                result.update({k: v[0] for k, v in query.items()})
            self.send_response(200 if valid else 400)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(
                ("채점실로 돌아가세요." if valid else "유효하지 않은 연결 요청입니다.").encode()
            )

    class Listener(HTTPServer):
        # Interrupted browser connections may close while our reply is being written.
        def handle_error(self, request, client_address):
            pass

    return Listener(("127.0.0.1", 0), Handler)


def login(
    config,
    host,
    profile=None,
    *,
    cancel,
    launch=webbrowser.open,
    pending_client=None,
    prompt_consent=False,
):
    client = profile[0] if profile else (pending_client or DYNAMIC)
    state, nonce, verifier = (secrets.token_urlsafe(40) for _ in range(3))
    result = {}
    with callback_listener(state, result) as listener:
        redirect = f"http://127.0.0.1:{listener.server_port}/auth/callback"
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .decode()
            .rstrip("=")
        )
        params = {
            "client_id": client,
            "ext_agent_host_id": host,
            "response_type": "code",
            "redirect_uri": redirect,
            "scope": SCOPES,
            "resource": RESOURCE,
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        if prompt_consent and profile:
            params["prompt"] = "consent"
        if client == DYNAMIC:
            params["agent_name_hint"] = APP_NAME
        if not launch(AUTHORIZE + "?" + urlencode(params)):
            raise PlanError("기본 브라우저를 열 수 없습니다.")
        listener.timeout = 0.3
        deadline = time.monotonic() + 180
        while not result and not cancel.is_set() and time.monotonic() < deadline:
            listener.handle_request()
    if cancel.is_set() or not result:
        raise PlanError("로그인이 취소되었거나 대기 시간이 끝났습니다.")
    if result.get("error"):
        raise service_error(result["error"], "OAuth")
    issued = result.get("client_id", client)
    if (
        not re.fullmatch(r"[A-Za-z0-9_.-]{1,255}", issued)
        or issued == DYNAMIC
        or (client != DYNAMIC and issued != client)
        or not result.get("code")
    ):
        raise PlanError("이 계정의 앱 등록 완료를 확인할 수 없습니다.")
    try:
        data = read_json(
            TOKEN,
            form={
                "grant_type": "authorization_code",
                "client_id": issued,
                "code": result["code"],
                "code_verifier": verifier,
                "redirect_uri": redirect,
                "resource": RESOURCE,
            },
        )
    except PlanError as exc:
        if exc.code == "invalid_grant":
            raise RetryRegistration(issued) from None
        raise
    claims = identity(data.get("id_token", ""), issued, nonce, read_json(JWKS))
    if profile and claims["sub"] != profile[1]:
        raise PlanError("기존에 선택한 계정과 현재 계정이 다릅니다.")
    label = claims.get("email") if claims.get("email_verified") is True else None
    label = label if isinstance(label, str) and label else "ChatGPT 계정"
    remember(config, issued, claims["sub"], label)
    if DIRECT not in str(data.get("scope", "")).split():
        raise ConsentNeeded(issued)
    return Session(issued, claims["sub"], label, data)
