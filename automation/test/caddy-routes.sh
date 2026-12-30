#!/usr/bin/env bash
# Runs the production Caddyfile in the production Caddy image, in front of a
# stub that stands in for n8n and answers with the path it was asked for. Then
# checks, path by path, what each hostname lets through: the applicant host
# only the form, the admin host only the webhooks, and neither one the
# editor or the API. public-webhooks.py sends hostile requests at the webhooks
# with a real n8n behind them.
#
# Needs Docker. Nothing here reaches the box.
#
#   automation/test/caddy-routes.sh
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
INFRA=$(cd "$HERE/../infra" && pwd)
IMAGE=$(sed -n -E 's/^[[:space:]]*image:[[:space:]]*(caddy:[^[:space:]]+).*/\1/p' "$INFRA/docker-compose.yml" | head -n 1)
[ -n "$IMAGE" ] || { echo "FAIL: no caddy image in docker-compose.yml"; exit 1; }

RUN="ose-caddy-routes-$$"
WORK=$(mktemp -d)
cleanup() {
  docker rm -f -v "$RUN-proxy" "$RUN-weak" "$RUN-n8n" >/dev/null 2>&1 || true
  docker network rm "$RUN" >/dev/null 2>&1 || true
  rm -rf "$WORK"
}
trap cleanup EXIT

KEY=$(printf "ab%.0s" {1..32})
docker network create "$RUN" >/dev/null

# The stand-in for n8n echoes the request line, so a test can see both that the
# request got through and what the rewrite turned it into.
printf ':5678 {\n\trespond "upstream {method} {uri} auth={header.Authorization} cookie={header.Cookie}" 200\n}\n' > "$WORK/upstream.caddy"
docker run -d --name "$RUN-n8n" --network "$RUN" --network-alias n8n \
  -v "$WORK/upstream.caddy:/etc/caddy/Caddyfile:ro" "$IMAGE" >/dev/null

docker run -d --name "$RUN-proxy" --network "$RUN" -p 127.0.0.1::443 \
  -e APPLY_HOST=apply.localhost -e N8N_HOST=admin.localhost -e ROOT_REDIRECT_HOST=root.localhost \
  -e OC_WEBHOOK_KEY="$KEY" \
  -v "$INFRA/Caddyfile:/etc/caddy/Caddyfile:ro" \
  -v "$INFRA/public:/srv/public:ro" "$IMAGE" >/dev/null
PORT=$(docker port "$RUN-proxy" 443/tcp | head -n 1 | sed 's/.*://')

failures=0
fail() { echo "FAIL: $*"; failures=$((failures + 1)); }

# fetch <host> <method> <path> [curl args...]: prints "<status> <body>"
fetch() {
  local host=$1 method=$2 path=$3
  shift 3
  # --path-as-is: curl would otherwise collapse ../ itself, and the dot-segment
  # cases would test nothing.
  curl -sk --path-as-is --max-time 10 -X "$method" --resolve "$host.localhost:$PORT:127.0.0.1" \
    -o "$WORK/body" -w '%{http_code}' "$@" "https://$host.localhost:$PORT$path" > "$WORK/code" || true
  printf '%s %s' "$(cat "$WORK/code")" "$(cat "$WORK/body" 2>/dev/null)"
}

# Caddy issues its internal certificates on the first start, which takes a
# moment, so wait for the applicant host to answer at all.
for _ in $(seq 1 30); do
  [ "$(fetch apply GET /form/apply-ose | cut -c1-3)" = 200 ] && break
  sleep 1
done

