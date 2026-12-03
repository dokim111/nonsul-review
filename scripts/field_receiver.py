"""Receive one encrypted upload in a new GitHub-hosted job. Never emit input or keys."""

import argparse
import base64
import hashlib
import hmac
import io
import os
import re
import stat
import time
import zipfile
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from nacl.public import PrivateKey, PublicKey, SealedBox

BRANCH = "research/s8-policy-pilot-1203"
FILES = {
    "문제.md",
    "일반_고정배점.md",
    "후한_고정배점.md",
    "학생답안/SA01.md",
    "학생답안/SB02.md",
    "학생답안/SB03.md",
}
MAX_ARCHIVE = 262144
MAX_ENVELOPE = ((MAX_ARCHIVE + 48 + 2) // 3) * 4 + 2
PUBLIC = "recipient-public.bin"
SECRET = "recipient-private.bin"


def initialize(key_dir):
    key_dir.mkdir(mode=0o700)
    key = PrivateKey.generate()
    with open(key_dir / SECRET, "xb", opener=private_opener) as stream:
        stream.write(bytes(key))
    (key_dir / PUBLIC).write_bytes(bytes(key.public_key))


def private_opener(path, flags):
    return os.open(path, flags, 0o600)


class NoRedirect(HTTPRedirectHandler):
    """The authenticated request must terminate at the GitHub REST endpoint."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch_envelope(token, repo, run_id, attempt, *, maximum_wait=720, interval=6):
    if repo != "dokim111/nonsul-review" or not run_id.isdecimal() or attempt != "1":
        raise ValueError("unexpected job identity")
    opener = build_opener(NoRedirect())
    deadline = time.monotonic() + maximum_wait
    url = f"https://api.github.com/repos/{repo}/contents/experiments/field-envelope/{run_id}-{attempt}.txt"
    while (remaining := deadline - time.monotonic()) > 0:
        query = urlencode({"ref": BRANCH, "_t": time.time_ns()})
        request = Request(
            f"{url}?{query}",
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github.raw+json",
                "Cache-Control": "no-cache",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "nonsul-field-pilot",
            },
        )
        try:
            with opener.open(request, timeout=min(12, remaining)) as response:
                payload = response.read(MAX_ENVELOPE + 1)
            if len(payload) > MAX_ENVELOPE:
                raise ValueError("oversized envelope")
            return base64.b64decode(payload.strip(), validate=True)
        except HTTPError as exc:
            with exc:
                if exc.code not in {404, 500, 502, 503, 504}:
                    raise
        except (TimeoutError, URLError):
            pass
        time.sleep(min(interval, max(0, deadline - time.monotonic())))
    raise TimeoutError("encrypted input did not arrive")


def unpack(plaintext, expected_sha, dest):
    if len(plaintext) > MAX_ARCHIVE or not re.fullmatch(r"[a-f0-9]{64}", expected_sha):
        raise ValueError("invalid archive or digest")
    if not hmac.compare_digest(hashlib.sha256(plaintext).hexdigest(), expected_sha):
        raise ValueError("archive digest mismatch")
    with zipfile.ZipFile(io.BytesIO(plaintext)) as archive:
        entries = archive.infolist()
        if len(entries) != len(FILES) or {i.orig_filename for i in entries} != FILES:
            raise ValueError("unexpected archive members")
        if any(
            stat.S_IFMT(i.external_attr >> 16) not in (0, stat.S_IFREG) for i in entries
        ):
            raise ValueError("archive member must be a plain file")
        if sum(i.file_size for i in entries) > MAX_ARCHIVE:
            raise ValueError("uncompressed input too large")
        dest.mkdir(mode=0o700)
        (dest / "학생답안").mkdir(mode=0o700)
        for i in entries:
            # The six exact paths were checked above; read also validates ZIP CRC.
            content = archive.read(i)
            with open(dest / i.filename, "xb", opener=private_opener) as stream:
                stream.write(content)


WORKSPACES = {
    "01_general_jev.json",
    "02_generous_jev.json",
    "03_generous_gemini.json",
    "04_general_gemini.json",
}


def seal_workspaces(directory, result, public_key):
    """Only the intended local researcher can open these four GUI documents."""
    entries = list(directory.iterdir())
    if {path.name for path in entries} != WORKSPACES:
        raise ValueError("unexpected workspace inventory")
    if any(not stat.S_ISREG(path.lstat().st_mode) for path in entries):
        raise ValueError("unexpected workspace type")
    bundle = io.BytesIO()
    with zipfile.ZipFile(bundle, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(entries):
            archive.writestr(path.name, path.read_bytes())
    if not re.fullmatch(r"[a-f0-9]{64}", public_key):
        raise ValueError("invalid researcher public key")
    box = SealedBox(PublicKey(bytes.fromhex(public_key)))
    with open(result, "xb", opener=private_opener) as stream:
        stream.write(box.encrypt(bundle.getvalue()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["key", "receive", "seal"])
    args = parser.parse_args()
    os.umask(0o077)
    temp = Path(os.environ["RUNNER_TEMP"])
    key_dir = temp / "s8-session"
    try:
        if args.command == "key":
            initialize(key_dir)
        elif args.command == "seal":
            researcher = (
                Path("experiments/field-researcher.pub").read_text("ascii").strip()
            )
            seal_workspaces(
                temp / "s8-private",
                temp / "s8-results/workspaces.sealed",
                researcher,
            )
        else:
            expected_sha = (
                Path("experiments/field-input.sha256").read_text("ascii").strip()
            )
            envelope = fetch_envelope(
                os.environ["GITHUB_TOKEN"],
                os.environ["GITHUB_REPOSITORY"],
                os.environ["GITHUB_RUN_ID"],
                os.environ["GITHUB_RUN_ATTEMPT"],
            )
            private_path = key_dir / SECRET
            key = PrivateKey(private_path.read_bytes())
            private_path.unlink()
            unpack(SealedBox(key).decrypt(envelope), expected_sha, temp / "s8-input")
    except Exception as exc:  # noqa: BLE001
        # Never include remote error bodies, payloads, secret paths or exception text.
        print(f"Field input step stopped ({type(exc).__name__}).")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
