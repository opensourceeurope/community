#!/usr/bin/env python3
"""Runs one morning of the payment check in a real n8n, from no server to a deleted one.

The four payments workflows run as committed. One local program stands in for Scaleway,
Open Collective, Slack and the data table. Time comes from the test. When payments 2 has
created a server, the test takes the setup it was given, unpacks the committed
read-documents from it, and lets it talk to payments 3, as the GPU server would. Only the
model is made up.

    python3 automation/test/payment-reader.py

Needs docker. Prints one line per case and exits non-zero if any case failed. Docker Desktop on
a Mac loses a few requests from a container to the Mac, so a case that fails there with "timeout
of 30000ms" in the log says nothing: run it again. CI runs on Linux, without that detour.
"""
import base64
import http.server
import importlib.machinery
import importlib.util
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid

AUTOMATION = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMPOSE = open(os.path.join(AUTOMATION, "infra", "docker-compose.yml")).read()
IMAGE = re.search(r"^\s*image:\s*(\S*n8nio/n8n:\S+)\s*$", COMPOSE, re.M).group(1)
PROJECT, FIREWALL = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
FILES = ("payments-fetch.json", "payments-report.json", "payments-gpu-server.json", "payments-readings.json")
SECRETS = {"scaleway-gpu": ("X-Auth-Token", "scw-secret"), "oc-expenses": ("Personal-Token", "oc-secret"),
           "opensanctions-api": ("Authorization", "os-secret")}
SERVER_IP = "198.51.100.7"
failures = 0


def check(name, passed, detail=""):
    global failures
    print(("ok   " if passed else "FAIL ") + name + ("" if passed else ": %s" % (detail,)))
    failures += not passed


def docker(*args, must=True):
    done = subprocess.run(["docker", *args], capture_output=True, text=True)
    if must and done.returncode:
        raise SystemExit("docker %s failed: %s" % (args[0], done.stderr[-800:]))
    return done.stdout.strip()


