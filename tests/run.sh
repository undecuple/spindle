#!/usr/bin/env bash
# Run every test: the pure-Python tests, then each headless Blender suite (tests/blender_*.py: the core round trip,
# the shared tools and each title's readers), the same set `nix flake check ./nix` runs.
# Inside the nix shell: nix develop ./nix -c tests/run.sh [OUT_FOLDER]
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root"
python3 -W error::ResourceWarning -m unittest discover -s tests
out=${1:-$(mktemp -d)}
[[ -n ${1:-} ]] || trap 'rm -rf "$out"' EXIT
mkdir -p "$out"
status=0
for suite in tests/blender_*.py; do
  name=$(basename "$suite" .py); name=${name#blender_}
  rc=0
  blender -b --factory-startup --python-exit-code 1 -P "$suite" -- "$out/$name" >"$out/$name.log" 2>&1 || rc=$?
  grep -v -E '^(Read prefs|Blender quit|$)' "$out/$name.log" | grep -v -E '^[0-9:]+ \| (INFO|WARNING):' | tail -20
  ((rc == 0)) || { echo "suite $name failed (exit $rc); log: $out/$name.log"; status=$rc; }
done
kz3=0
tests/kz3_cli.sh "$out/kz3" >"$out/kz3.log" 2>&1 || kz3=$?
tail -5 "$out/kz3.log"
((status)) || status=$kz3
exit "$status"
