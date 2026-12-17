#!/usr/bin/env python3
"""Runs apply 3b's sanctions screening nodes, and apply 6's gate, in a real n8n.

apply 3b reads each waiting application's admins and their legal names from Open
Collective, screens them on OpenSanctions, and records the result, which apply 6 reads to
hold Slack Approve back. What goes out to OpenSanctions, what a partial answer means, and
what reaches Slack all decide whether a sanctioned admin can slip through or a legal name
can leak, and no static check sees any of it. So each case runs the committed nodes, read
out of the exports rather than copied, inside the n8n image production runs, with stand-in
nodes for Open Collective and OpenSanctions, and asserts on what they return.

    python3 automation/test/sanctions-screening.py

Needs docker. Prints one line per case and exits non-zero if any case failed.
"""
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unicodedata

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("admin_details", os.path.join(HERE, "admin-details.py"))
admin_details = importlib.util.module_from_spec(spec)
spec.loader.exec_module(admin_details)
node, image, output = admin_details.node, admin_details.image, admin_details.output
MARKER = "=== sanctions-screening case ==="
EXPORT = "sanctions-screening.json"
DECIDE = "decide-from-slack.json"


def flow(index, steps):
    """A manual trigger, then each step in order: ("feed", name, items) is a stand-in Code
    node returning items, ("node", export, name) a committed node."""
    nodes = [{"id": "trigger", "name": "Manual", "type": "n8n-nodes-base.manualTrigger",
              "typeVersion": 1, "position": [0, 0], "parameters": {}}]
    chain = ["Manual"]
    for offset, step in enumerate(steps, start=1):
        if step[0] == "feed":
            _, name, items = step
            nodes.append({"id": f"feed{offset}", "name": name, "type": "n8n-nodes-base.code",
                          "typeVersion": 2, "position": [offset * 200, 0],
                          "parameters": {"mode": "runOnceForAllItems",
                                         "jsCode": "const items = " + json.dumps(items)
                                                   + ";\nreturn items.map((json) => ({ json }));"}})
        else:
            _, export, name = step
            copy = json.loads(json.dumps(node(export, name)))
            copy["id"] = f"test{offset}"
            copy["position"] = [offset * 200, 0]
            copy.pop("credentials", None)
            nodes.append(copy)
        chain.append(nodes[-1]["name"])
    return {"id": f"sanctions{index:04d}", "name": f"sanctions case {index}",
            "settings": {"executionOrder": "v1"}, "nodes": nodes,
            "connections": {a: {"main": [[{"node": b, "type": "main", "index": 0}]]}
                            for a, b in zip(chain, chain[1:])}}


def run_cases(cases):
    with tempfile.TemporaryDirectory(prefix="ose-sanctions-") as workdir:
        flows = os.path.join(workdir, "workflows")
        state = os.path.join(workdir, "n8n-home")
        os.makedirs(flows)
        os.makedirs(state)
        for path in (workdir, flows, state):
            os.chmod(path, 0o777)
        ids = []
        for index, case in enumerate(cases):
            one = flow(index, case["steps"])
            ids.append(one["id"])
            json.dump(one, open(os.path.join(flows, one["id"] + ".json"), "w"))
        runs = " ; ".join(f"echo '{MARKER}' ; n8n execute --id={i} 2>/dev/null" for i in ids)
        command = f"n8n import:workflow --separate --input=/data/workflows >/dev/null 2>&1 && {runs}"
        result = subprocess.run(
            ["docker", "run", "--rm", "--user", f"{os.getuid()}:{os.getgid()}",
             "-v", f"{workdir}:/data", "-v", f"{state}:/home/node/.n8n",
             "-e", "HOME=/home/node", "-e", "N8N_DIAGNOSTICS_ENABLED=false",
             "-e", "N8N_RUNNERS_ENABLED=true", "-e", "N8N_BLOCK_ENV_ACCESS_IN_NODE=false",
             "-e", "SLACK_DECIDERS=UDECIDER",
             "--entrypoint", "sh", image(), "-c", command],
            capture_output=True, text=True, timeout=1800)
    chunks = result.stdout.split(MARKER)[1:]
    if len(chunks) != len(cases):
        raise SystemExit("n8n did not run every case:\n" + (result.stderr or result.stdout)[-2000:])
    executions = []
    for chunk in chunks:
        if "{" not in chunk:
            executions.append({"error": chunk.strip()[-500:] or "no output"})
            continue
        executions.append(json.JSONDecoder().raw_decode(chunk[chunk.index("{"):])[0])
    return executions


def fingerprint(legal_name, country):
    normal = " ".join(unicodedata.normalize("NFKC", legal_name).lower().split())
    return hashlib.sha256(f"{normal}|{country}".encode()).hexdigest()


# --- stand-ins -----------------------------------------------------------------------

ANNA_LEGAL = "Anna Łucja Example"
ORG_LEGAL = "Example Labs GmbH"


