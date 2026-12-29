#!/usr/bin/env bash
# Runs automation/infra/backup.sh with docker, age and curl replaced by stubs,
# and checks that with a config no readable dump ever reaches the disk, that old
# readable ones are encrypted, and the off-box copy: skipped without a config, credentials never in an argument list, and a failed upload that
# fails the run while the local dump stays. Nothing here reaches a bucket.
#
#   automation/test/backup-upload.sh
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
BACKUP="${BACKUP:-$(cd "$HERE/../infra" && pwd)/backup.sh}"
WORK=$(mktemp -d)
finished=false
case_name="setup"
trap 'rc=$?; [ $rc -eq 0 ] || [ "$finished" = true ] || echo "backup-upload: the test itself stopped with $rc in [$case_name]"; rm -rf "$WORK"' EXIT

BIN="$WORK/bin"
mkdir -p "$BIN" "$WORK/infra"
export STUB_LOG="$WORK/calls.log"

# pg_dump output that survives backup.sh's checks: a schema, and enough
# incompressible bytes to clear the 10 KiB floor once gzipped.
cat > "$BIN/docker" <<'EOF'
#!/usr/bin/env bash
echo "docker $*" >> "$STUB_LOG"
echo "CREATE TABLE workflow_entity (id text);"
head -c 30000 /dev/urandom | base64 | sed 's/^/-- /'
exit "${STUB_DUMP_RC:-0}"
EOF
cat > "$BIN/age" <<'EOF'
#!/usr/bin/env bash
echo "age $*" >> "$STUB_LOG"
# What the disk holds while the dump streams through.
ls "$DEST" | sed 's/^/on-disk /' >> "$STUB_LOG"
[ "${STUB_AGE_RC:-0}" -eq 0 ] || exit "$STUB_AGE_RC"
echo "sealed"
cat
EOF
cat > "$BIN/curl" <<'EOF'
#!/usr/bin/env bash
echo "curl $*" >> "$STUB_LOG"
cat > "$(dirname "$STUB_LOG")/curl-config"
for a in "$@"; do
  case "$a" in *.age) [ -f "$a" ] && echo "uploaded-existing $a" >> "$STUB_LOG" ;; esac
done
exit "${STUB_CURL_RC:-0}"
EOF
# Free space on the backup disk, in KiB. The first call answers
# STUB_FREE_KIB, every later one STUB_FREE_KIB_LATER, so a case can run out
# between the dump and its encrypted copy.
cat > "$BIN/df" <<'EOF'
#!/usr/bin/env bash
echo "df $*" >> "$STUB_LOG"
n=$(cat "$STUB_LOG.df" 2>/dev/null || echo 0)
echo $((n + 1)) > "$STUB_LOG.df"
free=${STUB_FREE_KIB:-99999999}
[ "$n" -eq 0 ] || free=${STUB_FREE_KIB_LATER:-$free}
echo "Filesystem 1024-blocks Used Available Capacity Mounted on"
echo "/dev/vda1 19000000 1000 $free 1% /"
EOF
chmod +x "$BIN/docker" "$BIN/age" "$BIN/curl" "$BIN/df"

SECRET="scw-secret-5678"
export PATH="$BIN:$PATH" INFRA_DIR="$WORK/infra" DEST="$WORK/backups" \
  BACKUP_CONFIG="$WORK/backup.env"

write_config() {
  cat > "$WORK/backup.env" <<EOF
BACKUP_S3_BUCKET=ose-n8n-backups
BACKUP_S3_ACCESS_KEY=SCWTESTACCESS
BACKUP_S3_SECRET_KEY=$SECRET
BACKUP_AGE_RECIPIENT=age1testrecipient
EOF
  chmod 600 "$WORK/backup.env"
}

