#!/usr/bin/env bash
# Runs automation/infra/deploy.sh against a throwaway git repository and an
# origin it can fetch from, with docker, sudo, the workflow sync and the backup
# replaced by stubs that only record how they were called. Each case pushes one
# kind of change to origin, runs a deploy, and checks what it ran.
#
# Nothing here touches Docker, systemd or an n8n instance.
#
#   automation/test/deploy-infra.sh
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
DEPLOY="${DEPLOY:-$(cd "$HERE/../infra" && pwd)/deploy.sh}"
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

export STUB_LOG="$WORK/calls.log"
BIN="$WORK/bin"
mkdir -p "$BIN"

cat > "$BIN/docker" <<'EOF'
#!/usr/bin/env bash
echo "docker $*" >> "$STUB_LOG"
case "$*" in
  *"config --format json"*)
    printf '{"name":"infra","services":{"n8n":{"image":"%s"}}}\n' "${STUB_N8N_IMAGE:-n8n:1}" ;;
  *"config --quiet"*)
    if [ "${STUB_UNSET:-0}" = 1 ]; then
      echo 'WARN[0000] The "NEW_VAR" variable is not set. Defaulting to a blank string.' >&2
    fi ;;
  *"caddy validate"*) exit "${STUB_CADDY_RC:-0}" ;;
  *"ps -q n8n"*) echo cid ;;
  inspect*) echo "${STUB_RUNNING_IMAGE:-n8n:1}" ;;
  "image prune"*)
    echo "Total reclaimed space: ${STUB_RECLAIMED:-0B}"
    exit "${STUB_PRUNE_RC:-0}" ;;
esac
exit 0
EOF
# sudo records every call and really runs `install`, so the files land in the
# test's own directories and the next run can compare them with git.
cat > "$BIN/sudo" <<'EOF'
#!/usr/bin/env bash
echo "sudo $*" >> "$STUB_LOG"
if [ "${1:-}" = install ]; then shift; install "$@"; fi
exit 0
EOF
# systemctl, unprivileged, answers is-enabled. Timers named in
# STUB_TIMERS_OFF report disabled, every other one enabled.
cat > "$BIN/systemctl" <<'EOF'
#!/usr/bin/env bash
if [ "${1:-}" = is-enabled ]; then
  case " ${STUB_TIMERS_OFF:-} " in *" $2 "*) echo disabled; exit 1 ;; esac
  echo enabled
fi
exit 0
EOF
# The n8n API answers 502 for the first STUB_HEALTH_FAILS calls, then 200 with
# JSON. The data table route answers 200 with HTML for its first
# STUB_TABLES_HTML calls, as n8n can right after a restart.
cat > "$BIN/curl" <<'EOF'
#!/usr/bin/env bash
echo "curl $*" >> "$STUB_LOG"
n=$(cat "$STUB_LOG.health" 2>/dev/null || echo 0)
echo $((n + 1)) > "$STUB_LOG.health"
if [ "$n" -lt "${STUB_HEALTH_FAILS:-0}" ]; then printf '502 text/html'; exit 0; fi
case "$*" in
  */api/v1/data-tables*)
    t=$(cat "$STUB_LOG.tables" 2>/dev/null || echo 0)
    echo $((t + 1)) > "$STUB_LOG.tables"
    if [ "$t" -lt "${STUB_TABLES_HTML:-0}" ]; then printf '200 text/html; charset=utf-8'; exit 0; fi
    ;;
esac
printf '200 application/json; charset=utf-8'
EOF
chmod +x "$BIN/docker" "$BIN/sudo" "$BIN/curl" "$BIN/systemctl"

# --- the repository, as origin and as the box's checkout -------------------
git init -q --bare "$WORK/origin.git"
git -C "$WORK/origin.git" symbolic-ref HEAD refs/heads/main
git clone -q "$WORK/origin.git" "$WORK/dev" 2>/dev/null
dev() { git -C "$WORK/dev" "$@"; }
dev config user.email test@example.org
dev config user.name test
dev checkout -q -b main

mkdir -p "$WORK/dev/automation/infra/systemd" "$WORK/dev/automation/infra/public" \
  "$WORK/dev/automation/infra/apt" \
  "$WORK/dev/automation/n8n" "$WORK/dev/automation/scripts" "$WORK/dev/automation/docs"
