#!/usr/bin/env python3
"""Sends a batch with one refused address through every email node a sweep has.

A sweep once stopped at the first address the mail server refused. The emails before
it had gone out, none was recorded as sent, and the next run sent them again.

For each send node in CASES, the committed node and the committed node that fails the
run go into a small workflow in the n8n image production runs. A fake mail server on
this machine refuses the middle one of three addresses. The test checks that the other
two are sent once and recorded under their own slug, that the run still fails, and that
the error names the Collective and not the address. With a mail server that cannot be
reached or a missing credential, nothing may be recorded and the run must fail. A batch
with nothing refused must pass.

    python3 automation/test/refused-email.py

Needs docker. Prints one line per step and exits non-zero if any step failed.
"""
import json
import os
import re
import socketserver
import subprocess
import sys
import tempfile
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
COMPOSE = os.path.join(ROOT, "automation", "infra", "docker-compose.yml")
FAIL_NODE = "Fail the run if an email was refused"
CASES = [("followup.json", "Send form invitation", "Render form invitation",
          "Form invitation went out?"),
         ("followup.json", "Send reminder", "Render reminder", "Reminder went out?"),
         ("followup.json", "Send legal name reminder", "Render legal name reminder",
          "Legal name reminder went out?"),
         ("intake-sweep.json", "Send decision email", "Render decision email",
          "Decision email went out?")]
# What the mail server does, and the credential that gets it. n8n reports the last two
# on the success output: a host with several addresses fails with an empty message, and
# a send without its credential passes the row through.
MODES = {"refused": "smtptest", "all taken": "smtptest", "unreachable": "smtpdead",
         "no credential": "smtpmissing"}
MARK = "Mark as sent"


def image():
    override = os.environ.get("N8N_TEST_IMAGE")
    if override:
        return override
    match = re.search(r"^\s*image:\s*(docker\.n8n\.io/n8nio/n8n:\S+)\s*$", open(COMPOSE).read(), re.M)
    if not match:
        raise SystemExit(f"{COMPOSE}: no n8n image line found")
    return match.group(1)


class Mail(socketserver.StreamRequestHandler):
    accepted = []

    def say(self, line):
        self.wfile.write((line + "\r\n").encode())

    def handle(self):
        self.say("220 test")
        to = None
        for raw in self.rfile:
            line = raw.decode().strip()
            verb = line[:4].upper()
            if verb == "RCPT":
                to = re.search(r"<(.*?)>", line).group(1)
                self.say(f"550 5.1.1 <{to}> refused" if "refused" in to else "250 ok")
            elif verb == "DATA":
                self.say("354 go")
                while self.rfile.readline().strip() != b".":
                    pass
                Mail.accepted.append(to)
                self.say("250 ok")
            elif verb == "QUIT":
                self.say("221 bye")
                return
            else:
                self.say("250 ok")


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def build(number, file, send, render, gate, mode):
    export = json.load(open(os.path.join(ROOT, "automation", "n8n", file)))
    nodes = {node["name"]: node for node in export["nodes"]}
    sends = [n for n in export["nodes"] if n["type"] == "n8n-nodes-base.emailSend"]
    for node in sends:
        node["credentials"] = {"smtp": {"id": MODES[mode], "name": MODES[mode]}}
    middle = "refused" if mode == "refused" else "b"
    rows = [{"slug": f"slug-{name}", "to": f"{name}@example.org", "subject": "s", "body": "b"}
            for name in ("a", middle, "c")]

    def code(name, js, y, **more):
        return {"id": name, "name": name, "type": "n8n-nodes-base.code", "typeVersion": 2,
                "position": [200, y], "parameters": dict({"jsCode": js}, **more)}

    # The nodes of the other cases come along unconnected, because the fail node names them.
    others = [code(case[2], "return [];", 400) for case in CASES
              if case[0] == file and case[2] != render]
    link = lambda *names: [{"node": name, "type": "main", "index": 0} for name in names]
    return {
        "id": f"refused{number}", "name": f"refused {number}", "settings": {"executionOrder": "v1"},
        "nodes": [{"id": "t", "name": "Manual", "type": "n8n-nodes-base.manualTrigger",
                   "typeVersion": 1, "position": [0, 0], "parameters": {}},
                  code(render, "return %s.map((json) => ({ json }));" % json.dumps(rows), 0),
                  code(MARK, "return { json: { slug: $('%s').item.json.slug } };" % render, 0,
                       mode="runOnceForEachItem"),
                  nodes[FAIL_NODE], nodes[gate]] + sends + others,
        "connections": {"Manual": {"main": [link(render, FAIL_NODE)]},
                        render: {"main": [link(send)]},
                        send: {"main": [link(gate)]},
                        gate: {"main": [link(MARK)]}},
    }