failures=0
rc=0
run() {
  case_name="$1"; shift
  : > "$STUB_LOG"
  rm -f "$STUB_LOG.df"
  rm -rf "$DEST"
  [ -z "${SEED:-}" ] || "$SEED"
  rc=0
  "$BACKUP" > "$WORK/out.log" 2>&1 || rc=$?
}
fail() {
  echo "FAIL [$case_name] $*"
  sed 's/^/    | /' "$STUB_LOG"
  sed 's/^/    > /' "$WORK/out.log"
  failures=$((failures + 1))
}
count() { grep -c -E -e "$1" "$STUB_LOG" || true; }
dumps() { find "$DEST" -name 'n8n-*.sql.gz' | wc -l | tr -d ' '; }
leftovers() { find "$DEST" -name '*.part' | wc -l | tr -d ' '; }
sealed() { find "$DEST" -name '*.age' | wc -l | tr -d ' '; }

run "no config keeps the dump on the box"
[ "$rc" -eq 0 ] || fail "expected exit 0, got $rc"
[ "$(count '^(age|curl) ')" -eq 0 ] || fail "encrypted or uploaded without a config"
[ "$(dumps)" -eq 1 ] || fail "expected one local dump"
[ "$(grep -c 'only on this box' "$WORK/out.log" || true)" -gt 0 ] || fail "no warning that the dump stayed local"
[ "$(grep -c 'ok ' "$DEST/backup.log" || true)" -gt 0 ] || fail "backup.log did not record the run"

write_config
run "a config uploads an encrypted copy"
[ "$rc" -eq 0 ] || fail "expected exit 0, got $rc"
[ "$(count '^age -r age1testrecipient$')" -eq 1 ] || fail "not encrypted to the recipient"
[ "$(count '^uploaded-existing .*\.sql\.gz\.age$')" -eq 1 ] || fail "the upload was not the encrypted file"
[ "$(count 'aws-sigv4 aws:amz:pl-waw:s3 ')" -eq 1 ] || fail "not signed for pl-waw"
[ "$(count 'https://ose-n8n-backups\.s3\.pl-waw\.scw\.cloud/n8n-.*\.sql\.gz\.age')" -eq 1 ] || fail "wrong object URL"
[ "$(count "$SECRET")" -eq 0 ] || fail "the secret key reached an argument list"
[ "$(grep -c -F "$SECRET" "$WORK/curl-config" || true)" -eq 1 ] || fail "the secret key did not reach curl on stdin"
[ "$(sealed)" -eq 1 ] || fail "expected one encrypted dump on the box"
[ "$(head -n 1 "$DEST"/n8n-*.age)" = sealed ] || fail "the dump on the box is not encrypted"
[ "$(dumps)" -eq 0 ] || fail "a readable dump is on the box"
[ "$(count '^on-disk .*\.sql\.gz$')" -eq 0 ] || fail "a readable dump was on the disk during the run"
[ "$(leftovers)" -eq 0 ] || fail "a partial file was left behind"
[ "$(grep -c -E ' ok .* 1 tables' "$WORK/out.log" || true)" -eq 1 ] || fail "the tables were not counted"

STUB_CURL_RC=22 run "a failed upload fails the run and keeps the dump"
[ "$rc" -ne 0 ] || fail "expected a non-zero exit"
[ "$(sealed)" -eq 1 ] || fail "the local dump is gone"
[ "$(dumps)" -eq 0 ] || fail "a readable dump is on the box"

STUB_AGE_RC=1 run "a failed encryption fails the run and leaves nothing readable"
[ "$rc" -ne 0 ] || fail "expected a non-zero exit"
[ "$(dumps)$(sealed)$(leftovers)" = 000 ] || fail "a file was left behind"
[ "$(count '^curl ')" -eq 0 ] || fail "uploaded something"

STUB_DUMP_RC=1 run "a pg_dump that dies halfway leaves nothing that looks like a backup"
[ "$rc" -ne 0 ] || fail "expected a non-zero exit"
[ "$(dumps)$(sealed)$(leftovers)" = 000 ] || fail "a file was left behind"
[ "$(count '^curl ')" -eq 0 ] || fail "uploaded a broken dump"

