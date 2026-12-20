#!/usr/bin/env bash
# Run every test: the pure-Python tests, then the headless Blender round trip, the tools test and the R&C
# readers' round trip.
# Inside the nix shell: nix develop ./nix -c tests/run.sh [OUT_FOLDER]
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root"
python3 -W error::ResourceWarning -m unittest discover -s tests
out=${1:-$(mktemp -d)}
[[ -n ${1:-} ]] || trap 'rm -rf "$out"' EXIT
mkdir -p "$out"
status=0
blender -b --factory-startup --python-exit-code 1 -P tests/blender_roundtrip.py -- "$out" >"$out/blender.log" 2>&1 || status=$?
grep -v -E '^(Read prefs|Blender quit|$)' "$out/blender.log" | tail -40
tools=0
blender -b --factory-startup --python-exit-code 1 -P tests/blender_tools.py -- "$out/tools" >"$out/tools.log" 2>&1 || tools=$?
grep -v -E '^(Read prefs|Blender quit|$)' "$out/tools.log" | tail -20
((status)) || status=$tools
# The R&C readers on their synthetic fixtures, through the core build and export.
rc=0
blender -b --factory-startup --python-exit-code 1 -P tests/blender_rc.py -- "$out/rc" >"$out/blender_rc.log" 2>&1 || rc=$?
grep -v -E '^(Read prefs|Blender quit|$)' "$out/blender_rc.log" | tail -20
((status)) || status=$rc
exit "$status"
