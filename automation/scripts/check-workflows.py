#!/usr/bin/env python3
"""Check the n8n workflow exports for the invariants in AGENTS.md.

Every check here exists because the defect it looks for reached main at least
once. The list is kept short on purpose. See --help for what each one covers.

Standard library only: no dependencies, no network, no n8n API key.
"""
import argparse
import glob
import importlib.util
import json
import os
import re
import sys

CHECKS = """\
1. No disabled nodes. A node with "disabled": true fails. An export taken
   while nodes were switched off for a test once landed on main and silently
   disabled six Slack nodes in the record of truth.

2. No truncated expressions. n8n ends a {{ }} expression at the first }}, so a
   nested object literal has to space its closing braces as } }. Inside every
   {{ ... }} segment of every string parameter starting with =, more { than }
   means the terminator swallowed one and the rest of the expression is gone.
   validate_workflow does not catch this.

3. Every applicant-facing email is gated. The node feeding each emailSend must
   be a Code node whose source reads DRY_RUN. That render step is the only
   thing keeping mail off real applicants.

4. Form answers reach the reviewer. Every key of the responses object built by
   'Record submission' (form-ose.json) must appear in the label list of
   'Render submission thread reply' (form-ose.json), of
   'Render summary request' (summary.json) and of 'Choose the pending
   application' (decide-from-slack.json), which saves the answers on the
   Open Collective application. A key missing from a label list is
   dropped silently, so an answer the applicant gave never reaches the people
   deciding. A key in MODEL_FREE_KEYS is the other way round in the second
   list: it has to reach a person, so the Slack list carries it, and it must
   not reach a model, so the summary list is checked for its absence.

5. The data table is referenced the same way everywhere. Every data table node
   must point at ose_applications or ose_payment_checks in name mode. A half-updated reference fails
   silently rather than loudly.

6. Every workflow pins its timezone. A workflow with no timezone in its
   settings inherits GENERIC_TIMEZONE and drifts away from the others if that
   ever changes.

7. The form's labels are what reads them. n8n keys a form answer on the
   field's label, so three things break in silence when a label or a dropdown
   option is reworded in the editor. An expression reading
   $('Form page N').item.json['label'] returns undefined. A Switch comparing
   an answer to an option string stops matching and every applicant takes the
   fallback branch, which is the wrong set of questions rather than an error.
   The prefill link the apply 3 emails build from FORM_FIELD stops filling the
   field, and the form still loads, just empty.

8. Every variable a workflow reads reaches it. A $env.NAME read in any node
   must be passed to the n8n container by the n8n service in
   automation/infra/docker-compose.yml and documented in
   automation/.env.example. A variable the compose file does not pass is
   simply absent inside n8n, so the expression reads undefined and falls back
   or misbehaves with no error. The deploy on the box refuses a compose file
   that names a variable .env lacks, so this check is what makes that guard
   cover every variable the workflows depend on.

9. No email address reaches a model. A model request is found two ways: an
   HTTP node whose URL or body names a chat completions, messages or
   responses endpoint, traced back to the Code node that feeds it, and any
   Code node that writes a message with role user, in either quote style. In
   each one, the content of every user message must be a single call to
   redactAddresses with nothing added after it, and the helper must be the
   same text in every node that has one. A behaviour test,
   automation/test/model-input-redaction.mjs, checks what that helper
   removes. Outside comments, the node must not name an address column at
   all (contact_email, applicant_email, alternative_admin_name or
   alternative_admin_email), and must not read the row whole: no
   JSON.stringify(row), no Object.keys, values or entries of it, no for...in
   over it, and no row[key] with a computed key. The form keeps those fields
   out of the answers, and this keeps a later edit from putting them back.

10. The email copy in git is what goes out. Every template literal starting
   with "Subject: " in a Code node that feeds an emailSend must equal, after
   trimming, one file in automation/emails, and every file there must be sent
   by such a node. The copy is kept in two places so it can be read and
   reviewed as text, and a change made to only one of them leaves the file
   describing an email nobody receives. A node with a "Subject: " line the
   check cannot read as such a template fails too, rather than being skipped.
   A Code node that only shows the copy, such as the Slack dialog in apply 6
   that prefills the closing email for editing, is held to the same files:
   each of its templates must match one, though showing a file does not
   count as sending it.

11. Every export has an id in git. Each file in automation/n8n must be in MAP
   in automation/scripts/export-workflows.py, or in NOT_YET_DEPLOYED there
   while the deploy has not created it, and every file MAP names must exist.
   The deploy finds a workflow by name and follows a rename only through MAP,
   so renaming an unmapped workflow in git once stopped the sync for it while
   the old version kept running, and an export missing from MAP is never
   refreshed by export-workflows.py.

12. The sanctions screen sends a legal name, nothing else. Every
   HTTP node calling api.opensanctions.org must POST to a /match/ endpoint, so
   no name lands in a URL log, with the opensanctions-api credential and a
   body that is exactly the queries the builder made. The builder's
   screeningQuery must be the committed one, which puts only the name in a
   query, and the sanctions screening helpers must be the same text in
   every node that has a copy, since apply 3b screens and apply 6 checks the
   answer and the clearances with them. No node that builds a model request
   may name a sanctions_ column, outside comments.

13. A started form is followed up like an unopened one. In followup.json, both
   reads of the invited rows must take form_invited and form_started, both due
   filters must hold a form_started row back by its updatedAt, Mark escalated
   must match the stage that was read, and the invitation and the reminder must
   prefer applicant_email over the unconfirmed address from the form. The
   closing email and a question from Slack use that address only once the form
   is submitted, and only an invited or submitted row gets a closing email. Applications
   whose form was started once got no reminder and no escalation at all.

14. The system prompts in git are the ones in the workflows. Every section of every
   *.system.md file in automation/prompts must be a template literal, word for
   word after trimming, in a Code node. A file that opens with a "# " title
   explains itself first, so only its "## " sections count, and any other file
   is one section. The workflow uses only its own copy, so an edit to the file
   alone changes nothing, and one to the node alone leaves the file and the
   model tests that read it describing another prompt. It does not follow how
   the node joins the sections, so review that by reading the node.
"""

