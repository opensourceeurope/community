#!/usr/bin/env python3
"""Sends real and hostile requests at the public webhooks, through the real Caddy and n8n.

Two of the POST requests the admin host answers are tried here: Open
Collective's webhook, which carries a key in its URL that Caddy checks, and Slack's
interactions, which carry a signature apply 6 checks. payment-reader.py covers the third,
the GPU server's. This starts the pinned Caddy with
the committed Caddyfile in front of the pinned n8n, which runs the committed nodes of
both workflows up to the point where each request has been checked and routed. Then it
checks three things:

- through Caddy, only a request with the right key or a valid signature gets an answer
- a hostile body that does reach n8n is refused, and never fails the run, because every
  failed run posts an alert to Slack
- the form's later pages are linked on the applicant host, never on the admin host

    python3 automation/test/public-webhooks.py

Needs docker. Prints one line per case and exits non-zero if any case failed.
"""
import hashlib
import hmac
import http.client
import json
import os
import re
import socket
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.parse
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
INFRA = os.path.join(ROOT, "automation", "infra")
EXPORTS = os.path.join(ROOT, "automation", "n8n")
COMPOSE = open(os.path.join(INFRA, "docker-compose.yml")).read()
SECRET = "test-signing-secret"
KEY = "ab" * 32
APPLY, ADMIN = "apply.localhost", "admin.localhost"
OC, SLACK = "/webhook/oc-events", "/webhook/slack-interactions"
FORM_TYPE = "application/x-www-form-urlencoded"

failures = 0


def image(name):
    match = re.search(r"^\s*image:\s*(\S*%s:\S+)\s*$" % re.escape(name), COMPOSE, re.M)
    if not match:
        raise SystemExit("no %s image in docker-compose.yml" % name)
    return match.group(1)


def docker(*args, check=True):
    result = subprocess.run(["docker", *args], capture_output=True, text=True)
    if check and result.returncode:
        raise SystemExit("docker %s failed: %s" % (args[0], result.stderr.strip()[-800:]))
    return result.stdout.strip()


def check(name, passed, detail=""):
    global failures
    if passed:
        print("ok   %s" % name)
    else:
        failures += 1
        print("FAIL %s: %s" % (name, detail))


def cut(export, keep, ends):
    """The committed nodes in `keep` with their wiring, and an inert stand-in per `ends`."""
    flow = json.load(open(os.path.join(EXPORTS, export)))
    nodes = []
    for node in flow["nodes"]:
        if node["name"] in keep:
            nodes.append(node)
        elif node["name"] in ends:
            nodes.append({"id": node["id"], "name": node["name"], "type": "n8n-nodes-base.noOp",
                          "typeVersion": 1, "position": node["position"], "parameters": {}})
    names = {node["name"] for node in nodes}
    if names != set(keep) | set(ends):
        raise SystemExit("%s lacks %s" % (export, (set(keep) | set(ends)) - names))
    connections = {
        source: {"main": [[link for link in branch or [] if link["node"] in names]
                          for branch in outputs["main"]]}
        for source, outputs in flow["connections"].items() if source in keep}
    return {"id": "test" + export.split("-")[0].ljust(12, "0"), "name": export,
            "settings": {"executionOrder": "v1", "binaryMode": flow["settings"].get("binaryMode", "separate")},
            "nodes": nodes, "connections": connections}


def form_flow():
    fields = {"values": [{"fieldLabel": "Name"}]}
    return {"id": "testform00000000", "name": "form", "settings": {"executionOrder": "v1"},
            "nodes": [
                {"id": "f1", "name": "Page 1", "type": "n8n-nodes-base.formTrigger", "typeVersion": 2.3,
                 "position": [0, 0], "webhookId": "apply-ose",
                 "parameters": {"formTitle": "t", "formFields": fields, "options": {"path": "apply-ose"}}},
                {"id": "f2", "name": "Page 2", "type": "n8n-nodes-base.form", "typeVersion": 2.3,
                 "position": [200, 0], "webhookId": "page-two", "parameters": {"formFields": fields, "options": {}}}],
            "connections": {"Page 1": {"main": [[{"node": "Page 2", "type": "main", "index": 0}]]}}}


OC_FLOW = cut("oc-events-intake.json", ["OC events webhook", "Event type"], ["Hosts to sync", "Get open rows"])
SLACK_FLOW = cut("decide-from-slack.json",
                 ["Slack interaction", "Build the signed string", "Sign with the Slack secret",
                  "Signed by Slack in the last five minutes?", "Refuse an unsigned request",
                  "Route by interaction", "Acknowledge anything else", "Acknowledge the click"],
                 ["Read the clicked application"])


