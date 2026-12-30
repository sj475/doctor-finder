#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 was not found. Install Python 3, then run this script again." >&2
  exit 1
fi
echo "Starting Doctor Finder at http://127.0.0.1:8000/"
echo "Keep this terminal open. Press Ctrl+C to stop."
exec python3 -m http.server 8000 --bind 127.0.0.1
