#!/bin/bash
# Finder launcher for the public source archive. Compatible with macOS Bash 3.2.
set -eu
umask 077

show_error() {
    printf '\n%s\n' "$1" >&2
    if [ "$(uname -s)" = Darwin ]; then
        /usr/bin/osascript - "$1" <<'APPLESCRIPT' >/dev/null 2>&1 || true
on run argv
    display alert "서술형 채점실" message (item 1 of argv) as warning
end run
APPLESCRIPT
    fi
}

project_dir="$(cd -- "$(dirname -- "$0")" && pwd -P)"
if [ ! -f "$project_dir/src/nonsul_review/grading/app.py" ]; then
    show_error 'GitHub에서 받은 ZIP의 압축을 모두 풀고, src 폴더와 같은 위치에 있는 채점실 열기.command를 여세요.'
    exit 1
fi

python_path=''
for candidate in \
    "$project_dir/.venv/bin/python" \
    /Library/Frameworks/Python.framework/Versions/Current/bin/python3 \
    /opt/homebrew/bin/python3 /usr/local/bin/python3 \
    "$HOME/miniforge3/bin/python3" "$HOME/miniconda3/bin/python3" "$HOME/anaconda3/bin/python3" \
    /opt/miniforge3/bin/python3 /opt/miniconda3/bin/python3 /opt/anaconda3/bin/python3 \
    "$(command -v python3 || true)" \
    /Library/Frameworks/Python.framework/Versions/3.*/bin/python3
do
    [ -x "$candidate" ] || continue
    # Apple's shim can prompt for developer tools when a full Python is absent.
    if [ "$candidate" = /usr/bin/python3 ] && [ "$(uname -s)" = Darwin ]; then
        /usr/bin/xcode-select -p >/dev/null 2>&1 || continue
    fi
    if "$candidate" -I -c 'import sys, tkinter, venv; tkinter.Tcl(); sys.exit(sys.version_info < (3, 10))' >/dev/null 2>&1; then
        python_path="$candidate"
        break
    fi
done

if [ -z "$python_path" ]; then
    show_error '화면을 열 수 있는 Python 3.10 이상과 Tk가 필요합니다. python.org/downloads/macos에서 macOS용 Python을 설치하고 이 파일을 다시 여세요.'
    exit 1
fi

if ! "$python_path" -I - "$project_dir" <<'PYTHON'
import fcntl
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import sysconfig
import venv

root = Path(sys.argv[1])
digest = hashlib.sha256()
for value in (str(Path(sys.base_prefix).resolve()), sys.version, sysconfig.get_platform()):
    digest.update(value.encode() + b"\0")
package = root / "src" / "nonsul_review"
files = [root / "pyproject.toml", *(p for p in package.rglob("*")
         if p.is_file() and p.suffix in {".py", ".txt", ".json", ".md"})]
for path in sorted(files):
    digest.update(path.relative_to(root).as_posix().encode() + b"\0")
    digest.update(path.read_bytes() + b"\0")

cache = Path.home() / "Library" / "Caches" / "org.nonsulreview.public-grader"
cache.mkdir(parents=True, exist_ok=True)
key = digest.hexdigest()
envdir = cache / key
python = envdir / "bin" / "python"
ready = envdir / "installed"
with (cache / (key + ".lock")).open("a") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    if not (ready.exists() and python.is_file()):
        print("이 버전의 채점실을 준비합니다. 처음에는 인터넷 연결이 필요합니다.", flush=True)
        venv.EnvBuilder(with_pip=True, clear=True).create(envdir)
        subprocess.run([str(python), "-I", "-m", "pip", "--disable-pip-version-check",
                        "install", "--no-input", str(root)], check=True)
        subprocess.run([str(python), "-I", "-c",
                        "import tkinter, nonsul_review.grading.app"], check=True)
        ready.touch()

os.execv(str(python), [str(python), "-I", "-m", "nonsul_review.grading.app"])
PYTHON
then
    show_error '채점실을 열지 못했습니다. 처음 설치하는 경우 인터넷 연결과 저장 공간을 확인한 뒤 다시 여세요. 자세한 오류는 이 창의 마지막 줄에 표시됩니다.'
    exit 1
fi