class Target:
    """One way in: straight to n8n, or through Caddy as a given host."""

    def __init__(self, port, host=None):
        self.port, self.host = port, host

    def send(self, method, path, body=b"", headers=None):
        if self.host:
            context = ssl._create_unverified_context()
            conn = http.client.HTTPSConnection(self.host, self.port, timeout=20, context=context)
            conn.sock = context.wrap_socket(socket.create_connection(("127.0.0.1", self.port), 20),
                                            server_hostname=self.host)
        else:
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        try:
            conn.request(method, path, body, dict({"Host": self.host or "localhost"}, **(headers or {})))
            answer = conn.getresponse()
            return answer.status, answer.read().decode("utf-8", "replace"), dict(answer.getheaders())
        except (BrokenPipeError, ConnectionResetError):
            # Refused before the whole body was read, which is a refusal.
            return 413, "", {}
        finally:
            conn.close()


def slack_body(payload):
    return ("payload=" + urllib.parse.quote_plus(json.dumps(payload))).encode()


def signed(body, secret=SECRET, age=0, kind=FORM_TYPE):
    stamp = str(int(time.time()) - age)
    digest = hmac.new(secret.encode(), b"v0:" + stamp.encode() + b":" + body, hashlib.sha256).hexdigest()
    return {"Content-Type": kind, "X-Slack-Request-Timestamp": stamp, "X-Slack-Signature": "v0=" + digest}


def wait_for(target, method, path, want, container, tries=60):
    for _ in range(tries):
        if docker("inspect", "-f", "{{.State.Running}}", container, check=False) != "true":
            break
        try:
            if target.send(method, path)[0] in want:
                return
        except (OSError, http.client.HTTPException):
            pass
        time.sleep(1)
    raise SystemExit("%s %s never answered %s\n%s" % (method, path, want, subprocess.run(
        ["docker", "logs", "--tail", "25", container], capture_output=True, text=True)))


CLICK = slack_body({"type": "block_actions", "user": {"id": "U1"},
                    "actions": [{"action_id": "ose_decide_approve", "value": "x' OR 1=1 --"}]})
OTHER = slack_body({"type": "shortcut"})


def through_caddy(admin, apply):
    print("== Slack's endpoint, through Caddy")
    send = lambda body, headers, path=SLACK, method="POST": admin.send(method, path, body, headers)[0]
    check("a signed click is acknowledged", send(CLICK, signed(CLICK)) == 200)
    check("a signed request of another kind is acknowledged", send(OTHER, signed(OTHER)) == 200)
    check("the wrong secret is refused", send(CLICK, signed(CLICK, secret="guess")) == 401)
    check("an empty secret is refused", send(CLICK, signed(CLICK, secret="")) == 401)
    check("a signature six minutes old is refused", send(CLICK, signed(CLICK, age=360)) == 401)
    check("a signature from the future is refused", send(CLICK, signed(CLICK, age=-360)) == 401)
    check("a body changed after signing is refused", send(CLICK + b"%20", signed(CLICK)) == 401)
    check("a second payload field is refused",
          send(CLICK + b"&payload=%7B%7D", signed(CLICK + b"&payload=%7B%7D")) == 401)
    for name in ("X-Slack-Signature", "X-Slack-Request-Timestamp", "Content-Type"):
        headers = signed(CLICK)
        del headers[name]
        check("no %s never reaches n8n" % name, send(CLICK, headers) == 404)
    check("a malformed signature never reaches n8n",
          send(CLICK, dict(signed(CLICK), **{"X-Slack-Signature": "v0=x"})) == 404)
    check("JSON never reaches n8n", send(b"{}", signed(b"{}", kind="application/json")) == 404)
    check("multipart never reaches n8n",
          send(b"--x--", signed(b"--x--", kind="multipart/form-data; boundary=x")) == 404)
    check("GET is refused", send(b"", signed(b""), method="GET") == 404)
    big = b"payload=" + b"a" * (1 << 20)
    check("a body of one megabyte is refused", send(big, signed(big)) == 413)

    print("== Open Collective's endpoint, through Caddy")
    event = json.dumps({"type": "collective.apply", "data": {}}).encode()
    send = lambda query, body=event, kind="application/json", method="POST": admin.send(
        method, OC + query, body, {"Content-Type": kind})[0]
    check("the right key is let in", send("?key=" + KEY) == 200)
    check("a charset on the content type is fine", send("?key=" + KEY, kind="application/json; charset=utf-8") == 200)
    for name, query in {"no key": "", "an empty key": "?key=", "a wrong key": "?key=" + "cd" * 32,
                        "half the key": "?key=" + KEY[:32], "the key and more": "?key=" + KEY + "a",
                        "a wildcard": "?key=*", "a placeholder": "?key=%7B%24OC_WEBHOOK_KEY%7D",
                        "another name": "?token=" + KEY}.items():
        check("%s is refused" % name, send(query) == 404)
    check("the key does not open Slack's endpoint without a signature",
          admin.send("POST", SLACK + "?key=" + KEY, b"{}", {"Content-Type": "application/json"})[0] == 404)
    check("GET with the key is refused", send("?key=" + KEY, method="GET") == 404)
    check("a form body with the key is refused", send("?key=" + KEY, kind=FORM_TYPE) == 404)
    check("a body of one megabyte is refused", send("?key=" + KEY, b'"' + b"a" * (1 << 20) + b'"') == 413)

    print("== the form stays on the applicant host")
    boundary = "x"
    body = ('--x\r\nContent-Disposition: form-data; name="field-0"\r\n\r\nA\r\n--x--\r\n').encode()
    status, text, _ = apply.send("POST", "/", body, {"Content-Type": "multipart/form-data; boundary=" + boundary})
    link = (json.loads(text) if text.startswith("{") else {}).get("formWaitingUrl", "")
    check("page two is linked on the applicant host", link.startswith("https://%s/form-waiting/" % APPLY),
          "%s %s" % (status, text[:200]))
    if link:
        path = link.split(APPLY, 1)[-1]
        time.sleep(2)
        check("page two opens there", apply.send("GET", path)[0] == 200, path)
        status, _, headers = admin.send("GET", path)
        check("an old link on the admin host redirects there",
              status == 307 and headers.get("Location") == link, "%s %s" % (status, headers.get("Location")))
        check("and a browser may follow it from n8n's sandboxed page",
              headers.get("Access-Control-Allow-Origin") == "*", headers)
    check("a form post of two megabytes is refused", apply.send(
        "POST", "/", body + b"a" * (2 << 20), {"Content-Type": "multipart/form-data; boundary=x"})[0] == 413)


