#!/usr/bin/env bash
# Back up everything that cannot be recreated from git.
#
# One Postgres database holds n8n's workflows, its credentials, AND the
# ose_applications Data table with applicant state — so this single dump is the
# whole backup. Workflow JSON in automation/n8n/ is a copy for review, not a
# restore path: it carries no credentials and no applicant rows.
#
# The dump stays on this box for KEEP_DAYS. When ~/.config/ose-backup/backup.env
# exists, the dump is encrypted with age on its way to the disk, so no readable
# copy is ever written, and the same file also goes to the off-box bucket. The key
# that opens it is only in the password vault, never on this box.
#
# Run from anywhere. Installed as a daily timer by the runbook in README.md.
set -euo pipefail

INFRA_DIR="${INFRA_DIR:-$HOME/community/automation/infra}"
DEST="${DEST:-$HOME/backups}"
KEEP_DAYS="${KEEP_DAYS:-3}"
CONFIG="${BACKUP_CONFIG:-$HOME/.config/ose-backup/backup.env}"
# Space left free for Postgres after a write. The dumps share its disk, and a
# backup that fills that disk stops n8n.
MIN_FREE_MB="${MIN_FREE_MB:-1024}"
case "$MIN_FREE_MB" in
  ''|*[!0-9]*) echo "ERROR: MIN_FREE_MB must be a whole number of MiB, not '$MIN_FREE_MB'" >&2; exit 1 ;;
esac
# find prints paths as DEST spells them, and the newest dump is spared by
# comparing against such a path, so a trailing slash would spare nothing.
DEST="${DEST%/}"

mkdir -p "$DEST"
# The log file keeps the history, and stdout still reaches the journal, so
# `journalctl -u ose-backup.service` and the failure alert both see the run.
# A log left by the old unit belongs to root, because systemd created it. The
# run must not fail over that, so it logs to the journal only and says why.
LOG="$DEST/backup.log"
if [ ! -e "$LOG" ] || [ -w "$LOG" ]; then
  exec > >(tee -a "$LOG") 2>&1
else
  echo "WARNING: $LOG is not writable, so this run is logged to the journal only. Fix: sudo chown $(id -un): $LOG" >&2
fi

free_kib() { df -Pk "$DEST" | awk 'NR == 2 { print $4 }'; }
# room_for <KiB> <what>: stop unless writing that many KiB still leaves
# MIN_FREE_MB free.
room_for() {
  local free need
  free=$(free_kib)
  # A df that answers nothing must not read as enough space.
  case "$free" in
    ''|*[!0-9]*) echo "ERROR: could not read the free space on $DEST" >&2; return 1 ;;
  esac
  need=$(( $1 + MIN_FREE_MB * 1024 ))
  if [ "$free" -lt "$need" ]; then
    echo "ERROR: $2 needs about $(( $1 / 1024 )) MiB and ${MIN_FREE_MB} MiB must stay free for Postgres, but only $(( free / 1024 )) MiB is free on $DEST. See what takes the space with: df -h / ; du -sh $DEST ; docker system df" >&2
    return 1
  fi
}

# Read, never sourced: the file holds values, not shell.
setting() {
  sed -n "s/^[[:space:]]*$1[[:space:]]*=[[:space:]]*//p" "$CONFIG" | tail -n 1 | tr -d "\"'" | tr -d '[:space:]'
}
# With a config, a dump is encrypted or the run fails. Falling back to a readable
# one would hide a broken config. Without a config this is a new box, where a
# readable backup beats none.
RECIPIENT=""
if [ -f "$CONFIG" ]; then
  RECIPIENT=$(setting BACKUP_AGE_RECIPIENT)
  [ -n "$RECIPIENT" ] || { echo "ERROR: $CONFIG is missing: BACKUP_AGE_RECIPIENT. Nothing was dumped, because the dump would be readable" >&2; exit 1; }
  command -v age >/dev/null || { echo "ERROR: age is missing: sudo apt-get install -y age. Nothing was dumped, because the dump would be readable" >&2; exit 1; }
fi

# The newest dump is the best guess at the size of the next one.
LAST=""
for f in "$DEST"/n8n-*.sql.gz "$DEST"/n8n-*.sql.gz.age; do
  [ -e "$f" ] || continue
  if [ -z "$LAST" ] || [ "$f" -nt "$LAST" ]; then LAST=$f; fi
done
LAST_KIB=0
if [ -n "$LAST" ]; then
  LAST_KIB=$(( $(stat -c %s "$LAST" 2>/dev/null || stat -f %z "$LAST") / 1024 ))
fi
# Expired dumps go before the new one is written, so their space counts. The
# newest dump always stays, so backups that keep failing never leave the box
# with none.
find "$DEST" \( -name 'n8n-*.sql.gz' -o -name 'n8n-*.sql.gz.age' -o -name 'n8n-*.SUSPECT*' \) -mtime +"$KEEP_DAYS" ! -path "$LAST" -delete
# A killed run cannot remove its own partial file, which may be readable. The hour
# spares a run that is still writing, such as the one before an n8n upgrade.
find "$DEST" -name 'n8n-*.part' -mmin +60 -delete