DATA_TABLES = ("ose_applications", "ose_payment_checks")
DATA_TABLE_MODE = "name"
CODE_TYPE = "n8n-nodes-base.code"
EMAIL_TYPE = "n8n-nodes-base.emailSend"

ANSWERS_NODE = "Record submission"
ANSWERS_FILE = "form-ose.json"
# The third element says whether the list is read into a model prompt.
LABEL_NODES = [("form-ose.json", "Render submission thread reply", False),
               ("summary.json", "Render summary request", True),
               ("decide-from-slack.json", "Choose the pending application", False)]
# Answers that are not about the application. Only public project material goes to a
# model, and how the applicant found the form is not that, so these keys stay out of
# every label list that feeds one.
MODEL_FREE_KEYS = {"form_feedback"}

# Row columns holding a person's address or name. No node that builds a model request
# may read one.
ADDRESS_COLUMNS = ("contact_email", "applicant_email",
                   "alternative_admin_name", "alternative_admin_email", "oc_admins",
                   "admin_countries")
HTTP_TYPE = "n8n-nodes-base.httpRequest"
MODEL_ENDPOINT = re.compile(r"chat/completions|/v1/messages|/v1/responses")
USER_ROLE = re.compile(r"""["']?role["']?\s*:\s*["'`]user["'`]""")
CONTENT_KEY = re.compile(r"""["']?content["']?\s*:\s*""")
REDACT_CALL = "redactAddresses("
HELPER_START = "const ADDRESS_REMOVED"
HELPER_END = ".replace(SPELLED_ADDRESS, ADDRESS_REMOVED);"
WHOLE_ROW = re.compile(r"JSON\.stringify\(\s*row\b|Object\.(?:keys|values|entries)\(\s*row\b"
                       r"|\bin\s+row\b|\brow\s*\[\s*[^'\"\s\]]")

SCREEN_HOST = "api.opensanctions.org"
SCREEN_URL = re.compile(r"^https://api\.opensanctions\.org/match/[a-z_]+(\?|$)")
SCREEN_BODY = ("={{ JSON.stringify({ queries: $json.state === 'screen' ? $json.request.queries"
               " : {} }) }}")
SCREEN_CREDENTIAL = "opensanctions-api"
SCREEN_HELPER_START = "// --- sanctions screening helpers"
SCREEN_HELPER_END = "// --- end of the sanctions screening helpers ---"
# The only shape a query may take. Widening it is a deliberate change to this check.
SCREEN_QUERY = """const screeningQuery = (admin) => ({
  schema: admin.type === 'INDIVIDUAL' ? 'Person' : 'LegalEntity',
  properties: { name: [String(admin.legalName).trim()] },
});"""
SANCTIONS_COLUMN = re.compile(r"\bsanctions_\w+")

FORM_FILE = "form-ose.json"
FOLLOW_UP_FILE = "followup.json"
FORM_TYPES = ("n8n-nodes-base.formTrigger", "n8n-nodes-base.form")
# The first page is the trigger, so the nodes right after it read its answers as
# input['label'] rather than through $('Form page 1').
FORM_TRIGGER_TYPE = "n8n-nodes-base.formTrigger"
# A quoted JS string. The labels carry apostrophes ("Your collective's Open
# Collective URL"), so a pattern that ends at the first quote of either kind
# reads half a label, or misses the reference and checks nothing at all.
QUOTED = r"""(?P<q%s>['"])(?P<%s>(?:\\.|(?!(?P=q%s)).)*)(?P=q%s)"""
NODE_REF = re.compile(r"\$\(\s*" + QUOTED % ("n", "node", "n", "n") + r"\s*\)"
                      r"(?:\.item|\.first\(\)|\.last\(\))?\.json"
                      r"\[\s*" + QUOTED % ("l", "label", "l", "l") + r"\s*\]")
INPUT_REF = re.compile(r"input\[\s*" + QUOTED % ("l", "label", "l", "l") + r"\s*\]")
FORM_FIELD_CONST = re.compile(r"FORM_FIELD\s*=\s*" + QUOTED % ("l", "label", "l", "l"))


def display(path):
    """The path as a reader of the CI log would type it."""
    try:
        relative = os.path.relpath(path)
    except ValueError:
        return path
    return path if relative.startswith("..") else relative


class Workflow:
    def __init__(self, path, doc):
        self.path = display(path)
        self.file = os.path.basename(path)
        self.doc = doc
        self.nodes = doc.get("nodes") or []
        self.by_name = {n.get("name"): n for n in self.nodes}

    def predecessors(self, name):
        """Names of the nodes whose main output feeds `name`."""
        found = []
        for source, outputs in (self.doc.get("connections") or {}).items():
            for branches in (outputs.get("main") or []):
                for link in (branches or []):
                    if link.get("node") == name and source not in found:
                        found.append(source)
        return found


def fail(problems, workflow, node, problem):
    problems.append("%s: %s: %s" % (workflow.path, node, problem))


# --- check 1 ---------------------------------------------------------------

def check_disabled(workflow, problems):
    for node in workflow.nodes:
        if node.get("disabled") is True:
            fail(problems, workflow, node.get("name"),
                 "node is disabled; an export taken with nodes switched off is "
                 "not the record of truth")


