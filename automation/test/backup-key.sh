#!/usr/bin/env bash
# Runs automation/scripts/backup-key.sh with real age keys made on the spot. The
# editor, the clipboard and SSH are stubs, and the "box" is a directory, so this
# reaches no server and needs no vault.
#
#   automation/test/backup-key.sh
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
SCRIPT="$HERE/../scripts/backup-key.sh"
command -v age-keygen >/dev/null || { echo "backup-key: age is missing, so nothing was tested" >&2; exit 1; }
LAB=$(mktemp -d)
finished=false
case_name=setup
trap 'rc=$?; [ $rc -eq 0 ] || [ "$finished" = true ] || echo "backup-key: the test itself stopped with $rc in [$case_name]"; rm -rf "$LAB"' EXIT

BIN="$LAB/bin"; BOX="$LAB/box"; export LAB BOX
mkdir -p "$BIN" "$LAB/home" "$BOX/.config/ose-backup"
# What the person pastes. "vault" is what they saved while the script waited, and
# "clipboard.now" is whatever the clipboard holds at that moment.
cat > "$BIN/nano" <<'EOF'
#!/usr/bin/env bash
for f in "$@"; do :; done
cat "$LAB/$(cat "$LAB/paste")" > "$f"
EOF
cat > "$BIN/pbcopy" <<'EOF'
#!/usr/bin/env bash
cat > "$LAB/clipboard.new"
[ ! -s "$LAB/clipboard.new" ] || cp "$LAB/clipboard.new" "$LAB/vault"
mv "$LAB/clipboard.new" "$LAB/clipboard.now"
EOF
cat > "$BIN/ssh" <<'EOF'
#!/usr/bin/env bash
while [ "${1#-}" != "$1" ]; do
  case "$1" in -o) shift 2 ;; -O) exit 0 ;; -fN) shift ;; *) echo "unexpected ssh option $1" >&2; exit 9 ;; esac
