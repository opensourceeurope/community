#!/usr/bin/env bash
# Bring the checkout on this box up to origin/main, apply what changed in
# automation/infra, then push the workflow exports in automation/n8n into the
# running n8n, after adding any data table column the docs name and the
# instance lacks.
#
# The box pulls. GitHub never pushes, so no n8n API key lives in a GitHub
# secret and nothing has to be opened inbound for a deploy.
#
# Run from anywhere. Installed as a timer by the runbook in README.md.
#
#   deploy.sh                 fast-forward, apply infra, then sync workflows
#   deploy.sh --dry-run       report what origin/main would change, change nothing
#   deploy.sh --no-pull       deploy the checkout as it stands, leave git alone
set -euo pipefail

REPO="${REPO:-$HOME/community}"
BRANCH="${BRANCH:-main}"
KEY_FILE="${N8N_API_KEY_FILE:-$HOME/.n8n-api-key}"
STATE_DIR="${OSE_DEPLOY_STATE_DIR:-$HOME/.local/state/ose-deploy}"
UNIT_DIR="${OSE_UNIT_DIR:-/etc/systemd/system}"
APT_CONF_DIR="${OSE_APT_CONF_DIR:-/etc/apt/apt.conf.d}"
HEALTH_TRIES="${OSE_HEALTH_TRIES:-24}"
HEALTH_INTERVAL="${OSE_HEALTH_INTERVAL:-5}"

EXPORTS="automation/n8n"
INFRA="automation/infra"
INFRA_DIR="$REPO/$INFRA"
SYNC="$INFRA_DIR/sync-workflows.py"
CHECK="$REPO/automation/scripts/check-workflows.py"
TABLE="$REPO/automation/scripts/create-data-table.py"
BACKUP="$INFRA_DIR/backup.sh"
MARKER="$STATE_DIR/infra-applied"

dry_run=false
pull=true
sync_args=()

die() { echo "ERROR: $*" >&2; exit 1; }
say() { echo "$(date -u +%FT%TZ) $*"; }

reexec_args=()
while [ $# -gt 0 ]; do
  case "$1" in
    --no-pull) ;;
    *) reexec_args+=("$1") ;;
  esac
  case "$1" in
    --dry-run) dry_run=true; sync_args+=(--dry-run) ;;
    --no-pull) pull=false ;;
    -h|--help) sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "unknown option $1" ;;
  esac
  shift
done

[ -d "$REPO/.git" ] || die "no checkout at $REPO. Set REPO to point at it"
[ -f "$SYNC" ] || die "no $SYNC in the checkout"
[ -f "$INFRA_DIR/.env" ] || die "no $INFRA_DIR/.env. The stack cannot run without it"
command -v python3 >/dev/null || die "python3 is missing: sudo apt-get install -y python3"

# The deploy talks to n8n on this box, because Caddy does not serve the API to
# the internet. The public address counts as unset: a run of the version before
# this one exported it, and this version inherits it when it takes over.
host=$(sed -n 's/^[[:space:]]*N8N_HOST[[:space:]]*=[[:space:]]*//p' "$INFRA_DIR/.env" | tail -n 1 | tr -d "\"'")
if [ -z "${N8N_API_URL:-}" ] || [ "${N8N_API_URL%/}" = "https://$host" ]; then
  N8N_API_URL="http://127.0.0.1:5678"
fi
export N8N_API_URL

# The key stays in its file: this passes the path, so the value never reaches an
# argument list, an environment dump or this log.
if [ -z "${N8N_API_KEY:-}" ]; then
  [ -f "$KEY_FILE" ] || die "no API key at $KEY_FILE. See 'Deploying on merge' in README.md"
  mode=$(stat -c %a "$KEY_FILE" 2>/dev/null || stat -f %Lp "$KEY_FILE")
  case "$mode" in
    600|400) ;;
    *) die "$KEY_FILE is mode $mode, so others can read it: chmod 600 $KEY_FILE" ;;
  esac
  export N8N_API_KEY_FILE="$KEY_FILE"
fi

dir="$REPO/$EXPORTS"
src="$INFRA_DIR"
target=$(git -C "$REPO" rev-parse HEAD)
tmp=""
trap '[ -z "$tmp" ] || rm -rf "$tmp"' EXIT

