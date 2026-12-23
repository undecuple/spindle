#!/usr/bin/env bash
# The Killzone 3 reader through the headless CLI: write the synthetic files, read them (core files and archive),
# check both GLBs, and check that bad input exits with 2. Usage: tests/kz3_cli.sh OUT_FOLDER (Blender on PATH).
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
out=$1
mkdir -p "$out"
game=$out/game
python3 "$root/tests/kz3_fixture.py" "$game" >/dev/null
cli=(blender -b --factory-startup --python-exit-code 1 -P "$root/spindle/core/cli.py" --)
run() {  # run LOG ARGS...: the CLI, failing with the log's tail
  local log=$1
  shift
  "${cli[@]}" "$@" >"$log" 2>&1 || { tail -30 "$log"; echo "FAIL: spindle $*"; return 1; }
}
run "$out/readers.log" readers
grep -q '^kz3.level' "$out/readers.log" || { echo "FAIL: kz3.level is not listed"; exit 1; }
run "$out/files.log" read kz3.level "$game/level.core" "$out/files.glb" --blend "$out/files.blend" \
  --option rtti="$game/rtti.json" --option shared="$game/shared.core" --option textures="$out/textures-files"
run "$out/archive.log" read kz3.level "$game/level.psarc" "$out/archive.glb" \
  --option rtti="$game/rtti.json" --option entry=LocalCachePS3/lumps/level.core \
  --option shared=LocalCachePS3/lumps/shared.core --option textures="$out/textures-archive"
python3 "$root/tests/check_kz3_glb.py" "$out/files.glb" "$out/archive.glb"
code=0
"${cli[@]}" read kz3.level "$game/level.core" "$out/bad.glb" >"$out/bad.log" 2>&1 || code=$?
if [[ $code != 2 ]] || ! grep -q "needs option rtti" "$out/bad.log"; then
  echo "FAIL: a read without the RTTI schema exited with $code, expected 2"
  exit 1
fi
refused() {  # refused NAME TEXT ARGS...: the CLI must exit with 2 and one line with TEXT, without a traceback
  local name=$1 text=$2 code=0
  shift 2
  "${cli[@]}" "$@" >"$out/$name.log" 2>&1 || code=$?
  if [[ $code != 2 ]] || ! grep -q "^spindle: .*$text" "$out/$name.log" || grep -q Traceback "$out/$name.log"; then
    tail -5 "$out/$name.log"
    echo "FAIL: $name exited with $code, expected 2 and one line with '$text'"
    exit 1
  fi
}
printf '\377\376{' >"$out/utf16.json"
refused utf16 "not a scene file" scene "$out/utf16.json" "$out/bad.glb"
sed 's/"members"/"member"/g' "$game/rtti.json" >"$out/damaged-rtti.json"
refused schema "RTTI schema" read kz3.level "$game/level.core" "$out/bad.glb" --option rtti="$out/damaged-rtti.json"
echo "kz3 cli: 6 checks passed (readers, core files, archive, bad input and a damaged scene file or schema exit 2)"