done
echo "$1" >> "$LAB/ssh-hosts"; echo "$2" >> "$LAB/ssh-commands"
[ "${STUB_SSH_RC:-0}" -eq 0 ] || exit "$STUB_SSH_RC"
HOME="$BOX" bash -c "$2"
EOF
chmod +x "$BIN"/*
export PATH="$BIN:$PATH" HOME="$LAB/home"
ENV_FILE="$BOX/.config/ose-backup/backup.env"

age-keygen -o "$LAB/right" 2>/dev/null
age-keygen -o "$LAB/wrong" 2>/dev/null
age-keygen -y "$LAB/right" > "$LAB/public"
fold -w 40 "$LAB/right" > "$LAB/folded"
tr '\n' ' ' < "$LAB/right" > "$LAB/joined"
: > "$LAB/nothing"
printf 'CREATE TABLE a (id int);\nCREATE TABLE b (id int);\n' | gzip | age -r "$(cat "$LAB/public")" > "$LAB/dump.age"

failures=0
fail() { echo "FAIL [$case_name] $*"; sed 's/^/    > /' "$LAB/out"; failures=$((failures + 1)); }
says() { [ "$(grep -c -e "$1" "$LAB/out" || true)" -gt 0 ] || fail "does not say: $1"; }
# run <name> <what is pasted> <arguments...>
run() {
  case_name="$1"; echo "$2" > "$LAB/paste"; shift 2
  printf 'BACKUP_S3_SECRET_KEY=keep\nBACKUP_AGE_RECIPIENT=%s\nBACKUP_S3_REGION=x\n' "$(cat "$LAB/public")" > "$ENV_FILE"
  chmod 600 "$ENV_FILE"; cp "$ENV_FILE" "$LAB/env-before"; : > "$LAB/ssh-commands"
  rc=0; printf '\n\n' | "$SCRIPT" "$@" > "$LAB/out" 2>&1 || rc=$?
  [ "$(grep -c 'AGE-SECRET-KEY-1[0-9A-Z]' "$LAB/out" "$LAB/ssh-commands" | grep -vc ':0$' || true)" -eq 0 ] || fail "a private key was printed or sent to the box"
}
unchanged() { cmp -s "$ENV_FILE" "$LAB/env-before" || fail "the box was changed"; }

for shape in right folded joined; do
  run "check accepts the key when it is $shape" "$shape" check
  [ "$rc" -eq 0 ] || fail "exit $rc"
  says 'OK: .* opens the backups .* writes'; unchanged
done
run "check opens a real backup" right check "$LAB/dump.age"
[ "$rc" -eq 0 ] || fail "exit $rc"
says 'holds 2 tables'
run "check refuses another key" wrong check
[ "$rc" -eq 1 ] || fail "exit $rc"
says 'encrypts to another key'
run "check refuses another key for a file" wrong check "$LAB/dump.age"
[ "$rc" -eq 1 ] || fail "exit $rc"
says 'does not open'
run "check names the public key" public check
[ "$rc" -eq 1 ] || fail "exit $rc"
says 'that is the public key'
run "check refuses an empty paste" nothing check
[ "$rc" -eq 1 ] || fail "exit $rc"
says 'no private key'
STUB_SSH_RC=255 run "check does not pass when the box is unreachable" right check
[ "$rc" -eq 1 ] || fail "exit $rc"
says 'could not read'

run "replace leaves the box alone when the vault holds another key" wrong replace
[ "$rc" -eq 1 ] || fail "exit $rc"
says 'The box was not changed'; unchanged
[ -f "$HOME/ose-backup.key" ] || fail "the new key is gone"
run "replace refuses a paste that is only the clipboard" clipboard.now replace
[ "$rc" -eq 1 ] || fail "exit $rc"
says 'no private key'; unchanged
kept=$(age-keygen -y "$HOME/ose-backup.key")
STUB_SSH_RC=255 run "replace keeps the new key when the box is unreachable" vault replace
[ "$rc" -eq 1 ] || fail "exit $rc"
unchanged
[ -f "$HOME/ose-backup.key" ] || fail "the new key is gone"
run "replace switches the box, with the key of the run that stopped" vault replace
[ "$rc" -eq 0 ] || fail "exit $rc"
says 'DONE: '
[ "$(grep -c "^BACKUP_AGE_RECIPIENT=$kept\$" "$ENV_FILE" || true)" -eq 1 ] || fail "the box does not hold the new key"
[ "$(grep -c '^BACKUP_AGE_RECIPIENT=' "$ENV_FILE")" -eq 1 ] || fail "more than one recipient"
[ "$(grep -c -e '^BACKUP_S3_SECRET_KEY=keep$' -e '^BACKUP_S3_REGION=x$' "$ENV_FILE")" -eq 2 ] || fail "another setting was lost"
mode=$(stat -c %a "$ENV_FILE" 2>/dev/null || stat -f %Lp "$ENV_FILE")
[ "$mode" = 600 ] || fail "the settings are mode $mode"
[ -e "$HOME/ose-backup.key" ] || fail "the only other copy went before a check"
[ ! -s "$LAB/clipboard.now" ] || fail "the private key stayed on the clipboard"

cp "$ENV_FILE" "$LAB/env-new"
again() { cp "$LAB/env-new" "$ENV_FILE"; rc=0; printf '\n\n' | "$SCRIPT" "$@" > "$LAB/out" 2>&1 || rc=$?; }
case_name="replace does not reuse a key the box already has"; again replace
[ "$rc" -eq 1 ] || fail "exit $rc"
says 'already uses the key'
case_name="a check from the vault deletes the copy"; again check
[ "$rc" -eq 0 ] || fail "exit $rc"
[ ! -e "$HOME/ose-backup.key" ] || fail "the private key stayed on this machine"
case_name="a later line with spaces counts, as in backup.sh"
printf 'BACKUP_AGE_RECIPIENT = %s\n' "$(age-keygen -y "$LAB/wrong")" >> "$LAB/env-new"; again check
[ "$rc" -eq 1 ] || fail "exit $rc"
again replace; [ "$rc" -eq 0 ] || fail "replace: exit $rc"
[ "$(grep -c 'BACKUP_AGE_RECIPIENT' "$ENV_FILE")" -eq 1 ] || fail "an old recipient stayed"
run "advice names the box it is about" wrong --host box.example check
says 'host box.example replace'

run "--host reaches another box" right --host box.example check
[ "$(tail -n 1 "$LAB/ssh-hosts")" = debian@box.example ] || fail "went to $(tail -n 1 "$LAB/ssh-hosts")"
run "a wrong command is refused" right chekc
[ "$rc" -eq 2 ] || fail "exit $rc"

finished=true
[ "$failures" -eq 0 ] || { echo "$failures assertion(s) failed"; exit 1; }
echo "backup-key: all cases passed"