echo ".env" > "$WORK/dev/.gitignore"
echo "services: {}" > "$WORK/dev/automation/infra/docker-compose.yml"
echo "example.org {}" > "$WORK/dev/automation/infra/Caddyfile"
echo "[Service]" > "$WORK/dev/automation/infra/systemd/ose-test.service"
echo 'APT::Periodic::Unattended-Upgrade "1";' > "$WORK/dev/automation/infra/apt/20auto-upgrades"
echo 'Unattended-Upgrade::Automatic-Reboot "true";' > "$WORK/dev/automation/infra/apt/52ose-unattended-upgrades"
echo "png" > "$WORK/dev/automation/infra/public/og_image.png"
echo "{}" > "$WORK/dev/automation/n8n/flow.json"
echo "| Column | Type |" > "$WORK/dev/automation/docs/data-tables.md"
cat > "$WORK/dev/automation/infra/sync-workflows.py" <<'EOF'
import os, sys
open(os.environ["STUB_LOG"], "a").write("sync %s\n" % " ".join(sys.argv[1:]))
sys.exit(int(os.environ.get("STUB_SYNC_RC", "0")))
EOF
cat > "$WORK/dev/automation/scripts/create-data-table.py" <<'EOF'
import os, sys
open(os.environ["STUB_LOG"], "a").write("table %s %s\n" % (sys.argv[0], " ".join(sys.argv[1:])))
sys.exit(int(os.environ.get("STUB_TABLE_RC", "0")))
EOF
cat > "$WORK/dev/automation/scripts/check-workflows.py" <<'EOF'
import os, sys
log = open(os.environ["STUB_LOG"], "a")
log.write("check %s %s\n" % (sys.argv[0], " ".join(sys.argv[1:])))
beside = os.path.dirname(os.path.dirname(os.path.abspath(sys.argv[0])))
log.write("check-reads %s\n" % " ".join(sorted(os.listdir(beside))))
EOF
mkdir -p "$WORK/dev/automation/emails" "$WORK/dev/automation/prompts"
touch "$WORK/dev/automation/emails/a.md" "$WORK/dev/automation/prompts/a.system.md"
echo "DRY_RUN=true" > "$WORK/dev/automation/.env.example"
cat > "$WORK/dev/automation/infra/backup.sh" <<'EOF'
#!/usr/bin/env bash
echo "backup" >> "$STUB_LOG"
exit "${STUB_BACKUP_RC:-0}"
EOF
chmod +x "$WORK/dev/automation/infra/backup.sh"
dev add -A
dev commit -q -m seed
dev push -q origin main 2>/dev/null

git clone -q "$WORK/origin.git" "$WORK/box" 2>/dev/null
ENV_FILE="$WORK/box/automation/infra/.env"
write_env() {  # write_env [LINE ...]: a complete .env, each LINE replacing the default for its name
  local defaults=(
    "N8N_HOST=automation.example.org"
    "APPLY_HOST=apply.example.org"
    "POSTGRES_PASSWORD=pg"
    "N8N_ENCRYPTION_KEY=key"
    "AI_API_KEY=secret-ai-value"
    'SLACK_CHANNEL="#reviews"'
    "SMTP_FROM=Test <test@example.org>"
    "OC_WEBHOOK_KEY=abababababababababababababababababababababababababababababababab"
    "DRY_RUN=true"
    "DRY_RUN_RECIPIENT=test@example.org"
  )
  local line name override
  : > "$ENV_FILE"
  for line in "${defaults[@]}"; do
    name=${line%%=*}
    for override in "$@"; do
      [ "$(echo "$override" | sed -E 's/^export[[:space:]]+//; s/[[:space:]]*=.*//')" = "$name" ] && continue 2
    done
    echo "$line" >> "$ENV_FILE"
  done
  for override in "$@"; do echo "$override" >> "$ENV_FILE"; done
}
write_env

change() {  # change <path under the repo> <content>
  echo "$2" > "$WORK/dev/$1"
  dev add -A
  dev commit -q -m "change $1"
  dev push -q origin main 2>/dev/null
}

