#!/usr/bin/env bash
# Runs check 12 of automation/scripts/check-workflows.py against a copy of the
# automation tree with the sanctions screen widened in one place at a time, and
# checks that each widening is reported and the committed exports pass.
#
#   automation/test/check-workflows-sanctions.sh
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/../.." && pwd)
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

failures=0

fresh() {
  rm -rf "$WORK/automation" && mkdir -p "$WORK/automation"
  cp -R "$ROOT/automation/scripts" "$ROOT/automation/n8n" "$ROOT/automation/emails" "$ROOT/automation/prompts" \
        "$ROOT/automation/infra" "$WORK/automation/"
  cp "$ROOT/automation/.env.example" "$WORK/automation/"
}

edit() {  # edit <export> <node> <field> <old> <new>: replace text in one node's parameter
  python3 - "$WORK/automation/n8n/$1" "$2" "$3" "$4" "$5" <<'PY'
import json, sys
path, name, field, old, new = sys.argv[1:]
doc = json.load(open(path))
node = next(n for n in doc["nodes"] if n["name"] == name)
value = node["parameters"][field]
assert old in value, (name, field, old)
node["parameters"][field] = value.replace(old, new)
json.dump(doc, open(path, "w"), indent=2, ensure_ascii=False)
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
expect "the committed exports" pass

fresh
edit sanctions-screening.json "Build the screening request" jsCode \
  "properties: { name: [String(admin.legalName).trim()] }," "properties: { name: [String(admin.legalName).trim()], country: [admin.country] },"
expect "a query that sends the country again" "changes screeningQuery"

fresh
edit decide-from-slack.json "Screen the admins on OpenSanctions now" jsonBody \
  "queries: \$json.state" "row: \$('Read the row to decide').first().json, queries: \$json.state"
expect "a body that adds the row" "sends OpenSanctions a body other than the queries"

fresh
edit sanctions-screening.json "Screen on OpenSanctions" url "/match/sanctions?" "/search/sanctions?"
expect "a search endpoint, which takes the name in the URL" "other than by POST to a /match/ endpoint"

fresh
edit decide-from-slack.json "Choose the pending application" jsCode \
  "const normaliseName = (name) => String(name || '')" "const normaliseName = (name) => String(name ?? '')"
expect "one copy of the helpers drifts" "the sanctions screening helpers differ"

fresh
edit summary.json "Render summary request" jsCode "const LABELS" "const verdict = row.sanctions_check;
const LABELS"
expect "a model request reads a sanctions column" "names the sanctions column sanctions_check"

if [ "$failures" -gt 0 ]; then
  echo "$failures case(s) failed"
  exit 1
fi
echo "check-workflows-sanctions: all cases passed"
