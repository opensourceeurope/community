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
mkdir -p "$BIN" "$LAB/tmp" "$LAB/home" "$BOX/.config/ose-backup" "$BOX/backups"
cat > "$BIN/nano" <<'EOF'
#!/usr/bin/env bash
for f in "$@"; do :; done
cat "$LAB/$(cat "$LAB/paste")" > "$f"
EOF
cat > "$BIN/ssh" <<'EOF'
#!/usr/bin/env bash
master=
while [ "${1#-}" != "$1" ]; do
  case "$1" in -o) shift 2 ;; -O) echo closed >> "$LAB/ssh-closed"; exit 0 ;; -fN) shift; master=1 ;; *) echo "unexpected ssh option $1" >&2; exit 9 ;; esac
done
if [ -n "$master" ]; then
  [ "$(cat "$LAB/cut")" != hang-login ] || { touch "$LAB/hanging"; sleep 2; }
  exit "$(cat "$LAB/login")"
fi
echo "$2" >> "$LAB/ssh-commands"
[ "$(cat "$LAB/cut")" = no ] || case "$2:$(cat "$LAB/cut")" in
  *gunzip*:hang-load) touch "$LAB/hanging"; sleep 2; exit 255 ;;
  *:hang-counts) [ "$(grep -c gunzip "$LAB/ssh-commands")" -eq 0 ] || [ -e "$LAB/hanging" ] || case "$2" in *gunzip*) ;; *) touch "$LAB/hanging"; sleep 2 ;; esac ;;
  *:hang-*) ;;
  *gunzip*) kill -TERM "$(cat "$LAB/pid")"; sleep 1; exit 255 ;; esac
HOME="$BOX" bash -c "$2"
EOF
# docker compose --project-directory {DIR} exec -T postgres {COMMAND...}
cat > "$BIN/docker" <<'EOF'
#!/usr/bin/env bash
[ "$1 $2 $4 $5" = "compose --project-directory exec -T" ] || { echo "unexpected: docker $*" >&2; exit 9; }
shift 5
env=()
if [ "$1" = -e ]; then env=(-e "$2"); shift 2; fi
[ "$1" = postgres ] || { echo "unexpected service $1" >&2; exit 9; }
shift
exec "$REAL_DOCKER" exec -i ${env[@]+"${env[@]}"} "$PG" "$@"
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
    INSERT INTO \"data_table_user_aB3x\" SELECT n, 'y' FROM generate_series(3, 30) n;
    INSERT INTO \"data_table_user_aB3x\" VALUES (1, 'person@example.org'), (2, 'x');"
fi

age-keygen -o "$LAB/right" 2>/dev/null
age-keygen -o "$LAB/wrong" 2>/dev/null
recipient=$(age-keygen -y "$LAB/right")
printf 'BACKUP_AGE_RECIPIENT=%s\n' "$recipient" > "$BOX/.config/ose-backup/backup.env"
dump() { "$REAL_DOCKER" exec "$PG" pg_dump -U n8n --clean --if-exists n8n; }
seal() { gzip | age -r "$recipient" > "$BOX/backups/$1"; }
echo "not the newest" | seal n8n-2026-01-01T000000Z.sql.gz.age
touch -t 202501010000 "$BOX/backups/n8n-2026-01-01T000000Z.sql.gz.age"
GOOD=n8n-2026-01-02T000000Z.sql.gz.age
dump > "$LAB/plain.sql"
seal "$GOOD" < "$LAB/plain.sql"
no_rows_in_log() { [ "$("$REAL_DOCKER" logs "$PG" 2>&1 | grep -c 'person@example' || true)" -eq 0 ] || fail "Postgres logged an address"; }

failures=0
fail() { echo "FAIL [$case_name] $*"; sed 's/^/    > /' "$LAB/out"; failures=$((failures + 1)); }
says() { [ "$(grep -c -e "$1" "$LAB/out" || true)" -gt 0 ] || fail "does not say: $1"; }
databases() { query postgres "SELECT count(*) FROM pg_database WHERE datname = 'ose_restore_check'"; }
live() { dump | grep -v -e '^\\restrict' -e '^\\unrestrict' | cksum; }
before=$(live)
echo 0 > "$LAB/login"; echo no > "$LAB/cut"
# Nothing of a run may stay on this machine, and its connection is closed.
after() {
  [ -z "$(ls -A "$LAB/tmp")" ] || fail "files stayed on this machine, maybe the key"
  [ ! -s "$LAB/ssh-commands" ] || [ -s "$LAB/ssh-closed" ] || fail "the connection stayed open"
}
# run <name> <what is pasted> <free MiB> <expected exit code>
run() {
  case_name="$1"; echo "$2" > "$LAB/paste"; echo "$3" > "$LAB/free"; : > "$LAB/ssh-commands"; : > "$LAB/ssh-closed"
  rc=0; printf '\n' | PATH="$BIN:$PATH" HOME="$LAB/home" TMPDIR="$LAB/tmp" bash -c 'echo $$ > "$LAB/pid"; exec "$0" rehearse' "$SCRIPT" > "$LAB/out" 2>&1 || rc=$?
  [ "$rc" -eq "$4" ] || fail "exit $rc, not $4"
  [ "$(databases)" = 0 ] || fail "the scratch database stayed"
  after "$4"
  [ "$(live)" = "$before" ] || fail "the live database changed"
  [ "$(grep -c -e 'AGE-SECRET-KEY-1[0-9A-Z]' "$LAB/ssh-commands" || true)" -eq 0 ] || fail "the key went to the box"
  [ "$(grep -c -e 'AGE-SECRET-KEY-1[0-9A-Z]' -e 'person@example' "$LAB/out" || true)" -eq 0 ] || fail "a key or an address was printed"
}