seed_readable() {
  mkdir -p "$DEST"
  echo old | gzip > "$DEST/n8n-2026-01-01T000000Z.sql.gz"
  touch -t "$(date +%Y%m%d)0000" "$DEST/n8n-2026-01-01T000000Z.sql.gz"
  touch -r "$DEST/n8n-2026-01-01T000000Z.sql.gz" "$WORK/seed-time"
}
SEED=seed_readable run "readable dumps from before are encrypted and keep their date"
[ "$rc" -eq 0 ] || fail "expected exit 0, got $rc"
[ "$(dumps)" -eq 0 ] || fail "a readable dump is still on the box"
[ "$(sealed)" -eq 2 ] || fail "expected the old dump and the new one, encrypted"
old="$DEST/n8n-2026-01-01T000000Z.sql.gz.age"
if [ "$old" -nt "$WORK/seed-time" ] || [ "$old" -ot "$WORK/seed-time" ]; then fail "the old dump lost its date"; fi

seed_expired_sealed() {
  mkdir -p "$DEST"
  for d in 1 2; do
    echo x > "$DEST/n8n-2026-01-0${d}T000000Z.sql.gz.age"
    touch -t "2020010${d}0000" "$DEST/n8n-2026-01-0${d}T000000Z.sql.gz.age"
  done
}
seed_leftovers() {
  mkdir -p "$DEST"
  echo x > "$DEST/n8n-2026-01-01T000000Z.sql.gz.part"
  echo x > "$DEST/n8n-2026-01-01T000000Z.sql.gz.SUSPECT.age"
  touch -t 202001010000 "$DEST"/n8n-*
  echo x > "$DEST/n8n-2026-01-02T000000Z.sql.gz.age.part"
}
SEED=seed_leftovers run "leftovers of killed and refused runs go, a run in progress stays"
[ "$rc" -eq 0 ] || fail "expected exit 0, got $rc"
[ ! -e "$DEST/n8n-2026-01-01T000000Z.sql.gz.part" ] || fail "an old partial file is still there"
[ ! -e "$DEST/n8n-2026-01-01T000000Z.sql.gz.SUSPECT.age" ] || fail "an expired suspect dump is still there"
[ -e "$DEST/n8n-2026-01-02T000000Z.sql.gz.age.part" ] || fail "the partial file of a running backup was deleted"

SEED=seed_expired_sealed run "expired encrypted dumps go, the newest stays"
[ "$rc" -eq 0 ] || fail "expected exit 0, got $rc"
[ ! -e "$DEST/n8n-2026-01-01T000000Z.sql.gz.age" ] || fail "the older expired dump is still there"
[ "$(sealed)" -eq 2 ] || fail "expected the newest old dump and the new one"

chmod 644 "$WORK/backup.env"
run "a readable config is refused"
[ "$rc" -ne 0 ] || fail "expected a non-zero exit"
[ "$(count '^curl ')" -eq 0 ] || fail "uploaded with a world-readable config"

write_config
sed -i.bak '/BACKUP_AGE_RECIPIENT/d' "$WORK/backup.env"
run "a missing setting is named"
[ "$rc" -ne 0 ] || fail "expected a non-zero exit"
[ "$(grep -c 'missing: BACKUP_AGE_RECIPIENT' "$WORK/out.log" || true)" -eq 1 ] || fail "the error does not name the setting"
[ "$(count '^(curl|docker) ')" -eq 0 ] || fail "dumped or uploaded without a recipient"

rm -f "$WORK/backup.env"
case_name="a root-owned log does not stop the backup"
: > "$STUB_LOG"; rm -rf "$DEST"; mkdir -p "$DEST"
echo "old" > "$DEST/backup.log"; chmod 444 "$DEST/backup.log"
rc=0; "$BACKUP" > "$WORK/out.log" 2>&1 || rc=$?
[ "$rc" -eq 0 ] || fail "expected exit 0, got $rc"
[ "$(dumps)" -eq 1 ] || fail "no dump was written"
[ "$(grep -c 'not writable' "$WORK/out.log" || true)" -gt 0 ] || fail "no warning about the unwritable log"
[ "$(grep -c -E ' ok .*tables' "$WORK/out.log" || true)" -gt 0 ] || fail "the ok line did not reach the output"
chmod 644 "$DEST/backup.log"