if [ "$pull" = true ]; then
  current=$(git -C "$REPO" rev-parse --abbrev-ref HEAD)
  [ "$current" = "$BRANCH" ] || die "the checkout is on '$current', not '$BRANCH'. Deploying a branch is a manual decision: git -C $REPO checkout $BRANCH"
  [ -z "$(git -C "$REPO" status --porcelain)" ] || die "the checkout has local changes. Read 'git -C $REPO status' before deploying over them"

  git -C "$REPO" fetch --quiet origin "$BRANCH"
  before=$(git -C "$REPO" rev-parse HEAD)
  after=$(git -C "$REPO" rev-parse "origin/$BRANCH")
  target="$after"

  if [ "$before" = "$after" ]; then
    say "checkout already at ${after:0:8}"
  elif [ "$dry_run" = true ]; then
    say "would fast-forward ${before:0:8} to ${after:0:8}:"
    git -C "$REPO" log --oneline --no-decorate "$before..$after" | sed 's/^/  /'
    # A dry run leaves the checkout alone, so everything it checks has to come
    # out of origin/main rather than out of the working tree.
    tmp=$(mktemp -d)
    # The checker and .env.example come along, so the export checks compare
    # the new workflows with the new compose file and not the checkout's.
    # The column table comes along too, because create-data-table.py reads it
    # from beside itself.
    git -C "$REPO" archive "origin/$BRANCH" "$EXPORTS" "$INFRA" \
      automation/scripts automation/docs automation/.env.example | tar -x -C "$tmp"
    dir="$tmp/$EXPORTS"
    src="$tmp/$INFRA"
    CHECK="$tmp/automation/scripts/check-workflows.py"
    TABLE="$tmp/automation/scripts/create-data-table.py"
    # The sync follows renames through the id map, so it reads the new one.
    sync_args+=(--id-map "$tmp/automation/scripts/export-workflows.py")
  else
    git -C "$REPO" merge --ff-only --quiet "origin/$BRANCH"
    say "fast-forwarded ${before:0:8} to ${after:0:8}:"
    git -C "$REPO" log --oneline --no-decorate "$before..$after" | sed 's/^/  /'
    # Bash has already loaded this script, so after a fast-forward that changed
    # it the rest of this run would still be the old version. It would then
    # record the new commit as applied, and whatever the new version does
    # differently would never happen. So the run starts again as the new
    # version, once, without pulling a second time.
    if [ -z "${OSE_DEPLOY_REEXEC:-}" ] \
      && [ -n "$(git -C "$REPO" diff --name-only "$before" "$after" -- "$INFRA/deploy.sh")" ]; then
      say "deploy.sh changed, so the run continues as the new version"
      OSE_DEPLOY_REEXEC=1 exec "$INFRA_DIR/deploy.sh" --no-pull ${reexec_args[@]+"${reexec_args[@]}"}
    fi
  fi
fi

# ---------------------------------------------------------------------------
# Required values. The compose check further down catches a variable that is
# missing from .env, but an empty one passes it and fails later, inside a
# workflow. These are the ones the stack cannot work without, so an empty value
# stops the run before anything changes. Only names are printed, never values.
# ---------------------------------------------------------------------------
REQUIRED_VALUES=(N8N_HOST APPLY_HOST POSTGRES_PASSWORD N8N_ENCRYPTION_KEY AI_API_KEY SLACK_CHANNEL SMTP_FROM OC_WEBHOOK_KEY)

