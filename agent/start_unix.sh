#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3.10+ is required. Install Python and try again."
  exit 1
fi
if [ ! -x ".venv/bin/python" ]; then
  python3 -m venv .venv
fi
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt
printf '\nEnter the HTTPS backend URL from your Render service.\nExample: https://your-backend.onrender.com\nBackend URL: '
read -r KD_SERVER
if [ -z "$KD_SERVER" ]; then
  echo "Backend URL is required."
  exit 1
fi
exec .venv/bin/python kd_agent.py --server "$KD_SERVER"
