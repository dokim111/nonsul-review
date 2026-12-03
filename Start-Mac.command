#!/bin/bash
set -e
cd "$(dirname "$0")/desktop"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
for tool in node npm python3; do
  if ! command -v "$tool" >/dev/null; then echo "먼저 $tool 을 설치하세요. desktop/README.md를 참고하세요."; read -r -p "Enter를 눌러 닫기"; exit 1; fi
done
node -e 'const [major, minor] = process.versions.node.split(".").map(Number); if (major < 22 || (major === 22 && minor < 12)) throw Error("Node.js 22.12 이상이 필요합니다.")'
python3 -c 'import sys; assert sys.version_info >= (3,10), "Python 3.10 이상이 필요합니다."'
if [[ ! -f .runtime/ready || package-lock.json -nt .runtime/ready || setup.mjs -nt .runtime/ready || ! -d node_modules/electron/dist ]]; then
  npm ci
  node node_modules/electron/install.js
  mkdir -p .runtime
  touch .runtime/ready
fi
exec npm start
