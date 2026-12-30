#!/usr/bin/env python3
"""Runs the Accept and Request changes path of a payment check in a real n8n.

The committed nodes and their wiring run as they are, from a click or a submitted
dialog to the Slack reply. Stand-ins of the same name replace the nodes that call
Slack, Open Collective, or the data table. The test checks which of them ran, and what
Open Collective would have been asked.

    python3 automation/test/payment-decision.py

Needs docker. Prints one line per case and exits non-zero if any case failed.
"""
import importlib.util
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("slack_decision", os.path.join(HERE, "slack-decision.py"))
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)

START = "Route by interaction"
READS = ("Read the clicked payment check", "Read the payment check to decide", "Read every check of that expense")
CLAIM, SEND = "Claim the payment check", "Send the payment decision to Open Collective"
RECORD, RELEASE = "Record the payment decision", "Release the payment claim"
OPEN, REFUSE = "Open the decision dialog", "Tell the clicker why not"
REPLY = "Reply with the Slack decision in thread"
ACKNOWLEDGE = ("Acknowledge the payment click", "Close the payment dialog")
REAL = ("Render the payment dialog", "Open the dialog?", "Read the payment decision",
        "Plan the payment decision", "May the payment decision go ahead?", "Won the payment claim?",
        "Anything for Open Collective?", "Read Open Collective's answer on the payment",
        "Did Open Collective take it?", "Render the payment decision reply",
        "Render the failed payment reply", "Render the refused payment reply")

ID = "exp_1.0a1b"
ROW = {"check_id": ID, "expense_id": "exp_1", "collective_name": "Sample Collective",
       "description": "Lunch", "draft": "Please fix the total.", "decision": None,
       "decision_claimed_at": None, "checked_at": "2026-12-28T07:00:00.000Z", "slack_channel_id": "C0PAY", "slack_thread_ts": "1.2"}


def workflow(index, case):
    export = json.load(open(base.EXPORT))
    by_name = {node["name"]: node for node in export["nodes"]}
    passes = "return $input.all();"
    fake = {START: base.feed([case["event"]]), CLAIM: base.feed([case.get("claimed", {"check_id": ID, "decision_claimed_at": "now"})]),
            SEND: base.feed([case.get("answer", {})]), RECORD: passes, RELEASE: passes,
            OPEN: passes, REFUSE: passes, REPLY: passes}
    fake.update({name: base.feed([case.get("row", ROW)]) for name in READS})
    fake.update({name: passes for name in ACKNOWLEDGE})
    if "checks" in case:
        fake[READS[2]] = base.feed(case["checks"])
    nodes = [{"id": "trigger", "name": "Manual", "type": "n8n-nodes-base.manualTrigger",
              "typeVersion": 1, "position": [672, 280], "parameters": {}}]
    # n8n blocks $env in this container, so the two values read are fixed ones.
    for name in REAL:
        node = json.loads(json.dumps(by_name[name]))
        if "jsCode" in node["parameters"]:
            node["parameters"]["jsCode"] = node["parameters"]["jsCode"].replace(
                "$env.SLACK_DECIDERS", "'U1, U2'").replace("$env.STALE_CLAIM_MINUTES", "'15'")
        nodes.append(node)
    nodes += [base.stand_in(by_name[name], js) for name, js in fake.items()]
    kept = {node["name"] for node in nodes}
    first = ACKNOWLEDGE[0] if case["event"]["kind"] == "payment_click" else ACKNOWLEDGE[1]
    connections = {"Manual": {"main": [[{"node": START, "type": "main", "index": 0}]]},
                   START: {"main": [[{"node": first, "type": "main", "index": 0}]]}}
    for source, outputs in export["connections"].items():
        if source in kept and source not in connections:
            connections[source] = {"main": [[l for l in branch if l["node"] in kept] for branch in outputs["main"]]}
    return {"id": f"paymentcase{index:05d}", "name": f"payment case {index}",
            "settings": {"executionOrder": "v1"}, "nodes": nodes, "connections": connections}


def click(action, user="U1", value=ID):
    return {"kind": "payment_click", "payload": {"type": "block_actions", "trigger_id": "T1", "user": {"id": user},
            "channel": {"id": "C0PAY"}, "message": {"ts": "1.2"},
            "actions": [{"action_id": "ose_payment_" + action, "value": value}]}}


def submit(decision, text="", user="U1"):
    return {"kind": "payment_confirm", "payload": {"type": "view_submission", "user": {"id": user}, "view": {
            "private_metadata": json.dumps({"check_id": ID, "decision": decision}),
            "state": {"values": {"ose_text": {"value": {"value": text}}}}}}}


