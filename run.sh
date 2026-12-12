#!/usr/bin/env bash
# Shuffle Sync launcher for macOS / Linux
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -x .venv/bin/python ]; then
  echo "Setting up Shuffle Sync for the first time..."
  python3 -m venv .venv
  .venv/bin/pip install --upgrade pip --quiet
  .venv/bin/pip install -r requirements.txt --quiet
fi

exec .venv/bin/python start.py
