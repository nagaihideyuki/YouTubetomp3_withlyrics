#!/bin/sh
# Starts the app on macOS and Linux. The first run installs the Python packages.
# Later runs update them, because YouTube changes often and old yt-dlp versions stop working.
cd "$(dirname "$0")" || exit 1

if .venv/bin/python -m pip --version >/dev/null 2>&1; then
  echo "Checking for updates."
  .venv/bin/python -m pip install --quiet --disable-pip-version-check --retries 0 --timeout 10 \
    --upgrade -r requirements.txt || echo "Couldn't update the Python packages."
else
  for python in python3 python3.15 python3.14 python3.13 python3.12 python3.11 ""; do
    "$python" -c "import sys; sys.exit(sys.version_info < (3, 11))" 2>/dev/null && break
  done
  if [ -z "$python" ]; then
    echo "This app needs Python 3.11 or newer: https://www.python.org/downloads/"
    exit 1
  fi
  echo "Setting up. This takes about a minute."
  "$python" -m venv --clear .venv || exit 1
  if ! .venv/bin/python -m pip install --quiet --disable-pip-version-check -r requirements.txt; then
    echo "Couldn't install the Python packages. Check your internet connection, then start again."
    exit 1
  fi
fi

exec .venv/bin/python run.py "$@"