def row(**extra):
    base = {"slug": "sample-collective", "host_slug": "europe", "stage": "awaiting_decision",
            "slack_channel_id": "C0SAMPLE", "slack_thread_ts": "1730000000.000100",
            "admin_countries": "Anna Example (@anna-example): Germany\nExample Org (@example-org): Other or not sure",
            "contact_email": "applicant@example.org", "sanctions_check": "", "sanctions_matches": "",
            "sanctions_screened": "", "sanctions_check_reason": "", "sanctions_clearances": ""}
    base.update(extra)
    return base


def members(total=None, admins=None):
    admins = admins if admins is not None else [
        {"slug": "anna-example", "name": "Anna Example", "type": "INDIVIDUAL"},
        {"slug": "example-org", "name": "<!channel> Org", "type": "ORGANIZATION"}]
    return {"data": {"account": {"slug": "sample-collective", "isApproved": False, "host": {"slug": "europe"},
                                 "members": {"totalCount": len(admins) if total is None else total,
                                             "nodes": [{"account": a} for a in admins]}}}}


def legal_names(anna=ANNA_LEGAL, org=ORG_LEGAL):
    return {"data": {"host": {"legalName": "Open Collective Europe ASBL"},
                     "a0": {"slug": "anna-example", "legalName": anna, "type": "INDIVIDUAL"},
                     "a1": {"slug": "example-org", "legalName": org, "type": "ORGANIZATION"}}}


def build_steps(the_row, fetched, names):
    return [("feed", "Claim the row for screening", [the_row]),
            ("feed", "Fetch the admins", [fetched]),
            ("feed", "Ask for each admin's legal name", [names]),
            ("node", EXPORT, "Build the screening request")]


def no_match(status=200):
    return {"status": status, "results": [{"id": "Q1", "caption": "Someone Else", "match": False, "score": 0.4,
                                           "datasets": ["eu_fsf"]}]}


MATCH = {"id": "NK-abc123", "caption": "<!channel> Listed Person", "match": True, "score": 0.873,
         "datasets": ["eu_fsf", "us_ofac_sdn"]}


def screen_steps(the_row, answer, names=None, fetched=None):
    return build_steps(the_row, fetched or members(), names or legal_names()) + [
        ("feed", "Screen on OpenSanctions", [answer]),
        ("node", EXPORT, "Read the screening answer")]


# --- checks --------------------------------------------------------------------------

def built(execution):
    items = output(execution, "Build the screening request")
    assert len(items) == 1, items
    return items[0]


def read(execution):
    return output(execution, "Read the screening answer")


def check_request(execution):
    item = built(execution)
    assert item["state"] == "screen", item
    queries = item["request"]["queries"]
    assert set(queries) == {"q0", "q1"}, queries
    assert queries["q0"] == {"schema": "Person", "properties": {"name": [ANNA_LEGAL], "country": ["Germany"]}}, queries
    assert queries["q1"] == {"schema": "LegalEntity", "properties": {"name": [ORG_LEGAL]}}, queries
    sent = json.dumps(item["request"])
    for leak in ("anna-example", "example-org", "sample-collective", "applicant@example.org", "Anna Example\""):
        assert leak not in sent, f"{leak} reached the OpenSanctions request"
    assert item["fingerprints"] == {"anna-example": fingerprint(ANNA_LEGAL, "Germany"),
                                    "example-org": fingerprint(ORG_LEGAL, "")}, item["fingerprints"]


def check_clear(execution):
    items = read(execution)
    assert len(items) == 1, items
    one = items[0]
    assert one["sanctions_check"] == "clear" and one["action"] == "clear", one
    assert json.loads(one["sanctions_screened"]) == {"anna-example": fingerprint(ANNA_LEGAL, "Germany"),
                                                     "example-org": fingerprint(ORG_LEGAL, "")}
    assert one["sanctions_matches"] == "[]", one
    assert ANNA_LEGAL not in json.dumps(one) and ORG_LEGAL not in json.dumps(one), "a legal name left the reader"


def check_match(execution):
    one = read(execution)[0]
    assert one["sanctions_check"] == "possible_match" and one["action"] == "possible_match", one
    assert json.loads(one["sanctions_matches"]) == [{"admin": "anna-example", "entity_id": "NK-abc123",
                                                      "caption": "<!channel> Listed Person",
                                                      "datasets": ["eu_fsf", "us_ofac_sdn"], "score": 0.87}], one
    replies = output(execution, "Render sanctions thread reply")
    assert len(replies) == 1, replies
    text = replies[0]["text"]
    assert "<!channel>" not in text and "&lt;!channel&gt;" in text, text
    assert "https://www.opensanctions.org/entities/NK-abc123/" in text, text
    assert ANNA_LEGAL not in text, "a legal name reached Slack"
    buttons = replies[0]["blocks"][1]["elements"]
    assert buttons == [{"type": "button", "text": {"type": "plain_text", "text": "Not the same person"},
                        "action_id": "ose_sanctions_clear", "value": "sample-collective"}], buttons


def check_failed(reason_part, refused=False):
    def check(execution):
        one = read(execution)[0]
        assert one["sanctions_check"] == "failed", one
        assert reason_part in one["sanctions_check_reason"], one
        assert one["refused"] is refused, one
        assert one["sanctions_screened"] == "", "a failed screen recorded fingerprints"
    return check


