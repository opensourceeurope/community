#!/usr/bin/env bash
# Runs check 13 of automation/scripts/check-workflows.py against a copy of the
# automation tree with followup.json changed, and checks that each way to stop
# following up a started form, or to mail the wrong address, is reported.
#
#   automation/test/check-workflows-follow-up.sh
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

change() {  # change <node> <python statement on its parameters, p> [export]
  python3 - "$WORK/automation/n8n/${3:-followup.json}" "$1" "$2" <<'PY'
import json, sys
path, name, statement = sys.argv[1:]
doc = json.load(open(path))
p = next(node for node in doc["nodes"] if node["name"] == name)["parameters"]
before = json.dumps(p)
exec(statement)
assert json.dumps(p) != before, "the change did nothing"
json.dump(doc, open(path, "w"), indent=2, ensure_ascii=False)
PY
}

expect() {  # expect <case> <text the output must contain, or "pass">
  local out rc=0
  out=$(python3 -B "$WORK/automation/scripts/check-workflows.py" 2>&1) || rc=$?
  if [ "$2" = pass ]; then
    [ "$rc" -eq 0 ] || { echo "FAIL [$1] expected a pass, got:"; printf '%s\n' "$out"; failures=$((failures + 1)); }
  elif [ "$rc" -eq 0 ] || [ "$(printf '%s\n' "$out" | grep -c -F -e "$2" || true)" -eq 0 ]; then
    echo "FAIL [$1] expected a failure mentioning: $2"
    printf '%s\n' "$out"
    failures=$((failures + 1))
  fi
}

fresh
expect "the committed follow-up" pass

for node in "Get invited rows" "Get invited rows (escalation)"; do
  fresh
  change "$node" 'p["filters"]["conditions"].pop()'
  expect "$node without form_started" "$node: must read the stages"
  fresh
  change "$node" 'p["matchType"] = "allConditions"'
  expect "$node asking for both stages at once" "$node: must read the stages"
done

for node in "Reminder due" "Escalation due"; do
  fresh
  change "$node" 'p["conditions"]["conditions"].pop()'
  expect "$node without the quiet day" "$node: does not hold back"
done

fresh
change "Mark escalated" 'p["filters"]["conditions"].pop()'
expect "an escalation that ignores the stage" "Mark escalated: does not match the stage"

for node in "Render form invitation" "Render reminder"; do
  fresh
  change "$node" 'p["jsCode"] = p["jsCode"].replace("row.applicant_email || row.contact_email", "row.contact_email || row.applicant_email")'
  expect "$node to the unconfirmed address" "$node: must prefer applicant_email"
done

typed='p["jsCode"] = p["jsCode"].replace("(row.form_submitted_at && row.contact_email)", "row.contact_email")'
for file in oc-events-intake.json intake-sweep.json; do
  fresh
  change "Extract decision" "$typed" "$file"
  expect "$file: a decision to the unconfirmed address" "Extract decision: must use contact_email only once"
  fresh
  change "Invited before the decision?" 'p["conditions"]["conditions"][0]["leftValue"] = "={{ true }}"' "$file"
  expect "$file: a decision to someone who heard nothing" "Invited before the decision?: must let through exactly"
done
fresh
change "Render the question email" "$typed" decide-from-slack.json
expect "a question to the unconfirmed address" "Render the question email: must use contact_email only once"

if [ "$failures" -gt 0 ]; then
  echo "check-workflows-follow-up: $failures case(s) failed"
  exit 1
fi
echo "check-workflows-follow-up: all cases passed"