# --- running and asserting --------------------------------------------------
export PATH="$BIN:$PATH"
export REPO="$WORK/box" N8N_API_URL=https://automation.example.org N8N_API_KEY=stub
export OSE_DEPLOY_STATE_DIR="$WORK/state" OSE_UNIT_DIR="$WORK/units" OSE_APT_CONF_DIR="$WORK/apt"
export OSE_HEALTH_TRIES=3 OSE_HEALTH_INTERVAL=0
MARKER="$WORK/state/infra-applied"
mkdir -p "$WORK/units" "$WORK/apt"

failures=0
case_name=""
rc=0

# A helper that dies under `set -e` would end the run silently, which reads as
# a pass. This makes any such exit loud.
finished=false
trap 'rc=$?; [ $rc -eq 0 ] || [ "$finished" = true ] || echo "deploy-infra: the test itself stopped with $rc in [$case_name]"; rm -rf "$WORK"' EXIT

run() {  # run <case name> [deploy.sh arguments]
  case_name="$1"; shift
  : > "$STUB_LOG"
  rm -f "$STUB_LOG.health" "$STUB_LOG.tables"
  rc=0
  "$DEPLOY" "$@" > "$WORK/out.log" 2>&1 || rc=$?
}

fail() {
  echo "FAIL [$case_name] $*"
  sed 's/^/    | /' "$STUB_LOG"
  sed 's/^/    > /' "$WORK/out.log"
  failures=$((failures + 1))
}

count() { grep -c -E -e "$1" "$STUB_LOG" || true; }
ran() { [ "$(count "$1")" -gt 0 ] || fail "expected a call matching: $1"; }
not_ran() { [ "$(count "$1")" -eq 0 ] || fail "expected no call matching: $1"; }
exit_ok() { [ "$rc" -eq 0 ] || fail "expected exit 0, got $rc"; }
out_has() { [ "$(grep -c -F -e "$1" "$WORK/out.log" || true)" -gt 0 ] || fail "expected output containing: $1"; }
out_lacks() { [ "$(grep -c -F -e "$1" "$WORK/out.log" || true)" -eq 0 ] || fail "expected no output containing: $1"; }
exit_failed() { [ "$rc" -ne 0 ] || fail "expected a non-zero exit"; }
marker_is() {
  local want
  want=$(git -C "$WORK/box" rev-parse "$1")
  [ "$(cat "$MARKER" 2>/dev/null)" = "$want" ] || fail "expected the marker at $1"
}
first_line() { { grep -n -E -e "$1" "$STUB_LOG" || true; } | head -n 1 | cut -d: -f1; }
before() {
  local a b
  a=$(first_line "$1"); b=$(first_line "$2")
  if [ -z "$a" ] || [ -z "$b" ] || [ "$a" -ge "$b" ]; then fail "expected '$1' before '$2'"; fi
}

UP_ALL='compose .* up -d$'
RECREATE_CADDY='up -d --no-deps --force-recreate caddy$'
VALIDATE='caddy validate'

# --- cases ------------------------------------------------------------------
run "no marker applies everything"
exit_ok
ran 'config --quiet'
ran "$VALIDATE"
ran "$UP_ALL"
ran "$RECREATE_CADDY"
ran 'sudo install -m 644 .*/systemd/ose-test.service'
ran 'sudo systemctl daemon-reload'
ran '^sync '
before '^table ' '^sync '
marker_is HEAD

ran 'sudo install -m 644 .*/apt/20auto-upgrades .*/apt/20auto-upgrades$'
ran 'sudo install -m 644 .*/apt/52ose-unattended-upgrades .*/apt/52ose-unattended-upgrades$'

run "nothing changed runs no docker action"
exit_ok
not_ran 'config --quiet'
not_ran ' up -d'
not_ran '^sudo '
ran '^sync '

STUB_RECLAIMED="5.176GB" run "every run removes unused images and says what it freed"
exit_ok
ran '^docker image prune -af$'
out_has 'removed unused Docker images, 5.176GB freed'

run "nothing to remove says nothing"
exit_ok
out_lacks 'removed unused Docker images'

STUB_PRUNE_RC=1 run "a failed image removal does not stop the deploy"
exit_ok
out_has 'removing unused Docker images failed'
ran '^sync '
marker_is HEAD