# expect <host> <method> <path> <status> [<body prefix>] [-- curl args...]
expect() {
  local host=$1 method=$2 path=$3 want=$4 body=${5:-}
  shift 4
  [ $# -gt 0 ] && shift
  [ "${1:-}" = -- ] && shift
  local got
  got=$(fetch "$host" "$method" "$path" "$@")
  if [ "${got%% *}" != "$want" ]; then
    fail "$host $method $path answered ${got%% *}, wanted $want"
  elif [ -n "$body" ] && [[ "${got#* }" != "$body"* ]]; then
    fail "$host $method $path reached upstream as '${got#* }', wanted '$body'"
  else
    echo "ok   $host $method $path -> $want"
  fi
}

OC=(-H "Content-Type: application/json")
SLACK=(-H "Content-Type: application/x-www-form-urlencoded" -H "X-Slack-Request-Timestamp: 1700000000"
  -H "X-Slack-Signature: v0=$(printf 'cd%.0s' {1..32})")
READER=(-H "Content-Type: application/json" -H "X-Payment-Reader: 11111111-2222-3333-4444-555555555555")

echo "== the applicant host serves the form and nothing else"
expect apply GET / 200 "upstream GET /form/apply-ose"
expect apply GET "/?Your%20collective=x" 200 "upstream GET /form/apply-ose?Your%20collective=x"
expect apply POST "/?a=1" 200 "upstream POST /form/apply-ose?a=1"
expect apply GET /form/apply-ose 200 "upstream GET /form/apply-ose"
expect apply GET "/form-waiting/42?signature=s" 200 "upstream GET /form-waiting/42?signature=s"
expect apply GET /form-waiting/42/n8n-execution-status 200 "upstream GET /form-waiting/42/n8n-execution-status"
expect apply GET /static/og_image.png 200
for p in /signin /setup /rest/settings /rest/login /api/v1/workflows /api/v1/docs/ \
  /webhook/x /webhook-test/x /healthz /assets/index.js /home/workflows /form-test/apply-ose; do
  expect apply GET "$p" 404
done

echo "== the admin host lets in the webhooks, and n8n never sees the key"
expect admin POST "/webhook/oc-events?key=$KEY" 200 "upstream POST /webhook/oc-events auth= cookie=" -- "${OC[@]}"
expect admin POST "/webhook/oc-events?key=$KEY&x=1" 200 "upstream POST /webhook/oc-events auth= cookie=" -- \
  "${OC[@]}" -H "Authorization: Bearer x" -H "Cookie: n8n-auth=x"
expect admin POST /webhook/slack-interactions 200 "upstream POST /webhook/slack-interactions auth= cookie=" -- "${SLACK[@]}"
expect admin POST "/webhook/slack-interactions?x=1" 200 "upstream POST /webhook/slack-interactions auth= cookie=" -- "${SLACK[@]}"

expect admin POST "/webhook/payments-reader?x=1" 200 "upstream POST /webhook/payments-reader auth= cookie=" -- "${READER[@]}"

echo "== and nothing else, with or without what opens the webhooks"
expect admin POST /webhook/payments-reader 404 "" -- "${OC[@]}"
expect admin GET /webhook/payments-reader 404 "" -- "${READER[@]}"
expect admin POST /webhook/payments-reader 404 "" -- "${OC[@]}" -H "X-Payment-Reader: 1"
expect apply POST /webhook/payments-reader 404 "" -- "${READER[@]}"
for p in / /signin /setup /rest/settings /rest/login /rest/push /assets/index.js /webhook-test/oc-events \
  /webhook/x /webhook/oc-events/x /webhook/oc-events/ /webhook-waiting/1 /home/workflows /api/v1 /api/v1/workflows \
  /api/v1/openapi.yml /healthz /healthz/readiness /metrics /mcp/x /form/apply-ose /form-test/apply-ose /static/og_image.png; do
  expect admin GET "$p" 404
  expect admin POST "$p?key=$KEY" 404 "" -- "${OC[@]}"
done
expect admin POST /webhook/oc-events 404 "" -- "${OC[@]}"
expect admin POST /webhook/slack-interactions 404
for m in GET PUT DELETE OPTIONS PATCH; do
  expect admin "$m" "/webhook/oc-events?key=$KEY" 404 "" -- "${OC[@]}"
  expect admin "$m" /webhook/slack-interactions 404 "" -- "${SLACK[@]}"
done
for m in GET POST; do
  expect admin "$m" "/form-waiting/42?signature=s" 307
done
where=$(curl -sk --max-time 10 --resolve "admin.localhost:$PORT:127.0.0.1" -o /dev/null -w '%{redirect_url}' "https://admin.localhost:$PORT/form-waiting/42?signature=s" || true)
if [ "$where" = "https://apply.localhost/form-waiting/42?signature=s" ]; then
  echo "ok   an old form link goes to the applicant host"
else
  fail "an old form link redirected to '$where'"
fi

echo "== an empty or weak key in .env opens nothing"
for weak in "" short; do
  docker run -d --name "$RUN-weak" --network "$RUN" -p 127.0.0.1::443 \
    -e APPLY_HOST=apply.localhost -e N8N_HOST=admin.localhost -e ROOT_REDIRECT_HOST=root.localhost \
    -e OC_WEBHOOK_KEY="$weak" -v "$INFRA/Caddyfile:/etc/caddy/Caddyfile:ro" "$IMAGE" >/dev/null
  strong=$PORT
  PORT=$(docker port "$RUN-weak" 443/tcp | head -n 1 | sed 's/.*://')
  for _ in $(seq 1 30); do
    [ "$(fetch apply GET /form/apply-ose | cut -c1-3)" = 200 ] && break
    sleep 1
  done
  expect apply GET /form/apply-ose 200
  expect admin POST "/webhook/oc-events?key=$weak" 404 "" -- "${OC[@]}"
  expect admin POST /webhook/oc-events 404 "" -- "${OC[@]}"
  PORT=$strong
  docker rm -f -v "$RUN-weak" >/dev/null
done

echo "== a path that is not clean is refused on both hosts"
# Caddy matches the cleaned path but forwards the raw one, so each of these
# would otherwise pass an open rule and land on a router n8n matches by prefix.
for p in "/webhook-test/x/../../form/x" "/mcp/x/../../form/x" "/form-test/x/../../form/x" \
  "/rest/settings/../../form/x" "/rest/settings/../../api/v1/x" "/webhook-test/x/%2e%2e/%2e%2e/form/x" \
  "/webhook-test%2f..%2f..%2fform/x" "/webhook-test%5cx" "//rest/settings" "/form/x;y" "/api/v1/..%2frest"; do
  expect apply GET "$p" 400
  expect admin GET "$p" 400
done
# An encoded slash with no dot segment cleans to an ordinary path, so it gets
# that path's answer, which is closed on both.
expect apply GET "/webhook-test%2fx" 404
expect admin GET "/webhook-test%2fx" 404

echo "== the bare domain redirects to the website and reaches nothing else"
for p in / "/about?x=1" /webhook/oc-events /form/apply-ose /api/v1/workflows; do
  expect root GET "$p" 301
  where=$(curl -sk --max-time 10 --resolve "root.localhost:$PORT:127.0.0.1" -o /dev/null -w '%{redirect_url}' "https://root.localhost:$PORT$p" || true)
  if [ "$where" = "https://www.opensourceeurope.org$p" ]; then
    echo "ok   root GET $p -> $where"
  else
    fail "root GET $p redirected to '$where', wanted https://www.opensourceeurope.org$p"
  fi
done

echo "== the admin host logs webhook calls, and nothing else"
expect admin POST /webhook/access-log-probe 404
LOG=/data/logs/webhook-access.log
docker exec "$RUN-proxy" cat "$LOG" > "$WORK/access.log" 2>/dev/null || true
probe=$(grep -c '"uri":"/webhook/access-log-probe"' "$WORK/access.log" || true)
webhook=$(grep -c '"uri":"/webhook/oc-events[?]key=REDACTED' "$WORK/access.log" || true)
if [ "$probe" -ge 1 ] && [ "$webhook" -ge 1 ]; then
  echo "ok   webhook calls are in $LOG"
else
  fail "$LOG lacks the webhook calls this test made"
fi
other=$(grep -v -c '"uri":"/webhook/' "$WORK/access.log" || true)
if [ "$other" -eq 0 ]; then
  echo "ok   no other path is in $LOG"
else
  fail "$LOG holds $other line(s) for paths other than /webhook/*"
  grep -v '"uri":"/webhook/' "$WORK/access.log" | head -n 3
fi
leaked=$(grep -c -F "$KEY" "$WORK/access.log" || true)
if [ "$leaked" -eq 0 ]; then
  echo "ok   the webhook key is not in $LOG"
else
  fail "$LOG holds the webhook key"
fi

if [ "$failures" -gt 0 ]; then
  echo "caddy-routes: $failures failure(s)"
  docker logs "$RUN-proxy" 2>&1 | tail -n 20
  exit 1
fi
echo "caddy-routes: all checks passed"