def misplaced(file):
    """Children of the fail node's parents that run after it, or a trigger that misses it.

    n8n runs sibling branches from the top down. Only the node that records a
    successful sweep may be lower, because the failure has to stop it.
    """
    export = json.load(open(os.path.join(ROOT, "automation", "n8n", file)))
    height = {node["name"]: node["position"][1] for node in export["nodes"]}
    parents = [links["main"][0] for links in export["connections"].values()
               if any(link["node"] == FAIL_NODE for link in (links.get("main") or [[]])[0] or [])]
    found = [link["node"] for links in parents for link in links
             if link["node"] not in (FAIL_NODE, "Mark the sweep finished")
             and height[link["node"]] >= height[FAIL_NODE]]
    if height.get("Mark the sweep finished", height[FAIL_NODE] + 1) <= height[FAIL_NODE]:
        found.append("Mark the sweep finished")
    if file == "followup.json" and len(parents) != 2:
        found.append("a trigger does not reach it")
    return found if parents else ["nothing reaches it"]


def main():
    failures = 0

    def check(step, ok, detail):
        nonlocal failures
        failures += 0 if ok else 1
        print(f"{'pass' if ok else 'FAIL'}  {step}{'' if ok else '   ' + detail}")

    for file in sorted({case[0] for case in CASES}):
        check(f"{file}: the run fails only after every other branch", not misplaced(file),
              f"{misplaced(file)}")

    runs = [(case, mode) for case in CASES for mode in MODES]
    server = Server(("0.0.0.0", 0), Mail)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory(prefix="ose-refused-email-") as workdir:
        os.chmod(workdir, 0o777)
        with open(os.path.join(workdir, "credentials.json"), "w") as handle:
            json.dump([{"id": name, "name": name, "type": "smtp",
                        "data": {"host": host, "port": port, "secure": False,
                                 "disableStartTls": True, "user": "", "password": ""}}
                       for name, host, port in (
                           ("smtptest", "host.docker.internal", server.server_address[1]),
                           ("smtpdead", "dead.test", 9))], handle)
        with open(os.path.join(workdir, "workflows.json"), "w") as handle:
            json.dump([build(i, *case, mode) for i, (case, mode) in enumerate(runs)], handle)
        # Only an n8n that has started once has the key that encrypts credentials.
        script = ("n8n start >&2 & pid=$!; "
                  "for i in $(seq 90); do wget -qO- http://127.0.0.1:5678/healthz/readiness "
                  ">/dev/null 2>&1 && break; sleep 1; done; kill $pid; wait $pid; "
                  "n8n import:credentials --input=/data/credentials.json >&2 && "
                  "n8n import:workflow --input=/data/workflows.json >&2 || exit 1; "
                  f"for i in $(seq 0 {len(runs) - 1}); do echo \"@@@\"; "
                  "n8n execute --id=refused$i --rawOutput; done")
        result = subprocess.run(
            ["docker", "run", "--rm", "--add-host", "host.docker.internal:host-gateway",
             "--add-host", "dead.test:127.0.0.1", "--add-host", "dead.test:127.0.0.2",
             "-v", f"{workdir}:/data:ro", "-e", "N8N_DIAGNOSTICS_ENABLED=false",
             "-e", "N8N_RUNNERS_ENABLED=true", "-e", "N8N_BLOCK_ENV_ACCESS_IN_NODE=false",
             "-e", "SMTP_FROM=ose@example.org",
             "--entrypoint", "sh", image(), "-c", script],
            capture_output=True, text=True, timeout=600)
    server.shutdown()
    outputs = result.stdout.split("@@@")[1:]
    if len(outputs) != len(runs):
        raise SystemExit("n8n did not run the workflows:\n" + (result.stderr or result.stdout)[-3000:])

    for ((_, send, _, _), mode), output in zip(runs, outputs):
        try:
            data = json.JSONDecoder().raw_decode(output[output.index("{"):])[0]["data"]["resultData"]
        except (ValueError, KeyError):
            check(f"{send}: ran", False, output[-600:])
            continue
        run = data["runData"]
        marked = [item["json"]["slug"] for item in (run[MARK][0]["data"]["main"][0] if MARK in run else [])]
        error = (data.get("error") or {}).get("message", "")
        if mode in ("unreachable", "no credential"):
            check(f"{send}, {mode}: nothing is recorded and the run names every Collective",
                  not marked and all(f"slug-{x} ({send})" in error for x in "abc"),
                  f"marked={marked} error={error!r}")
        elif mode == "refused":
            check(f"{send}: the others are recorded as sent, under their own slug",
                  marked == ["slug-a", "slug-c"], f"marked={marked}")
            check(f"{send}: the run fails and names the Collective, not the address",
                  "slug-refused" in error and send in error and "@" not in error, f"error={error!r}")
        else:
            check(f"{send}: a batch with nothing refused passes",
                  marked == ["slug-a", "slug-b", "slug-c"] and not error, f"marked={marked} error={error!r}")
    check("no email was sent twice",
          sorted(Mail.accepted) == sorted(["a@example.org", "c@example.org"] * 2 * len(CASES)
                                          + ["b@example.org"] * len(CASES)), f"accepted={Mail.accepted}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