run "the newest backup restores" right 999999 0
says "OK: $GOOD restores"
[ -n "${REHEARSAL_PG:-}" ] || says '^applications  *30  30$'
[ -z "${REHEARSAL_PG:-}" ] || cat "$LAB/out"
query postgres "CREATE DATABASE ose_restore_check OWNER n8n" >/dev/null
run "a scratch database left by a run that was cut is replaced" right 999999 0
run "a full disk stops it before anything is created" right 100 1
says 'only 100 MiB is'
[ "$(grep -c 'gunzip' "$LAB/ssh-commands" || true)" -eq 0 ] || fail "it loaded the backup anyway"
echo 255 > "$LAB/login"
run "a login that fails" right 999999 1
says 'could not log in'
[ ! -s "$LAB/ssh-commands" ] || fail "it went on without a connection"
echo 0 > "$LAB/login"
echo yes > "$LAB/cut"
run "a run that is interrupted" right 999999 1
says 'interrupted before it finished'
# A window of its own with an interactive shell, as a person has it, closed while the
# script works at that point. The window sends its signal more than once.
closed_window() {
  case_name="the window with $1 is closed during the $2"
  echo "hang-$2" > "$LAB/cut"; : > "$LAB/ssh-commands"; : > "$LAB/ssh-closed"; : > "$LAB/out"
  rm -f "$LAB/hanging" "$LAB/pid"
  PATH="$BIN:$PATH" HOME="$LAB/home" TMPDIR="$LAB/tmp" python3 - "$1" "$SCRIPT" "$LAB" <<'EOF' || fail "the run did not start or did not end"
import os, pty, select, sys, time
shell, script, lab = sys.argv[1:]
until = time.time() + 40
seen, window = b"", None
def drain():
    """Reads what the window shows, because zsh waits until somebody has."""
    global seen
    if window is None: time.sleep(0.1)
    elif select.select([window], [], [], 0.1)[0]: seen += os.read(window, 4096)
def wait(done):
    while not done():
        if time.time() > until: sys.exit(1)
        drain()
def gone():
    try: os.kill(int(open(lab + "/pid").read()), 0)
    except ProcessLookupError: return True
pid, window = pty.fork()
if pid == 0:
    os.environ["PS1"] = "ready>"
    os.execvp(shell, [shell, "-f", "-i"] if shell == "zsh" else [shell, "--norc", "-i"])
wait(lambda: b"ready>" in seen)
os.write(window, f"bash -c 'echo $$ > {lab}/pid; exec {script} rehearse'\n".encode())
wait(lambda: b"Press Enter" in seen)
os.write(window, b"\n")
wait(lambda: os.path.exists(lab + "/hanging"))
os.close(window)
window = None
wait(gone)
EOF
  [ "$(databases)" = 0 ] || fail "the scratch database stayed"
  after
  echo no > "$LAB/cut"
}
for shell in bash zsh; do
  command -v "$shell" >/dev/null || continue
  for point in login load counts; do closed_window "$shell" "$point"; done
done
echo no > "$LAB/cut"
run "another key is refused" wrong 999999 1
says 'does not fit the box'

NEW="$BOX/backups/n8n-2026-01-03T000000Z.sql.gz.age"
head -c 200 "$BOX/backups/$GOOD" > "$NEW"
run "a backup that was cut off" right 999999 1
says 'did not restore'
if [ -z "${REHEARSAL_PG:-}" ]; then
  # An address where a number belongs. Postgres quotes it in the error itself.
  sed 's/^2	x$/person@example.org	x/' "$LAB/plain.sql" | seal "${NEW##*/}"
  run "a backup with a row Postgres refuses" right 999999 1
  says 'did not restore'
  says 'ERROR:  22P02'
  no_rows_in_log
  grep -v -E '^(2	x|1[0-9]	y)$' "$LAB/plain.sql" | seal "${NEW##*/}"
  run "a backup without some applications" right 999999 1
  says 'are not in the backup'
  sed '/ADD CONSTRAINT/s/.*/ALTER COLUMN id SET NOT NULL;/' "$LAB/plain.sql" | seal "${NEW##*/}"
  run "a backup without the keys" right 999999 1
  says 'keys or indexes differ'
  grep -v -E '^[0-9]+	(x|y|person.*)$' "$LAB/plain.sql" | seal "${NEW##*/}"
  run "a backup without the applications" right 999999 1
  says 'missing something'
  { cat "$LAB/plain.sql"; echo 'CREATE TABLE public.extra (id int);'; } | seal "${NEW##*/}"
  run "a backup with other tables" right 999999 1
  says 'keys or indexes differ'
fi
rm -f "$NEW"
gzip < "$LAB/plain.sql" | age -r "$(age-keygen -y "$LAB/wrong")" > "$NEW"
run "a backup made with the key before this one" right 999999 1
says 'made with an older key'
rm -f "$NEW"; touch -t 202601020000 "$BOX/backups/$GOOD"; touch -t 202501010000 "$BOX"/backups/*-01T*
run "backups that stopped long ago" right 999999 1
says 'hours old'
rm -f "$BOX"/backups/*
run "no backup at all" right 999999 1
says 'no encrypted backup'

finished=true
[ "$failures" -eq 0 ] || { echo "$failures assertion(s) failed"; exit 1; }
echo "restore-rehearsal: all cases passed"
