#!/usr/bin/env bash
# Opens the private n8n editor and API on this laptop, at http://localhost:5678.
#
# The internet cannot reach either one. This forwards a port of this laptop to
# n8n on the box over SSH, for as long as it runs. Ctrl-C closes it again. It
# needs a key the box accepts, and it runs nothing on the box.
#
#   automation/scripts/n8n-tunnel.sh
#   automation/scripts/n8n-tunnel.sh --host {ADMIN_HOSTNAME}
set -euo pipefail

# COPYING: OSE's box. A copy of this setup passes its own with --host.
HOST=automation.opensourceeurope.org
PORT=5678

while [ $# -gt 0 ]; do
  case "$1" in
    --host) HOST="${2:-}"; shift ;;
    -h | --help) sed -n '2,10s/^# \{0,1\}//p' "$0"; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
  shift
done
case "$HOST" in
  "" | -*) echo "--host needs a hostname" >&2; exit 2 ;;
esac

# Asked for by its number and not its name, because localhost can be IPv6 first
# and another program could hold only that one.
if curl -s -o /dev/null --max-time 2 "http://127.0.0.1:$PORT/" || curl -s -o /dev/null --max-time 2 "http://[::1]:$PORT/"; then
  echo "Something already answers on port $PORT. If it is this tunnel in another terminal, use that one." >&2
  exit 1
fi

echo "Connecting to $HOST. Once it says connected, open http://localhost:$PORT"
echo "Ctrl-C closes the tunnel."
# ExitOnForwardFailure: a tunnel whose port is taken must fail, not sit there
# connected and forwarding nothing. The local command runs once SSH is in.
exec ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 \
  -o PermitLocalCommand=yes -o "LocalCommand=echo connected" \
  -L "127.0.0.1:$PORT:127.0.0.1:$PORT" "debian@$HOST"