class World:
    """What exists outside n8n."""

    def __init__(self):
        self.servers, self.disks, self.expenses, self.checked, self.posts = {}, {}, [], [], []
        self.calls, self.stock, self.boots, self.slack_works, self.price = [], "available", True, True, 23500000
        self.slack_refuses, self.slack_tries, self.alerts = None, [], []
        self.before, self.lists, self.names_work = [], [], True
        self.threads, self.unpayable, self.threads_work = [], set(), True
        self.screened = []

    def answer(self, method, path, headers, body):
        path, _, query = path.partition("?")
        self.calls.append((method, path))
        if path.startswith("/scw/") and not re.search("/availability|local-images|public-catalog", path):
            if headers.get("X-Auth-Token") != "scw-secret":
                return 401, {}
        elif headers.get("X-Auth-Token"):
            return 599, {}
        if headers.get("Personal-Token") and not path.startswith("/oc"):
            return 599, {}
        if path.endswith("/products/servers/availability"):
            page = {"RTX4500B-1-32G": {"availability": self.stock}} if "page=2" in query else {
                "OTHER-%d" % i: {"availability": "available"} for i in range(100)}
            return 200, {"servers": page}
        if path.endswith("/public-catalog/products"):
            return 200, {"products": [{"product": "RTX4500B-1-32G", "locality": {"zone": "fr-par-2"},
                                       "unit_of_measure": {"unit": "minute", "size": 1},
                                       "price": {"retail_price": {"currency_code": "EUR", "units": 0, "nanos": self.price}}}]}
        if path.endswith("/local-images"):
            return 200, {"local_images": [{"id": "33333333-3333-4333-8333-333333333333"}]}
        if path.endswith("/volumes"):
            return 200, {"volumes": list(self.disks.values())}
        if "/volumes/" in path and method == "PATCH":
            if not self.names_work:
                return 500, {}
            self.disks[path.rsplit("/", 1)[1]]["name"] = json.loads(body)["name"]
            return 200, {}
        if "/volumes/" in path and method == "DELETE":
            self.disks.pop(path.rsplit("/", 1)[1])
            return 204, None
        if path.endswith("/servers") and method == "GET":
            return 200, {"servers": list(self.servers.values())} if "project=" + PROJECT in query else {}
        if path.endswith("/servers"):
            order = json.loads(body)
            if set(order["volumes"]["0"]) != {"size", "volume_type"}:
                return 400, {"type": "invalid_arguments"}
            disk = "disk-%d" % len(self.calls)
            self.disks[disk] = {"id": disk, "name": "Ubuntu_sbs_volume_0", "status": "in_use"}
            server = dict(order, id=str(uuid.uuid4()), state="stopped", creation_date=self.now, order=order,
                          public_ip={"address": SERVER_IP}, public_ips=[], allowed_actions=["poweron"], volumes={"0": {"id": disk}})
            self.servers[server["id"]] = server
            return 201, {"server": server}
        found = re.search(r"/servers/([0-9a-f-]{36})(/.*)?$", path)
        if found and found[1] not in self.servers:
            return 404, {"type": "not_found"}
        if found:
            server, rest = self.servers[found[1]], found[2]
            if rest == "/user_data/cloud-init":
                server["setup"], server["setup_type"] = body.decode(), headers.get("Content-Type")
                return 204, None
            if rest == "/action" and json.loads(body)["action"] == "poweron":
                if not self.boots:
                    return 412, {"type": "resource_out_of_stock", "message": "out of stock"}
                server.update(state="running", allowed_actions=["poweroff", "terminate"])
                return 202, {"task": {"id": "t", "status": "pending"}}
            if rest == "/action" or method == "DELETE":
                disk = self.servers.pop(found[1])["volumes"]["0"]["id"]
                self.disks[disk]["status"] = "available"  # as Scaleway does: the disk stays
                return (202, {"task": {"id": "t"}}) if rest else (204, None)
            return 200, {"server": server}
        if path == "/os/match/sanctions":
            if headers.get("Authorization") != "os-secret":
                return 401, {}
            self.screened.append(json.loads(body))
            return 200, {"responses": {key: {"status": 200, "results": [
                {"id": "NK-1", "caption": "Listed Person", "match": True, "score": 0.9, "datasets": ["eu"], "properties": {}}]
                if one["properties"]["name"] == ["Payee exp_3"] else []} for key, one in self.screened[-1]["queries"].items()}}
        if path == "/oc/graphql/v2" and b"payee{" in body:
            asked = json.loads(body)["variables"]
            return 200, {"data": {"host": {"legalName": "Sample Host"}, **{key: {"id": one["id"], "payee": {
                "type": "INDIVIDUAL", "name": "nick", "legalName": "Payee " + one["id"]}} for key, one in asked.items() if key != "h"}}}
        if path == "/oc/graphql/v2":
            ready = [e for e in self.expenses if e["id"] not in self.unpayable]
            return (200, {"data": {"expenses": {"totalCount": len(self.expenses), "nodes": self.expenses},
                                 "ready": {"totalCount": len(ready), "nodes": ready}}}) \
                if headers.get("Personal-Token") == "oc-secret" else (401, {})
        if path.startswith("/oc/api/files/"):
            name = path.rsplit("/", 1)[1]
            if headers.get("Personal-Token") != "oc-secret" or not query.startswith("json") or name == "refused":
                return 403, {}
            return 200, {"url": "https://bucket.s3.us-west-1.amazonaws.com/%s?signed=1" % name}
        if path == "/checked":
            return 200, {"ids": [row["check_id"] for row in self.checked + self.before]}
        if path == "/rows":
            return 200, {"rows": [{"checked_at": self.now, **r} for r in self.checked + [{"verdict": "skipped", **r} for r in self.before]]}
        if path == "/remember":
            row = json.loads(body)
            (self.checked if "verdict" in row else self.before).append(row)
            return 200, {}
        if path == "/alert":
            self.alerts.append(json.loads(body)["workflow"]["name"])
            return 200, {}
        if path == "/slack":
            message = json.loads(body)
            if "check_id" not in message:
                reply = "thread_ts" in message
                if not self.slack_works or (reply and not self.threads_work):
                    return 500, {}
                (self.threads if reply else self.lists).append(message if reply else message["text"])
                # As Slack answers: n8n's node renames the first ts, so only message.ts reaches the next node.
                ts = "9.%d" % len(self.lists)
                return 200, {"ok": True, "channel": "C0PAY", "ts": ts, "message": {"ts": ts, "text": message["text"]}}
            self.slack_tries.append(json.loads(body)["check_id"])
            if path == "/slack" and (not self.slack_works or self.slack_tries[-1].startswith(str(self.slack_refuses))):
                return 500, {}
            self.posts.append(json.loads(body))
            return 200, {"ok": True, "channel": "C0PAY", "ts": "1.%d" % len(self.posts)}
        return 404, {}


world = World()