# --- check 2 ---------------------------------------------------------------

def strings_in(value, path):
    """Every string in a parameter tree, with a dotted path to it."""
    if isinstance(value, dict):
        for key, item in value.items():
            for found in strings_in(item, path + [str(key)]):
                yield found
    elif isinstance(value, list):
        for index, item in enumerate(value):
            for found in strings_in(item, path + [str(index)]):
                yield found
    elif isinstance(value, str):
        yield ".".join(path), value


def check_truncated_expressions(workflow, problems):
    for node in workflow.nodes:
        for where, text in strings_in(node.get("parameters") or {}, []):
            if not text.startswith("="):
                continue
            cursor = 0
            while True:
                start = text.find("{{", cursor)
                if start < 0:
                    break
                end = text.find("}}", start + 2)
                if end < 0:
                    fail(problems, workflow, node.get("name"),
                         "parameter %s has a {{ with no closing }}" % where)
                    break
                body = text[start + 2:end]
                if body.count("{") > body.count("}"):
                    fail(problems, workflow, node.get("name"),
                         "parameter %s is truncated: the expression %s... "
                         "closes at the first }} of a nested object literal; "
                         "space the closing braces as } }"
                         % (where, body.strip()[:60]))
                cursor = end + 2


# --- check 3 ---------------------------------------------------------------

def check_dry_run_gate(workflow, problems):
    for node in workflow.nodes:
        if node.get("type") != EMAIL_TYPE:
            continue
        name = node.get("name")
        sources = workflow.predecessors(name)
        if not sources:
            fail(problems, workflow, name,
                 "email node has no incoming connection, so nothing checks DRY_RUN")
            continue
        for source in sources:
            render = workflow.by_name.get(source)
            if render is None:
                fail(problems, workflow, name,
                     "the node feeding it, %r, is not in the export" % source)
            elif render.get("type") != CODE_TYPE:
                fail(problems, workflow, name,
                     "the node feeding it, %r, is a %s, not a Code node that "
                     "checks DRY_RUN" % (source, render.get("type")))
            elif "DRY_RUN" not in (render.get("parameters") or {}).get("jsCode", ""):
                fail(problems, workflow, name,
                     "the Code node feeding it, %r, never reads DRY_RUN, so "
                     "this can mail a real applicant during a dry run" % source)


# --- check 4 ---------------------------------------------------------------

def balanced_span(text, open_at):
    """The index just past the brace matching the one at open_at, or -1.

    Tracks quotes so a brace inside a string literal does not shift the depth.
    """
    depth = 0
    quote = None
    index = open_at
    while index < len(text):
        char = text[index]
        if quote:
            if char == "\\":
                index += 2
                continue
            if char == quote:
                quote = None
        elif char in "'\"`":
            quote = char
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return index + 1
        index += 1
    return -1


def top_level_keys(body):
    """Keys of an object literal body, ignoring anything nested inside it."""
    keys = []
    depth = 0
    quote = None
    segment_start = 0
    segments = []
    index = 0
    while index < len(body):
        char = body[index]
        if quote:
            if char == "\\":
                index += 2
                continue
            if char == quote:
                quote = None
        elif char in "'\"`":
            quote = char
        elif char in "{[(":
            depth += 1
        elif char in "}])":
            depth -= 1
        elif char == "," and depth == 0:
            segments.append(body[segment_start:index])
            segment_start = index + 1
        index += 1
    segments.append(body[segment_start:])
    for segment in segments:
        match = re.match(r"\s*([A-Za-z_$][A-Za-z0-9_$]*)\s*:", segment)
        if match:
            keys.append(match.group(1))
    return keys


def answer_keys(workflow, problems):
    """The keys of the responses object built by Record submission."""
    node = workflow.by_name.get(ANSWERS_NODE)
    if node is None:
        fail(problems, workflow, ANSWERS_NODE,
             "node is missing, so the form answer keys cannot be checked")
        return None
    columns = ((node.get("parameters") or {}).get("columns") or {}).get("value") or {}
    expression = columns.get("answers")
    if not isinstance(expression, str):
        fail(problems, workflow, ANSWERS_NODE,
             "no answers expression, so the form answer keys cannot be checked")
        return None
    match = re.search(r"responses\s*:\s*\{", expression)
    if not match:
        fail(problems, workflow, ANSWERS_NODE,
             "the answers expression builds no responses object")
        return None
    open_at = match.end() - 1
    close_at = balanced_span(expression, open_at)
    if close_at < 0:
        fail(problems, workflow, ANSWERS_NODE,
             "the responses object in the answers expression is not balanced")
        return None
    keys = top_level_keys(expression[open_at + 1:close_at - 1])
    if not keys:
        fail(problems, workflow, ANSWERS_NODE,
             "the responses object in the answers expression has no keys")
        return None
    return keys


def label_keys(workflow, node_name, problems):
    """The keys of the hardcoded LABELS list of a render Code node."""
    node = workflow.by_name.get(node_name)
    if node is None:
        fail(problems, workflow, node_name,
             "node is missing, so the form answer labels cannot be checked")
        return None
    code = (node.get("parameters") or {}).get("jsCode")
    if not isinstance(code, str):
        fail(problems, workflow, node_name, "node has no source to read labels from")
        return None
    match = re.search(r"LABELS\s*=\s*\[", code)
    if not match:
        fail(problems, workflow, node_name, "node has no LABELS list")
        return None
    return re.findall(r"\[\s*'([^']+)'\s*,", code[match.end():])


