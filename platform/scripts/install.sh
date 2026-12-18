#!/bin/sh

set -eu

# Use the first Python 3.11+ interpreter found, preferring explicit versions.
PYTHON_BIN=""
for candidate in python3.12 python3.11 python3.13 python3.14 python3; do
  if command -v "$candidate" >/dev/null 2>&1 &&
    "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1; then
    PYTHON_BIN=$candidate
    break
  fi
done
if [ -z "$PYTHON_BIN" ]; then
  echo "Python 3.11 or newer is required." >&2
  exit 1
fi

if ! command -v pnpm >/dev/null 2>&1; then
  echo "pnpm is required to install the frontend (https://pnpm.io/installation)." >&2
  exit 1
fi

echo "Installing frontend dependencies..."
pnpm --dir client install --frozen-lockfile

echo "Installing backend dependencies with $PYTHON_BIN..."
"$PYTHON_BIN" -m venv .venv
.venv/bin/python -m pip install -e 'server[dev]'

echo "Installation complete."
