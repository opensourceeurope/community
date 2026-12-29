#!/usr/bin/env bash
# Runs check 11 of automation/scripts/check-workflows.py against a copy of the
# automation tree with the id map in export-workflows.py changed, and checks
# that an export missing from it, a stale entry, and a file in both lists are
# reported, while a new export listed as not yet deployed passes.
#
#   automation/test/check-workflows-ids.sh
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/../.." && pwd)
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

failures=0

fresh() {  # a copy of what the check reads
  rm -rf "$WORK/automation" && mkdir -p "$WORK/automation"
  cp -R "$ROOT/automation/scripts" "$ROOT/automation/n8n" "$ROOT/automation/emails" "$ROOT/automation/prompts" \
        "$ROOT/automation/infra" "$WORK/automation/"
  cp "$ROOT/automation/.env.example" "$WORK/automation/"
}

map_edit() {  # map_edit <old> <new>: in export-workflows.py
  python3 - "$WORK/automation/scripts/export-workflows.py" "$1" "$2" <<'PY'
import sys
path, old, new = sys.argv[1:]
text = open(path).read()
assert text.count(old) == 1, old
open(path, "w").write(text.replace(old, new))
PY
}

waiting_add() {  # waiting_add <file>: adds it to NOT_YET_DEPLOYED, whatever that holds now
  python3 - "$WORK/automation/scripts/export-workflows.py" "$1" <<'PY'
import ast, re, sys
path, name = sys.argv[1:]
text = open(path).read()
line = re.search(r"^NOT_YET_DEPLOYED = (.*)$", text, re.M)
assert line, "no NOT_YET_DEPLOYED line"
waiting = set(ast.literal_eval(line.group(1).replace("set()", "[]"))) | {name}
new = "NOT_YET_DEPLOYED = {" + ", ".join(repr(w).replace("'", '"') for w in sorted(waiting)) + "}"
open(path, "w").write(text[:line.start()] + new + text[line.end():])
PY
}

expect() {  # expect <case> <text the output must contain, or "pass">
  local out rc=0
  out=$(python3 -B "$WORK/automation/scripts/check-workflows.py" 2>&1) || rc=$?
  if [ "$2" = pass ]; then
    [ "$rc" -eq 0 ] || { echo "FAIL [$1] expected a pass, got:"; printf '%s\n' "$out" | sed 's/^/    > /'; failures=$((failures + 1)); }
  elif [ "$rc" -eq 0 ] || [ "$(printf '%s\n' "$out" | grep -c -F -e "$2" || true)" -eq 0 ]; then
    echo "FAIL [$1] expected a failure mentioning: $2"
    printf '%s\n' "$out" | sed 's/^/    > /'
    failures=$((failures + 1))
  fi
}

fresh
expect "the committed map" pass

fresh
map_edit '    "8G9DRzhfQ4cVZTp6": "decide-from-slack.json",' ''
expect "an export missing from the map" "decide-from-slack.json: not in MAP or NOT_YET_DEPLOYED"

fresh
cp "$WORK/automation/n8n/review.json" "$WORK/automation/n8n/brand-new.json"
expect "a new export nobody listed" "brand-new.json: not in MAP or NOT_YET_DEPLOYED"

fresh
cp "$WORK/automation/n8n/review.json" "$WORK/automation/n8n/brand-new.json"
waiting_add brand-new.json
expect "a new export waiting for its id" "pass"

fresh
waiting_add review.json
expect "a file in both lists" "review.json: in both MAP and NOT_YET_DEPLOYED"

fresh
rm "$WORK/automation/n8n/review.json"
expect "a map entry with no export" "review.json: named in export-workflows.py, but there is no such export"

if [ "$failures" -gt 0 ]; then
  echo "check-workflows-ids: $failures case(s) failed"
  exit 1
fi
echo "check-workflows-ids: all cases passed"
