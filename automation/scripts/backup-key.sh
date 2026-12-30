#!/usr/bin/env bash
# Checks or replaces the key that opens the backups, or rehearses a restore. Run it on your own machine:
# it logs into the box over SSH, and it asks for the key out of the vault.
#
#   automation/scripts/backup-key.sh check            does the vault's key fit the box?
#   automation/scripts/backup-key.sh check {FILE}     and does it open this backup?
#   automation/scripts/backup-key.sh rehearse         does the box's newest backup really restore?
#   automation/scripts/backup-key.sh replace          make a new key pair and switch the box to it
#   automation/scripts/backup-key.sh --host {ADMIN_HOSTNAME} check
#
# The box holds only the public half, which starts with age1 and cannot open
# anything. The vault has to hold the private half, AGE-SECRET-KEY-1. Saving the
# wrong one looks fine until the day a restore is needed, so `replace` reads the
# key back from the vault before it touches the box. Its own copy of the key stays on
# this machine until a later `check` read the vault again. It never prints a key.
#
# `rehearse` loads the backup into a scratch database next to the live one, compares
# the two, and drops the scratch one. The backup passes through this machine to be
# decrypted, because the key must not reach the box, and nothing readable is written
# here. It never touches the live database, beyond counting in it.
set -euo pipefail

# COPYING: OSE's box. A copy of this setup passes its own with --host.
HOST=automation.opensourceeurope.org
NEW_KEY="$HOME/ose-backup.key"
VAULT_ENTRY="OSE automation — backup decryption key"
# The box expands the tilde and the paths below, not this machine.
# shellcheck disable=SC2088
ENV_FILE='~/.config/ose-backup/backup.env'

SELF="$0"
stop() { echo "STOP: $1" >&2; exit 1; }
usage() { sed -n '2,9s/^# \{0,1\}//p' "$0"; }

if [ "${1:-}" = "--host" ]; then HOST="${2:-}"; shift $(( $# > 1 ? 2 : 1 )); fi
case "$HOST" in "" | -*) echo "--host needs a hostname" >&2; exit 2 ;; esac
# Advice names the host, so that pasting it cannot reach another box.
SELF="$SELF --host $HOST"
command="${1:-}"
case "$command" in
  check | rehearse | replace) ;;
  -h | --help) usage; exit 0 ;;
  *) usage >&2; exit 2 ;;
esac
command -v age-keygen >/dev/null || stop "age is missing. On macOS: brew install age"

umask 077
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

# An editor and not the clipboard: copying the command that starts this script
# replaces a key copied before it, and nobody sees that happen.
read_vault_key() {
  echo "An editor opens now. Paste the private key from the vault into it, the one that"
  echo "starts with AGE-SECRET-KEY-1. Then press Ctrl+X, Y and Enter."
  printf 'Press Enter to open it. '
  read -r _
  : > "$WORK/pasted"
  nano -w "$WORK/pasted"
  # A vault can fold the key or join its lines, so spaces and line ends go first.
  tr -d '[:space:]' < "$WORK/pasted" | grep -oE 'AGE-SECRET-KEY-1[0-9A-Z]{58}' | sed -n 1p > "$WORK/key" || true
  if [ ! -s "$WORK/key" ]; then
    if [ "$(grep -c 'age1' "$WORK/pasted" || true)" -gt 0 ]; then
      stop "that is the public key. It cannot open a backup. Look for AGE-SECRET-KEY-1 in the vault. If it is not there, run: $SELF replace"
    fi
    stop "there is no private key in what you pasted. Nothing was changed"
  fi
  VAULT_PUBLIC=$(age-keygen -y "$WORK/key" 2>/dev/null) || stop "the pasted key is damaged. Copy it again"
}

# Reads the line the way backup.sh does, so both see the same key.
box_public() {
  # shellcheck disable=SC2029
  ssh "debian@$HOST" "sed -n 's/^[[:space:]]*BACKUP_AGE_RECIPIENT[[:space:]]*=[[:space:]]*//p' $ENV_FILE" | tail -n 1 | tr -d "\"'[:space:]"
}