def check_answer_labels(workflows, problems, complete):
    """Check 4 spans two exports, so it only runs when both are in the set.

    A partial run (one file named on the command line) skips it and says so; a
    full run over the export directory treats a missing export as a failure.
    """
    form = workflows.get(ANSWERS_FILE)
    if form is None:
        if not complete:
            print("skipped check 4: %s is not among the files checked" % ANSWERS_FILE)
            return
        problems.append("%s: %s: export is missing, so the form answer keys "
                        "cannot be checked" % (ANSWERS_FILE, ANSWERS_NODE))
        return
    keys = answer_keys(form, problems)
    if keys is None:
        return
    for filename, node_name, feeds_model in LABEL_NODES:
        workflow = workflows.get(filename)
        if workflow is None:
            if not complete:
                print("skipped check 4 for %s: it is not among the files checked"
                      % filename)
                continue
            problems.append("%s: %s: export is missing, so the form answer "
                            "labels cannot be checked" % (filename, node_name))
            continue
        labels = label_keys(workflow, node_name, problems)
        if labels is None:
            continue
        for key in keys:
            if feeds_model and key in MODEL_FREE_KEYS:
                if key in labels:
                    fail(problems, workflow, node_name,
                         "label list carries the answer key %r, which is not about the "
                         "application and must not reach a model" % key)
                continue
            if key not in labels:
                fail(problems, workflow, node_name,
                     "label list is missing the answer key %r, which %s records; "
                     "the answer is dropped silently" % (key, ANSWERS_NODE))


# --- check 5 ---------------------------------------------------------------

def check_data_table_reference(workflow, problems):
    for node in workflow.nodes:
        if "datatable" not in (node.get("type") or "").lower():
            continue
        name = node.get("name")
        reference = (node.get("parameters") or {}).get("dataTableId")
        if not isinstance(reference, dict):
            fail(problems, workflow, name, "data table node has no dataTableId")
            continue
        mode = reference.get("mode")
        value = reference.get("value")
        if mode != DATA_TABLE_MODE or value not in DATA_TABLES:
            fail(problems, workflow, name,
                 "references the data table as %r in %r mode; every data table "
                 "node must use %s in %r mode"
                 % (value, mode, " or ".join(DATA_TABLES), DATA_TABLE_MODE))


# --- check 6 ---------------------------------------------------------------

def check_timezone(workflow, problems):
    timezone = (workflow.doc.get("settings") or {}).get("timezone")
    if not isinstance(timezone, str) or not timezone.strip():
        fail(problems, workflow, "(workflow settings)",
             "no timezone is pinned, so this workflow inherits GENERIC_TIMEZONE "
             "and drifts away from the others when that changes")


# --- check 7 ---------------------------------------------------------------

def form_fields(workflow):
    """Every form node's labels, each mapped to the options it offers.

    A field with no option list maps to an empty set, which means the check on
    compared strings has nothing to compare against and skips it.
    """
    pages = {}
    for node in workflow.nodes:
        if node.get("type") not in FORM_TYPES:
            continue
        fields = {}
        values = ((node.get("parameters") or {}).get("formFields") or {}).get("values") or []
        for field in values:
            label = field.get("fieldLabel")
            if not isinstance(label, str):
                continue
            options = (field.get("fieldOptions") or {}).get("values") or []
            fields[label] = {o.get("option") for o in options if isinstance(o.get("option"), str)}
        pages[node.get("name")] = fields
    return pages


def trigger_fields(workflow):
    """The labels of the form trigger, which is page 1."""
    for node in workflow.nodes:
        if node.get("type") == FORM_TRIGGER_TYPE:
            return form_fields(workflow).get(node.get("name")) or {}
    return {}


def check_form_label_reads(workflow, pages, problems):
    """Every $('Form page N').item.json['label'] names a field that page has."""
    for node in workflow.nodes:
        for where, text in strings_in(node.get("parameters") or {}, []):
            for match in NODE_REF.finditer(text):
                page, label = match.group("node"), match.group("label")
                if page not in pages or label in pages[page]:
                    continue
                fail(problems, workflow, node.get("name"),
                     "parameter %s reads %r from %r, which has no such field. "
                     "The answer comes back undefined. Its fields are: %s"
                     % (where, label, page, ", ".join(sorted(pages[page])) or "(none)"))


def check_form_option_matches(workflow, pages, problems):
    """Every string a Switch or If compares an answer to is an option of that field."""
    for node in workflow.nodes:
        if node.get("type") not in ("n8n-nodes-base.switch", "n8n-nodes-base.if"):
            continue
        parameters = node.get("parameters") or {}
        for rule in ((parameters.get("rules") or {}).get("values") or []) + [parameters]:
            for condition in ((rule.get("conditions") or {}).get("conditions") or []):
                left = condition.get("leftValue")
                right = condition.get("rightValue")
                if not isinstance(left, str) or not isinstance(right, str) or not right:
                    continue
                match = NODE_REF.search(left)
                if match is None:
                    continue
                page, label = match.group("node"), match.group("label")
                options = pages.get(page, {}).get(label)
                if not options or right in options:
                    continue
                fail(problems, workflow, node.get("name"),
                     "compares %r of %r against %r, which is not one of its "
                     "options. Nothing matches, so every applicant takes the "
                     "fallback branch. Its options are: %s"
                     % (label, page, right, ", ".join(sorted(options))))