change automation/infra/docker-compose.yml "services: {a: {}}"
run "a compose change runs preflight then up -d"
exit_ok
before 'config --quiet' "$UP_ALL"
not_ran "$RECREATE_CADDY"
not_ran "$VALIDATE"
marker_is HEAD

change automation/infra/Caddyfile "example.org { respond 200 }"
run "a Caddyfile change validates then recreates caddy"
exit_ok
before "$VALIDATE" "$RECREATE_CADDY"
not_ran "$UP_ALL"

change automation/infra/systemd/ose-test.service "[Service]
Type=oneshot"
run "a unit change installs it and reloads"
exit_ok
before 'sudo install -m 644 .*/ose-test.service' 'sudo systemctl daemon-reload'
not_ran ' up -d'

change automation/infra/public/og_image.png "png2"
run "a public/ change runs nothing"
exit_ok
not_ran ' up -d'
not_ran '^sudo '
marker_is HEAD

previous=$(cat "$MARKER")
change automation/infra/docker-compose.yml "services: {b: {}}"
STUB_UNSET=1 run "an unset variable stops the run before anything changes"
exit_failed
not_ran ' up -d'
not_ran '^sync '
[ "$(cat "$MARKER")" = "$previous" ] || fail "the marker moved"
grep -c 'missing from' "$WORK/out.log" >/dev/null || fail "the error does not name the missing variable"

run "the next run retries the apply once the variable exists"
exit_ok
ran "$UP_ALL"
marker_is HEAD

change automation/infra/docker-compose.yml "services: {c: {}}"
STUB_N8N_IMAGE=n8n:2 run "a new n8n image is backed up first"
exit_ok
before '^backup' "$UP_ALL"
before 'image prune' '^backup'
before 'image prune' "$UP_ALL"

change automation/infra/docker-compose.yml "services: {d: {}}"
previous=$(cat "$MARKER")
STUB_N8N_IMAGE=n8n:2 STUB_BACKUP_RC=1 run "a failed backup leaves n8n alone"
exit_failed
not_ran ' up -d'
ran 'image prune'
[ "$(cat "$MARKER")" = "$previous" ] || fail "the marker moved"

STUB_N8N_IMAGE=n8n:1 run "same image, no backup"
exit_ok
not_ran '^backup'
ran "$UP_ALL"

change automation/infra/Caddyfile "broken {"
previous=$(cat "$MARKER")
STUB_CADDY_RC=1 run "an invalid Caddyfile is not deployed"
exit_failed
not_ran "$RECREATE_CADDY"
[ "$(cat "$MARKER")" = "$previous" ] || fail "the marker moved"
run "the fixed environment applies the pending Caddyfile"
exit_ok
ran "$RECREATE_CADDY"

change automation/n8n/flow.json '{"columns": "new"}'
STUB_TABLE_RC=1 run "a column that cannot be added stops the workflow sync"
exit_failed
ran '^table '
not_ran '^sync '
[ "$(grep -c 'dataTableColumn:create' "$WORK/out.log" || true)" -gt 0 ] || fail "the error does not name the scope"
run "the next run adds the column and syncs"
exit_ok
before '^table ' '^sync '

change automation/infra/docker-compose.yml "services: {e: {}}"
STUB_SYNC_RC=1 run "a failed workflow sync still records the infra apply"
exit_failed
ran "$UP_ALL"
marker_is HEAD

change automation/infra/docker-compose.yml "services: {f: {}}"
previous=$(cat "$MARKER")
head_before=$(git -C "$WORK/box" rev-parse HEAD)
run "a dry run checks origin/main and changes nothing" --dry-run
exit_ok
ran 'config --quiet'
not_ran ' up -d'
not_ran '^sudo '
not_ran "-f $WORK/box/automation/infra/docker-compose.yml .*config --quiet"
ran "-f .*/automation/infra/docker-compose.yml .*config --quiet"
[ "$(cat "$MARKER")" = "$previous" ] || fail "the marker moved"
[ "$(git -C "$WORK/box" rev-parse HEAD)" = "$head_before" ] || fail "the checkout moved"
ran '^sync .*--dry-run'
not_ran 'image prune'
not_ran "^check $WORK/box/"
ran '^check .*/automation/scripts/check-workflows.py .*/automation/n8n$'
ran '^check-reads .*docs emails infra n8n prompts scripts'
not_ran "^table $WORK/box/"
ran '^table .*/automation/scripts/create-data-table.py --dry-run$'