# A previous dump of 2 MiB, and a disk with less free than that plus the
# headroom: the run stops before pg_dump and writes nothing.
seed_previous() {
  mkdir -p "$DEST"
  head -c 2097152 /dev/zero > "$DEST/n8n-2026-01-01T000000Z.sql.gz"
}
SEED=seed_previous MIN_FREE_MB=1 STUB_FREE_KIB=2500 run "too little space for the dump stops before it"
[ "$rc" -ne 0 ] || fail "expected a non-zero exit"
[ "$(count '^docker ')" -eq 0 ] || fail "dumped with no room for it"
[ "$(dumps)" -eq 1 ] || fail "expected only the previous dump"
[ "$(grep -c 'must stay free for Postgres' "$WORK/out.log" || true)" -eq 1 ] || fail "the error does not say why"

SEED=seed_previous MIN_FREE_MB=1 STUB_FREE_KIB=4000 run "enough space for the dump goes ahead"
[ "$rc" -eq 0 ] || fail "expected exit 0, got $rc"
[ "$(dumps)" -eq 2 ] || fail "expected the previous dump and a new one"

seed_expired() {
  seed_previous
  touch -t 202001010000 "$DEST/n8n-2026-01-01T000000Z.sql.gz"
}
seed_two_expired() {
  seed_expired
  head -c 2048 /dev/zero > "$DEST/n8n-2026-01-02T000000Z.sql.gz"
  touch -t 202001020000 "$DEST/n8n-2026-01-02T000000Z.sql.gz"
}
SEED=seed_two_expired run "expired dumps but the newest go before the new one is written"
[ "$rc" -eq 0 ] || fail "expected exit 0, got $rc"
[ "$(dumps)" -eq 2 ] || fail "expected the newest old dump and the new one"
[ ! -e "$DEST/n8n-2026-01-01T000000Z.sql.gz" ] || fail "the older expired dump is still there"

SEED=seed_expired STUB_FREE_KIB=oops run "an unreadable free space refuses and keeps the only dump"
[ "$rc" -ne 0 ] || fail "expected a non-zero exit"
[ "$(count '^docker ')" -eq 0 ] || fail "dumped without knowing the free space"
[ -e "$DEST/n8n-2026-01-01T000000Z.sql.gz" ] || fail "the only dump was deleted"

SEED=seed_two_expired DEST="$DEST/" MIN_FREE_MB=1 STUB_FREE_KIB=10 run "a failing backup keeps the newest expired dump"
[ "$rc" -ne 0 ] || fail "expected a non-zero exit"
[ ! -e "$DEST/n8n-2026-01-01T000000Z.sql.gz" ] || fail "the older expired dump is still there"
[ -e "$DEST/n8n-2026-01-02T000000Z.sql.gz" ] || fail "the newest dump was deleted"

MIN_FREE_MB=1g run "a MIN_FREE_MB that is not a number is refused"
[ "$rc" -ne 0 ] || fail "expected a non-zero exit"
[ "$(count '^docker ')" -eq 0 ] || fail "dumped with a broken MIN_FREE_MB"
[ "$(grep -c 'whole number of MiB' "$WORK/out.log" || true)" -eq 1 ] || fail "the error does not say why"

write_config
SEED=seed_readable MIN_FREE_MB=1 STUB_FREE_KIB=99999999 STUB_FREE_KIB_LATER=100 run "too little space to encrypt an old dump keeps it and warns"
[ "$rc" -eq 0 ] || fail "expected exit 0, got $rc"
[ "$(dumps)" -eq 1 ] || fail "the old dump is gone"
[ "$(sealed)" -eq 1 ] || fail "the new dump is missing"
[ "$(grep -c 'still readable' "$WORK/out.log" || true)" -eq 1 ] || fail "no warning about the readable dump"
rm -f "$WORK/backup.env"

finished=true
if [ "$failures" -gt 0 ]; then
  echo "$failures assertion(s) failed"
  exit 1
fi
echo "backup-upload: all cases passed"