def check_form_prefill_field(workflows, problems, complete):
    """The label the apply 3 emails prefill is a field the form trigger has.

    Spans two exports the way check 4 does, so a partial run skips it.
    """
    form = workflows.get(FORM_FILE)
    if form is None:
        if not complete:
            print("skipped check 7 for the prefill label: %s is not among the "
                  "files checked" % FORM_FILE)
            return
        problems.append("%s: (form pages): export is missing, so the prefill "
                        "label cannot be checked" % FORM_FILE)
        return
    labels = trigger_fields(form)
    if not labels:
        problems.append("%s: (form trigger): no form trigger with fields, so "
                        "the prefill label cannot be checked" % FORM_FILE)
        return
    # Every Code node is scanned rather than a fixed list, so a new email that
    # builds the same link is covered the day it is added.
    seen = 0
    for workflow in workflows.values():
        for node in workflow.nodes:
            code = (node.get("parameters") or {}).get("jsCode")
            if not isinstance(code, str):
                continue
            for match in FORM_FIELD_CONST.finditer(code):
                seen += 1
                label = match.group("label")
                if label in labels:
                    continue
                fail(problems, workflow, node.get("name"),
                     "builds a prefill link for %r, which is not a field on the "
                     "form's first page. The link still opens, with the field "
                     "empty. Its fields are: %s"
                     % (label, ", ".join(sorted(labels))))
    if seen:
        return
    # Nothing to compare means the invitation stopped prefilling, or the
    # export that sends it was not among the files checked. Neither is a pass.
    if complete:
        problems.append("%s: (prefill label): no FORM_FIELD constant in any "
                        "export, so no email prefills the form link"
                        % FORM_FILE)
    else:
        print("skipped check 7 for the prefill label: no export among the "
              "files checked builds the link")


def check_form_direct_reads(workflow, problems):
    """A Code node fed by the form trigger reads input['label'] off page 1.

    Only the nodes the trigger feeds are checked. Further down the workflow
    `input` is whatever the node before it returned, not the form answers.
    """
    trigger = None
    for node in workflow.nodes:
        if node.get("type") == FORM_TRIGGER_TYPE:
            trigger = node.get("name")
            break
    if trigger is None:
        return
    labels = trigger_fields(workflow)
    if not labels:
        return
    for node in workflow.nodes:
        name = node.get("name")
        if node.get("type") != CODE_TYPE or trigger not in workflow.predecessors(name):
            continue
        code = (node.get("parameters") or {}).get("jsCode") or ""
        for match in INPUT_REF.finditer(code):
            label = match.group("label")
            if label in labels:
                continue
            fail(problems, workflow, name,
                 "reads %r off %r, which has no such field. The answer comes "
                 "back undefined. Its fields are: %s"
                 % (label, trigger, ", ".join(sorted(labels))))


# --- check 8 ---------------------------------------------------------------

# Every way of naming one variable on $env: $env.NAME and $env?.NAME, and
# $env['NAME'], $env["NAME"] or $env[`NAME`], with or without ?. and spaces.
ENV_READ = re.compile(
    r"""\$env\s*(?:\?\.|\.)\s*([A-Za-z_]\w*)"""
    r"""|\$env\s*(?:\?\.)?\s*\[\s*(["'`])([A-Za-z_]\w*)\2\s*\]""")
ENV_ANY = re.compile(r"\$env\b")

def repo_file(*parts):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, *parts)


def compose_n8n_environment(path):
    """Variable names the n8n service's environment block passes in."""
    names, in_n8n, in_env = set(), False, False
    with open(path) as handle:
        for line in handle:
            if re.match(r"^  [a-z][\w-]*:\s*$", line):
                in_n8n, in_env = line.strip() == "n8n:", False
            elif in_n8n and re.match(r"^    environment:\s*$", line):
                in_env = True
            elif in_n8n and re.match(r"^    [a-z_]+:", line):
                in_env = False
            elif in_env:
                match = re.match(r"^      ([A-Z][A-Z0-9_]*):", line)
                if match:
                    names.add(match.group(1))
    return names


# Read by a workflow, but documented with the infra variables in automation/infra/README.md.
INFRA_VARIABLES = {"N8N_HOST"}


def documented_variables(path):
    with open(path) as handle:
        return set(re.findall(r"^([A-Z][A-Z0-9_]*)=", handle.read(), re.M)) | INFRA_VARIABLES


def env_reads(text):
    """The variable names a string reads, and how many $env uses it could not name."""
    names, unreadable = set(), 0
    for found in ENV_ANY.finditer(text):
        match = ENV_READ.match(text, found.start())
        if match:
            names.add(match.group(1) or match.group(3))
        else:
            unreadable += 1
    return names, unreadable


def check_env_reads(workflow, passed, documented, problems):
    for node in workflow.nodes:
        names, unreadable = set(), 0
        for _, text in strings_in(node.get("parameters") or {}, []):
            found, missed = env_reads(text)
            names |= found
            unreadable += missed
        if unreadable:
            fail(problems, workflow, node.get("name"),
                 "uses $env in a form check 8 cannot name, such as "
                 "destructuring or a computed key. Read each variable as "
                 "$env.NAME so CI can check it reaches n8n")
        for name in sorted(names):
            if name not in passed:
                fail(problems, workflow, node.get("name"),
                     "reads $env.%s, which docker-compose.yml does not pass "
                     "to the n8n container" % name)
            if name not in documented:
                fail(problems, workflow, node.get("name"),
                     "reads $env.%s, which automation/.env.example does not "
                     "document" % name)


# --- check 9 ---------------------------------------------------------------
def enclosing_object(code, start, end):
    """The text between the braces around code[start:end], or None."""
    depth = 0
    for opening in range(start - 1, -1, -1):
        if code[opening] == "}":
            depth += 1
        elif code[opening] == "{":
            if depth == 0:
                break
            depth -= 1
    else:
        return None
    depth = 0
    for closing in range(end, len(code)):
        if code[closing] == "{":
            depth += 1
        elif code[closing] == "}":
            if depth == 0:
                return code[opening + 1:closing]
            depth -= 1
    return None


