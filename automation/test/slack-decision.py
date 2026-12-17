#!/usr/bin/env python3
"""Runs apply 6's Confirm path, from the won claim to the pending check, in a real n8n.

A Confirm in the Slack dialog asks Open Collective whether the application still waits,
asks for each admin's legal name, and decides whether to go ahead. Which items reach a
node, and what `$('Some node').first()` returns, depend on how the nodes are wired and
on n8n's own execution order, which no static check and no plain `node` run can see. A
node wired to both outputs of another reads the branch that connects them directly
unless it names one, so it can get an empty error branch where the answer was meant. So
this test takes the committed nodes, their positions, and the connections
between them out of the export, swaps each node that calls Open Collective or the data
table for a stand-in of the same name, and runs every case in the n8n image production
runs.

    python3 automation/test/slack-decision.py

Needs docker. Prints one line per case and exits non-zero if any case failed.
"""
import json
import os
import re
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
EXPORT = os.path.join(ROOT, "automation", "n8n", "decide-from-slack.json")
COMPOSE = os.path.join(ROOT, "automation", "infra", "docker-compose.yml")
MARKER = "=== slack-decision case ==="

# The nodes under test run as committed.
REAL = ("Won the claim?", "Ask for the pending application", "Build the screen before deciding",
        "Choose the pending application", "Pending on Open Collective?")
# Each of these is replaced by a Code node of the same name that returns the case's items.
FIND = "Find the pending application"
NAMES = "Ask for each admin's legal name"
SCREEN = "Screen the admins on OpenSanctions now"
FED = ("Read the confirmation", "Read the row to decide", "Claim the row for a decision",
       FIND, NAMES, SCREEN)
# Where the path ends: a decision goes ahead, the claim is released, or the claim was lost.
ENDS = ("Save the email for the decision", "Release the claim",
        "Render the refused decision reply")


def image():
    """The pinned n8n image production runs, unless the caller overrides it."""
    override = os.environ.get("N8N_TEST_IMAGE")
    if override:
        return override
    for line in open(COMPOSE):
        match = re.match(r"^\s*image:\s*(docker\.n8n\.io/n8nio/n8n:\S+)\s*$", line)
        if match:
            return match.group(1)
    raise SystemExit(f"{COMPOSE}: no n8n image line found")


def stand_in(original, js, **extra):
    """A Code node with the original's name and position."""
    node = {"id": original["id"], "name": original["name"], "type": "n8n-nodes-base.code",
            "typeVersion": 2, "position": original["position"],
            "parameters": {"mode": "runOnceForAllItems", "jsCode": js}}
    node.update(extra)
    return node


def feed(items):
    return "const items = " + json.dumps(items) + ";\nreturn items.map((json) => ({ json }));"


def workflow(index, case):
    export = json.load(open(EXPORT))
    by_name = {node["name"]: node for node in export["nodes"]}
    kept = set(REAL) | set(FED) | set(ENDS)
    nodes = [{"id": "trigger", "name": "Manual", "type": "n8n-nodes-base.manualTrigger",
              "typeVersion": 1, "position": [1120, 900], "parameters": {}}]
    for name in REAL:
        nodes.append(json.loads(json.dumps(by_name[name])))
    for name in FED:
        original = by_name[name]
        if name == FIND:
            # The real lookup continues on its error output, so the stand-in does too.
            js = ("throw new Error('Open Collective is unreachable');" if case["find"] is None
                  else feed([case["find"]]))
            nodes.append(stand_in(original, js, onError=original.get("onError"),
                                  alwaysOutputData=original.get("alwaysOutputData", False)))
        elif name in (NAMES, SCREEN):
            nodes.append(stand_in(original, feed([case["feeds"][name]]),
                                  alwaysOutputData=original.get("alwaysOutputData", False)))
        else:
            nodes.append(stand_in(original, feed([case["feeds"][name]])))
    for name in ENDS:
        nodes.append(stand_in(by_name[name], "return $input.all();"))
    # The committed wiring between the nodes kept, so a rewiring is what gets tested.
    connections = {"Manual": {"main": [[{"node": FED[0], "type": "main", "index": 0}]]},
                   FED[0]: {"main": [[{"node": FED[1], "type": "main", "index": 0}]]},
                   FED[1]: {"main": [[{"node": FED[2], "type": "main", "index": 0}]]}}
    for source, outputs in export["connections"].items():
        if source not in kept or source in connections:
            continue
        connections[source] = {"main": [[link for link in branch if link["node"] in kept]
                                        for branch in outputs["main"]]}
    return {"id": f"slackdecision{index:04d}", "name": f"slack decision case {index}",
            "settings": {"executionOrder": "v1"}, "nodes": nodes, "connections": connections}


