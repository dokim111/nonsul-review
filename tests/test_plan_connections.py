"""Local host configuration, verified download and conflicting updates."""

import hashlib
import io
import json
import tarfile
from pathlib import Path

import pytest

from nonsul_review.grading import plan_connections as configure


def test_config_preserves_other_settings_and_backs_up_only_once(tmp_path):
    p = tmp_path / "Claude" / "claude_desktop_config.json"
    entry = {"command": "/apps/채점실/nonsul-claude-mcp", "args": []}
    p.parent.mkdir()
    original = b'{"preferences":{"language":"ko"},"mcpServers":{"existing":{"command":"example"}}}'
    p.write_bytes(original)
    backup = configure.install_claude_server(p, entry, previous=original)
    assert backup.read_bytes() == original
    assert json.loads(p.read_bytes()) == {
        "preferences": {"language": "ko"},
        "mcpServers": {"existing": {"command": "example"}, "nonsul-grader": entry},
    }
    assert configure.install_claude_server(p, entry, previous=p.read_bytes()) is None
    assert list(p.parent.glob("*.bak")) == [backup]


def test_refuses_broken_config_or_overwriting_concurrent_changes(tmp_path):
    p = tmp_path / "settings.json"
    entry = {"command": "sample", "args": []}
    p.write_bytes(b"invalid json")
    with pytest.raises(ValueError):
        configure.install_claude_server(p, entry, previous=None)
    assert p.read_bytes() == b"invalid json"
    p.write_bytes(b'{"mcpServers":[]}')
    with pytest.raises(ValueError):
        configure.install_claude_server(p, entry, previous=p.read_bytes())
    p.write_bytes(b'{"after":"teacher change"}')
    with pytest.raises(ValueError, match="변경"):
        configure.install_claude_server(p, entry, previous=b"{}")
    assert p.read_bytes() == b'{"after":"teacher change"}'


def test_first_config_and_source_command(tmp_path, monkeypatch):
    p = tmp_path / "Claude" / "test.json"
    monkeypatch.delattr(configure.sys, "frozen", raising=False)
    entry = configure.claude_server_entry()
    assert Path(entry["command"]).is_absolute()
    assert entry["args"] == ["-m", "nonsul_review.grading.claude_host"]
    assert configure.install_claude_server(p, entry, previous=None) is None
    assert json.loads(p.read_bytes())["mcpServers"]["nonsul-grader"] == entry


def google_fixture(mac, bad_hash=False, url=None):
    payload = b"MZ\x90\x00" + b"fake-windows"
    if mac:
        b = io.BytesIO()
        with tarfile.open(fileobj=b, mode="w:gz") as tf:
            body = b"\xcf\xfa\xed\xfe" + b"fake-mac"
            item = tarfile.TarInfo("antigravity")
            item.size = len(body)
            tf.addfile(item, io.BytesIO(body))
        payload = b.getvalue()
    url = url or (
        "https://storage.googleapis.com/antigravity-public/antigravity-cli/test/google."
        + ("tar.gz" if mac else "exe")
    )
    checksum = "0" * 128 if bad_hash else hashlib.sha512(payload).hexdigest()

    def get(target):
        return io.BytesIO(
            payload if target == url else json.dumps({"url": url, "sha512": checksum}).encode()
        )

    return get


@pytest.mark.parametrize("kind", ["darwin_arm64", "windows_amd64"])
def test_google_installs_verified_executable_without_replacing_existing(tmp_path, kind):
    mac = kind.startswith("darwin")
    path = tmp_path / "bin" / ("agy" if mac else "agy.exe")
    assert configure.install_google_cli((kind, path), google_fixture(mac)) == path
    expected = b"\xcf\xfa\xed\xfefake-mac" if mac else b"MZ\x90\x00fake-windows"
    assert path.read_bytes() == expected
    with pytest.raises(ValueError, match="이미"):
        configure.install_google_cli((kind, path), google_fixture(mac))
    assert path.read_bytes() == expected


def test_google_installer_rejects_mismatch_and_untrusted_manifest(tmp_path):
    target = ("windows_amd64", tmp_path / "agy.exe")
    for get in (
        google_fixture(False, True),
        google_fixture(False, url="https://unverified.example/download.exe"),
    ):
        with pytest.raises(ValueError):
            configure.install_google_cli(target, get)
        assert not target[1].exists()