def redacted_content(message):
    """True when the message's content is one redactAddresses(...) call and nothing more."""
    key = CONTENT_KEY.search(message)
    if not key or not message.startswith(REDACT_CALL, key.end()):
        return False
    depth = 0
    for index in range(key.end() + len(REDACT_CALL) - 1, len(message)):
        if message[index] == "(":
            depth += 1
        elif message[index] == ")":
            depth -= 1
            if depth == 0:
                rest = message[index + 1:].lstrip()
                return rest == "" or rest.startswith(",")
    return False


def model_request_nodes(workflow, problems):
    """The Code nodes that build a model request, by what they write or what they feed."""
    found = {}
    for node in workflow.nodes:
        code = (node.get("parameters") or {}).get("jsCode")
        if node.get("type") == CODE_TYPE and isinstance(code, str) and USER_ROLE.search(code):
            found[node.get("name")] = node
    for node in workflow.nodes:
        if node.get("type") != HTTP_TYPE:
            continue
        if not any(MODEL_ENDPOINT.search(text)
                   for _, text in strings_in(node.get("parameters") or {}, [])):
            continue
        queue, seen, builders = list(workflow.predecessors(node.get("name"))), set(), []
        while queue:
            name = queue.pop(0)
            if name in seen:
                continue
            seen.add(name)
            source = workflow.by_name.get(name) or {}
            if source.get("type") == CODE_TYPE:
                builders.append(source)
            else:
                queue.extend(workflow.predecessors(name))
        if not builders:
            fail(problems, workflow, node.get("name"),
                 "calls a model, and no Code node upstream builds its request, so "
                 "check 9 cannot see whether email addresses are removed")
        for source in builders:
            found[source.get("name")] = source
    return list(found.values())


def check_model_input(workflow, problems):
    """Returns (workflow, node name, helper text) for every copy of the helper."""
    helpers = []
    for node in model_request_nodes(workflow, problems):
        name = node.get("name")
        code = (node.get("parameters") or {}).get("jsCode") or ""
        roles = list(USER_ROLE.finditer(code))
        if not roles:
            fail(problems, workflow, name,
                 "feeds a model, and check 9 finds no message with role user in it "
                 "to check for redactAddresses")
        for role in roles:
            message = enclosing_object(code, role.start(), role.end())
            if message is None or not redacted_content(message):
                fail(problems, workflow, name,
                     "builds a model request whose user message content is not a single "
                     "redactAddresses(...) call, so an email address in free text "
                     "reaches the model")
        if HELPER_START in code and HELPER_END in code:
            start = code.index(HELPER_START)
            helpers.append((workflow, name,
                            code[start:code.index(HELPER_END, start) + len(HELPER_END)]))
        else:
            fail(problems, workflow, name,
                 "builds a model request but does not define the redactAddresses helper")
        source = "\n".join(line for line in code.splitlines()
                           if not line.lstrip().startswith("//"))
        for column in ADDRESS_COLUMNS:
            if re.search(r"\b%s\b" % column, source):
                fail(problems, workflow, name,
                     "builds a model request and names the address column %s" % column)
        if WHOLE_ROW.search(source):
            fail(problems, workflow, name,
                 "builds a model request and reads the row whole, which reaches the "
                 "address columns: %s" % WHOLE_ROW.search(source).group(0))
    return helpers


def check_helper_copies(helpers, problems):
    if not helpers:
        return
    first_workflow, first_name, first = helpers[0]
    for workflow, name, text in helpers[1:]:
        if text != first:
            fail(problems, workflow, name,
                 "redactAddresses differs from the copy in %s (%s); keep the two "
                 "identical" % (first_name, first_workflow.file))


# --- check 12 --------------------------------------------------------------

def check_sanctions_screen(workflow, problems):
    """Returns (workflow, node name, helper text) for every copy of the screening helpers."""
    helpers = []
    for node in workflow.nodes:
        name = node.get("name")
        params = node.get("parameters") or {}
        if node.get("type") == HTTP_TYPE and any(
                SCREEN_HOST in text for _, text in strings_in(params, [])):
            if params.get("method") != "POST" or not SCREEN_URL.match(str(params.get("url", ""))):
                fail(problems, workflow, name,
                     "calls OpenSanctions other than by POST to a /match/ endpoint, so a "
                     "legal name could land in a URL log")
            if params.get("jsonBody") != SCREEN_BODY:
                fail(problems, workflow, name,
                     "sends OpenSanctions a body other than the queries the builder made")
            credential = ((node.get("credentials") or {}).get("httpHeaderAuth") or {}).get("name")
            if credential != SCREEN_CREDENTIAL:
                fail(problems, workflow, name,
                     "calls OpenSanctions without the %s credential" % SCREEN_CREDENTIAL)
        code = params.get("jsCode")
        if node.get("type") != CODE_TYPE or not isinstance(code, str) or SCREEN_HELPER_START not in code:
            continue
        if SCREEN_HELPER_END not in code:
            fail(problems, workflow, name, "has the sanctions screening helpers without their end marker")
            continue
        start = code.index(SCREEN_HELPER_START)
        text = code[start:code.index(SCREEN_HELPER_END, start) + len(SCREEN_HELPER_END)]
        if SCREEN_QUERY not in text:
            fail(problems, workflow, name,
                 "changes screeningQuery, which decides what goes to OpenSanctions: only "
                 "the legal name may")
        helpers.append((workflow, name, text))
    for node in model_request_nodes(workflow, []):
        code = (node.get("parameters") or {}).get("jsCode") or ""
        source = "\n".join(line for line in code.splitlines() if not line.lstrip().startswith("//"))
        found = SANCTIONS_COLUMN.search(source)
        if found:
            fail(problems, workflow, node.get("name"),
                 "builds a model request and names the sanctions column %s" % found.group(0))
    return helpers


