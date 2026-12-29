#!/usr/bin/env bash
# Checks or replaces the key that opens the backups. Run it on your own machine:
# it logs into the box over SSH, and it asks for the key out of the vault.
#
#   automation/scripts/backup-key.sh check            does the vault's key fit the box?
#   automation/scripts/backup-key.sh check {FILE}     and does it open this backup?
#   automation/scripts/backup-key.sh replace          make a new key pair and switch the box to it
#   automation/scripts/backup-key.sh --host {ADMIN_HOSTNAME} check
#
# The box holds only the public half, which starts with age1 and cannot open
# anything. The vault has to hold the private half, AGE-SECRET-KEY-1. Saving the
# wrong one looks fine until the day a restore is needed, so `replace` reads the
# key back from the vault before it touches the box. Its own copy of the key stays on
# this machine until a later `check` read the vault again. It never prints a key.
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
usage() { sed -n '2,8s/^# \{0,1\}//p' "$0"; }

if [ "${1:-}" = "--host" ]; then HOST="${2:-}"; shift $(( $# > 1 ? 2 : 1 )); fi
case "$HOST" in "" | -*) echo "--host needs a hostname" >&2; exit 2 ;; esac
# Advice names the host, so that pasting it cannot reach another box.
SELF="$SELF --host $HOST"
command="${1:-}"
case "$command" in
  check | replace) ;;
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
