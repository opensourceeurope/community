#!/usr/bin/env python3
"""Opens the form at every stage, and invites applicants who opened it early.

The form is public, so someone can send page 1 before apply 3 has invited them. That
once moved the row to form_started, where neither the review nor the invitation looks,
and the applicant got neither, nor any reminder.

The committed nodes of apply 4 and apply 3 run with a real data table, in the n8n image
production runs. Only the form page, the email and Slack are stand-ins.

    python3 automation/test/early-form-start.py

Needs docker. Prints one line per step and exits non-zero if any step failed.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TABLE = {"__rl": True, "mode": "name", "value": "ose_applications"}
COLUMNS = {"slug": "string", "stage": "string", "contact_email": "string", "form_page": "number",
           "form_invited_at": "string", "dry_run": "boolean"}
# slug and stage before page 1, then the stage right after it.
FORM = {"applied": "applied", "reviewed": "reviewed", "form_invited": "form_started",
        "form_started": "form_started", "escalated": "form_started", "form_submitted": "form_submitted"}
# slug: stage and form_page when the invitation has gone out, then the stage after it.
INVITE = {"early": ("reviewed", 2, "form_started"), "waiting": ("reviewed", None, "form_invited"),
          "submitted-meanwhile": ("form_submitted", 6, "form_submitted")}


def image():
    override = os.environ.get("N8N_TEST_IMAGE")
    if override:
        return override
    compose = os.path.join(ROOT, "automation", "infra", "docker-compose.yml")
    return re.search(r"^\s*image:\s*(docker\.n8n\.io/n8nio/n8n:\S+)\s*$", open(compose).read(), re.M).group(1)


# Invited, and not part of FORM, so only the real form moves it.
STILL_INVITED = {"slug": "still-invited", "stage": "form_invited"}


def node(name, kind, version, parameters, y=0):
    return {"id": name, "name": name, "type": "n8n-nodes-base." + kind, "typeVersion": version,
            "position": [0, y], "parameters": parameters}


def code(name, rows, y=0):
    return node(name, "code", 2, {"jsCode": "return %s.map((json, item) => ({ json, pairedItem: { item: 0 } }));"
                                  % json.dumps(rows)}, y)


def flow(id, nodes, links):
    """A workflow a POST to /webhook/<id> starts. It answers with the items of the node
    that ran last, because `n8n execute` has no data tables."""
    return {"id": id, "name": id, "settings": {"executionOrder": "v1"},
            "nodes": [dict(node("Start", "webhook", 2, {"httpMethod": "POST", "path": id, "options": {},
                                "responseMode": "lastNode", "responseData": "allEntries"}), webhookId=id)] + nodes,
            "connections": {a: {"main": [[{"node": b, "type": "main", "index": 0} for b in out] for out in outs]}
                            for a, outs in links.items()}}


def committed(file, names):
    """The named nodes of an export, and the connections between them."""
    export = json.load(open(os.path.join(ROOT, "automation", "n8n", file)))
    nodes = [n for n in export["nodes"] if n["name"] in names]
    assert len(nodes) == len(names), "a node is missing from " + file
    links = {name: [[link["node"] for link in out or [] if link["node"] in names]
                    for out in export["connections"][name]["main"]]
             for name in names if name in export["connections"]}
    return nodes, links


def reachable(file, start, stop):
    """Every node after start, not going past stop."""
    links = json.load(open(os.path.join(ROOT, "automation", "n8n", file)))["connections"]
    found, todo = set(), [start]
    while todo:
        name = todo.pop()
        if name in found:
            continue
        found.add(name)
        if name not in stop:
            todo += [link["node"] for out in links.get(name, {}).get("main", []) for link in out or []]
    return found


def workflows():
    start = [{"slug": s, "stage": s, "contact_email": ""} for s in FORM]
    start += [dict({"slug": s, "stage": v[0]}, **({"form_page": v[1]} if v[1] else {})) for s, v in INVITE.items()]
    start.append(STILL_INVITED)
    fields = [name for name in COLUMNS if name in ("slug", "stage", "form_page")]
    setup = flow("setup", [
        node("Table", "dataTable", 1.1, {"resource": "table", "operation": "create", "tableName": TABLE["value"],
             "columns": {"column": [{"name": n, "type": t} for n, t in COLUMNS.items()]}, "options": {}}),
        code("Rows", start),
        node("Insert", "dataTable", 1.1, {"operation": "insert", "dataTableId": TABLE, "options": {},
             "columns": {"mappingMode": "defineBelow", "matchingColumns": [], "schema": [],
                         "value": {n: "={{ $json.%s ?? null }}" % n for n in fields}}})],
        {"Start": [["Table"]], "Table": [["Rows"]], "Rows": [["Insert"]]})

    pages = {"Apply on Open Collective first", "Already in progress", "Which kind of applicant?"}
    names = reachable("form-ose.json", "Look up application", pages) - pages
    nodes, links = committed("form-ose.json", names)
    export = json.load(open(os.path.join(ROOT, "automation", "n8n", "form-ose.json")))["connections"]
    for name in names:
        for i, out in enumerate(export.get(name, {}).get("main", [])):
            links[name][i] += [link["node"] for link in out or [] if link["node"] in pages]
    form = flow("form", [code("Derive slug", [{"slug": s, "contact_email": s + "@typed.example"} for s in FORM])]
                + nodes + [node(p, "noOp", 1, {}, 0) for p in sorted(pages)],
                dict(links, **{"Start": [["Derive slug"]], "Derive slug": [["Look up application"]]}))

    # The committed form up to page 2, for one real applicant in a browser's place.
    second = {"Form page 2", "Form page 2 for communities", "Form page 2 for infrastructure"}
    names = reachable("form-ose.json", "Form page 1", second)
    nodes, links = committed("form-ose.json", names)
    real = {"id": "realform", "name": "realform", "settings": {"executionOrder": "v1"}, "nodes": nodes,
            "connections": {a: {"main": [[{"node": b, "type": "main", "index": 0} for b in out] for out in outs]}
                            for a, outs in links.items() if a not in second}}

    reply = "Render invitation thread reply"
    names = reachable("followup.json", "Mark form_invited", {reply}) - {reply}
    nodes, links = committed("followup.json", names)
    export = json.load(open(os.path.join(ROOT, "automation", "n8n", "followup.json")))["connections"]
    links["Mark form_invited"] = [[link["node"] for link in export["Mark form_invited"]["main"][0]]]
    invite = flow("invite", [code("Render form invitation", [{"slug": s, "suppressed": False} for s in INVITE])] + nodes
                  + [node(reply, "noOp", 1, {}, 9)],
                  dict(links, **{"Start": [["Render form invitation"]],
                                 "Render form invitation": [["Mark form_invited"]]}))
    read = flow("read", [node("Get", "dataTable", 1.1, {"operation": "get", "dataTableId": TABLE, "returnAll": True})],
                {"Start": [["Get"]]})
    return [setup, form, invite, read], real


def send_page_one(port, slug):
    """Sends page 1 as a browser does, and returns the page the form shows next."""
    form = next(n for n in json.load(open(os.path.join(ROOT, "automation", "n8n", "form-ose.json")))["nodes"]
                if n["name"] == "Form page 1")
    typed = {"Contact email": "someone@typed.example",
             "Your collective's Open Collective URL": "https://opencollective.com/" + slug}
    body = ""
    for i, field in enumerate(form["parameters"]["formFields"]["values"]):
        if field.get("fieldType") == "html":
            continue
        value = typed.get(field["fieldLabel"]) or field["fieldOptions"]["values"][0]["option"]
        body += f'--x\r\nContent-Disposition: form-data; name="field-{i}"\r\n\r\n{value}\r\n'
    request = urllib.request.Request(f"http://127.0.0.1:{port}/form/{form['parameters']['options']['path']}",
                                     (body + "--x--\r\n").encode(),
                                     {"Content-Type": "multipart/form-data; boundary=x"})
    waiting = json.load(urllib.request.urlopen(request, timeout=60))["formWaitingUrl"]
    path = "/form-waiting/" + waiting.split("/form-waiting/")[1]
    for _ in range(20):
        page = urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=60).read().decode()
        if "Repository URL" in page:
            break
        time.sleep(0.5)
    return page


def main():
    failures = 0

    def check(step, got, wanted):
        nonlocal failures
        failures += got != wanted
        print(f"{'pass' if got == wanted else 'FAIL'}  {step}" + ("" if got == wanted else f"   got {got}, not {wanted}"))

    flows, real = workflows()
    name = "ose-early-form-" + uuid.uuid4().hex[:8]
    docker = lambda *a: subprocess.run(["docker", *a], capture_output=True, text=True, check=True).stdout.strip()

    def post(path, wait=60):
        """n8n answers 404 until it has registered the webhook."""
        for _ in range(wait):
            try:
                request = urllib.request.Request(f"http://127.0.0.1:{port}/webhook/{path}", b"", method="POST")
                body = urllib.request.urlopen(request, timeout=60).read()
                if body.lstrip()[:1] in (b"[", b"{"):  # not "n8n is starting up"
                    return json.loads(body)
            except urllib.error.HTTPError as error:
                if error.code not in (404, 503):
                    raise SystemExit(f"{path} failed: {error.read().decode()[:500]}\n" + docker("logs", "--tail", "30", name))
            except OSError:
                pass
            time.sleep(1)
        raise SystemExit(f"{path} never answered\n" + docker("logs", "--tail", "30", name))

    with tempfile.TemporaryDirectory(prefix="ose-early-form-") as work:
        os.chmod(work, 0o755)
        json.dump(flows + [real], open(os.path.join(work, "flows.json"), "w"))
        script = "n8n import:workflow --input=/data/flows.json && " + "".join(
            f"n8n publish:workflow --id={f['id']} && " for f in flows + [real]) + "exec n8n start"
        try:
            docker("run", "-d", "--name", name, "-p", "127.0.0.1::5678", "-v", work + ":/data:ro",
                   "-e", "N8N_DIAGNOSTICS_ENABLED=false", "-e", "N8N_BLOCK_ENV_ACCESS_IN_NODE=false",
                   "--entrypoint", "sh", image(), "-c", script)
            port = docker("port", name, "5678/tcp").splitlines()[0].rsplit(":", 1)[1]
            answers = {f["id"]: post(f["id"]) for f in flows}
            page_two = send_page_one(port, "reviewed")
            send_page_one(port, "still-invited")
            after = {row["slug"]: row["stage"] for row in post("read")}
        finally:
            subprocess.run(["docker", "rm", "-f", "-v", name], capture_output=True)

    slugs = lambda items: sorted(i["slug"] for i in items)
    rows = {row["slug"]: row for row in answers["read"]}
    for slug, stage in FORM.items():
        check(f"page 1 sent at {slug}: the stage is {stage}", rows[slug]["stage"], stage)
    open_form = sorted(s for s in FORM if s != "form_submitted")
    check("page 1 and its address are saved for them, and for nobody else",
          sorted(s for s in FORM if rows[s]["form_page"] == 1 and rows[s]["contact_email"] == s + "@typed.example"), open_form)
    check("the real form shows page 2 to someone not invited yet", "Repository URL" in page_two, True)
    check("and their application still waits for the invitation", after["reviewed"], "reviewed")
    check("an invited applicant is at form_started while page 2 is still open", after["still-invited"], "form_started")
    for slug, (_, _, stage) in INVITE.items():
        check(f"invited, {slug}: the stage is {stage}", rows[slug]["stage"], stage)
    check("every invitation is recorded", sorted(s for s in rows if rows[s]["form_invited_at"]), sorted(INVITE))
    check("every invitation still reaches the thread reply", slugs(answers["invite"]), sorted(INVITE))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