def check_screen_helper_copies(helpers, problems):
    if not helpers:
        return
    first_workflow, first_name, first = helpers[0]
    for workflow, name, text in helpers[1:]:
        if text != first:
            fail(problems, workflow, name,
                 "the sanctions screening helpers differ from the copy in %s (%s); keep "
                 "every copy identical" % (first_name, first_workflow.file))


# --- check 10 --------------------------------------------------------------

# A template is a JS template literal. They hold {{ }} placeholders and never a
# backtick or ${ }, so one regex finds each whole.
# The node that picks an address after a decision or a question, and the node that keeps
# an applicant who heard nothing from getting a closing email.
TYPED_ADDRESS = "(row.form_submitted_at && row.contact_email) || row.applicant_email || row.contact_email"
ADDRESS_NODES = {"oc-events-intake.json": "Extract decision", "intake-sweep.json": "Extract decision",
                 "decide-from-slack.json": "Render the question email"}
HEARD_FROM_US = "={{ !!($json.form_invited_at || $json.form_submitted_at) }}"


def check_applicant_address(workflow, problems):
    name = ADDRESS_NODES.get(workflow.file)
    if name is None:
        return
    nodes = {node["name"]: node.get("parameters", {}) for node in workflow.nodes}
    if TYPED_ADDRESS not in nodes.get(name, {}).get("jsCode", ""):
        fail(problems, workflow, name,
             "must use contact_email only once the form is submitted, and applicant_email before")
    if name == "Extract decision":
        gate = "Invited before the decision?"
        found = nodes.get(gate, {}).get("conditions", {}).get("conditions", [])
        if [c.get("leftValue") for c in found] != [HEARD_FROM_US]:
            fail(problems, workflow, gate,
                 "must let through exactly the rows with form_invited_at or form_submitted_at")


def check_form_follow_up(workflow, problems):
    check_applicant_address(workflow, problems)
    if workflow.file != FOLLOW_UP_FILE:
        return
    nodes = {node["name"]: node for node in workflow.nodes}

    def parameters(name):
        if name not in nodes:
            fail(problems, workflow, name, "node not found, so check 13 cannot read it")
            return None
        return nodes[name].get("parameters", {})

    for name in ("Get invited rows", "Get invited rows (escalation)"):
        found = parameters(name)
        if found is None:
            continue
        stages = {(c.get("keyName"), c.get("keyValue"))
                  for c in found.get("filters", {}).get("conditions", [])}
        if (found.get("matchType") != "anyCondition"
                or stages != {("stage", "form_invited"), ("stage", "form_started")}):
            fail(problems, workflow, name,
                 "must read the stages form_invited and form_started, any of them")
    for name in ("Reminder due", "Escalation due"):
        found = parameters(name)
        if found is not None and not any(
                "form_started" in str(c.get("leftValue")) and "updatedAt" in str(c.get("leftValue"))
                for c in found.get("conditions", {}).get("conditions", [])):
            fail(problems, workflow, name,
                 "does not hold back a form_started row that changed within the last day")
    found = parameters("Mark escalated")
    if found is not None and not any(
            c.get("keyName") == "stage" and "Escalation due" in str(c.get("keyValue"))
            for c in found.get("filters", {}).get("conditions", [])):
        fail(problems, workflow, "Mark escalated",
             "does not match the stage it read, so it can overwrite a submitted form")
    for name in ("Render form invitation", "Render reminder"):
        found = parameters(name)
        if found is not None and "row.applicant_email || row.contact_email" not in found.get("jsCode", ""):
            fail(problems, workflow, name,
                 "must prefer applicant_email over the unconfirmed contact_email")


EMAIL_TEMPLATE = re.compile(r"`(Subject: [^`]*)`")
SUBJECT_LINE = re.compile(r"Subject: (?!'\.length)")


def check_email_copy(workflows, problems, complete):
    if not complete:
        print("skipped check 10: it needs every export, to know no file is unsent")
        return
    copies = {}
    for path in sorted(glob.glob(repo_file("emails", "*.md"))):
        with open(path) as handle:
            copies["automation/emails/" + os.path.basename(path)] = handle.read().strip()
    sent = set()
    for workflow in workflows.values():
        renders = []
        for node in workflow.nodes:
            if node.get("type") == EMAIL_TYPE:
                renders += [s for s in workflow.predecessors(node.get("name")) if s not in renders]
        shows = [node.get("name") for node in workflow.nodes
                 if node.get("type") == CODE_TYPE and node.get("name") not in renders
                 and SUBJECT_LINE.search((node.get("parameters") or {}).get("jsCode", ""))]
        for name in renders + shows:
            code = ((workflow.by_name.get(name) or {}).get("parameters") or {}).get("jsCode", "")
            templates = EMAIL_TEMPLATE.findall(code)
            # A template this check cannot read would otherwise be skipped without a word,
            # and the file it should match still counts as sent when another node sends it.
            # 'Subject: '.length is how every render node cuts the subject line off, and
            # is not a template.
            subjects = len(SUBJECT_LINE.findall(code))
            if subjects != len(templates):
                fail(problems, workflow, name,
                     "check 10 finds %d email template(s) it can read but %d 'Subject: ' "
                     "line(s). Keep each email one template literal starting with "
                     "`Subject: , with no backtick or ${ in the copy"
                     % (len(templates), subjects))
            for template in templates:
                matches = [file for file, text in copies.items() if text == template.strip()]
                if name in renders:
                    sent.update(matches)
                if template.endswith("\\"):
                    fail(problems, workflow, name,
                         "the email whose subject line is %r contains a backtick, which "
                         "check 10 cannot read. Write the copy without one"
                         % template.split("\n", 1)[0])
                elif not matches:
                    fail(problems, workflow, name,
                         "the email whose subject line is %r matches no file in "
                         "automation/emails word for word, so the copy and the file "
                         "have drifted apart" % template.split("\n", 1)[0])
    for file in sorted(set(copies) - sent):
        problems.append("%s: no Code node feeding an email send carries this text word "
                        "for word" % file)


