#!/usr/bin/env bash
# Runs `backup-key.sh rehearse` against a real Postgres of production's version. The
# editor and SSH are stubs, and the "box" is a directory plus that container, so this
# reaches no server and needs no vault.
#
#   automation/test/restore-rehearsal.sh
#
# Needs docker and age. REHEARSAL_PG names a running Postgres container to use instead,
# such as one a stopped n8n has filled.
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
SCRIPT="$HERE/../scripts/backup-key.sh"
command -v age-keygen >/dev/null || { echo "restore-rehearsal: age is missing, so nothing was tested" >&2; exit 1; }
REAL_DOCKER=$(command -v docker) || { echo "restore-rehearsal: docker is missing, so nothing was tested" >&2; exit 1; }
LAB=$(mktemp -d)
PG="${REHEARSAL_PG:-ose-rehearsal-$$}"
finished=false
case_name=setup
cleanup() {
  rc=$?
  [ $rc -eq 0 ] || [ "$finished" = true ] || echo "restore-rehearsal: the test itself stopped with $rc in [$case_name]"
  [ -n "${REHEARSAL_PG:-}" ] || "$REAL_DOCKER" rm -f -v "$PG" >/dev/null 2>&1 || true
  rm -rf "$LAB"
}
trap cleanup EXIT