INCOMPLETE = {"data": {"processExpense": {"id": "exp_1", "status": "INCOMPLETE"}}}
REFUSED = {"errors": [{"message": "This personal token is not pre-authorized for 2FA"}], "data": None}
# (name, case, the nodes that must run among the ones with an effect, text the last item must hold)
EFFECTS = (CLAIM, SEND, RECORD, RELEASE, OPEN, REFUSE, REPLY)
CASES = [
    ("Request changes opens with the draft", {"event": click("request_changes")}, {OPEN}, "Please fix the total."),
    ("Accept opens and says it does not pay", {"event": click("accept")}, {OPEN}, "does not pay"),
    ("somebody else cannot open a dialog", {"event": click("accept", user="U9")}, {REFUSE}, "SLACK_DECIDERS"),
    ("a decided check opens nothing", {"event": click("accept"), "row": dict(ROW, decision="accepted")}, {REFUSE}, "already has a decision"),
    ("an unknown check opens nothing", {"event": click("accept"), "row": {}}, {REFUSE}, "not in the table"),
    ("changes go to Open Collective and are recorded", {"event": submit("changes_requested", "Fix <b>this</b>\nplease"), "answer": INCOMPLETE},
     {CLAIM, SEND, RECORD, REPLY}, "requested changes"),
    ("accept without a text sends nothing", {"event": submit("accepted")}, {CLAIM, RECORD, REPLY}, "accepted this"),
    ("accept with a text posts a comment", {"event": submit("accepted", "Thanks"), "answer": {"data": {"createComment": {"id": "c1"}}}},
     {CLAIM, SEND, RECORD, REPLY}, "comment is on the expense"),
    ("a refusal releases the claim and says why", {"event": submit("changes_requested", "x"), "answer": REFUSED},
     {CLAIM, SEND, RELEASE, REPLY}, "pre-authorized for 2FA"),
    ("no answer is not a success", {"event": submit("changes_requested", "x"), "answer": {"error": "timeout"}},
     {CLAIM, SEND, RELEASE, REPLY}, "no clear answer"),
    ("another status is not a success", {"event": submit("changes_requested", "x"), "answer": {"data": {"processExpense": {"status": "APPROVED"}}}},
     {CLAIM, SEND, RELEASE, REPLY}, "no clear answer"),
    ("changes without a text are refused", {"event": submit("changes_requested", "  ")}, {REPLY}, "empty"),
    ("somebody removed from the list is refused", {"event": submit("accepted", user="U9")}, {REPLY}, "SLACK_DECIDERS"),
    ("a second decision is refused", {"event": submit("accepted"), "row": dict(ROW, decision="accepted")}, {REPLY}, "already has a decision"),
    ("an older message about a changed expense sends nothing", {"event": submit("changes_requested", "x"),
     "checks": [ROW, dict(ROW, check_id="exp_1.ffff", checked_at="2026-12-29T07:00:00.000Z")]}, {REPLY}, "newer message"),
    ("the newest message still decides", {"event": submit("accepted"),
     "checks": [ROW, dict(ROW, check_id="exp_1.ffff", checked_at="2026-12-27T07:00:00.000Z")]}, {CLAIM, RECORD, REPLY}, "accepted this"),
    ("a lost claim sends nothing", {"event": submit("changes_requested", "x"), "claimed": {}}, {CLAIM, REPLY}, "same moment"),
]


def main():
    base.workflow = workflow
    failed = 0
    # Three containers side by side, a third of the cases each.
    size = -(-len(CASES) // 3)
    parts = [[c[1] for c in CASES[i:i + size]] for i in range(0, len(CASES), size)]
    with ThreadPoolExecutor(3) as pool:
        runs = [run for part in pool.map(base.run_cases, parts) for run in part]
    for (name, _, effects, text), run in zip(CASES, runs):
        result = run.get("data", {}).get("resultData", {})
        data = result.get("runData", {})
        ran = {node for node in EFFECTS if data.get(node)}
        last = json.dumps([data[n][0]["data"]["main"][0] for n in (OPEN, REFUSE, REPLY) if data.get(n)])
        problem = ""
        if run.get("error") or result.get("error"):
            problem = json.dumps(run.get("error") or result.get("error"))[:400]
        elif ran != effects:
            problem = "ran %s" % sorted(ran)
        elif text not in last:
            problem = last[:500]
        elif "changes go to" in name:
            request = data["Plan the payment decision"][0]["data"]["main"][0][0]["json"]["request"]
            if request["variables"] != {"e": {"id": "exp_1"}, "m": "Fix &lt;b&gt;this&lt;/b&gt;<br>please"} or "MARK_AS_INCOMPLETE" not in request["query"]:
                problem = json.dumps(request)
        print(("ok   " if not problem else "FAIL ") + name + (": " + problem if problem else ""))
        failed += bool(problem)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