if [ "$command" = check ]; then
  file="${2:-}"
  [ -z "$file" ] || [ -f "$file" ] || stop "there is no file $file"
  read_vault_key
  if [ -n "$file" ]; then
    tables=$(age -d -i "$WORK/key" "$file" | gunzip | grep -c '^CREATE TABLE') || stop "the vault's key does not open $file, or the file is damaged"
    echo "OK: the vault's key opens $file, which holds $tables tables."
  fi
  public=$(box_public) || stop "could not read the key's public half from the box"
  [ -n "$public" ] || stop "the box has no BACKUP_AGE_RECIPIENT in $ENV_FILE"
  [ "$public" = "$VAULT_PUBLIC" ] || stop "the box encrypts to another key, so the vault's key opens none of its new backups. Run: $SELF replace"
  echo "OK: the vault's key opens the backups $HOST writes."
  if [ -f "$NEW_KEY" ] && [ "$(age-keygen -y "$NEW_KEY" 2>/dev/null || true)" = "$VAULT_PUBLIC" ]; then
    rm -f "$NEW_KEY"
    echo "The vault holds it, so the copy in $NEW_KEY is deleted."
  fi
  exit 0
fi

# --- rehearse ---------------------------------------------------------------
SCRATCH=ose_restore_check
COMPOSE='docker compose --project-directory ~/community/automation/infra exec -T postgres'
# on_box <command>: bash with pipefail, so no stage can fail unseen.
on_box() {
  # shellcheck disable=SC2029
  ssh "debian@$HOST" "set -euo pipefail; $1"
}
# sql <database> <query>: the query goes in on stdin, so nothing has to survive two shells.
sql() { printf '%s\n' "$2" | on_box "$COMPOSE psql -U n8n -d $1 -v ON_ERROR_STOP=1 -qtA"; }
drop_scratch() { sql postgres "DROP DATABASE IF EXISTS $SCRATCH WITH (FORCE)" 2>/dev/null; }
# Counts only: no address and no answer leaves the box.
counts() {
  local table
  table=$(sql "$1" "SELECT 'data_table_user_' || id FROM data_table WHERE name = 'ose_applications'") || return 1
  case "$table" in data_table_user_*[!0-9A-Za-z_]* | '') return 1 ;; data_table_user_?*) ;; *) return 1 ;; esac
  sql "$1" "SELECT (SELECT count(*) FROM information_schema.tables WHERE table_schema = current_schema()), (SELECT count(*) FROM workflow_entity), (SELECT count(*) FROM credentials_entity), (SELECT count(*) FROM \"$table\")"
}

if [ "$command" = rehearse ]; then
  read_vault_key
  public=$(box_public) || stop "could not read the key's public half from the box"
  [ "$public" = "$VAULT_PUBLIC" ] || stop "the vault's key does not fit the box. Run: $SELF check"
  # The restored copy shares the disk with the live database, so it may not fill it.
  # shellcheck disable=SC2016
  found=$(on_box 'dump=; for f in ~/backups/n8n-*.sql.gz.age; do [ -f "$f" ] || continue; if [ -z "$dump" ] || [ "$f" -nt "$dump" ]; then dump=$f; fi; done; [ -n "$dump" ] || exit 0
    echo "${dump##*/} $(( $(stat -c %s "$dump" 2>/dev/null || stat -f %z "$dump") / 1048576 )) $(df -Pm ~/backups | tail -n 1 | tr -s " " | cut -d " " -f 4)"') || stop "could not list the backups on the box"
  read -r dump mib free <<< "$found" || true
  case "$dump" in n8n-*.sql.gz.age) ;; *) stop "the box has no encrypted backup. Take one first" ;; esac
  case "$dump" in *[!0-9A-Za-z.-]*) stop "unexpected backup name" ;; esac
  live_mib=$(sql postgres "SELECT pg_database_size('n8n') / 1048576") || stop "could not read the size of the live database"
  case "$live_mib:$free" in *[!0-9:]* | :* | *:) stop "could not read the sizes on the box" ;; esac
  need=$(( live_mib * 3 / 2 + 2048 ))
  [ "$free" -ge "$need" ] || stop "the rehearsal needs $need MiB free on the box, and only $free MiB is. Nothing was changed"

  echo "Restoring $dump ($mib MiB) into the scratch database $SCRATCH. This can take several minutes."
  trap 'drop_scratch || echo "The scratch database may still be on the box. Run this again to remove it." >&2; rm -rf "$WORK"' EXIT
  drop_scratch || stop "could not clear the scratch database"
  sql postgres "CREATE DATABASE $SCRATCH OWNER n8n" || stop "could not create the scratch database"
  # Terse, because a full Postgres error quotes the row it failed on.
  on_box "cat ~/backups/$dump" | age -d -i "$WORK/key" \
    | on_box "gunzip | $COMPOSE psql -U n8n -d $SCRATCH -q -v ON_ERROR_STOP=1 -v VERBOSITY=terse > /dev/null" \
    || stop "$dump did not restore. The live database was not touched"
  restored=$(counts "$SCRATCH") || stop "$dump loaded, but its tables could not be read"
  live=$(counts n8n) || stop "could not count in the live database"
  IFS='|' read -r r_tables r_workflows r_credentials r_rows <<< "$restored"
  IFS='|' read -r l_tables l_workflows l_credentials l_rows <<< "$live"
  echo "              restored  live"
  printf '%-13s %8s  %s\n' tables "$r_tables" "$l_tables" workflows "$r_workflows" "$l_workflows" \
    credentials "$r_credentials" "$l_credentials" applications "$r_rows" "$l_rows"
  for n in "$r_tables" "$r_workflows" "$r_credentials" "$r_rows"; do
    [ "${n:-0}" -gt 0 ] || stop "the restored database is missing something"
  done
  [ "$r_tables" = "$l_tables" ] || stop "the number of tables differs. That is expected only if n8n was upgraded after this backup"
  drop_scratch || stop "the backup restores, but the scratch database is still on the box. Run this again to remove it"
  trap 'rm -rf "$WORK"' EXIT
  echo "OK: $dump restores. The scratch database is gone again."
  exit 0
