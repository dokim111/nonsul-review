"""Configure local first-party applications while preserving other user settings."""

import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

SERVER = "nonsul-grader"
GOOGLE_DOWNLOAD = "https://antigravity.google/download"
CLAUDE_DOWNLOAD = "https://claude.com/download"
MANIFEST_ROOT = "https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests/"
MAX_DOWNLOAD = 450_000_000


def claude_config_path():
    filename = "claude_desktop_config.json"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/Claude" / filename
    if sys.platform == "win32" and os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / "Claude" / filename
    raise ValueError("Claude Desktop 로컬 연결은 Mac과 Windows를 지원합니다.")


def claude_server_entry():
    exe = Path(sys.executable)
    if not getattr(sys, "frozen", False):
        # Keep the virtual environment path (resolving its symlink can select another Python).
        return {"command": str(exe.absolute()), "args": ["-m", "nonsul_review.grading.claude_host"]}
    if "AppTranslocation" in exe.parts:
        raise ValueError("채점실을 응용 프로그램 폴더에 옮기고 다시 열어 주세요.")
    companion = exe.with_name(
        "nonsul-claude-mcp.exe" if sys.platform == "win32" else "nonsul-claude-mcp"
    )
    if not companion.is_file():
        raise ValueError("배포 ZIP 전체를 풀어 채점실과 Claude 연결 프로그램을 함께 보관하세요.")
    return {"command": str(companion), "args": []}


def read_claude_config(path):
    def unique_pairs(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("같은 이름의 설정 항목이 중복되어 있습니다.")
        return obj

    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None, {}
    data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_pairs)
    if not isinstance(data, dict) or not isinstance(data.get("mcpServers", {}), dict):
        raise ValueError("Claude Desktop 설정의 mcpServers 형식을 확인하세요.")
    return raw, data


def install_claude_server(path, entry, *, previous):
    """Return the private backup, if needed. Compare against the exact consented version."""
    raw, data = read_claude_config(path)
    servers = data.setdefault("mcpServers", {})
    if servers.get(SERVER) == entry:
        return None
    if raw != previous:
        raise ValueError("Claude 설정이 변경되었습니다. 현재 설정을 보고 다시 연결하세요.")
    path.parent.mkdir(parents=True, exist_ok=True)
    backup = None
    if raw is not None:
        with tempfile.NamedTemporaryFile(
            dir=path.parent, prefix=path.name + ".", suffix=".bak", delete=False
        ) as f:
            backup = Path(f.name)
            f.write(raw)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".nonsul-", delete=False) as f:
        staged = Path(f.name)
    try:
        servers[SERVER] = entry
        staged.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if read_claude_config(path)[0] != raw:
            raise ValueError("Claude 설정이 변경되었습니다. 다시 연결하세요.")
        os.replace(staged, path)
    finally:
        staged.unlink(missing_ok=True)
    return backup


def open_claude_desktop():
    if sys.platform == "darwin":
        subprocess.run(
            ["/usr/bin/open", "-a", "Claude"], check=True, timeout=12, capture_output=True
        )
    elif sys.platform == "win32":
        os.startfile("claude://")
    else:
        raise ValueError("Mac 또는 Windows에서 공식 Claude Desktop을 실행하세요.")


def agy_target():
    machine = platform.machine().lower()
    arch = {"aarch64": "arm64", "arm64": "arm64", "x86_64": "amd64", "amd64": "amd64"}.get(machine)
    if not arch:
        raise ValueError("이 프로세서에 맞는 Google CLI를 공식 다운로드에서 확인하세요.")
    if sys.platform == "darwin":
        return "darwin_" + arch, Path.home() / ".local/bin/agy"
    if sys.platform == "win32" and os.environ.get("LOCALAPPDATA"):
        return "windows_" + arch, Path(os.environ["LOCALAPPDATA"]) / "agy/bin/agy.exe"
    raise ValueError("앱 내 Google CLI 설치는 Mac과 Windows를 지원합니다.")


def _copy_bounded(reader, writer, limit, digest=None):
    size = 0
    for chunk in iter(lambda: reader.read(1 << 20), b""):
        size += len(chunk)
        if size > limit:
            raise ValueError("Google 설치 파일의 크기를 확인할 수 없습니다.")
        if digest:
            digest.update(chunk)
        writer.write(chunk)
    return size


def _official_open(url):
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None

    return urllib.request.build_opener(NoRedirect()).open(url, timeout=60)


def install_google_cli(target=None, fetch=_official_open):
    """Verify Google's published SHA-512 and install one executable without a shell."""
    kind, path = target if target else agy_target()
    if kind not in {"darwin_amd64", "darwin_arm64", "windows_amd64", "windows_arm64"}:
        raise ValueError("지원하지 않는 Google CLI 설치 대상입니다.")
    if path.exists() or path.is_symlink():
        raise ValueError("이미 설치된 Google CLI가 있습니다. 로그인·모델 조회를 눌러 주세요.")
    with fetch(MANIFEST_ROOT + kind + ".json") as response:
        manifest = response.read(32769)
    if len(manifest) > 32768:
        raise ValueError("Google 설치 목록이 너무 큽니다.")
    release = json.loads(manifest)
    url = urlsplit(release["url"])
    mac = kind.startswith("darwin")
    if (
        url.scheme != "https"
        or url.netloc != "storage.googleapis.com"
        or not url.path.startswith("/antigravity-public/antigravity-cli/")
        or not url.path.endswith(".tar.gz" if mac else ".exe")
        or not re.fullmatch(r"[0-9a-fA-F]{128}", release["sha512"])
    ):
        raise ValueError("공식 Google CLI 설치 파일의 주소와 검증 값을 확인할 수 없습니다.")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        payload = Path(temp) / "release"
        digest = hashlib.sha512()
        with fetch(release["url"]) as src, payload.open("xb") as f:
            _copy_bounded(src, f, MAX_DOWNLOAD, digest)
        if digest.hexdigest() != release["sha512"].lower():
            raise ValueError("Google CLI 파일의 SHA-512가 공식 배포 값과 다릅니다.")
        candidate = payload
        if mac:
            candidate = Path(temp) / "agy"
            with tarfile.open(payload, "r|gz") as tar:
                for member in tar:
                    if member.name not in {"antigravity", "./antigravity"}:
                        continue
                    if not member.isfile() or not 0 < member.size <= 800_000_000:
                        raise ValueError("Google CLI 압축 형식을 확인할 수 없습니다.")
                    with tar.extractfile(member) as binary, candidate.open("xb") as out:
                        _copy_bounded(binary, out, 800_000_000)
                    break
                else:
                    raise ValueError("압축파일에서 공식 Google CLI를 찾지 못했습니다.")
        with candidate.open("rb") as f:
            magic = f.read(4)
        if (
            mac
            and magic.hex()
            not in {"feedfacf", "cffaedfe", "cafebabe", "bebafeca", "cafebabf", "bfbafeca"}
        ) or (not mac and magic[:2] != b"MZ"):
            raise ValueError("이 운영체제용 Google CLI 실행 파일을 확인하지 못했습니다.")
        candidate.chmod(0o755)
        os.link(candidate, path)
    return path