room_for "$LAST_KIB" "the dump" || exit 1

STAMP=$(date -u +%Y-%m-%dT%H%M%SZ)
OUT="$DEST/n8n-$STAMP.sql.gz"
[ -z "$RECIPIENT" ] || OUT="$OUT.age"
# Written under another name until it passed every check, so a run that dies
# halfway leaves nothing that looks like a backup.
PART="$OUT.part"
WORK=$(mktemp -d)
trap 'rm -rf "$WORK" "$PART"' EXIT

seal() {
  if [ -n "$RECIPIENT" ]; then age -r "$RECIPIENT"; else cat; fi
}

# The tables are counted while the dump streams past, because once it is
# encrypted this box cannot read it back. pipefail makes a failure of any stage,
# pg_dump included, fail the run.
cd "$INFRA_DIR"
umask 077
mkfifo "$WORK/copy"
grep -c '^CREATE TABLE' < "$WORK/copy" > "$WORK/tables" &
counter=$!
if ! docker compose exec -T postgres pg_dump -U n8n --clean --if-exists n8n \
  | tee "$WORK/copy" | gzip | seal > "$PART"; then
  echo "ERROR: the dump failed, so nothing was kept from this run" >&2
  exit 1
fi
wait "$counter" || true
TABLES=$(cat "$WORK/tables")

# A dump that restores nothing is worse than no dump: fail loudly instead of
# leaving a plausible-looking empty file behind.
SIZE=$(stat -c %s "$PART" 2>/dev/null || stat -f %z "$PART")
if [ "$SIZE" -lt 10240 ]; then
  echo "ERROR: dump is only ${SIZE} bytes — refusing to treat this as a backup" >&2
  exit 1
fi
if [ "${TABLES:-0}" -lt 1 ]; then
  echo "ERROR: dump contains no CREATE TABLE — schema missing" >&2
  exit 1
fi
mv "$PART" "$OUT"

echo "$(date -u +%FT%TZ) ok $OUT ($((SIZE/1024)) KiB, ${TABLES} tables, keeping ${KEEP_DAYS}d)"

# Readable dumps from before the box encrypted them, or from before it had a
# config. Each keeps its date, so it expires when it would have. Best effort: the
# backup itself is done, so a failure here only warns, and the next run retries.
if [ -n "$RECIPIENT" ]; then
  for f in "$DEST"/n8n-*.sql.gz "$DEST"/n8n-*.sql.gz.SUSPECT; do
    [ -f "$f" ] || continue
    kib=$(( $(stat -c %s "$f" 2>/dev/null || stat -f %z "$f") / 1024 ))
    if room_for "$kib" "encrypting $f" && age -r "$RECIPIENT" < "$f" > "$PART" \
      && touch -r "$f" "$PART" && mv "$PART" "$f.age"; then
      rm -f "$f"
      echo "encrypted the readable dump $f"
    else
      echo "WARNING: $f is still readable. The next run tries again" >&2
    fi
  done
fi

# ---------------------------------------------------------------------------
# Off-box copy. The local dump above is already written and kept whatever
# happens here, so a failed upload costs the off-box copy and nothing else.
# ---------------------------------------------------------------------------
if [ ! -f "$CONFIG" ]; then
  echo "WARNING: no $CONFIG, so this dump exists only on this box, and anyone who can read the disk can read it" >&2
  exit 0
fi

mode=$(stat -c %a "$CONFIG" 2>/dev/null || stat -f %Lp "$CONFIG")
case "$mode" in
  600|400) ;;
  *) echo "ERROR: $CONFIG is mode $mode, so others can read it: chmod 600 $CONFIG" >&2; exit 1 ;;
esac

missing=""
for name in BACKUP_S3_BUCKET BACKUP_S3_ACCESS_KEY BACKUP_S3_SECRET_KEY; do
  [ -n "$(setting "$name")" ] || missing="$missing $name"
done
BUCKET=$(setting BACKUP_S3_BUCKET)
ACCESS_KEY=$(setting BACKUP_S3_ACCESS_KEY)
SECRET_KEY=$(setting BACKUP_S3_SECRET_KEY)
REGION=$(setting BACKUP_S3_REGION)
REGION="${REGION:-pl-waw}"
ENDPOINT="${BACKUP_S3_ENDPOINT:-https://$BUCKET.s3.$REGION.scw.cloud}"
if [ -n "$missing" ]; then
  echo "ERROR: $CONFIG is missing:$missing" >&2
  exit 1
fi
OBJECT=$(basename "$OUT")

# The key pair reaches curl on stdin, never as an argument.
if ! printf 'user = "%s:%s"\n' "$ACCESS_KEY" "$SECRET_KEY" \
  | curl -sS --fail --max-time 300 -K - \
      --aws-sigv4 "aws:amz:$REGION:s3" \
      -T "$OUT" "$ENDPOINT/$OBJECT" -o /dev/null; then
  echo "ERROR: upload of $OBJECT to $BUCKET failed. The local dump $OUT is kept" >&2
  exit 1
fi

echo "$(date -u +%FT%TZ) ok uploaded $OBJECT to $BUCKET ($REGION)"