BIN="$LAB/bin"; BOX="$LAB/box"; export LAB BOX PG REAL_DOCKER
mkdir -p "$BIN" "$LAB/home" "$BOX/.config/ose-backup" "$BOX/backups"
cat > "$BIN/nano" <<'EOF'
#!/usr/bin/env bash
for f in "$@"; do :; done
cat "$LAB/$(cat "$LAB/paste")" > "$f"
EOF
cat > "$BIN/ssh" <<'EOF'
#!/usr/bin/env bash
echo "$2" >> "$LAB/ssh-commands"
HOME="$BOX" bash -c "$2"
EOF
# docker compose --project-directory {DIR} exec -T postgres {COMMAND...}
cat > "$BIN/docker" <<'EOF'
#!/usr/bin/env bash
[ "$1 $2 $4 $5 $6" = "compose --project-directory exec -T postgres" ] || { echo "unexpected: docker $*" >&2; exit 9; }
shift 6
exec "$REAL_DOCKER" exec -i "$PG" "$@"
EOF
cat > "$BIN/df" <<'EOF'
#!/usr/bin/env bash
printf 'Filesystem 1M-blocks Used Available Capacity Mounted\n/dev/x 9 9 %s 9%% /\n' "$(cat "$LAB/free")"
EOF
chmod +x "$BIN"/*

query() { "$REAL_DOCKER" exec -i "$PG" psql -U n8n -d "$1" -v ON_ERROR_STOP=1 -qtAc "$2"; }
if [ -z "${REHEARSAL_PG:-}" ]; then
  image=$(sed -n 's/^ *image: \(postgres:.*\)$/\1/p' "$HERE/../infra/docker-compose.yml")
  "$REAL_DOCKER" run -d --name "$PG" -e POSTGRES_USER=n8n -e POSTGRES_PASSWORD=x -e POSTGRES_DB=n8n "$image" >/dev/null
  # The image starts Postgres once to set it up, on a socket only, so ask over TCP.
  ready=false
  for _ in $(seq 60); do
    if "$REAL_DOCKER" exec "$PG" pg_isready -q -h 127.0.0.1 -U n8n -d n8n; then ready=true; break; fi
    sleep 1
  done
  [ "$ready" = true ] || { echo "restore-rehearsal: Postgres did not start"; exit 1; }
  # Ids are mixed case in n8n, so an unquoted table name would fail here.
  query n8n "CREATE TABLE data_table (id text, name text);
    CREATE TABLE workflow_entity (id text); CREATE TABLE credentials_entity (id text);
    CREATE TABLE \"data_table_user_aB3x\" (id int PRIMARY KEY, contact_email text);
    INSERT INTO data_table VALUES ('aB3x', 'ose_applications'), ('zz', 'other');
    INSERT INTO workflow_entity VALUES ('1'), ('2'); INSERT INTO credentials_entity VALUES ('1');
    INSERT INTO \"data_table_user_aB3x\" VALUES (1, 'person@example.org'), (2, 'x'), (3, 'y');"
fi

age-keygen -o "$LAB/right" 2>/dev/null
age-keygen -o "$LAB/wrong" 2>/dev/null
recipient=$(age-keygen -y "$LAB/right")
printf 'BACKUP_AGE_RECIPIENT=%s\n' "$recipient" > "$BOX/.config/ose-backup/backup.env"
dump() { "$REAL_DOCKER" exec "$PG" pg_dump -U n8n --clean --if-exists n8n; }
seal() { gzip | age -r "$recipient" > "$BOX/backups/$1"; }
echo "not the newest" | seal n8n-2026-01-01T000000Z.sql.gz.age
touch -t 202601010000 "$BOX/backups/n8n-2026-01-01T000000Z.sql.gz.age"
GOOD=n8n-2026-01-02T000000Z.sql.gz.age
dump > "$LAB/plain.sql"
seal "$GOOD" < "$LAB/plain.sql"

failures=0
fail() { echo "FAIL [$case_name] $*"; sed 's/^/    > /' "$LAB/out"; failures=$((failures + 1)); }
says() { [ "$(grep -c -e "$1" "$LAB/out" || true)" -gt 0 ] || fail "does not say: $1"; }
databases() { query postgres "SELECT count(*) FROM pg_database WHERE datname = 'ose_restore_check'"; }
live() { dump | grep -v -e '^\\restrict' -e '^\\unrestrict' | cksum; }
before=$(live)
# run <name> <what is pasted> <free MiB> <expected exit code>
run() {
  case_name="$1"; echo "$2" > "$LAB/paste"; echo "$3" > "$LAB/free"; : > "$LAB/ssh-commands"
  rc=0; printf '\n' | PATH="$BIN:$PATH" HOME="$LAB/home" "$SCRIPT" rehearse > "$LAB/out" 2>&1 || rc=$?
  [ "$rc" -eq "$4" ] || fail "exit $rc, not $4"
  [ "$(databases)" = 0 ] || fail "the scratch database stayed"
  [ "$(live)" = "$before" ] || fail "the live database changed"
  [ "$(grep -c -e 'AGE-SECRET-KEY-1[0-9A-Z]' "$LAB/ssh-commands" || true)" -eq 0 ] || fail "the key went to the box"
  [ "$(grep -c -e 'AGE-SECRET-KEY-1[0-9A-Z]' -e 'person@example' "$LAB/out" || true)" -eq 0 ] || fail "a key or an address was printed"
}

run "the newest backup restores" right 999999 0
says "OK: $GOOD restores"
[ -n "${REHEARSAL_PG:-}" ] || says '^applications  *3  3$'
[ -z "${REHEARSAL_PG:-}" ] || cat "$LAB/out"
query postgres "CREATE DATABASE ose_restore_check OWNER n8n" >/dev/null
run "a scratch database left by a run that was cut is replaced" right 999999 0
run "a full disk stops it before anything is created" right 100 1
says 'only 100 MiB is'
[ "$(grep -c 'gunzip' "$LAB/ssh-commands" || true)" -eq 0 ] || fail "it loaded the backup anyway"
run "another key is refused" wrong 999999 1
says 'does not fit the box'

NEW="$BOX/backups/n8n-2026-01-03T000000Z.sql.gz.age"
head -c 200 "$BOX/backups/$GOOD" > "$NEW"
run "a backup that was cut off" right 999999 1
says 'did not restore'
if [ -z "${REHEARSAL_PG:-}" ]; then
  # A second row with the same id. Postgres quotes the row in the full error.
  sed 's/^2	x$/1	person@example.org/' "$LAB/plain.sql" | seal "${NEW##*/}"
  run "a backup with a row Postgres refuses" right 999999 1
  says 'did not restore'
  grep -v '^[123]	' "$LAB/plain.sql" | seal "${NEW##*/}"
  run "a backup without the applications" right 999999 1
  says 'missing something'
  { cat "$LAB/plain.sql"; echo 'CREATE TABLE public.extra (id int);'; } | seal "${NEW##*/}"
  run "a backup with other tables" right 999999 1
  says 'number of tables differs'
fi
rm -f "$BOX"/backups/*
run "no backup at all" right 999999 1
says 'no encrypted backup'

finished=true
[ "$failures" -eq 0 ] || { echo "$failures assertion(s) failed"; exit 1; }
echo "restore-rehearsal: all cases passed"
