#!/usr/bin/env bash
set -euo pipefail

echo "Setting up $(basename $(pwd))..."

if ! command -v python3 &>/dev/null; then
  echo "ERROR: python3 not found" && exit 1
fi

if command -v uv &>/dev/null; then
  uv venv .venv
  if [ -f requirements.txt ]; then
    uv pip install -r requirements.txt --quiet
  elif [ -f pyproject.toml ]; then
    uv pip install -e . --quiet
  fi
else
  python3 -m venv .venv
  source .venv/bin/activate
  if [ -f requirements.txt ]; then
    pip install -r requirements.txt --quiet
  elif [ -f pyproject.toml ]; then
    pip install -e . --quiet
  fi
fi

if [ -f .env ]; then
  export $(grep -v '^#' .env | xargs)
  echo "✓ .env loaded"
fi

echo "✓ Environment ready"
echo "  Python: $(which python3)"
echo "  Run: source .venv/bin/activate"