def straight_to_n8n(n8n):
    """What each workflow does with a body Caddy would have stopped, or that a caller
    holding the key or the secret could send. None of it may fail the run."""
    print("== hostile bodies that reach n8n")
    kinds = {"json": "application/json", "form": FORM_TYPE, "text": "text/plain",
             "multipart": "multipart/form-data; boundary=x"}
    for name, kind, body in (("nothing", "json", b""), ("an empty object", "json", b"{}"),
                             ("an array", "json", b"[1]"), ("no payload field", "form", b"a=b"),
                             ("broken JSON in payload", "form", b"payload=%7B"),
                             ("a broken escape", "form", b"payload=%ZZ"),
                             ("null as payload", "form", b"payload=null"),
                             ("text", "text", b"hello"), ("an empty form", "multipart", b"--x--\r\n")):
        status = n8n.send("POST", SLACK, body, signed(body, kind=kinds[kind]))[0]
        check("Slack's endpoint refuses %s" % name, status == 401, status)
    for body in ({"type": 123}, {"type": None}, {"type": {"a": 1}}, {"type": ["collective.apply"]}, {},
                 [], [1], {"type": "={{ $env.AI_API_KEY }}"},
                 {"type": "collective.approved", "data": None},
                 {"type": "collective.approved", "data": {"collective": {"slug": {"$ne": ""}}}},
                 {"__proto__": {"type": "collective.apply"}}):
        n8n.send("POST", OC, json.dumps(body).encode(), {"Content-Type": "application/json"})
    n8n.send("POST", OC, b"", {})
    n8n.send("POST", OC, b"text", {"Content-Type": "text/plain"})


def failed_runs(home):
    db = sqlite3.connect(os.path.join(home, "database.sqlite"))
    rows = db.execute("select w.name, e.status, count(*) from execution_entity e "
                      "join workflow_entity w on w.id = e.workflowId group by 1, 2").fetchall()
    db.close()
    return rows