class Handler(http.server.BaseHTTPRequestHandler):
    def handle_any(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        status, answer = world.answer(self.command, self.path, self.headers, body)
        data = b"" if answer is None else json.dumps(answer).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = do_PATCH = do_DELETE = handle_any

    def log_message(self, *args):
        pass


def workflows(outside):
    """The committed exports, with this program in place of every address outside."""
    ids = {"payments-fetch.json": "testfetch0000000", "payments-report.json": "testreport000000",
           "payments-gpu-server.json": "testserver000000", "payments-readings.json": "testreadings0000"}
    for name in FILES:
        text = open(os.path.join(AUTOMATION, "n8n", name)).read()
        for old, new in (("kf2fdpso5dGgM3rd", ids["payments-fetch.json"]),
                         ("i8eIPU5oP3M3IGdu", ids["payments-report.json"]),
                         ("https://api.scaleway.com", outside + "/scw"),
                         ("https://api.opencollective.com", outside + "/oc"),
                         ("https://api.opensanctions.org", outside + "/os"),
                         ("$now.setZone('Europe/Berlin')",
                          "DateTime.fromISO($('Every ten minutes').first().json.query.now, { zone: 'Europe/Berlin' })")):
            if name == "payments-readings.json" and old.startswith("$now"):
                new = "DateTime.fromISO($('GPU server calls').first().json.headers['x-test-now'] || '2026-12-28T07:00:00', { zone: 'Europe/Berlin' })"
            text = text.replace(old, new)
        flow = json.loads(text)
        flow.update(id=ids[name])
        flow["settings"]["errorWorkflow"] = "testalert0000000"
        for node in flow["nodes"]:
            def become(kind, version, parameters):
                node.update(type="n8n-nodes-base." + kind, typeVersion=version, parameters=parameters)
                node.pop("credentials", None)
            if node["name"] == "Every ten minutes":
                become("webhook", 2.1, {"path": "tick", "responseMode": "lastNode", "options": {}})
                node["webhookId"] = "tick"
            elif node["type"].endswith("dataTable") and node["parameters"]["operation"] == "rowNotExists":
                become("code", 2, {"jsCode": "const seen = await this.helpers.httpRequest({ url: '%s/checked', json: true });\n"
                                             "return $input.all().filter((i) => !seen.ids.includes(i.json.check_id));" % outside})
            elif node["type"].endswith("dataTable") and node["parameters"]["operation"] == "get":
                become("code", 2, {"jsCode": "const all = await this.helpers.httpRequest({ url: '%s/rows', json: true });\n"
                                             "return all.rows.map((json) => ({ json }));" % outside})
            elif node["type"].endswith("slack") and node["parameters"].get("operation") == "getPermalink":
                become("code", 2, {"jsCode": "return $input.all().map((i) => ({ json: { permalink: 'https://sample.slack.com/archives/C0PAY/p' + i.json.ts } }));"})
            elif node["type"].endswith("dataTable"):
                become("httpRequest", 4.5, {"method": "POST", "url": outside + "/remember", "sendBody": True,
                                            "specifyBody": "json", "jsonBody": "={{ JSON.stringify($json) }}", "options": {}})
            elif node["type"].endswith("slack"):
                become("httpRequest", 4.5, {"method": "POST", "url": outside + "/slack", "sendBody": True,
                                            "specifyBody": "json", "jsonBody": "={{ JSON.stringify($json) }}", "options": {}})
            elif node["name"] == "Ask Open Collective for a short-lived link":
                node["parameters"]["url"] = "={{ $json.url.replace('https://opencollective.com', '%s/oc') }}?json" % outside
        yield flow
    yield {"id": "testalert0000000", "name": "alert", "settings": {"executionOrder": "v1", "saveDataSuccessExecution": "none"}, "nodes": [
        {"id": "a", "name": "Failed", "type": "n8n-nodes-base.errorTrigger", "typeVersion": 1, "position": [0, 0], "parameters": {}},
        {"id": "b", "name": "Alert", "type": "n8n-nodes-base.httpRequest", "typeVersion": 4.5, "position": [220, 0], "parameters": {
            "method": "POST", "url": outside + "/alert", "sendBody": True, "specifyBody": "json", "jsonBody": "={{ JSON.stringify($json) }}", "options": {}}}],
        "connections": {"Failed": {"main": [[{"node": "Alert", "type": "main", "index": 0}]]}}}


def expense(number, *files, total=1000):
    return {"id": "exp_%d" % number, "legacyId": number, "type": "RECEIPT", "status": "APPROVED", "createdAt": "2026-12-01T00:00:00Z", "onHold": False, "description": "Expense %d" % number,
            "amountV2": {"valueInCents": total * len(files), "currency": "EUR"}, "account": {"slug": "sample", "name": "Sample", "stats": {"balance": {"valueInCents": 5, "currency": "EUR"}}},
            "inAccountCurrency": {"valueInCents": total * len(files), "currency": "EUR"},
            "items": [{"incurredAt": "2026-12-01", "url": "https://opencollective.com/api/files/" + f,
                       "amountV2": {"valueInCents": total, "currency": "EUR"}} for f in files],
            "attachedFiles": [], "invoiceFile": None}


def main():
    outside = http.server.ThreadingHTTPServer(("0.0.0.0", 0), Handler)
    threading.Thread(target=outside.serve_forever, daemon=True).start()
    name = "ose-payment-reader-" + uuid.uuid4().hex[:8]
    with tempfile.TemporaryDirectory(prefix=name) as work:
        os.chmod(work, 0o755)
        os.makedirs(os.path.join(work, "flows"))
        flows = list(workflows("http://outside:%d" % outside.server_port))
        for flow in flows:
            json.dump(flow, open(os.path.join(work, "flows", flow["id"] + ".json"), "w"))
        used = {node["credentials"]["httpHeaderAuth"]["name"]: node["credentials"]["httpHeaderAuth"]["id"]
                for flow in flows for node in flow["nodes"] if "httpHeaderAuth" in node.get("credentials", {})}
        json.dump([{"id": used[n], "name": n, "type": "httpHeaderAuth", "data": {"name": h, "value": v}}
                   for n, (h, v) in SECRETS.items()], open(os.path.join(work, "credentials.json"), "w"))
        try:
            docker("run", "-d", "--name", name, "-p", "127.0.0.1::5678", "--add-host", "outside:host-gateway",
                   "-v", work + ":/in:ro", "-e", "N8N_DIAGNOSTICS_ENABLED=false", "-e", "N8N_BLOCK_ENV_ACCESS_IN_NODE=false",
                   "-e", "N8N_PROXY_HOPS=1", "-e", "EXECUTIONS_DATA_PRUNE=true",
                   "-e", "EXECUTIONS_DATA_PRUNE_HARD_DELETE_INTERVAL=" + re.search(
                       r'EXECUTIONS_DATA_PRUNE_HARD_DELETE_INTERVAL: "(\d+)"', COMPOSE)[1], "-e", "SLACK_PAYMENTS_CHANNEL=C0PAY", "-e", "N8N_HOST=admin.example",
                   "-e", "SCALEWAY_GPU_PROJECT_ID=" + PROJECT, "-e", "SCALEWAY_GPU_SECURITY_GROUP_ID=" + FIREWALL, IMAGE)
            base = "http://127.0.0.1:" + docker("port", name, "5678/tcp").splitlines()[0].rsplit(":", 1)[1]

            def send(path, message=None, headers=None):
                request = urllib.request.Request(base + path, None if message is None else json.dumps(message).encode(),
                                                 {"Content-Type": "application/json", **(headers or {})})
                try:
                    with urllib.request.urlopen(request, timeout=120) as reply:
                        return reply.status, reply.read().decode()
                except urllib.error.HTTPError as error:
                    return error.code, error.read().decode()
                except OSError:
                    return 0, ""

            def wait(path, wanted):
                for _ in range(90):
                    if send(path)[0] in wanted:
                        return
                    time.sleep(1)
                raise SystemExit("%s never answered\n%s" % (path, docker("logs", "--tail", "30", name)))

            wait("/healthz/readiness", (200,))
            docker("exec", name, "sh", "-c", "n8n import:credentials --input=/in/credentials.json && "
                   "n8n import:workflow --separate --input=/in/flows && "
                   + " && ".join("n8n publish:workflow --id=" + flow["id"] for flow in flows))

            def tick(when):
                world.now = when
                world.calls.clear()
                return send("/webhook/tick?now=" + when.replace("+", "%2B"))

            world.expenses, world.unpayable = [expense(100, "a"), expense(101, "a")], {"exp_100", "exp_101"}
            for _ in range(60):  # Saturday: it answers once published, and says nothing
                if tick("2026-12-26T07:00:00+01:00")[0] == 200:
                    break
                time.sleep(1)
            check("switched on at a weekend, it waits for Monday to say so", not world.lists and not world.before, world.lists)
            tick("2026-12-25T05:00:00+01:00")  # Friday: it only notes down what is approved
            story(world, tick, send, base)
            time.sleep(150)  # as in production, unsaved runs go every minute
            docker("stop", "-t", "20", name)
            docker("cp", name + ":/home/node/.n8n", os.path.join(work, "home"))
            leftovers(os.path.join(work, "home"))
        finally:
            if failures:
                print(docker("logs", "--tail", "40", name, must=False))
            docker("rm", "-f", "-v", name, must=False)
    print("payment-reader: %s" % ("%d failure(s)" % failures if failures else "all checks passed"))
    return 1 if failures else 0


def unpacked(server):
    """What the server would find on its disk: the settings, and read-documents as a module."""
    setup = server["setup"]
    settings = dict(re.findall(r"^      ([A-Z0-9_]+)=(.*)$", setup, re.M))
    code = base64.b64decode(re.search(r"path: /usr/local/sbin/read-documents\n.*\n.*\n    content: (\S+)", setup)[1])
    folder = tempfile.mkdtemp()
    path = os.path.join(folder, "read-documents")
    open(path, "wb").write(code)
    loader = importlib.machinery.SourceFileLoader("read_documents", path)
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("read_documents", loader))
    sys.dont_write_bytecode = True
    loader.exec_module(module)
    return settings, module