def run_cases(cases):
    """Import one workflow per case, execute each, and return each case's execution."""
    with tempfile.TemporaryDirectory(prefix="ose-slack-decision-") as workdir:
        flows = os.path.join(workdir, "workflows")
        state = os.path.join(workdir, "n8n-home")
        os.makedirs(flows)
        os.makedirs(state)
        for path in (workdir, flows, state):
            os.chmod(path, 0o777)
        ids = []
        for index, case in enumerate(cases):
            flow = workflow(index, case)
            ids.append(flow["id"])
            json.dump(flow, open(os.path.join(flows, flow["id"] + ".json"), "w"))
        runs = " ; ".join(f"echo '{MARKER}' ; n8n execute --id={i} 2>/dev/null" for i in ids)
        command = (f"n8n import:workflow --separate --input=/data/workflows >/data/import.log 2>&1 "
                   f"|| {{ cat /data/import.log >&2 ; exit 1 ; }} ; {runs}")
        result = subprocess.run(
            ["docker", "run", "--rm", "--user", f"{os.getuid()}:{os.getgid()}",
             "-v", f"{workdir}:/data", "-v", f"{state}:/home/node/.n8n",
             "-e", "HOME=/home/node", "-e", "N8N_DIAGNOSTICS_ENABLED=false",
             "-e", "N8N_RUNNERS_ENABLED=true",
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


def ending(execution):
    """The one end node that received an item, and that item."""
    result = execution.get("data", {}).get("resultData", {})
    if execution.get("error") or result.get("error"):
        raise AssertionError("execution failed: "
                             + json.dumps(execution.get("error") or result.get("error"))[:600])
    reached = []
    for name in ENDS:
        for run in result.get("runData", {}).get(name, []):
            reached += [(name, item["json"]) for item in (run["data"]["main"][0] or [])]
    assert len(reached) == 1, f"expected one item at one end, got {reached}"
    return reached[0]


# --- cases ------------------------------------------------------------------------------

SLUG = "sample-collective"
ROW = {"slug": SLUG, "host_slug": "europe", "stage": "form_submitted",
       "legal_name_final_call_at": None,
       "answers": json.dumps({"page": 6, "responses": {"activities": "Parses files."}})}
ADMINS = {"nodes": [{"account": {"slug": "admin-a", "name": "Admin A"}},
                    {"account": {"slug": "admin-b", "name": "Admin B"}}]}


def found(admins=None, slug=SLUG):
    data = {"host": {"hostApplications": {"nodes": [
        {"id": "ha_other", "account": {"slug": "other-collective"}},
        {"id": "ha_sample", "account": {"slug": slug}}]}}}
    if admins is not None:
        data["account"] = {"members": admins}
    return {"data": data}


def named(b_legal_name="Admin B Legal"):
    return {"data": {"host": {"legalName": "Open Source Europe"},
                     "a0": {"slug": "admin-a", "legalName": "Admin A Legal"},
                     "a1": {"slug": "admin-b", "legalName": b_legal_name}}}


# OpenSanctions found nothing on either admin.
CLEAR = {"responses": {"q0": {"status": 200, "results": []}, "q1": {"status": 200, "results": []}}}


def case(name, action, find, names, check, row=None, claimed=None, screen=None):
    return {"case": name, "find": find, "check": check,
            "feeds": {"Read the confirmation": {"slug": SLUG, "action": action},
                      "Read the row to decide": row or ROW,
                      "Claim the row for a decision": claimed or row or ROW,
                      NAMES: names, SCREEN: screen or CLEAR}}


def goes_ahead(action, missing=()):
    def check(execution):
        end, item = ending(execution)
        assert end == "Save the email for the decision", (end, item)
        assert item["ok"] is True and item["application_id"] == "ha_sample", item
        variables = item["request"]["variables"]
        assert variables["a"] == {"id": "ha_sample"} and variables["x"] == action, variables
        assert "Parses files." in variables["d"]["applicationForm"], variables
        assert item["legal_names_missing"] == list(missing), item
    return check


def refused(execution):
    end, _ = ending(execution)
    assert end == "Render the refused decision reply", end


def released(reason_start, blocked=False, sanctions=False):
    def check(execution):
        end, item = ending(execution)
        assert end == "Release the claim", (end, item)
        assert item["ok"] is False and item["reason"].startswith(reason_start), item
        assert bool(item.get("legal_names_blocked")) == blocked, item
        assert bool(item.get("sanctions_blocked")) == sanctions, item
    return check


CASES = [
    case("reject-pending", "REJECT", found(), {"data": {"host": {"legalName": "OSE"}}},
         goes_ahead("REJECT")),
    case("approve-every-legal-name", "APPROVE", found(ADMINS), named(),
         goes_ahead("APPROVE")),
    case("approve-legal-name-missing", "APPROVE", found(ADMINS), named(b_legal_name=None),
         released("not every admin has a legal name", blocked=True)),
    # The final call overrides the legal name check, never the sanctions screen, which needs
    # every legal name.
    case("approve-after-final-call", "APPROVE", found(ADMINS), named(b_legal_name=" "),
         released("not every admin has a legal name", sanctions=True),
         row=dict(ROW, legal_name_final_call_at="2026-12-01T10:00:00.000Z")),
    case("approve-possible-match", "APPROVE", found(ADMINS), named(),
         released("the sanctions screening found a possible match", sanctions=True),
         screen={"responses": {"q0": {"status": 200, "results": [
             {"id": "NK-1", "caption": "Listed", "match": True, "score": 0.9, "datasets": ["eu_fsf"]}]},
             "q1": {"status": 200, "results": []}}}),
    case("approve-screen-failed", "APPROVE", found(ADMINS), named(),
         released("the sanctions screening could not tell", sanctions=True),
         screen={"error": {"message": "timeout"}}),
    case("approve-names-request-failed", "APPROVE", found(ADMINS),
         {"error": {"message": "timeout"}},
         released("Open Collective did not answer the request", blocked=True)),
    case("lookup-failed", "REJECT", None, {}, released("Open Collective refused the lookup")),
    # A GraphQL error answers 200, so it leaves the lookup on its first output and comes
    # round through the legal name request like a good answer.
    case("lookup-graphql-error", "APPROVE", {"errors": [{"message": "Not allowed"}]}, named(),
         released("Open Collective refused the lookup: Not allowed")),
    case("claim-lost", "APPROVE", found(ADMINS), named(), refused,
         claimed=dict(ROW, slug="")),
    case("decided-elsewhere", "APPROVE", found(ADMINS, slug="someone-else"), named(),
         released("Open Collective has no pending application")),
]


def main():
    selected = [c for c in CASES if len(sys.argv) < 2 or c["case"] in sys.argv[1:]]
    executions = run_cases(selected)
    failures = 0
    for chosen, execution in zip(selected, executions):
        try:
            chosen["check"](execution)
            print(f"pass  {chosen['case']}")
        except (AssertionError, AttributeError, IndexError, KeyError, TypeError,
                ValueError) as error:
            failures += 1
            print(f"FAIL  {chosen['case']}: {str(error)[:600]}")
    print(f"{len(selected) - failures}/{len(selected)} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
