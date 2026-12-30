#!/usr/bin/env bash
set -euo pipefail

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
api_dir="$(cd -- "$script_dir/.." && pwd)"
repo_root="$(git -C "$api_dir" rev-parse --show-toplevel)"

cd "$api_dir"
python -m py_compile app/services/readiness.py tests/test_readiness_diagnostics.py
python -m compileall -q app
python -m pytest -q tests/test_readiness_diagnostics.py
git -C "$repo_root" diff --check HEAD