def story(world, tick, send, base):
    print("== no server is started without a reason")
    check("nothing starts for what was approved before the check was switched on", not world.servers and sorted(r.get("expense_id", "") for r in world.before) == ["", "exp_100", "exp_101"], world.before)
    check("which is said once", len(world.lists) == 1 and "Already approved: *2*, of which *0* can be paid now" in world.lists[0], world.lists)
    tick("2026-12-26T07:10:00+01:00")
    check("nothing starts on a Saturday", not world.servers and not any("graphql" in p for _, p in world.calls), world.calls)
    world.expenses = [expense(9, "a")]
    for day in ("2026-12-26", "2026-12-27"):
        for hour in ("06:00", "07:20", "09:50", "10:00", "10:10"):
            tick("%sT%s:00+01:00" % (day, hour))
    check("a waiting payment starts and posts nothing on a Saturday or a Sunday", not world.servers and not world.posts and not world.checked and len(world.lists) == 1, world.lists)
    tick("2026-12-24T14:00:00+01:00")
    check("switched on in the afternoon, it reports nothing as not read", not world.checked and not world.servers, world.checked)
    world.expenses = []
    tick("2026-12-28T05:50:00+01:00")
    check("nothing starts before six", not world.servers)
    world.expenses = [expense(100, "a"), expense(101, "a")]
    tick("2026-12-28T06:00:00+01:00")
    check("nothing starts and nothing is said when no expense waits", not world.servers and len(world.lists) == 1 and ("POST", "/oc/graphql/v2") in world.calls, world.lists)
    world.expenses = [expense(1, "a", "b"), expense(2, "refused"), expense(3, *["m%d" % i for i in range(14)]), expense(4, "z")]
    world.stock = "shortage"
    tick("2026-12-28T06:10:00+01:00")
    check("no stock creates nothing", not world.servers, world.calls)
    check("the list of the day comes in the morning", len(world.lists) == 2 and "*4 to check*" in world.lists[1] and "nothing else is waiting" in world.lists[1], world.lists)
    world.stock, world.price = "available", 26000000
    tick("2026-12-28T06:11:00+01:00")
    check("a GPU above the agreed price creates nothing", not world.servers, world.calls)
    world.price = 0
    check("a price that cannot be read is an error, not a reason to start", tick("2026-12-28T06:12:00+01:00")[0] == 500 and not world.servers)
    world.price, world.boots = 23500000, False
    tick("2026-12-28T06:20:00+01:00")
    check("a GPU that ran out leaves a stopped server", [s["state"] for s in world.servers.values()] == ["stopped"], world.servers)
    tick("2026-12-28T06:30:00+01:00")
    check("which the next run deletes", not world.servers and len(world.disks) == 1, world.servers)
    tick("2026-12-28T06:40:00+01:00")
    check("and then its disk", not world.disks and not world.servers, world.disks)

    print("== a server reads the documents")
    world.boots = True
    tick("2026-12-28T06:50:00+01:00")
    check("one server runs", [s["state"] for s in world.servers.values()] == ["running"], world.servers)
    server = next(iter(world.servers.values()))
    settings, reader = unpacked(server)
    order = server["order"]
    check("it is in the right project behind the right firewall", (order["project"], order["security_group"]) == (PROJECT, FIREWALL), order)
    check("the setup is plain text and complete", server["setup_type"].startswith("text/plain") and server["setup"].startswith("#cloud-config")
          and settings["N8N_URL"] == "https://admin.example/webhook/payments-reader" and settings["SERVER_ID"] == server["id"], settings)
    token = settings["TOKEN"]
    check("the key is long, and Scaleway's list shows only its hash", re.fullmatch("[0-9a-f]{64}", token) and token not in json.dumps(order), order)
    tick("2026-12-28T07:00:00+01:00")
    check("no second server starts beside it", len(world.servers) == 1)

    print("== only that server gets a link")
    url = "/webhook/payments-reader"
    good = {"X-Payment-Reader": server["id"], "X-Forwarded-For": SERVER_IP}
    refused = {
        "a wrong key": ({"token": "0" * 64}, good), "no key": ({}, good), "a key that is no text": ({"token": {"a": 1}}, good),
        "another address": ({"token": token}, dict(good, **{"X-Forwarded-For": "203.0.113.9"})),
        "an unknown server": ({"token": token}, dict(good, **{"X-Payment-Reader": str(uuid.uuid4())})),
        "a path as the server": ({"token": token}, dict(good, **{"X-Payment-Reader": "../servers"})),
        "a list as the body": ([1], good),
    }
    for name, (message, headers) in refused.items():
        world.calls.clear()
        status, text = send(url, message, headers)
        check(name + " is refused", status == 401 and "amazonaws" not in text and not any("/oc" in p for _, p in world.calls), (status, text))
    server["project"] = FIREWALL
    check("a server of another project is refused", send(url, {"token": token}, good)[0] == 401)
    server["project"] = PROJECT

    links, rounds = [], []

    def fetch(link):
        links.append(link)
        return link.encode()

    def call(address, server_id, key, message):
        status, text = send(url, {"token": key, **message}, {"X-Payment-Reader": server_id, "X-Forwarded-For": SERVER_IP})
        if status != 200:
            raise SystemExit("payments 3 answered %s %s" % (status, text))
        rounds.append(len(json.loads(text)["documents"]))
        return json.loads(text)

    def read(link):
        if link is None:
            return reader.UNAVAILABLE
        link = link.decode()
        return {"status": "read", "kind": "receipt", "seller": "Secretseller", "seller_address": True, "seller_tax_id": True,
                "description": True, "recipient": None, "date": "2026-12-01", "total": "10.00", "currency": "EUR", "vat": "1.00",
                "tax_exemption": False, "number": "N-" + link.split("/")[-1].split("?")[0], "extra": "Secretextra",
                "apple_device": "mac" if "/d" in link else None, "apple_serial": "C02XK1ABCDEF" if "/d" in link else None, "apple_order": "<!channel>"}

    reader.call, reader.fetch, reader.read = call, fetch, read
    world.slack_refuses = "exp_1."
    os.environ.update(N8N_URL=settings["N8N_URL"], SERVER_ID=server["id"], TOKEN=token)
    sys.argv = ["read-documents"]
    reader.main()
    verdicts = {row["expense_id"]: row["verdict"] for row in world.checked}
    check("one that Slack refuses, or with a refused link, holds up no other", verdicts == {"exp_3": "check", "exp_4": "ok"} and len(world.posts) == 2,
          [(r["expense_id"], r["findings"]) for r in world.checked])
    check("a refused message is tried again alone, and raises an alert", [t[:6] for t in world.slack_tries].count("exp_4.") == 1
          and any(a.startswith("payments 4") for a in world.alerts), (world.slack_tries, world.alerts))
    results = {row["expense_id"]: row["sanctions_check"] for row in world.checked}
    check("the payee who matches a sanctions list is flagged, and no other", results == {"exp_3": "possible_match", "exp_4": "clear"}, results)
    check("OpenSanctions gets names alone", world.screened and all(set(one) == {"schema", "properties"} and set(one["properties"]) == {"name"}
          for sent in world.screened for one in sent["queries"].values()), world.screened)
    check("no payee's name reaches Slack or the table", "Payee exp_" not in json.dumps(world.posts + world.checked))
    check("the documents came a few at a time", rounds[-1] == 0 and max(rounds) <= 15, rounds)
    check("every document was fetched once, from the storage alone", len(links) == len(set(links)) == 17, len(links))
    check("no text from a document reaches Slack or the table", "Secret" not in json.dumps([p["blocks"] for p in world.posts] + world.checked))
    check("the server still runs until it says it is done", len(world.servers) == 1)
    sys.argv = ["read-documents", "--finished"]
    reader.main()
    check("then it is deleted, and its disk is left", not world.servers and len(world.disks) == 1, world.disks)
    check("its key is worth nothing afterwards", send(url, {"token": token}, good)[0] == 401)

    print("== when things go wrong")
    tick("2026-12-28T07:10:00+01:00")
    check("the next run deletes the disk", not world.disks, world.disks)
    tick("2026-12-28T07:15:00+01:00")
    check("what is left gets the second server", len(world.servers) == 1)
    world.expenses.append(expense(5, "late"))
    tick("2026-12-28T07:20:00+01:00")
    second = dict(world.servers)
    tick("2026-12-28T07:50:00+01:00")
    check("a silent server keeps its hour", world.servers == second and len(second) == 1)
    tick("2026-12-28T08:30:00+01:00")
    check("and is deleted after it", not world.servers)
    tick("2026-12-28T08:35:00+01:00")
    tick("2026-12-28T08:40:00+01:00")
    check("a third server is not started on one day", not world.servers)
    world.slack_refuses = "exp_5."
    stuck = {"id": str(uuid.uuid4()), "tags": ["ose-payment-check"], "state": "running", "creation_date": "2026-12-28T09:50:00+01:00", "volumes": {"0": {"id": "s"}}}
    world.servers, world.disks = {stuck["id"]: stuck}, {}
    tick("2026-12-28T10:00:00+01:00")
    check("a server that still reads at ten is left to finish", len(world.checked) == 2 and world.servers)
    world.servers, world.disks = {}, {"s": {"id": "s", "name": "ose-payment-check", "status": "available"}}
    tick("2026-12-28T10:10:00+01:00")
    late = {r["expense_id"]: r for r in world.checked[2:]}
    check("after it the rest is reported as not checked, whatever Slack says to one of them", sorted(late) == ["exp_1", "exp_2"]
          and all(r["verdict"] == "not_checked" and "not read today" in r["findings"] and not r["draft"] for r in late.values()), late)
    world.slack_refuses = None
    tick("2026-12-28T10:20:00+01:00")
    check("a refused one is tried again, and nothing is said twice", sorted(r["expense_id"] for r in world.checked[4:]) == ["exp_5"], world.checked[4:])
    tick("2026-12-28T10:30:00+01:00")
    tick("2026-12-28T10:40:00+01:00")
    check("the disk goes too", len(world.checked) == 5 and not world.disks, world.disks)
    world.disks = {"x": {"id": "x", "name": "somebody else's", "status": "available"}}
    status = tick("2026-12-28T12:00:00+01:00")[0]
    check("a disk it did not create is reported and kept", status == 500 and len(world.disks) == 1, status)
    world.disks = {}
    check("the list comes once a day", len(world.lists) == 2, world.lists)
    world.slack_works = False
    world.expenses = [e for e in world.expenses if e["id"] != "exp_3"] + [expense(6, "q")]
    world.names_work = False
    tick("2026-12-29T06:00:00+01:00")
    check("a list that Slack refuses holds up no server", len(world.lists) == 2 and len(world.servers) == 1, world.servers)
    server = next(iter(world.servers.values()))
    settings, _ = unpacked(server)
    os.environ.update(SERVER_ID=server["id"], TOKEN=settings["TOKEN"])
    sys.argv = ["read-documents"]
    rounds.clear()
    reader.main()
    check("without Slack the server stops asking, and the expense waits", len(rounds) == 2 and len(world.checked) == 5, rounds)
    world.slack_works = True
    # The message that reads exp_4 as it is now was the second one, after an edit.
    second_id = next(r["check_id"] for r in world.checked if r["expense_id"] == "exp_4")
    next(r for r in world.checked if r["expense_id"] == "exp_4")["check_id"] = "exp_4.before"
    world.checked.append({"check_id": second_id, "expense_id": "exp_4", "verdict": "ok", "slack_thread_ts": "2.1", "slack_channel_id": "C0PAY",
                          "checked_at": "2026-12-29T06:20:00+01:00", "decision": "paid"})
    for row in world.checked[:5]:
        row["checked_at"] = "2026-12-28T10:10:00+01:00"
    # The silent server is deleted after its hour, then its disk, and then a run can start again.
    unnamed = [d for d in world.disks.values() if d["name"] != "ose-payment-check"]
    tick("2026-12-29T07:10:00+01:00")
    tick("2026-12-29T07:20:00+01:00")
    check("a disk that could not be named is deleted too", len(unnamed) == 1 and not world.disks, (unnamed, world.disks))
    # Two from before the start, one of them payable by now, and two others that cannot be paid yet.
    world.expenses += [expense(100, "a"), expense(101, "a")]
    world.unpayable = {"exp_100", "exp_6", "exp_2"}
    tick("2026-12-29T07:30:00+01:00")
    said = world.lists[2] if len(world.lists) == 3 else ""
    check("the list is tried again, without what was paid or whose newest message was marked as paid", "*2 to check*" in said and "*3 still waiting*" in said
          and said.count("|Open the message>") == 3 and not re.search(r"Expense (3|4|100)\b", said), world.lists[2:])
    check("it accounts for what it leaves out", "*1* marked as paid here, but still approved" in said
          and "*Cannot be paid yet: 3* of 7" in said and "status=APPROVED|" in said
          and "*Not listed above: 2* of 7" in said and "*1* approved before" in said and "gets a message here once it can be paid" in said, said)
    reply = world.threads[0] if len(world.threads) == 1 else {}
    lines = "\n".join(b["text"]["text"] for b in (json.loads(reply["blocks"])["blocks"] if isinstance(reply.get("blocks"), str) else reply.get("blocks", [])))
    check("a reply under the list names who cannot pay", str(reply.get("thread_ts")) == "9.3" and "3 expenses of 1 Collectives" in lines
          and "`Sample`" in lines and "has 0.05 EUR" in lines and "too little money" in lines, world.threads)
    # No server starts any more today: both starts are used. The next morning has nothing new.
    known = {r["expense_id"] for r in world.checked + world.before if r.get("expense_id")}
    world.expenses = [e for e in world.expenses if e["id"] in known]
    for hour in ("09:00", "09:10", "09:20"):
        tick("2026-12-29T%s:00+01:00" % hour)
    check("the same day has one list and one reply", len(world.lists) == 3 and len(world.threads) == 1, (world.lists[3:], world.threads[1:]))
    world.unpayable.discard("exp_100")  # payable only after the last server of the morning
    for minute in ("00", "10", "20"):
        tick("2026-12-29T10:%s:00+01:00" % minute)
    world.unpayable.add("exp_100")
    older = [r for r in world.checked if r["expense_id"] in ("exp_100", "exp_101")]
    check("one approved before the start gets one message once it can be paid", [r["expense_id"] for r in older] == ["exp_101"]  # and exp_100 waits
          and older[0]["check_id"].endswith(".payable") and older[0]["slack_thread_ts"], older)
    noticed, world.threads_work = len(world.alerts), False
    for minute in ("10", "20", "30"):
        tick("2026-12-30T07:%s:00+01:00" % minute)
    check("a refused reply raises one alert, and the list is not posted twice", len(world.lists) == 4 and len(world.threads) == 1
          and len(world.alerts) == noticed + 1 and not world.servers, (world.lists[3:], len(world.threads), world.alerts[noticed:], list(world.servers)))
    world.threads_work = True
    world.unpayable.discard("exp_100")
    tick("2026-12-31T07:00:00+01:00")
    server = next(iter(world.servers.values()), None)
    check("one from before the start that can be paid now starts a server", server is not None)
    if server:
        settings, _ = unpacked(server)
        os.environ.update(SERVER_ID=server["id"], TOKEN=settings["TOKEN"])
        sys.argv = ["read-documents"]
        reader.main()
        reader.main()
        got = [r for r in world.checked if r["expense_id"] == "exp_100"]
        check("its document is read, and it gets one message", [r["verdict"] for r in got] == ["ok"] and got[0]["check_id"].endswith(".payable"), got)
        world.expenses.append(expense(200))
        posts, lists = len(world.posts), len(world.lists)
        world.calls.clear()
        status, text = send(url, {"token": settings["TOKEN"], "readings": {"w": {"status": "read"}}}, {"X-Payment-Reader": server["id"], "X-Forwarded-For": SERVER_IP, "X-Test-Now": "2027-01-02T07:00:00"})
        check("a server that outlives its Friday reads and posts nothing, and is deleted", status == 200 and json.loads(text) == {"documents": []}
              and not world.servers and (len(world.posts), len(world.lists)) == (posts, lists) and not any("/oc" in p for _, p in world.calls), (status, text))
        # Monday: no GPU is free, and then the price cannot be read. An older one still gets its message.
        world.expenses = [expense(200, "w"), expense(201, "v")]
        world.before += [{"check_id": "exp_201.old", "expense_id": "exp_201"}]
        world.stock = "shortage"
        for minute in ("20", "30"):
            tick("2027-01-04T07:%s:00+01:00" % minute)
        world.stock, world.price = "available", 0
        world.expenses.append(expense(202, "u"))
        world.before += [{"check_id": "exp_202.old", "expense_id": "exp_202"}]
        failed = tick("2027-01-04T07:40:00+01:00")[0]
        tick("2027-01-04T10:00:00+01:00")
        tick("2027-01-04T10:10:00+01:00")
        got = sorted((r["expense_id"], r["verdict"]) for r in world.checked if r["expense_id"] in ("exp_200", "exp_201", "exp_202"))
        check("a morning without a server still gives every payment one message", failed == 500 and got == [(e, "not_checked") for e in ("exp_200", "exp_201", "exp_202")], (failed, got))


def leftovers(home):
    print("== what n8n keeps")
    db = sqlite3.connect(os.path.join(home, "database.sqlite"))
    kept = db.execute("select w.name, e.status, count(*) from execution_entity e join workflow_entity w on w.id = e.workflowId "
                      "group by 1, 2").fetchall()
    data = db.execute("select count(*) from execution_data where data like '%Secretseller%' or data like '%Payee exp_%'").fetchone()[0]
    check("no run is kept", not kept, kept)
    check("no reading is kept", data == 0, data)


if __name__ == "__main__":
    sys.exit(main())
