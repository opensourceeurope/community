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
    node returning items, ("node", export, name) a committed node, and ("orphan", name) a
    stand-in never connected, for a node the one under test only asks whether it ran."""
    nodes = [{"id": "trigger", "name": "Manual", "type": "n8n-nodes-base.manualTrigger",
              "typeVersion": 1, "position": [0, 0], "parameters": {}}]
    chain = ["Manual"]
    for offset, step in enumerate(steps, start=1):
        if step[0] == "orphan":
            nodes.append({"id": f"orphan{offset}", "name": step[1], "type": "n8n-nodes-base.noOp",
                          "typeVersion": 1, "position": [offset * 200, 400], "parameters": {}})
            continue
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


def fingerprint(legal_name):
    normal = " ".join(unicodedata.normalize("NFKC", legal_name).lower().split())
    return hashlib.sha256(normal.encode()).hexdigest()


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


# The caption is one of the entry's names, and often not the one that matched, so the
# reply lists the others: the caption again in other case and accents drops out, a
# repeated name in another spelling counts once, and an alias is escaped like the caption.
MATCH = {"id": "NK-abc123", "caption": "<!channel> Listed Person", "match": True, "score": 0.873,
         "datasets": ["eu_fsf", "us_ofac_sdn"],
         "properties": {"name": ["<!CHANNEL> LISTED PERSÖN", "Anders Mårtin MÜLLER", "Anders Martin Muller"],
                        "alias": ["<https://evil.test|Alias One>", " "],
                        "birthDate": ["1972-02-15", "1971", "1972-02-15"],
                        "birthPlace": ["Exampletown", "Elsewhere"]}}


# More listed names than the reply keeps: the one sharing words with the query comes
# first, written another way (Ł as L, upper case), and odd values are dropped or cut.
RANKED = {"id": "NK-ranked", "caption": "Zed Caption", "match": True, "score": 0.8, "datasets": [],
          "properties": {"name": ["Zed One", "Zed Two", "Zed Three", "Zed Four", "Zed Five", "Zed Six",
                                  "ANNA LUCJA Exampel"],
                         "alias": [42, "Line\nBreak"], "birthDate": ["1982", "1980", "1981"]}}
ODD = {"id": "NK-odd", "caption": "", "match": True, "score": 0.75, "datasets": [],
       "properties": {"name": "Not An Array", "alias": ["y" * 100, None], "birthPlace": ["  Some\nTown "]}}
BARE = {"id": "NK-bare", "caption": "Bare", "match": True, "score": 0.7, "datasets": [], "properties": None}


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
    assert queries["q0"] == {"schema": "Person", "properties": {"name": [ANNA_LEGAL]}}, queries
    assert queries["q1"] == {"schema": "LegalEntity", "properties": {"name": [ORG_LEGAL]}}, queries
    sent = json.dumps(item["request"])
    for leak in ("anna-example", "example-org", "sample-collective", "applicant@example.org", "Anna Example\"",
                 "Germany", "country"):
        assert leak not in sent, f"{leak} reached the OpenSanctions request"
    assert item["fingerprints"] == {"anna-example": fingerprint(ANNA_LEGAL),
                                    "example-org": fingerprint(ORG_LEGAL)}, item["fingerprints"]


def check_clear(execution):
    items = read(execution)
    assert len(items) == 1, items
    one = items[0]
    assert one["sanctions_check"] == "clear" and one["action"] == "clear", one
    assert json.loads(one["sanctions_screened"]) == {"anna-example": fingerprint(ANNA_LEGAL),
                                                     "example-org": fingerprint(ORG_LEGAL)}
    assert one["sanctions_matches"] == "[]", one
    assert ANNA_LEGAL not in json.dumps(one) and ORG_LEGAL not in json.dumps(one), "a legal name left the reader"


def check_match(execution):
    one = read(execution)[0]
    assert one["sanctions_check"] == "possible_match" and one["action"] == "possible_match", one
    assert json.loads(one["sanctions_matches"]) == [{"admin": "anna-example", "entity_id": "NK-abc123",
                                                      "caption": "<!channel> Listed Person",
                                                      "also_listed_as": ["Anders Mårtin MÜLLER",
                                                                         "<https://evil.test|Alias One>"],
                                                      "born": "born 1971 or 1972-02-15 in Exampletown",
                                                      "datasets": ["eu_fsf", "us_ofac_sdn"], "score": 0.87}], one
    replies = output(execution, "Render sanctions thread reply")
    assert len(replies) == 1, replies
    text = replies[0]["text"]
    assert "<!channel>" not in text and "&lt;!channel&gt;" in text, text
    assert "https://www.opensanctions.org/entities/NK-abc123/" in text, text
    assert ("also listed as *Anders Mårtin MÜLLER*, *&lt;https://evil.test|Alias One&gt;*, "
            "born 1971 or 1972-02-15 in Exampletown, score 0.87.") in text, text
    assert "<https://evil.example" not in text, text
    assert ANNA_LEGAL not in text, "a legal name reached Slack"
    buttons = replies[0]["blocks"][-1]["elements"]
    assert buttons == [{"type": "button", "text": {"type": "plain_text", "text": "Not the same person"},
                        "action_id": "ose_sanctions_clear", "value": "sample-collective"}], buttons


def check_listing_details(execution):
    one = read(execution)[0]
    got = {m["entity_id"]: (m["also_listed_as"], m["born"]) for m in json.loads(one["sanctions_matches"])}
    assert got["NK-ranked"] == (["ANNA LUCJA Exampel", "Zed One", "Zed Two", "Zed Three", "Zed Four"],
                                "born 1980 or 1981 (and 1 more date)"), got
    assert got["NK-odd"] == (["y" * 79 + "…"], "born in Some Town"), got
    assert got["NK-bare"] == ([], ""), got
    assert ANNA_LEGAL not in json.dumps(one), "a legal name left the reader"


def many_matches():
    long = "Q" * 80
    return [{"admin": admin, "entity_id": f"NK-{admin}-{n}", "caption": long, "score": 0.8, "datasets": [],
             "also_listed_as": [f"{long[:-1]}{k}" for k in range(5)], "born": "born " + "1" * 75}
            for admin in ("anna-example", "example-org") for n in range(5)]


def check_long_reply(execution):
    reply = output(execution, "Render sanctions thread reply")[0]
    sections = [b for b in reply["blocks"] if b["type"] == "section"]
    assert len(sections) > 1 and all(len(b["text"]["text"]) <= 3000 for b in sections), \
        [len(b["text"]["text"]) for b in sections]
    shown = "\n".join(b["text"]["text"] for b in sections)
    for m in many_matches():
        assert f"/entities/{m['entity_id']}/" in shown, m["entity_id"]
    assert reply["blocks"][-1]["type"] == "actions", reply["blocks"][-1]


def check_failed(reason_part, refused=False):
    def check(execution):
        one = read(execution)[0]
        assert one["sanctions_check"] == "failed", one
        assert reason_part in one["sanctions_check_reason"], one
        assert one["refused"] is refused, one
        assert one["sanctions_screened"] == "", "a failed screen recorded fingerprints"
        assert ANNA_LEGAL not in json.dumps(one), "a legal name reached the recorded reason"
    return check


def check_missing_name(execution):
    item = built(execution)
    assert item["state"] == "missing_name" and item["request"] == {"queries": {}}, item
    one = read(execution)[0]
    assert one["sanctions_check"] == "missing_name" and one["missing"] == ["<!channel> Org"], one
    assert one["action"] == "none", "a missing legal name posted a reply: apply 3 already says so"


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


SCREENED = json.dumps({"anna-example": fingerprint(ANNA_LEGAL), "example-org": fingerprint(ORG_LEGAL)})
STORED_MATCH = [{"admin": "anna-example", "entity_id": "NK-abc123", "caption": "x", "datasets": [], "score": 0.9}]

def check_due(execution):
    due = sorted(item["slug"] for item in output(execution, "Screening due?"))
    assert due == ["escalated-no-check", "names-complete"], due


DUE_ROWS = [
    {"slug": "names-complete", "stage": "awaiting_decision", "legal_name_check": "complete"},
    {"slug": "names-missing", "stage": "awaiting_decision", "legal_name_check": "missing"},
    {"slug": "names-unchecked", "stage": "awaiting_decision", "legal_name_check": ""},
    {"slug": "escalated-no-check", "stage": "escalated", "legal_name_check": ""},
    {"slug": "decided", "stage": "awaiting_decision", "legal_name_check": "complete", "decision": "approved"},
]

# A real answer from /match/sanctions, trimmed to the fields the workflows read: a listed
# person who matches, and a made-up name that does not. OpenSanctions lists every source
# that mentions an entity, not only sanctions lists.
REAL_ANSWER = json.loads(r"""{"responses": {"q0": {"status": 200, "results": [{"id": "Q7747", "caption": "Vladimir Putin", "schema": "Person", "score": 1.0, "match": true, "datasets": ["gb_coh_disqualified", "wd_categories", "wd_peps", "wd_curated", "ru_kremlin_persons", "ua_nsdc_sanctions", "mc_fund_freezes", "eu_fsf", "eu_journal_sanctions", "au_dfat_sanctions", "ua_war_sanctions", "be_fod_sanctions", "ch_seco_sanctions", "kp_rusi_reports", "gb_fcdo_sanctions", "us_cia_world_leaders", "ca_dfatd_sema_sanctions", "jp_mof_sanctions", "us_trade_csl", "wikidata", "lt_fiu_freezes", "nz_russia_sanctions", "ann_pep_positions", "us_sam_exclusions", "fr_tresor_gels_avoir", "ru_acf_bribetakers", "tw_shtc", "us_ofac_sdn"]}], "total": {"value": 1, "relation": "eq"}}, "q1": {"status": 200, "results": [], "total": {"value": 0, "relation": "eq"}}}, "limit": 5}""")


def check_real_answer(execution):
    one = read(execution)[0]
    assert one["sanctions_check"] == "possible_match" and one["action"] == "possible_match", one
    matches = json.loads(one["sanctions_matches"])
    assert [(m["admin"], m["entity_id"]) for m in matches] == [("anna-example", "Q7747")], matches
    # An answer without properties still reads, with nothing more to show.
    assert matches[0]["also_listed_as"] == [] and matches[0]["born"] == "", matches


CASES = [
    {"case": "a row waits for apply 3 to find every legal name, unless it is escalated",
     "steps": [("feed", "Get rows waiting for a decision", DUE_ROWS), ("node", EXPORT, "Screening due?")],
     "check": check_due},
    {"case": "only the legal name goes to OpenSanctions",
     "steps": build_steps(row(), members(), legal_names()), "check": check_request},
    {"case": "a real OpenSanctions answer reads as one possible match",
     "steps": screen_steps(row(), REAL_ANSWER), "check": check_real_answer},
    {"case": "no match on any admin is clear",
     "steps": screen_steps(row(), {"responses": {"q0": no_match(), "q1": no_match()}}), "check": check_clear},
    {"case": "a match is a possible match, escaped, with the button",
     "steps": screen_steps(row(), {"responses": {"q0": {"status": 200, "results": [MATCH]}, "q1": no_match()}})
     + [("node", EXPORT, "Render sanctions thread reply")], "check": check_match},
    {"case": "a match lists the closest other names and the birth, and odd values are tamed",
     "steps": screen_steps(row(), {"responses": {"q0": {"status": 200, "results": [RANKED, ODD, BARE]},
                                                 "q1": no_match()}}), "check": check_listing_details},
    {"case": "a reply too long for one Slack section splits into several",
     "steps": render_steps(many_matches(), []), "check": check_long_reply},
    {"case": "an answer missing one admin fails",
     "steps": screen_steps(row(), {"responses": {"q0": no_match()}}), "check": check_failed("no result")},
    {"case": "one admin answered with an error fails",
     "steps": screen_steps(row(), {"responses": {"q0": no_match(), "q1": no_match(500)}}),
     "check": check_failed("no result")},
    {"case": "a refused key fails and is marked refused",
     "steps": screen_steps(row(), {"error": {"message": "402 - Payment Required", "httpCode": "402"}}),
     "check": check_failed("refused", refused=True)},
    {"case": "an error that echoes the query keeps only the status code",
     "steps": screen_steps(row(), {"error": {"message": f'422 - {{"detail":[{{"input":"{ANNA_LEGAL}"}}]}}',
                                             "httpCode": "422"}}),
     "check": check_failed("HTTP 422")},
    {"case": "a changed country on the form screens nobody again",
     "steps": screen_steps(row(sanctions_check="clear", sanctions_screened=SCREENED,
                               admin_countries="Anna Example (@anna-example): Iran"), {}),
     "check": check_state("unchanged")},
    {"case": "a missing legal name on an escalated application gets a reply",
     "steps": screen_steps(row(stage="escalated"), {}, names=legal_names(org="  "))
     + [("node", EXPORT, "Render sanctions thread reply")],
     "check": lambda e: (read(e)[0]["action"] == "missing_name"
                         and "&lt;!channel&gt; Org" in output(e, "Render sanctions thread reply")[0]["text"])
     or (_ for _ in ()).throw(AssertionError(output(e, "Render sanctions thread reply")))},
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


# --- apply 6 ---------------------------------------------------------------------------

FP_ANNA = fingerprint(ANNA_LEGAL)
FP_ORG = fingerprint(ORG_LEGAL)


def click(action_id, user="UDECIDER"):
    return {"kind": "click", "payload": {"type": "block_actions", "trigger_id": "T1", "user": {"id": user},
                                          "actions": [{"action_id": action_id, "value": "sample-collective"}],
                                          "container": {"channel_id": "C0SAMPLE", "thread_ts": "1.2"},
                                          "message": {"thread_ts": "1.2"}}}


def decide_row(**extra):
    fields = {"collective_name": "Sample", "org": "OSE", "legal_name_check": "complete",
              "form_invited_at": "2026-12-01", "form_submitted_at": "2026-12-02"}
    fields.update(extra)
    return row(**fields)


def click_steps(action_id, the_row, user="UDECIDER"):
    return [("feed", "Route by interaction", [click(action_id, user)]),
            ("feed", "Read the clicked application", [the_row]),
            ("orphan", "Ask Open Collective for the legal names now"),
            ("node", DECIDE, "Render the decision dialog")]


def dialog(execution):
    items = output(execution, "Render the decision dialog")
    assert len(items) == 1, items
    return items[0]


def check_refused(part):
    def check(execution):
        one = dialog(execution)
        assert one["action"] == "refuse" and part in one["message"]["text"], one
    return check


def check_opens(execution):
    one = dialog(execution)
    assert one["action"] == "open" and one["body"]["view"]["callback_id"] == "ose_decision_edit", one


def check_clear_dialog(execution):
    view = dialog(execution)["body"]["view"]
    assert view["callback_id"] == "ose_sanctions_clear", view
    options = view["blocks"][1]["element"]["options"]
    assert [o["value"] for o in options] == ["example-org|Q9"], options
    meta = json.loads(view["private_metadata"])
    assert meta == {"slug": "sample-collective", "screened_at": "2026-12-17T10:00:00.000Z"}, meta
    assert FP_ORG not in json.dumps(view) and ORG_LEGAL not in json.dumps(view), "a fingerprint or name went to Slack"


TWO_MATCHES = json.dumps([
    {"admin": "anna-example", "entity_id": "NK-abc123", "caption": "Listed", "datasets": ["eu_fsf"], "score": 0.9},
    {"admin": "example-org", "entity_id": "Q9", "caption": "Listed Org", "datasets": ["us_ofac_sdn"], "score": 0.8}])
CLEARED_ANNA = json.dumps([{"admin": "anna-example", "entity_id": "NK-abc123", "fingerprint": FP_ANNA,
                            "by": "<@U1> (x)", "reason": "older", "at": "x"}])
CLEARED_BOTH = json.dumps(json.loads(CLEARED_ANNA) + [{"admin": "example-org", "entity_id": "Q9", "fingerprint": FP_ORG,
                                                         "by": "<@U1> (x)", "reason": "other", "at": "x"}])
MATCH_ROW = dict(sanctions_check="possible_match", sanctions_matches=TWO_MATCHES, sanctions_screened=SCREENED,
                 sanctions_screened_at="2026-12-17T10:00:00.000Z")


def confirmation(action="APPROVE"):
    return {"action": action, "slug": "sample-collective", "user_id": "UDECIDER", "email": "", "note": ""}


def pending(total=None):
    answer = members(total=total)
    answer["data"]["host"] = {"hostApplications": {"nodes": [{"id": "app1", "account": {"slug": "sample-collective"}}]}}
    return answer


def confirm_steps(the_row, answer, action="APPROVE", names=None):
    return [("feed", "Read the confirmation", [confirmation(action)]),
            ("feed", "Read the row to decide", [the_row]),
            ("feed", "Find the pending application", [pending()]),
            ("feed", "Ask for each admin's legal name", [names or legal_names()]),
            ("node", DECIDE, "Build the screen before deciding"),
            ("feed", "Screen the admins on OpenSanctions now", [answer]),
            ("node", DECIDE, "Choose the pending application")]


def chosen(execution):
    items = output(execution, "Choose the pending application")
    assert len(items) == 1, items
    return items[0]


def check_confirm_blocked(part):
    def check(execution):
        one = chosen(execution)
        assert one["ok"] is False and one.get("sanctions_blocked") is True and part in one["reason"], one
    return check


def check_confirm_ok(execution):
    one = chosen(execution)
    assert one["ok"] is True, one


def check_reject_screens_nobody(execution):
    built_one = output(execution, "Build the screen before deciding")[0]
    assert built_one["state"] == "skip" and built_one["request"] == {"queries": {}}, built_one
    check_confirm_ok(execution)


BOTH_MATCH = {"responses": {"q0": {"status": 200, "results": [dict(MATCH, id="NK-abc123")]},
                            "q1": {"status": 200, "results": [dict(MATCH, id="Q9")]}}}


def submission(values, user="UDECIDER", screened_at="2026-12-17T10:00:00.000Z"):
    return {"kind": "clear", "payload": {"type": "view_submission", "user": {"id": user, "name": "ada"},
                                          "view": {"callback_id": "ose_sanctions_clear",
                                                   "private_metadata": json.dumps({"slug": "sample-collective",
                                                                                   "screened_at": screened_at}),
                                                   "state": {"values": {
                                                       "ose_matches": {"value": {"selected_options": [{"value": v} for v in values]}},
                                                       "ose_reason": {"value": {"value": " Born 1950, admin is 25. "}}}}}}}


def clear_steps(sub, the_row, record=None):
    steps = [("feed", "Route by interaction", [sub]),
             ("node", DECIDE, "Read the clearance"),
             ("feed", "Read the row to clear", [the_row]),
             ("node", DECIDE, "Check the clearance")]
    if record is not None:
        steps += [("feed", "Record the clearance", [record]), ("node", DECIDE, "Render the clearance reply")]
    return steps


def check_clearance_ok(execution):
    one = output(execution, "Check the clearance")[0]
    assert one["ok"] is True and one["remaining"] == 0, one
    added = json.loads(one["clearances"])
    assert added[-1]["admin"] == "example-org" and added[-1]["entity_id"] == "Q9" and added[-1]["fingerprint"] == FP_ORG, added
    assert added[-1]["reason"] == "Born 1950, admin is 25." and added[-1]["by"] == "<@UDECIDER> (ada)", added
    assert one["previous"] == CLEARED_ANNA, one


def check_clearance_refused(part):
    def check(execution):
        one = output(execution, "Check the clearance")[0]
        assert one["ok"] is False and part in one["why"], one
    return check


def check_clearance_reply(part):
    def check(execution):
        text = output(execution, "Render the clearance reply")[0]["text"]
        assert part in text, text
    return check


CASES += [
    {"case": "click: Approve waits for a first screen",
     "steps": click_steps("ose_decide_approve", decide_row()), "check": check_refused("waits for the sanctions screening")},
    {"case": "click: an uncleared match blocks Approve",
     "steps": click_steps("ose_decide_approve", decide_row(**MATCH_ROW, sanctions_clearances=CLEARED_ANNA)),
     "check": check_refused("possible match")},
    {"case": "click: every match cleared opens Approve",
     "steps": click_steps("ose_decide_approve", decide_row(**MATCH_ROW, sanctions_clearances=CLEARED_BOTH)),
     "check": check_opens},
    {"case": "click: the legal name override does not open a failed screen",
     "steps": click_steps("ose_decide_approve", decide_row(stage="escalated", legal_name_check="missing",
                                                           legal_name_final_call_at="2026-12-10", sanctions_check="failed")),
     "check": check_refused("could not tell")},
    {"case": "click: Reject is never held back by the screen",
     "steps": click_steps("ose_decide_reject", decide_row(sanctions_check="failed")), "check": check_opens},
    {"case": "click: Not the same person lists only open matches",
     "steps": click_steps("ose_sanctions_clear", decide_row(**MATCH_ROW, sanctions_clearances=CLEARED_ANNA)),
     "check": check_clear_dialog},
    {"case": "click: Not the same person needs a decider",
     "steps": click_steps("ose_sanctions_clear", decide_row(**MATCH_ROW), user="USOMEONE"),
     "check": check_refused("SLACK_DECIDERS")},
    {"case": "confirm: a clear screen approves",
     "steps": confirm_steps(decide_row(), {"responses": {"q0": no_match(), "q1": no_match()}}),
     "check": check_confirm_ok},
    {"case": "confirm: a match nobody cleared blocks",
     "steps": confirm_steps(decide_row(sanctions_check="clear", sanctions_clearances=CLEARED_ANNA), BOTH_MATCH),
     "check": check_confirm_blocked("possible match")},
    {"case": "confirm: a match the row does not list asks apply 3b to screen again",
     "steps": confirm_steps(decide_row(sanctions_check="clear", sanctions_clearances=CLEARED_ANNA), BOTH_MATCH),
     "check": lambda e: chosen(e).get("sanctions_rescreen") is True or (_ for _ in ()).throw(AssertionError(chosen(e)))},
    {"case": "confirm: a match the row already lists does not screen again",
     "steps": confirm_steps(decide_row(**MATCH_ROW, sanctions_clearances=CLEARED_ANNA), BOTH_MATCH),
     "check": lambda e: chosen(e).get("sanctions_rescreen") is False or (_ for _ in ()).throw(AssertionError(chosen(e)))},
    {"case": "confirm: matches cleared for the same names approve",
     "steps": confirm_steps(decide_row(sanctions_clearances=CLEARED_BOTH), BOTH_MATCH), "check": check_confirm_ok},
    {"case": "confirm: a clearance for an edited name does not count",
     "steps": confirm_steps(decide_row(sanctions_clearances=CLEARED_BOTH), BOTH_MATCH, names=legal_names(anna="Anna Other")),
     "check": check_confirm_blocked("possible match")},
    {"case": "confirm: a failed screen blocks",
     "steps": confirm_steps(decide_row(), {"error": {"message": "timeout"}}), "check": check_confirm_blocked("could not tell")},
    {"case": "confirm: a missing legal name blocks even after the final call",
     "steps": confirm_steps(decide_row(legal_name_final_call_at="2026-12-10"), {}, names=legal_names(org="")),
     "check": check_confirm_blocked("legal name")},
    {"case": "confirm: a rejection screens nobody",
     "steps": confirm_steps(decide_row(), {}, action="REJECT"), "check": check_reject_screens_nobody},
    {"case": "clear: a decider's mark adds a clearance for the shown screen",
     "steps": clear_steps(submission(["example-org|Q9"]), decide_row(**MATCH_ROW, sanctions_clearances=CLEARED_ANNA)),
     "check": check_clearance_ok},
    {"case": "clear: a newer screen refuses the mark",
     "steps": clear_steps(submission(["example-org|Q9"], screened_at="2026-12-16T10:00:00.000Z"),
                          decide_row(**MATCH_ROW, sanctions_clearances=CLEARED_ANNA)),
     "check": check_clearance_refused("screened again")},
    {"case": "clear: a mark without a screened fingerprint is refused",
     "steps": clear_steps(submission(["example-org|Q9"]), decide_row(**dict(MATCH_ROW, sanctions_screened=""))),
     "check": check_clearance_refused("about to be screened again")},
    {"case": "click: a clearance without a fingerprint never counts on a row with none",
     "steps": click_steps("ose_decide_approve", decide_row(**dict(MATCH_ROW, sanctions_screened="",
         sanctions_clearances=json.dumps([{k: v for k, v in c.items() if k != "fingerprint"}
                                          for c in json.loads(CLEARED_BOTH)])))),
     "check": check_refused("possible match")},
    {"case": "clear: an already cleared match is refused",
     "steps": clear_steps(submission(["anna-example|NK-abc123"]), decide_row(**MATCH_ROW, sanctions_clearances=CLEARED_ANNA)),
     "check": check_clearance_refused("no longer open")},
    {"case": "clear: someone off the list is refused",
     "steps": clear_steps(submission(["example-org|Q9"], user="USOMEONE"), decide_row(**MATCH_ROW)),
     "check": check_clearance_refused("SLACK_DECIDERS")},
    {"case": "clear: the reply names who and why, escaped",
     "steps": clear_steps(submission(["example-org|Q9"]), decide_row(**MATCH_ROW, sanctions_clearances=CLEARED_ANNA),
                          record={"slug": "sample-collective"}),
     "check": check_clearance_reply("Born 1950, admin is 25.")},
    {"case": "clear: a lost compare and swap says nothing was recorded",
     "steps": clear_steps(submission(["example-org|Q9"]), decide_row(**MATCH_ROW, sanctions_clearances=CLEARED_ANNA),
                          record={}),
     "check": check_clearance_reply("nothing was recorded")},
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