def check_missing_name(execution):
    item = built(execution)
    assert item["state"] == "missing_name" and item["request"] == {"queries": {}}, item
    one = read(execution)[0]
    assert one["sanctions_check"] == "missing_name" and one["missing"] == ["<!channel> Org"], one


def check_state(state):
    def check(execution):
        assert built(execution)["state"] == state, built(execution)
        assert read(execution) == [], read(execution)
    return check


def check_cleared_render(execution):
    replies = output(execution, "Render sanctions thread reply")
    text = replies[0]["text"]
    assert "Already marked as not the same person" in text and "Approve is open" in text, text
    assert len(replies[0]["blocks"]) == 1, "a covered match still shows the button"


def render_steps(matches, clearances):
    item = {"slug": "sample-collective", "channel": "C0SAMPLE", "thread_ts": "1.2", "action": "possible_match",
            "sanctions_matches": json.dumps(matches), "admins": [{"slug": "anna-example", "name": "Anna Example"}],
            "fingerprints": {"anna-example": "f1"}, "clearances": clearances}
    return [("feed", "Read the screening answer", [item]), ("node", EXPORT, "Render sanctions thread reply")]


SCREENED = json.dumps({"anna-example": fingerprint(ANNA_LEGAL, "Germany"), "example-org": fingerprint(ORG_LEGAL, "")})
STORED_MATCH = [{"admin": "anna-example", "entity_id": "NK-abc123", "caption": "x", "datasets": [], "score": 0.9}]

CASES = [
    {"case": "only the legal name and country go to OpenSanctions",
     "steps": build_steps(row(), members(), legal_names()), "check": check_request},
    {"case": "no match on any admin is clear",
     "steps": screen_steps(row(), {"responses": {"q0": no_match(), "q1": no_match()}}), "check": check_clear},
    {"case": "a match is a possible match, escaped, with the button",
     "steps": screen_steps(row(), {"responses": {"q0": {"status": 200, "results": [MATCH]}, "q1": no_match()}})
     + [("node", EXPORT, "Render sanctions thread reply")], "check": check_match},
    {"case": "an answer missing one admin fails",
     "steps": screen_steps(row(), {"responses": {"q0": no_match()}}), "check": check_failed("no result")},
    {"case": "one admin answered with an error fails",
     "steps": screen_steps(row(), {"responses": {"q0": no_match(), "q1": no_match(500)}}),
     "check": check_failed("no result")},
    {"case": "a refused key fails and is marked refused",
     "steps": screen_steps(row(), {"error": {"message": "402 - Payment Required", "httpCode": "402"}}),
     "check": check_failed("refused", refused=True)},
    {"case": "a missing legal name screens nobody",
     "steps": screen_steps(row(), {}, names=legal_names(org="  ")), "check": check_missing_name},
    {"case": "more admins than one request reads fails",
     "steps": screen_steps(row(), {}, fetched=members(total=101)), "check": check_failed("more admins")},
    {"case": "nothing changed sends nothing and records nothing",
     "steps": screen_steps(row(sanctions_check="clear", sanctions_screened=SCREENED), {}),
     "check": check_state("unchanged")},
    {"case": "an edited legal name screens again",
     "steps": screen_steps(row(sanctions_check="clear", sanctions_screened=SCREENED),
                           {"responses": {"q0": no_match(), "q1": no_match()}}, names=legal_names(anna="Anna Other")),
     "check": lambda e: (built(e)["state"] == "screen") or (_ for _ in ()).throw(AssertionError(built(e)))},
    {"case": "Open Collective failing keeps an earlier answer",
     "steps": screen_steps(row(sanctions_check="clear", sanctions_screened=SCREENED), {},
                           fetched={"error": {"message": "timeout"}}),
     "check": lambda e: read(e) == [] or (_ for _ in ()).throw(AssertionError(read(e)))},
    {"case": "a cleared match shows no button",
     "steps": render_steps(STORED_MATCH, [{"admin": "anna-example", "entity_id": "NK-abc123", "fingerprint": "f1",
                                           "by": "<@U1>", "reason": "born 1950", "at": "x"}]),
     "check": check_cleared_render},
    {"case": "a clearance for another fingerprint does not count",
     "steps": render_steps(STORED_MATCH, [{"admin": "anna-example", "entity_id": "NK-abc123", "fingerprint": "old",
                                           "by": "<@U1>", "reason": "born 1950", "at": "x"}]),
     "check": lambda e: len(output(e, "Render sanctions thread reply")[0]["blocks"]) == 2
     or (_ for _ in ()).throw(AssertionError("an outdated clearance hid the button"))},
]


def main():
    executions = run_cases(CASES)
    failed = 0
    for case, execution in zip(CASES, executions):
        try:
            case["check"](execution)
            print(f"ok    {case['case']}")
        except AssertionError as error:
            failed += 1
            print(f"FAIL  {case['case']}: {str(error)[:600]}")
    if failed:
        raise SystemExit(f"{failed} case(s) failed")


if __name__ == "__main__":
    main()
