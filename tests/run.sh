#!/usr/bin/env bash
# Run every test inside the nix shell: tests/run.py with the shell's Blender, Node.js and glTF validator. Its steps
# come from the test inventory (tests/suites.json), the same as `nix flake check ./nix`: the pure-Python tests, each
# headless Blender suite (tests/blender_*.py) and the listed scripts (tests/kz3_cli.sh).
#   nix develop ./nix -c tests/run.sh [OUT_FOLDER] [SUITE ...]    # OUT_FOLDER keeps every output and log
#   nix develop ./nix -c tests/run.sh --list                     # the step names
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ $# -gt 0 && $1 != -* ]]; then
  out=$1
  shift
  set -- --out "$out" "$@"
fi
exec python3 tests/run.py "$@"