fi

# A run that stopped halfway left the new key here, and the vault may already
# hold it, so it is used again.
if [ ! -f "$NEW_KEY" ]; then
  age-keygen -o "$NEW_KEY" 2>/dev/null
fi
chmod 600 "$NEW_KEY"
new_public=$(age-keygen -y "$NEW_KEY") || stop "$NEW_KEY is not an age key. Move it away and run this again"
public=$(box_public) || stop "could not read $ENV_FILE on $HOST. Nothing was changed"
[ "$public" != "$new_public" ] || stop "$HOST already uses the key in $NEW_KEY. To finish that run: $SELF check"
echo "This changes the backup key of $HOST."
if command -v pbcopy >/dev/null; then
  grep '^AGE-SECRET-KEY-1' "$NEW_KEY" | tr -d '\n' | pbcopy
  echo "The new private key is on your clipboard."
else
  echo "The new private key is the last line of $NEW_KEY."
fi
echo "Save it in the vault as \"$VAULT_ENTRY\"."
echo "Keep the old entry under another name until its last backup has expired."
printf 'Press Enter once it is saved. '
read -r _
# Without this, pasting what is still on the clipboard would pass for a saved key.
if command -v pbcopy >/dev/null; then pbcopy < /dev/null; fi
echo
echo "Now copy the key back out of the vault, so this can check what was saved."
read_vault_key
[ "$VAULT_PUBLIC" = "$new_public" ] || stop "the vault holds another key than the new one. The box was not changed. Save the new key again, from $NEW_KEY"

# Written next to the file and moved over it, so a full disk or a lost connection
# cannot leave the settings half written. cp -p keeps the mode.
# shellcheck disable=SC2029
count=$(ssh "debian@$HOST" "F=$ENV_FILE; [ -f \$F ] && cp -p \$F \$F.new && { grep -v '^[[:space:]]*BACKUP_AGE_RECIPIENT[[:space:]]*=' \$F; echo 'BACKUP_AGE_RECIPIENT=$new_public'; } > \$F.new && mv \$F.new \$F && grep -c '^BACKUP_AGE_RECIPIENT=$new_public\$' \$F") || count=0
[ "$count" = 1 ] || stop "the box did not take the new key. It is still in $NEW_KEY, so run this again"
echo "DONE: $HOST uses the new key. Two things are left."
echo "1. Check the vault once more. That also deletes the copy of the key in $NEW_KEY:"
echo "  $SELF check"
echo "2. Take a backup, because no older one opens with the new key:"
echo "  ssh debian@$HOST 'sudo systemctl start ose-backup.service; journalctl -u ose-backup.service -n 5 --no-pager'"