# Reads one value the way docker compose reads .env: the last line for the name
# wins, an `export ` prefix is allowed, a quoted value ends at its closing
# quote, and an unquoted value ends where a space and `#` start a comment.
env_value() {
  local raw
  raw=$(sed -n -E "s/^[[:space:]]*(export[[:space:]]+)?$1[[:space:]]*=//p" "$INFRA_DIR/.env" | tail -n 1 | tr -d '\r')
  raw="${raw#"${raw%%[![:space:]]*}"}"
  case "$raw" in
    \"*) raw="${raw#\"}"; raw="${raw%%\"*}" ;;
    \'*) raw="${raw#\'}"; raw="${raw%%\'*}" ;;
    *) raw="${raw%%[[:space:]]#*}" ;;
  esac
  raw="${raw%"${raw##*[![:space:]]}"}"
  printf '%s' "$raw"
}

# DRY_RUN_RECIPIENT receives every suppressed applicant email, and the pipeline
# suppresses unless DRY_RUN is exactly false, the same test the render nodes use.
if [ "$(env_value DRY_RUN | tr '[:upper:]' '[:lower:]')" != false ]; then
  REQUIRED_VALUES+=(DRY_RUN_RECIPIENT)
fi

empty=()
for name in "${REQUIRED_VALUES[@]}"; do
  [ -n "$(env_value "$name")" ] || empty+=("$name")
done
if [ ${#empty[@]} -gt 0 ]; then
  die "empty or missing in $INFRA_DIR/.env: ${empty[*]}. Set them, then the next run deploys. Nothing was changed"
fi
# Caddy accepts no other shape, so a mistyped key would refuse every Open
# Collective webhook without a word.
if ! [[ "$(env_value OC_WEBHOOK_KEY)" =~ ^[0-9a-f]{64}$ ]]; then
  die "OC_WEBHOOK_KEY in $INFRA_DIR/.env is not 64 characters of 0-9 and a-f, as openssl rand -hex 32 makes it. Nothing was changed"
fi

# ---------------------------------------------------------------------------
# Infra. The marker names the last commit whose infra was applied, so a failed
# apply is retried on the next run instead of being skipped because the
# fast-forward already happened.
# ---------------------------------------------------------------------------

# Every compose call names the live project and the box's real .env, so a dry
# run against files extracted to a temporary directory still describes this
# stack and not a new one.
project=$(docker compose --project-directory "$INFRA_DIR" config --format json \
  | python3 -c 'import json, sys; print(json.load(sys.stdin)["name"])')

compose() {
  docker compose -p "$project" --project-directory "$src" \
    -f "$src/docker-compose.yml" --env-file "$INFRA_DIR/.env" "$@"
}

configured_image() {
  compose config --format json | python3 -c '
import json, sys
print(json.load(sys.stdin)["services"][sys.argv[1]]["image"])' "$1"
}

running_image() {
  local id
  id=$(compose ps -q "$1")
  [ -n "$id" ] || return 0
  docker inspect --format '{{.Config.Image}}' "$id"
}

# A recreated n8n takes 30 to 60 seconds to boot, and Caddy answers 502 until
# it does, so the workflow sync waits for /healthz instead of failing on it.
# The workflow sync needs the public API, and /healthz is not enough to know it
# is there. n8n answers /healthz as soon as its web server listens, seconds
# before it mounts /api/v1, and a sync started in that gap fails with "Cannot
# GET /api/v1/workflows". So this waits for the API itself, with the same key
# the sync uses. The key reaches curl on stdin, never as an argument.
# Right after a restart the data table route can still answer 200 with a body
# that is not JSON while the workflow route already works, and the column step
# then fails. So both routes must answer 200 with JSON.
api_answers() {
  local key="${N8N_API_KEY:-}"
  [ -n "$key" ] || key=$(tr -d '[:space:]' < "$N8N_API_KEY_FILE")
  printf 'header = "X-N8N-API-KEY: %s"\n' "$key" \
    | curl -s -o /dev/null -w '%{http_code} %{content_type}' --max-time 5 -K - "$N8N_API_URL/api/v1/$1" \
    || true
}

answers_json() {
  case "$(api_answers "$1")" in
    "200 application/json"*) return 0 ;;
    *) return 1 ;;
  esac
}

wait_for_n8n() {
  local try
  for ((try = 1; try <= HEALTH_TRIES; try++)); do
    if answers_json "workflows?limit=1" && answers_json "data-tables?limit=1"; then
      say "n8n is up and its API answers"
      return 0
    fi
    [ "$try" -lt "$HEALTH_TRIES" ] && sleep "$HEALTH_INTERVAL"
  done
  return 1
}

applied=""
if [ -f "$MARKER" ]; then
  applied=$(tr -d '[:space:]' < "$MARKER")
  git -C "$REPO" cat-file -e "${applied}^{commit}" 2>/dev/null || {
    echo "WARNING: the infra marker names ${applied:0:8}, which this checkout does not have. Applying everything" >&2
    applied=""
  }
fi

compose_changed=false
caddy_changed=false
units=()
apt_files=()
if [ -z "$applied" ]; then
  say "no infra marker, so this is a full apply"
  compose_changed=true
  caddy_changed=true
  for f in "$src"/systemd/*; do units+=("$(basename "$f")"); done
  for f in "$src"/apt/*; do [ -f "$f" ] && apt_files+=("$(basename "$f")"); done
elif [ "$applied" != "$target" ]; then
  while IFS= read -r path; do
    case "$path" in
      "$INFRA/docker-compose.yml") compose_changed=true ;;
      "$INFRA/Caddyfile") caddy_changed=true ;;
      "$INFRA"/systemd/*)
        if [ -f "$src/systemd/$(basename "$path")" ]; then
          units+=("$(basename "$path")")
        else
          echo "WARNING: $path was deleted in git. Disable and remove it from $UNIT_DIR by hand" >&2
        fi ;;
      "$INFRA"/apt/*)
        if [ -f "$src/apt/$(basename "$path")" ]; then
          apt_files+=("$(basename "$path")")
        else
          echo "WARNING: $path was deleted in git. Remove it from $APT_CONF_DIR by hand" >&2
        fi ;;
    esac
  done < <(git -C "$REPO" diff --name-only "$applied" "$target" -- "$INFRA")
fi

# Every run, not only after a change, checks the apt settings against git and
# that every timer in git is switched on. A run that missed them, such as the
# one that first brought them while still executing an older deploy.sh, is then
# repaired by the next run instead of never.
for f in "$src"/apt/*; do
  [ -f "$f" ] || continue
  a=$(basename "$f")
  cmp -s "$f" "$APT_CONF_DIR/$a" && continue
  case " ${apt_files[*]-} " in *" $a "*) ;; *) apt_files+=("$a") ;; esac
done
timers_off=()
for f in "$src"/systemd/*.timer; do
  [ -f "$f" ] || continue
  t=$(basename "$f")
  # Switching the deploy timer off is how a person pauses deploys, so a manual
  # run never switches it back on.
  [ "$t" = ose-deploy.timer ] && continue
  [ "$(systemctl is-enabled "$t" 2>/dev/null || true)" = enabled ] || timers_off+=("$t")
done

if [ "$compose_changed" = true ] || [ "$caddy_changed" = true ]; then
  # Compose only warns about a variable missing from .env and substitutes an
  # empty string, which is how a new variable would reach production empty.
  err=$(mktemp)
  if ! compose config --quiet 2>"$err"; then
    cat "$err" >&2; rm -f "$err"
    die "docker compose config failed. Nothing was changed"
  fi
  unset_count=$(grep -c 'is not set' "$err" || true)
  if [ "$unset_count" -gt 0 ]; then
    cat "$err" >&2; rm -f "$err"
    die "$unset_count variable(s) missing from $INFRA_DIR/.env. Add them, then the next run applies this. Nothing was changed"
  fi
  rm -f "$err"
fi

if [ "$caddy_changed" = true ]; then
  compose run --rm --no-deps -T caddy \
    caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null \
    || die "the Caddyfile does not validate. Nothing was changed"
fi

n8n_upgrade=false
if [ "$compose_changed" = true ]; then
  want=$(configured_image n8n)
  have=$(running_image n8n)
  if [ "$want" != "$have" ]; then
    n8n_upgrade=true
    say "n8n image: running '${have:-none}', configured '$want'"
  fi
fi

if [ "$dry_run" = true ]; then
  [ "$compose_changed" = true ] && say "would run: docker compose up -d"
  [ "$n8n_upgrade" = true ] && say "would back up the database first, because the n8n image changes"
  [ "$caddy_changed" = true ] && say "would recreate caddy"
  for u in ${units[@]+"${units[@]}"}; do say "would install $u"; done
  for a in ${apt_files[@]+"${apt_files[@]}"}; do say "would install apt setting $a"; done
  for t in ${timers_off[@]+"${timers_off[@]}"}; do say "would enable $t"; done
  if [ "$compose_changed" = false ] && [ "$caddy_changed" = false ] && [ ${#units[@]} -eq 0 ] && [ ${#apt_files[@]} -eq 0 ] && [ ${#timers_off[@]} -eq 0 ]; then
    say "no infra changes"
  fi
else
  # Each n8n upgrade leaves the previous image behind, about 1.7 GB, on a disk
  # that cannot grow. Only images no container uses go, so whatever runs stays.
  # Every run does this, so space freed by a merge does not wait for a change.
  # It comes before the backup, which refuses to run on a nearly full disk and
  # would otherwise block the upgrade that frees it, run after run.
  if ! prune_out=$(docker image prune -af 2>&1); then
    echo "WARNING: removing unused Docker images failed, and the deploy goes on: $prune_out" >&2
  else
    reclaimed=$(printf '%s\n' "$prune_out" | sed -n 's/^Total reclaimed space: //p')
    if [ -n "$reclaimed" ] && [ "$reclaimed" != "0B" ]; then
      say "removed unused Docker images, $reclaimed freed"
    fi
  fi
  if [ "$n8n_upgrade" = true ]; then
    say "backing up before the n8n image changes"
    "$BACKUP" || die "the backup failed, so the n8n image was not changed"
  fi
  if [ "$compose_changed" = true ]; then
    compose up -d
  fi
  if [ "$caddy_changed" = true ]; then
    # Git replaces a file with a new inode, and a single-file bind mount keeps
    # the old one, so only a new container sees the new Caddyfile.
    compose up -d --no-deps --force-recreate caddy
  fi
  if [ ${#units[@]} -gt 0 ]; then
    for u in "${units[@]}"; do
      sudo install -m 644 "$src/systemd/$u" "$UNIT_DIR/$u"
      say "installed $u"
    done
    sudo systemctl daemon-reload
    # A timer that was installed just now is not enabled yet either.
    for u in "${units[@]}"; do
      case "$u" in
        ose-deploy.timer) ;;
        *.timer) case " ${timers_off[*]-} " in *" $u "*) ;; *) timers_off+=("$u") ;; esac ;;
      esac
    done
  fi
  # A timer that arrives through git is switched on here, so nobody does it on
  # the box. Only a timer that is not enabled is touched.
  for t in ${timers_off[@]+"${timers_off[@]}"}; do
    sudo systemctl enable --now "$t" >/dev/null 2>&1
    say "enabled $t"
  done
  if [ ${#apt_files[@]} -gt 0 ]; then
    # The box patches itself: security updates daily, Docker's packages
    # included, and a reboot when a kernel update needs one. The settings live
    # in git like everything else, so nobody configures them by hand.
    if [ "$(dpkg-query -W -f='${Status}' unattended-upgrades 2>/dev/null | grep -c 'install ok installed' || true)" -eq 0 ]; then
      sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq unattended-upgrades
      say "installed unattended-upgrades"
    fi
    for a in "${apt_files[@]}"; do
      sudo install -m 644 "$src/apt/$a" "$APT_CONF_DIR/$a"
      say "installed apt setting $a"
    done
  fi
  mkdir -p "$STATE_DIR"
  echo "$target" > "$MARKER"
  if [ "$compose_changed" = false ] && [ "$caddy_changed" = false ] && [ ${#units[@]} -eq 0 ] && [ ${#apt_files[@]} -eq 0 ] && [ ${#timers_off[@]} -eq 0 ]; then
    say "no infra changes"
  else
    say "infra applied at ${target:0:8}"
  fi
fi

# ---------------------------------------------------------------------------
# Workflows. The same checks CI runs on every pull request. An export
# that fails one is a defect that has reached main before, and it must not
# reach the instance.
# ---------------------------------------------------------------------------
if [ -f "$CHECK" ]; then
  python3 "$CHECK" "$dir"
else
  echo "WARNING: no $CHECK, so the export checks did not run" >&2
fi

# ---------------------------------------------------------------------------
# n8n must answer before anything reads it, on every run and not only after
# this run restarted it. unattended-upgrades restarts Docker when it updates
# Docker's packages, and every container with it, so a run that starts in the
# minute after that meets a 502 from Caddy although it changed nothing itself.
# When n8n already answers, this costs two requests.
# ---------------------------------------------------------------------------
n8n_down="the n8n API at $N8N_API_URL did not answer on /api/v1/workflows and /api/v1/data-tables with JSON. The deploy key needs the workflow:list and dataTable:read scopes"
if [ "$dry_run" = true ]; then
  wait_for_n8n || die "$n8n_down"
else
  wait_for_n8n || die "$n8n_down. Any infra change is applied, and the next run syncs the workflows"
fi

# ---------------------------------------------------------------------------
# Columns. A pull request that adds a column to automation/docs/data-tables.md
# usually ships the workflow that writes it, and a data table node writing to
# a column the table lacks fails on every row it touches. So the columns go in
# first, and a run that cannot add them stops before the workflows change.
# The script only adds: it never removes, renames or retypes a column.
# ---------------------------------------------------------------------------
if [ -f "$TABLE" ]; then
  table_args=()
  [ "$dry_run" = true ] && table_args+=(--dry-run)
  python3 "$TABLE" ${table_args[@]+"${table_args[@]}"} \
    || die "could not bring the ose_applications columns up to date, so the workflows were not synced. The deploy key needs the dataTable:read and dataTableColumn:create scopes"
else
  echo "WARNING: no $TABLE, so no data table column was added" >&2
fi

python3 "$SYNC" --dir "$dir" ${sync_args[@]+"${sync_args[@]}"}
