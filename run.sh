#!/usr/bin/env bash
# 本地/内网一键启动：./run.sh  （端口可用 PORT=8080 ./run.sh 覆盖）
set -euo pipefail
cd "$(dirname "$0")"
export PATH="/opt/homebrew/opt/postgresql@17/bin:/opt/homebrew/bin:$PATH"

[[ -x .venv/bin/python ]] || python3 -m venv .venv
.venv/bin/pip install -q -r backend/requirements.txt -i "${PIP_INDEX_URL:-https://pypi.tuna.tsinghua.edu.cn/simple}"
[[ -f .env ]] || cp .env.example .env

# 若配置了本机 PostgreSQL 且未启动，自动拉起 brew services 或 pg_ctl
if grep -Eq '^DATABASE_URL=postgresql.*(127\.0\.0\.1|localhost)' .env && command -v pg_isready >/dev/null 2>&1; then
  if ! pg_isready -q -h 127.0.0.1 -p 5432; then
    echo "启动本机 PostgreSQL..."
    /opt/homebrew/bin/brew services start postgresql@17 >/dev/null 2>&1 || true
    for _ in {1..15}; do pg_isready -q -h 127.0.0.1 -p 5432 && break; sleep 1; done
  fi
fi

cd backend
exec ../.venv/bin/uvicorn app.main:app --host "${HOST:-0.0.0.0}" --port "${PORT:-8000}" --workers 1