def main():
    tag = "ose-public-webhooks-" + uuid.uuid4().hex[:8]
    with tempfile.TemporaryDirectory(prefix=tag) as work:
        os.chmod(work, 0o755)
        flows = [OC_FLOW, SLACK_FLOW, form_flow()]
        os.makedirs(os.path.join(work, "in", "flows"))
        for flow in flows:
            json.dump(flow, open(os.path.join(work, "in", "flows", flow["id"] + ".json"), "w"))
        used = next(n for n in SLACK_FLOW["nodes"] if n["name"] == "Sign with the Slack secret")["credentials"]
        json.dump([{"id": used["crypto"]["id"], "name": used["crypto"]["name"], "type": "crypto",
                    "data": {"hmacSecret": SECRET}}], open(os.path.join(work, "in", "credentials.json"), "w"))
        # The same URL settings production gives n8n, with the test's host names.
        settings = []
        for name in ("N8N_HOST", "N8N_PROTOCOL", "WEBHOOK_URL", "N8N_EDITOR_BASE_URL", "N8N_PROXY_HOPS"):
            value = re.search(r'^\s*%s:\s*"?([^"\n]+)"?\s*$' % name, COMPOSE, re.M).group(1)
            value = value.replace("${N8N_HOST}", ADMIN).replace("${APPLY_HOST}", APPLY)
            settings += ["-e", "%s=%s" % (name, value)]
        # Only a started n8n has the key that encrypts credentials, and only then can the
        # workflow that uses one be published. The running n8n picks both up.
        load = ("n8n import:credentials --input=/in/credentials.json && "
                "n8n import:workflow --separate --input=/in/flows && "
                + " && ".join("n8n publish:workflow --id=%s" % f["id"] for f in flows))
        try:
            docker("network", "create", tag)
            docker("run", "-d", "--name", tag + "-n8n", "--network", tag, "--network-alias", "n8n",
                   "-p", "127.0.0.1::5678", "-v", os.path.join(work, "in") + ":/in:ro",
                   "-e", "N8N_DIAGNOSTICS_ENABLED=false", "-e", "N8N_BLOCK_ENV_ACCESS_IN_NODE=false",
                   *settings, image("n8nio/n8n"))
            docker("run", "-d", "--name", tag + "-caddy", "--network", tag, "-p", "127.0.0.1::443",
                   "-e", "APPLY_HOST=" + APPLY, "-e", "N8N_HOST=" + ADMIN, "-e", "ROOT_REDIRECT_HOST=root.localhost",
                   "-e", "OC_WEBHOOK_KEY=" + KEY,
                   "-v", INFRA + "/Caddyfile:/etc/caddy/Caddyfile:ro", image("caddy"))
            port = lambda name, inner: int(docker("port", tag + name, inner).splitlines()[0].rsplit(":", 1)[1])
            n8n = Target(port("-n8n", "5678/tcp"))
            wait_for(n8n, "GET", "/healthz/readiness", (200,), tag + "-n8n")
            docker("exec", tag + "-n8n", "sh", "-c", load)
            wait_for(n8n, "GET", "/form/apply-ose", (200,), tag + "-n8n")
            # 401 is apply 6 refusing an unsigned request, so it is published too.
            wait_for(n8n, "POST", SLACK, (401, 500), tag + "-n8n")
            proxy = port("-caddy", "443/tcp")
            admin, apply = Target(proxy, ADMIN), Target(proxy, APPLY)
            wait_for(apply, "GET", "/", (200,), tag + "-caddy", 30)
            through_caddy(admin, apply)
            straight_to_n8n(n8n)
            time.sleep(3)
            docker("stop", "-t", "20", tag + "-n8n")
            print("== while n8n is down")
            status = admin.send("POST", OC + "?key=" + KEY, b"{}", {"Content-Type": "application/json"})[0]
            log = subprocess.run(["docker", "logs", tag + "-caddy"], capture_output=True, text=True)
            log = log.stdout + log.stderr
            check("a call gets a 502 and its key stays out of Caddy's log",
                  status == 502 and "key=REDACTED" in log and KEY not in log,
                  "%s, redacted %s, key %s" % (status, "key=REDACTED" in log, KEY in log))
            docker("cp", tag + "-n8n:/home/node/.n8n", os.path.join(work, "home"))
            runs = failed_runs(os.path.join(work, "home"))
            check("both workflows ran", {"oc-events-intake.json", "decide-from-slack.json"} <= {r[0] for r in runs}, runs)
            bad = [r for r in runs if r[1] in ("error", "crashed")]
            check("no hostile request failed a run, so none posts an alert", not bad, bad)
        finally:
            if failures:
                print(docker("logs", "--tail", "30", tag + "-caddy", check=False))
            for name in ("-n8n", "-caddy"):
                docker("rm", "-f", "-v", tag + name, check=False)
            docker("network", "rm", tag, check=False)
    if failures:
        print("public-webhooks: %d failure(s)" % failures)
        return 1
    print("public-webhooks: all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