change automation/infra/docker-compose.yml "services: {g: {}}"
previous=$(cat "$MARKER")
write_env "SMTP_FROM="
run "an empty required value stops the run before anything changes"
exit_failed
not_ran ' up -d'
not_ran '^sync '
[ "$(cat "$MARKER")" = "$previous" ] || fail "the marker moved"
[ "$(grep -c 'SMTP_FROM' "$WORK/out.log" || true)" -gt 0 ] || fail "the error does not name the empty variable"
[ "$(grep -c -e '#reviews' -e 'secret-ai-value' "$WORK/out.log" || true)" -eq 0 ] || fail "a value reached the output"

write_env 'SLACK_CHANNEL="" # set later'
run "an empty quoted value with a comment still counts as empty"
exit_failed
[ "$(grep -c 'SLACK_CHANNEL' "$WORK/out.log" || true)" -gt 0 ] || fail "the error does not name SLACK_CHANNEL"

write_env "export AI_API_KEY=other-secret" "DRY_RUN=false # live" "DRY_RUN_RECIPIENT="
run "an export prefix and a trailing comment read the way compose reads them"
exit_ok
ran "$UP_ALL"

write_env "DRY_RUN_RECIPIENT="
run "an empty recipient stops the run while mail is suppressed"
exit_failed
[ "$(grep -c 'DRY_RUN_RECIPIENT' "$WORK/out.log" || true)" -gt 0 ] || fail "the error does not name DRY_RUN_RECIPIENT"

write_env "DRY_RUN= FALSE " "DRY_RUN_RECIPIENT="
run "an empty recipient is fine once DRY_RUN is false"
exit_ok
ran '^sync '

write_env
change automation/infra/docker-compose.yml "services: {h: {}}"
STUB_HEALTH_FAILS=2 run "the sync waits for n8n to come back after a restart"
exit_ok
before "$UP_ALL" '/api/v1/workflows'
before '/api/v1/workflows' '^sync '
[ "$(count '/api/v1/workflows')" -eq 3 ] || fail "expected two failed API checks and one good one"
not_ran 'curl .*stub'
not_ran '/healthz' 

change automation/infra/docker-compose.yml "services: {h2: {}}"
STUB_TABLES_HTML=2 run "the sync waits until the data table route answers JSON"
exit_ok
[ "$(count '/api/v1/data-tables')" -eq 3 ] || fail "expected two HTML answers and one JSON answer from the data table route"
before '/api/v1/data-tables' '^sync '

change automation/infra/docker-compose.yml "services: {h3: {}}"
STUB_TABLES_HTML=9 run "a data table route that never answers JSON stops before the sync"
exit_failed
not_ran '^sync '
marker_is HEAD
[ "$(grep -c 'data-tables' "$WORK/out.log" || true)" -gt 0 ] || fail "the error does not name the data table route"

change automation/infra/docker-compose.yml "services: {i: {}}"
STUB_HEALTH_FAILS=9 run "an n8n that never comes back stops before the sync, with the infra recorded"
exit_failed
not_ran '^sync '
marker_is HEAD
[ "$(grep -c 'did not answer' "$WORK/out.log" || true)" -gt 0 ] || fail "the error does not say n8n did not answer"

change automation/infra/public/og_image.png "png3"
run "a change that restarts nothing checks the API once and goes on"
exit_ok
[ "$(count '/api/v1/workflows')" -eq 1 ] || fail "expected one API check on a run that restarted nothing"
not_ran ' up -d'

STUB_HEALTH_FAILS=2 run "a run that changed nothing waits for an n8n that Docker restarted under it"
exit_ok
not_ran ' up -d'
[ "$(count '/api/v1/workflows')" -eq 3 ] || fail "expected two failed API checks and one good one"
before '/api/v1/data-tables' '^sync '

STUB_HEALTH_FAILS=9 run "a run that changed nothing stops before the sync while n8n stays down"
exit_failed
not_ran '^sync '
[ "$(grep -c 'did not answer' "$WORK/out.log" || true)" -gt 0 ] || fail "the error does not say n8n did not answer"

