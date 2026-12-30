#!/bin/zsh
set -e
cd "$(dirname "$0")"
echo '启动独立演示站。请保持本窗口打开，关闭演示站会清除本次演示数据。'
exec .venv/bin/python -B backend/demo_server.py --lan --open