# --- check 14 --------------------------------------------------------------

TEMPLATE = re.compile(r"`((?:[^`\\]|\\.)*)`", re.S)


def prompt_sections(text):
    """(heading, body) for each part of a prompt file that reaches a model."""
    if not text.startswith("# "):
        return [("the whole file", text.strip())]
    parts = re.split(r"^## (.+)\n", text, flags=re.M)[1:]
    return [(heading, body.strip()) for heading, body in zip(parts[::2], parts[1::2])]


def check_prompt_copy(workflows, problems, complete):
    if not complete:
        print("skipped check 14: it needs every export, to know no prompt is unused")
        return
    embedded = set()
    for workflow in workflows.values():
        for node in workflow.nodes:
            if node.get("type") == CODE_TYPE:
                code = (node.get("parameters") or {}).get("jsCode", "")
                embedded.update(re.sub(r"\\([`$\\])", r"\1", t).strip() for t in TEMPLATE.findall(code))
    paths = sorted(glob.glob(repo_file("prompts", "*.system.md")))
    if not paths:
        problems.append("automation/prompts: check 14 found no *.system.md file")
    for path in paths:
        name = "automation/prompts/" + os.path.basename(path)
        with open(path) as handle:
            sections = prompt_sections(handle.read())
        if not sections:
            problems.append("%s: check 14 found no '## ' section in it" % name)
        for heading, body in sections:
            if body not in embedded:
                problems.append("%s: no Code node carries '%s' word for word, so the file "
                                "and the prompt the model gets have drifted apart" % (name, heading))


# --- driver ----------------------------------------------------------------

# --- check 11 --------------------------------------------------------------

def check_id_map(workflows, problems, complete):
    if not complete:
        print("skipped check 11: it needs every export, to compare them with the id map")
        return
    path = repo_file("scripts", "export-workflows.py")
    spec = importlib.util.spec_from_file_location("export_workflows", path)
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
        mapped = set(module.MAP.values())
        pending = set(module.NOT_YET_DEPLOYED)
    except Exception as error:
        problems.append("export-workflows.py: check 11 cannot read MAP and "
                        "NOT_YET_DEPLOYED from it: %s" % error)
        return
    exports = set(workflows)
    for name in sorted(exports - mapped - pending):
        problems.append("%s: not in MAP or NOT_YET_DEPLOYED in export-workflows.py. "
                        "A rename of a workflow MAP does not name stops the deploy "
                        "from updating it. Add its id from the editor URL to MAP, or "
                        "the file name to NOT_YET_DEPLOYED if the deploy has not "
                        "created it yet" % name)
    for name in sorted(mapped & pending):
        problems.append("%s: in both MAP and NOT_YET_DEPLOYED in export-workflows.py. "
                        "Once it has an id, take it out of NOT_YET_DEPLOYED" % name)
    for name in sorted((mapped | pending) - exports):
        problems.append("%s: named in export-workflows.py, but there is no such "
                        "export. Remove the entry, or fix the file name" % name)


def default_directory():
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "n8n")


def collect(paths):
    files = []
    for path in paths:
        if os.path.isdir(path):
            files.extend(sorted(glob.glob(os.path.join(path, "*.json"))))
        else:
            files.append(path)
    return files


def main(argv):
    parser = argparse.ArgumentParser(
        prog="check-workflows.py",
        description=__doc__,
        epilog=CHECKS,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paths", nargs="*", metavar="PATH",
                        help="workflow exports or a directory of them "
                             "(default: automation/n8n)")
    args = parser.parse_args(argv)

    complete = not args.paths or any(os.path.isdir(path) for path in args.paths)
    files = collect(args.paths or [default_directory()])
    if not files:
        print("check-workflows: no workflow exports found", file=sys.stderr)
        return 2

    passed = compose_n8n_environment(repo_file("infra", "docker-compose.yml"))
    documented = documented_variables(repo_file(".env.example"))

    workflows = {}
    problems = []
    helpers = []
    screen_helpers = []
    for path in files:
        try:
            with open(path) as handle:
                doc = json.load(handle)
        except (OSError, ValueError) as error:
            print("check-workflows: %s: %s" % (path, error), file=sys.stderr)
            return 2
        workflow = Workflow(path, doc)
        workflows[workflow.file] = workflow
        check_disabled(workflow, problems)
        check_truncated_expressions(workflow, problems)
        check_dry_run_gate(workflow, problems)
        check_data_table_reference(workflow, problems)
        check_timezone(workflow, problems)
        pages = form_fields(workflow)
        check_form_label_reads(workflow, pages, problems)
        check_form_option_matches(workflow, pages, problems)
        check_form_direct_reads(workflow, problems)
        check_env_reads(workflow, passed, documented, problems)
        check_form_follow_up(workflow, problems)
        helpers.extend(check_model_input(workflow, problems))
        screen_helpers.extend(check_sanctions_screen(workflow, problems))

    check_answer_labels(workflows, problems, complete)
    check_helper_copies(helpers, problems)
    check_screen_helper_copies(screen_helpers, problems)
    check_form_prefill_field(workflows, problems, complete)
    check_email_copy(workflows, problems, complete)
    check_id_map(workflows, problems, complete)
    check_prompt_copy(workflows, problems, complete)

    for problem in problems:
        print(problem)
    if problems:
        print("\n%d problem(s) in %d workflow export(s)."
              % (len(problems), len(files)))
        return 1
    print("%d workflow export(s) pass every check." % len(files))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