change automation/infra/apt/52ose-unattended-upgrades 'Unattended-Upgrade::Automatic-Reboot-Time "04:30";'
run "an apt setting change installs that file only, and makes sure the package is there"
exit_ok
ran 'sudo install -m 644 .*/apt/52ose-unattended-upgrades'
not_ran 'sudo install -m 644 .*/apt/20auto-upgrades'
before 'apt-get install -y -qq unattended-upgrades' 'sudo install -m 644 .*/apt/52ose-unattended-upgrades'
not_ran ' up -d'
marker_is HEAD

change automation/infra/apt/20auto-upgrades 'APT::Periodic::Unattended-Upgrade "0";'
run "a dry run installs no apt setting" --dry-run
exit_ok
not_ran 'sudo install'
[ "$(grep -c 'would install apt setting 20auto-upgrades' "$WORK/out.log" || true)" -eq 1 ] || fail "the dry run did not say it would install the apt setting"

change automation/infra/systemd/ose-test.timer "[Timer]
OnCalendar=daily"
run "a new timer is installed and switched on"
exit_ok
before 'sudo systemctl daemon-reload' 'sudo systemctl enable --now ose-test.timer'
not_ran 'enable --now ose-test.service'

STUB_TIMERS_OFF="ose-test.timer" run "a timer in git that is off is switched on, even with nothing changed"
exit_ok
ran 'sudo systemctl enable --now ose-test.timer'

STUB_TIMERS_OFF="ose-test.timer" run "a dry run only says it would switch a timer on" --dry-run
exit_ok
not_ran 'enable --now'
[ "$(grep -c 'would enable ose-test.timer' "$WORK/out.log" || true)" -eq 1 ] || fail "the dry run did not say it would enable the timer"

change automation/infra/systemd/ose-deploy.timer "[Timer]
OnCalendar=*:0/10"
STUB_TIMERS_OFF="ose-deploy.timer" run "a deploy timer a person switched off stays off"
exit_ok
not_ran 'enable --now ose-deploy.timer'

rm -f "$WORK/apt/20auto-upgrades"
run "an apt setting missing from the box is put back, even with nothing changed"
exit_ok
ran 'sudo install -m 644 .*/apt/20auto-upgrades'
run "and the run after that touches nothing"
exit_ok
not_ran '^sudo '

write_env "OC_WEBHOOK_KEY="
run "an empty webhook key stops the run before anything changes"
exit_failed
out_has "OC_WEBHOOK_KEY"
not_ran '^sync '

write_env "OC_WEBHOOK_KEY=not-a-key"
run "a webhook key Caddy would never accept stops the run, and is not printed"
exit_failed
out_has "OC_WEBHOOK_KEY"
out_lacks "not-a-key"
not_ran '^sync '
write_env

run "the public address a previous version exported is replaced by n8n on this box"
exit_ok
ran 'http://127\.0\.0\.1:5678/api/v1/workflows'
not_ran 'https://automation\.example\.org'

export N8N_API_URL=http://n8n.example.test
run "an address set on purpose is kept"
exit_ok
ran 'http://n8n\.example\.test/api/v1/workflows'
export N8N_API_URL=https://automation.example.org

# deploy.sh changing in git: the run must continue as the new version. The
# stand-in records how it was started.
# shellcheck disable=SC2016  # the stand-in expands these when it runs, not now
printf '#!/usr/bin/env bash\necho "reexec $* REEXEC=${OSE_DEPLOY_REEXEC:-}" >> "$STUB_LOG"\n' > "$WORK/dev/automation/infra/deploy.sh"
chmod +x "$WORK/dev/automation/infra/deploy.sh"
dev add -A
dev commit -q -m "change deploy.sh"
dev push -q origin main 2>/dev/null
run "a fast-forward that changes deploy.sh continues as the new version, without pulling again"
exit_ok
ran '^reexec --no-pull REEXEC=1$'
not_ran '^sync '

finished=true
if [ "$failures" -gt 0 ]; then
  echo "$failures assertion(s) failed"
  exit 1
fi
echo "deploy-infra: all cases passed"
