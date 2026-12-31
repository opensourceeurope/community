# Automation

Software that automates community operations for Open Source Europe (OSE),
starting with the application process for new Collectives.

Everything under `automation/` is licensed under the [MIT License](LICENSE).
The rest of this repository is covered by CC-BY-4.0.

## Human decisions

The AI review is advisory. It never approves, rejects, or closes an
application. A person approves or rejects, with the Approve and Reject
buttons in the application's Slack thread. Those buttons are the way to
decide. A decision made directly in the Open Collective dashboard is still
recorded and still gets the template email. It saves no form answers on
Open Collective and leaves no private note. It also skips the sanctions
screen gate, so when the screen was not clear the thread reply about the
decision carries an alarm to check the admins now. A button
opens a dialog where that person edits the closing email and writes an
optional private note, and asks them to confirm both before anything is sent.
Only that confirmation calls Open Collective, and nothing else in the
automation ever does. A third button, Ask the applicant, emails the applicant
from the same thread without deciding, after the person edits and confirms the
email. The rest of the automation only listens for the result.
OSE's
[AI policy](https://github.com/opensourceeurope/.github/blob/main/AI-POLICY.md)
lists "casting governance votes or approvals" as human-only.

Two reads go to the model, and they see different things.

The intake review sees public project material only: the Collective's
description, the application message, and the linked repository and website.

The summary that runs after the form sees more, because the summary exists to
make up for a thin Open Collective page. It sees the applicant's form answers
and the project's README. For a project, the model also receives whether the
license answer is on the Open Source Initiative (OSI) list of approved
licenses. For data and content, it receives whether the answer is on the Open
Definition's list. apply 5 fetches both lists, from opensource.org and opendefinition.org, and matches in
code rather than leaving the model to remember them. The form tells applicants
the same rule under the license question. The model also receives which license
file GitHub, GitLab, or a Gitea host found in the repository, and which list
that license is on. Forgejo, and so Codeberg, does not report a license, so
for those hosts the line is left out. GitHub allows 60 API calls an hour from
an address without a token, and the intake review and the summary share the
box's one address. A busy hour runs out of calls. The README and license then
read as not found, and nothing fails.

Neither read is given the fields where the form asks for a person: the
contact email, and the name and email of a second admin. The pipeline stores
those on the row, outside the answers, and no render step reads those
columns. Sending one to the model takes a deliberate edit, not an oversight.

Free text is the other way an address can reach the model. The form has free
text boxes, and a README or a public description is whatever its authors
wrote. Both render steps therefore replace email addresses in the message with
`[email address removed]` before it goes to the model. That covers an address
written with `@`, a fullwidth `＠`, `%40`, or `&#64;`, with letters from any
script. It also covers the bracketed forms that READMEs and imprint pages use,
such as `name(at)example.de` and `name [at] example [dot] org`. A `git@host:`
clone URL is left alone.

Two forms still get through. The first is `name at example dot org` written as
bare words, which looks too much like ordinary prose to remove safely. The
second is an address broken across a line. Nor does any of this cover other
personal details. A name, a phone number, or a street address written into a
free text answer still reaches the model. Anyone assessing what this pipeline
discloses should read that sentence as the real boundary.

The payment check uses a different model, on a temporary server of OSE's own. It reads
receipts and invoices, and a person still decides on every payment.
[How OSE uses AI to check invoices and receipts](docs/payment-check.md) says what it reads,
what happens to a document, and which risk remains.

## Running it

The deployment lives on one Scaleway instance: n8n on Postgres behind Caddy.
[`infra/README.md`](infra/README.md) is the operator runbook. It covers
installation from a fresh box, SSH recovery, backups, restore, upgrades, and
a troubleshooting table of failures already hit in practice.

To build your own copy of this setup, point Claude Code at this repository
and ask for a new instance. The `new-instance` skill in
[`.claude/skills/`](../.claude/skills/new-instance/SKILL.md) walks through it
in order, from the Scaleway instance to the first dry run, and asks before
anything that costs money.

A merge to `main` reaches that instance on its own. The box pulls the commit
every ten minutes and applies what changed in `automation/infra/`. It then
syncs the exports in `automation/n8n/` into the running n8n. It updates each
workflow in place and leaves its active state alone. See
[Deploying on merge](infra/README.md#deploying-on-merge).

### What you need on your machine

You can change the pipeline by hand, or ask an agent to change it through the
`change-wording` skill. Either way, you need no n8n of your own and no access
to the box. The following table lists the tools you need:

| Tool | What for |
|---|---|
| Git and a GitHub account that can open pull requests here, with the `gh` CLI signed in | Every change is a pull request, and merging it is what deploys |
| Python 3.9 or newer | The checks and the previews. They use the standard library only, so there is nothing to install |
| Docker, running | The previews and the node tests start the n8n version production runs in a throwaway container. The first run pulls the image, and the form preview also pulls a browser image, which takes a few minutes |
| Node.js 18 or newer, with `npx` | The `n8n-skills` Claude Code plugin starts its n8n MCP server with `npx`, and AGENTS.md requires that plugin before an agent touches a workflow. Without Node its tools never appear. The redaction test and the review eval need it too. Install it with `brew install node` or from nodejs.org |
| `jq` | The Claude Code hooks in `.claude/hooks/` read their input with it. Without it the branch guard refuses every edit. macOS 15 and later ship it. Elsewhere, install it with `brew install jq` or `sudo apt-get install jq` |
| A Slack account in the reviewers' workspace | Opening a Slack message preview in Block Kit Builder |
| The n8n API key, optional | Confirming after a merge that the live instance runs what was merged, as [Providing the n8n API key to Claude Code](#providing-the-n8n-api-key-to-claude-code) describes |

Running the box itself is a different job, with its own tools, listed in
[Tools on your machine](infra/README.md#tools-on-your-machine).

## The workflows

`automation/n8n/` holds the export of every workflow. The `apply` workflows
carry the application pipeline and coordinate through one data table
(`ose_applications`, keyed by Collective slug). The `ops` workflows sit
outside the pipeline. One posts to Slack when a workflow fails. Another posts
a digest of the applications still open, on Monday, Wednesday, and Friday
mornings.

The row is the record. A workflow reads state from the row and writes state
back, rather than handing work to another workflow and trusting it to arrive.
In some places a workflow does start the next one directly, but the call
carries no data and the caller never waits for it. The call only saves the
application a wait for the next scheduled run, and every stage keeps its own
schedule to recover a call that is lost. Each workflow sends its own emails and
Slack messages, and every applicant-facing email checks `DRY_RUN` first.

The automation serves OSE only. Open Collective Europe (OCE) appears in one
place: the AI review may suggest that a project fits OCE better.

What OSE hosts is read broadly, and the review is written to match. OSE hosts
software projects. It equally hosts the communities, meetups, conferences,
events, archives, and educational work that grow open source and the people
doing it. A group that maintains no repository of its own belongs here as much
as a library does. That is why the form asks what kind of applicant someone is,
rather than assuming a codebase. The review may only suggest OCE when the work
has no connection to open source at all. When the review is weighing OSE
against OCE, the prompt tells it to answer `unclear` rather than redirect.

On the instance, the workflows are named `apply <step>` plus a description, so
the workflow list reads in pipeline order. The export files use short names.
The following table lists each workflow:

| Workflow on the instance | Export | Trigger | What it does |
|---|---|---|---|
| `apply 1a — intake` | `oc-events-intake.json` | `POST /webhook/oc-events` | A `collective.apply` event carries no application, so new applications are read from the API. An approve or reject event names the Collective, so only that application is checked. One API call confirms the decision before anything is recorded. Open Collective signs nothing, so Caddy lets a call in by the key in its URL, and the payload alone is still never trusted. A new application gets a row. An approve or reject decision gets recorded, and the applicant gets the closing email. |
| `apply 1b — catch-up` | `intake-sweep.json` | `SWEEP_CRON`, and every five minutes after a failed run until a run succeeds | Fetches applications and decisions the webhook missed, and withdrawals, for which Open Collective sends no webhook. |
| `apply 2 — AI review` | `review.json` | A direct call from apply 1a or 1b, and `SWEEP_CRON` as the catch-up | Writes an advisory verdict on every row at stage `applied`, and posts it in the application's Slack thread. The Collective's admins and their public profile links follow it. |
| `apply 3 — follow-up` | `followup.json` | `FOLLOWUP_CRON`, every five minutes, for all three branches, and a direct call from apply 2 | Sends the form invitation for every reviewed row still pending on Open Collective. When a decision got there first, it posts in the thread instead. The verdict picks the email. The email asks for legal names now when an admin has none on Open Collective. After the form, it checks every admin's legal name on Open Collective again, at most every `LEGAL_NAME_CHECK_MINUTES`, and replies in the thread when the answer changes. While a name is missing it emails the applicant up to `LEGAL_NAME_REMINDERS` legal name reminders, then posts a final call with the Approve and Reject buttons. A Collective with a single admin hears that a second admin is needed before an admin invoices paid work. While the applicant has not submitted the form, started or not, it also sends up to `FORM_REMINDERS` reminders and then the Slack escalation, all derived from timestamps. The escalation carries the Approve and Reject buttons, so a person can close a silent application from the thread. |
| `apply 3b — sanctions screening` | `sanctions-screening.json` | Every ten minutes | Screens the admins of every application that shows the Approve button against the sanctions lists, through OpenSanctions. It starts once apply 3 has found a legal name for every admin, since Approve waits for that anyway, and on an escalated application, which apply 3 does not check, without waiting. It reads each admin and their legal name on Open Collective at most every `SANCTIONS_CHECK_MINUTES`, and sends OpenSanctions each admin's legal name, nothing else, only when an admin or a name changed since the last screen. It sends no country, because the applicant picks it and a different one lowers the score of a real match. It records `clear`, `possible_match`, `missing_name`, or `failed` on the row and replies in the thread when that changes, except for `missing_name` on an application waiting for a decision, which apply 3's legal name replies already cover. A possible match names the admin by public name and the listed entry with its link, never the legal name, and carries a Not the same person button. A refused key or empty credit balance fails the run, so the failure alert fires. Nothing here decides, rejects, or emails anyone. |
| `apply 4 — application form` | `form-ose.json` | `/form/apply-ose` | The step 2 form. Page 1 checks the state table and asks what the applicant is. The answer sets whether page 2 asks about a repository or about a community. Page 1 also tells the applicant what is automated, and where a Mistral model on Scaleway reads the application and what it writes. It says that a person makes every decision. It says that the answers are kept on the Open Collective application, where only OSE's admins and the Collective's own admins can read them. It links to this code and the AI policy. Page 3 asks whether the project is already a legal entity. The answer sets whether page 4 opens by asking what kind and where. After page 4, a page built from the Collective's admin list asks whether every admin is at least 18 and where each one lives. Page 5 also asks, optionally, for a second admin's name and email. Page 6 shows the whole application back for correction and ends with an optional question about the form itself. Answers persist after every page, and a submission puts them in the application's Slack thread. |
| `apply 5 — application summary` | `summary.json` | A direct call from apply 4, and `SUMMARY_CRON` as the catch-up | Reads a submitted form and the project's README. It then posts a verdict, a confidence, a one-paragraph description, and a marked list of what it found unclear or could not check into the thread. It is advisory, like the review, and it recommends no decision. The list states open points rather than questions, because the reviewer chooses which answers to follow up. It also posts a payout country check, described in "Payout countries". |
| `apply 6 — decision from Slack: approve, reject or ask the applicant from its thread` | `decide-from-slack.json` | `POST /webhook/slack-interactions`, Slack's interactivity requests | Answers the Approve and Reject buttons in the thread. apply 4 posts them when the form arrives, and apply 3 posts them with an escalation. Every request must carry Slack's signature, made less than five minutes ago, and come from a Slack user listed in `SLACK_DECIDERS`. Approve is refused until every admin has a legal name on Open Collective and every admin is screened against the sanctions lists, with no match or with each possible match marked as not the same person. apply 3 checks the legal names and apply 3b screens, and each records its answer on the row. When the row does not say complete and Approve is not an override, a click by a person in `SLACK_DECIDERS` asks Open Collective at once, so a name added since apply 3's last check opens Approve without waiting, and Confirm asks again. After apply 3's final call, or on an escalated application, the legal name check alone lets Approve through as an override. The sanctions screen has no override, and it needs every legal name, so in practice Approve waits for all of them. The click reads the screen from the row, and Confirm screens the admins once more, on the admins Open Collective lists at that moment, before deciding. When that finds a match the thread has not seen, Confirm has apply 3b screen again, so the match reaches the thread with its Not the same person button. Not the same person, on a possible match reply, opens a dialog listing the open matches with a required reason. Mark checks `SLACK_DECIDERS` again, refuses when the row was screened again since the dialog opened, records the clearance in `sanctions_clearances`, and says who marked what and why in the thread. A click opens a dialog with the closing email prefilled from the template and a field for a private note. A view then shows both for confirmation. Confirm claims the row and saves the edited email on it. It asks Open Collective to approve or reject, with no message of its own. It saves the applicant's form answers on the application as `customData`, one readable text under `applicationForm`. It posts the note as a comment only host admins see, and replies in the thread. The Collective's admins can read `customData`, so it holds only what the applicant wrote, never the AI review or a reviewer's words. apply 6 sends no decision email and records no decision. apply 1a or 1b does both, as for a decision made on Open Collective, and uses the edited email instead of the template. Approve's email starts from `decision-approved-payout-problem` when the payout check found a country where OSE may not be able to pay, as apply 1a and 1b do for a dashboard decision. Ask the applicant opens a dialog with an editable subject and email, from `question-payout-problem` when the payout check found such a country and from `question` otherwise, whose placeholder must be replaced. It works at any stage and decides nothing. A view shows the email for confirmation, and Send checks `SLACK_DECIDERS` again, sends the email under `DRY_RUN` like every applicant email, records `last_question_at` and `last_question_by` on the row once it was sent, and replies in the thread with what was sent. It also answers Mark as paid and Request changes on a payment check. Request changes opens the drafted text for editing, then marks the expense Incomplete on Open Collective with that text as a comment. Mark as paid records that a person checked the expense and paid it on Open Collective, with an optional comment. Neither pays. |
| `payments 1 — fetch` | `payments-fetch.json` | Called by `payments 2` and `payments 3` | Reads every approved expense on Open Collective, also one that cannot be paid yet, and notes why it cannot: too little money, on hold, or a missing tax form. On its very first run `ose_payment_checks` is empty: it then notes down what is already approved, says so once in `SLACK_PAYMENTS_CHANNEL`, and returns nothing, so none of them is checked at once. An expense noted down that way is handed over like a new one once it can be paid, and stays silent until then, also when it is edited. It uses the credential `oc-expenses`, whose token needs the `expenses` scope, and leaves out those already in `ose_payment_checks`. It writes nothing on Open Collective. |
| `payments 2 — GPU server` | `payments-gpu-server.json` | Every 10 minutes | On working days between 06:00 and 10:00, while an expense waits for its check, creates one temporary GPU server at Scaleway that reads documents with an open model. Switched on, it has `payments 1` note down at once what is approved already, or on Monday when that was at a weekend. No payment message is posted on a Saturday or a Sunday, only an alert when a run fails. While the first server of a morning gets ready, it posts the list of the day to `SLACK_PAYMENTS_CHANNEL`: how many expenses are to be checked, and a link to each message that still has no decision and whose expense is still approved. The list accounts for every approved expense: it says how many are not listed and why, such as approved before the checks began and not payable yet, and how many cannot be paid yet and why, with links to both lists on Open Collective. A reply in its thread names each Collective whose approved expenses cannot be paid, with what they need and its balance, because Open Collective has no filter for that. It posts none when nothing is new or waiting. It takes a GPU only when one is in stock and below the highest price set in `Choose a GPU`, and otherwise asks again on the next run. From 10:00, once no server runs, it hands what is still unchecked to `payments 4` as not checked, unless the workflow was switched on only after that morning. An expense from before the switch-on that became payable after that morning's last try to start a server waits for the next morning instead. At any hour it deletes a server that failed or is older than an hour, and a disk left behind. The server gets the files in [`gpu-reader/`](gpu-reader/), which the workflow carries as a copy. |
| `payments 3 — readings` | `payments-readings.json` | `POST /webhook/payments-reader`, the GPU server's calls | Answers only the server `payments 2` created: the key made for it, its id at Scaleway, and its address must all match. Each call brings what was read on the last documents, which goes to `payments 4`, and gets links to the next ones, which run out after a while. The documents themselves never pass through n8n. When the server says it is done, the workflow deletes it. Scaleway keeps its disk, which the next run of `payments 2` deletes. A server that still calls at a weekend is told it is done, so nothing is posted then. |
| `payments 4 — report` | `payments-report.json` | Called by another workflow | Compares what was read on each document with the expense and with OSE's rules for receipts and invoices, screens the payee against the sanctions lists through OpenSanctions, and posts the result to `SLACK_PAYMENTS_CHANNEL`, with links to the expense and its documents. A possible sanctions match comes first in the message, with the listed entry to compare, and a payee who could not be screened never gets a green message. The screen sends the payee's legal name alone, or the display name when no legal name is set, and the message then says so. When the model recognises an Apple device, the message carries its serial number and order number, as the model read them, with links to Apple's two lookup pages, where a person sees the product behind the one and the order behind the other. Apple offers no interface for a program, so such an expense never gets a green message. Every message carries the Mark as paid and Request changes buttons, which apply 6 answers. A message also says why an expense cannot be paid yet, which does not change the verdict. The documents of a grant are linked but never read. It keeps a row for each message in `ose_payment_checks`. The workflow drafts the text for Request changes from fixed rules, not with a model. It is advisory: a person decides on every payment, on Open Collective. n8n saves no data of its runs. |
| `ops — alert Slack when any apply workflow fails` | `ops-alert-on-failure.json` | An unhandled error in any other workflow, through its `Error Workflow` setting | Posts the workflow that failed, the node that threw, and the error text to `SLACK_CHANNEL`, with the workflow's id and the execution's id. It posts no link, because the editor is private. It sits outside the pipeline, so it holds no application state. |
| `ops — weekly digest of open applications in Slack` | `ops-weekly-digest.json` | `DIGEST_CRON`, Mondays, Wednesdays, and Fridays at 09:00 | Posts one message to `SLACK_CHANNEL` listing every application not yet approved, rejected, or resigned. The list is grouped by who has the next move: OSE, the applicant, or the pipeline itself. A submitted application whose admins still lack a legal name has its own group until the final call, with how many are missing and the last reminder. Each line says how long the application has waited and links to its thread. A line for an application that has waited on OSE longer than `DIGEST_STALE_DAYS` is marked, and so is one waiting on a possible sanctions match nobody marked or on a sanctions screen that keeps failing. When nothing is open, it posts nothing. It reads the table and changes nothing. |

One application flows through the workflows in this order:

```mermaid
flowchart TD
    START(["Applicant applies to OSE<br>on Open Collective"])
    START -->|"webhook"| A1a["apply 1a — intake<br>creates the application row"]
    A1b["apply 1b — catch-up<br>asks the Open Collective API for anything<br>the webhook missed"]
    A1a --> A2["apply 2 — AI review<br>writes the advisory verdict"]
    A1b --> A2
    A2 --> A3["apply 3 — follow-up<br>emails the form invitation<br>(reminds and escalates if it stays quiet)"]
    A3 --> A4["apply 4 — application form<br>the applicant answers,<br>their answers go to the Slack thread"]
    A4 --> A5s["apply 5 — application summary<br>reads the answers and the README,<br>summarizes them in the thread"]
    A5s --> LN["apply 3 — legal names<br>checks every admin's legal name,<br>reminds the applicant, then a final call"]
    LN --> HUMAN(["A human approves or rejects<br>with the buttons in the<br>Slack thread (apply 6),<br>Approve waits for the legal names"])
    A5s --> GONE(["Or the Collective moves<br>to another fiscal host,<br>or is deleted"])
    HUMAN --> A5["apply 1a or 1b, decision branch<br>records the outcome"]
    GONE --> A5
    A5 -->|"approved, rejected"| END(["Applicant receives<br>the closing email"])
    A5 -->|"resigned, or decided<br>before the invitation"| MARK(["Thread is marked,<br>no email is sent"])
```

An application moves through in one pass. Whichever intake creates the row
starts the AI review as soon as the row has its Slack thread anchor. The
review starts the follow-up as soon as it has written the verdict. The
invitation is the one stage that waits on purpose. apply 3 holds it until the
application is `INVITE_AFTER_MINUTES` old, `5` when unset, so a decision made
straight after applying lands first. The call from apply 2 always arrives
inside that wait, so apply 3's own schedule, `FOLLOWUP_CRON`, sends the
invitation. That schedule runs every five minutes, not hourly like the other
sweeps, so an applicant gets the form five to ten minutes after applying.

The schedules make the direct hand-offs safe. Every stage keeps the cron it always had
and still selects the rows its own stage owns. A hand-off that never lands
costs one sweep interval and nothing more. No stage waits for the stage it
started, and a hand-off that fails is not an error for the caller.

Sweeps that land together are also why every stage claims its row before
working on it. Three schedules on one cron means three runs over the same rows
at the same moment, which is how one application got two summaries in its
thread. A stage now stamps its claim column with a conditional update that only
one run can win, and the runs that lose skip the row in silence. See "The claim
columns" in [`docs/data-tables.md`](docs/data-tables.md).

`apply 1b — catch-up` exists because Open Collective delivers each
webhook event only once. If the server is unreachable at that moment, the
event is lost, and without the catch-up the application never enters the
pipeline. The catch-up asks the Open Collective API for pending applications.
It also asks for the current status of every application still open in the
data table, and processes anything the webhook missed. A lost event then means
the applicant hears from OSE one sweep later, not never.

A catch-up that fails, such as on an Open Collective outage, does not wait for
the next hourly run. A second schedule ticks every five minutes, at 5 to 55
past the hour, and runs the sweep only when no sweep has succeeded within the
last hour. The workflow remembers the last success in its static data. `Mark
the sweep finished` records it, and it is the lowest branch: n8n runs sibling
branches top to bottom, so it runs only after everything above it worked. Keep
it the lowest when you add a branch. A run n8n kills partway, on a restart,
records nothing, so it is retried like a failed one.
`automation/test/sweep-retry.py` runs the three nodes in the production image
and fails if the order or the saved state breaks. A failing run gives up on
Open Collective after its retries, about two minutes at most, so it ends
before the next tick. The retry assumes the hourly `SWEEP_CRON` of production.
With a shorter testing value, both schedules can start a sweep in the same
minute while a failure is open.

When an email does not go out, such as to an address the mail server refuses,
`apply 1b` and `apply 3` still send and record every other email of the run. The
run then fails, and the alert names the Collective whose email is missing. That
email stays due, so each run that finds it due tries again and fails until it goes
out. Two kinds stop earlier: a form reminder when the application is escalated, and
a legal name reminder at the final call.

Caddy's access log of `/webhook/*` shows whether a missed event ever reached
the box. See "Day to day" in [`infra/README.md`](infra/README.md).

## Checking the exports

[`scripts/check-workflows.py`](scripts/check-workflows.py) reads the exports in
`automation/n8n/` and enforces some of the invariants in `AGENTS.md`. Each
check exists because its defect reached main at least once, and the list is
kept short on purpose. A check that flags style rather than breakage gets
switched off, and the real checks get switched off with it.

1. No node is disabled. An export taken while nodes were switched off for a
   test is not the record of truth.
2. No expression is truncated. n8n ends a `{{ }}` expression at the first
   `}}`, so a nested object literal has to space its closing braces as `} }`.
   Inside a `{{ }}` segment, more `{` than `}` means the rest of the
   expression was swallowed. `validate_workflow` does not catch this.
3. Every applicant-facing email is gated. The node feeding each email send
   must be a Code node that reads `DRY_RUN`.
4. Form answers reach the reviewer. Every key of the `responses` object
   built by `Record submission` must appear in each of the following label
   lists:
   - `Render submission thread reply`
   - `Render summary request`
   - `Choose the pending application`, which saves the answers on Open
     Collective

   A key missing from a label list is dropped in silence, so an answer the applicant
   gave never reaches the people deciding. `form_feedback` is the exception,
   because it asks about the form and not about the application. The Slack
   list carries it so that a person reads it. The summary list is checked
   for its absence, because that list is a model prompt.
5. The data table is referenced the same way everywhere. Every data table
   node points at `ose_applications` in name mode.
6. Every workflow pins its timezone. A workflow with no timezone in its
   settings inherits `GENERIC_TIMEZONE` and drifts away from the others when
   that changes.
7. The form's labels still match what reads them. n8n keys an answer on the
   field's label, so rewording a label or a dropdown option in the editor
   breaks three things without an error. An expression reading
   `$('Form page N').item.json['label']` returns `undefined`. A Switch
   comparing an answer to an option string stops matching, and every applicant
   takes the fallback branch, so a community gets asked the project questions.
   The prefill link the apply 3 emails build stops filling the field, and the
   form still loads, but empty.
8. Every variable a workflow reads reaches n8n. A `$env` read must name a
   variable that `infra/docker-compose.yml` passes to the n8n container and
   `.env.example` documents. A variable the compose file does not pass is
   absent inside n8n, and the expression reads `undefined` with no
   error. A `$env` use the check cannot name, such as destructuring, fails too,
   so read each variable as `$env.NAME`.
9. No email address reaches a model. Every HTTP node that calls a model
   is traced back to the Code node that builds its request. There, each user
   message must be exactly one `redactAddresses(...)` call, and the helper must
   match the copy in the other node. The node must not name an address column
   or read the row whole. The address columns are `contact_email`,
   `applicant_email`, both `alternative_admin_*` columns, `oc_admins`, and
   `admin_countries`. [`test/model-input-redaction.mjs`](test/model-input-redaction.mjs)
   runs both nodes on text full of addresses and checks that none comes out.
   It also checks that the summary request gives the model today's date and the
   date the form was submitted, because a model does not know what day it is.
10. The email copy in git is what goes out. Every `Subject: ` template in a
   Code node that feeds an email send must equal a file in `emails/`, and every
   file there must be sent by such a node. Editing only one of the two fails.
   So does a template the check cannot read, such as one with a backtick in it
   or a subject line joined on with `+`.

The check needs no arguments, no dependencies, no network, and no API key, and
it never touches the live instance. Run it from the repository root:

```bash
python3 automation/scripts/check-workflows.py
```

It prints one line per problem, naming the export, the node, and what is wrong.
It exits non-zero if anything failed. `--help` lists the checks. Pass a path
to check a single export or a directory of them.

[`.github/workflows/check-workflows.yml`](../.github/workflows/check-workflows.yml)
runs the same command on every pull request and on pushes to main. A workflow is
changed in its export, and the merge deploys it. `scripts/export-workflows.py` reads
the live versions back, which shows whether the instance runs what was merged.

## Loading the exports on a real n8n

`check-workflows.py` reads the exports as files. It cannot say whether n8n
accepts them. The defect it misses is a node type, or a `typeVersion`, that the
n8n version in `infra/docker-compose.yml` does not have. An export like that
passes every file check, then opens in the editor as an unresolved node with
its parameters gone.

[`test/n8n-import-check.sh`](test/n8n-import-check.sh) boots that n8n version in
Docker and imports every export into it. It needs Docker, `python3`, and
`curl`. It runs `scripts/check-workflows.py` first, so one command covers
both.

Run it from the repository root:

```bash
automation/test/n8n-import-check.sh
```

It fails on any of the following:

- An export n8n rejects.
- A node type the build does not register.
- A `typeVersion` the node does not offer.
- A workflow that the import reported as successful, but that `n8n list:workflow` does not show afterwards.

Each file goes in on its own, so the message names the file.

The image tag comes from [`infra/docker-compose.yml`](infra/docker-compose.yml)
at run time, so the check and the deployment cannot drift.

The container is new every run and holds no credential. The script removes it
on exit. The check never reaches automation.opensourceeurope.org and it
activates nothing. It proves the exports load, but it does not run a workflow,
because that needs credentials and live Open Collective data.

[`.github/workflows/check-n8n-import.yml`](../.github/workflows/check-n8n-import.yml)
runs the same command on every pull request and on pushes to main.

## Previewing form pages

[`scripts/form-preview.py`](scripts/form-preview.py) screenshots pages of the
application form as an applicant sees them. The form is rendered in the
browser, and n8n filters its custom HTML and CSS. As a result, neither the export nor a
fetch of the live form shows what an applicant gets. The script starts the n8n
image production runs in a throwaway container and imports one preview workflow
per page. It takes each screenshot from a headless browser in a second
container.

A page that reads other nodes by name, such as `Form page 6`, gets a stub node
of that name returning sample data from
[`test/fixtures/form-preview.json`](test/fixtures/form-preview.json). That data
is invented, and stays invented because this repository is public.

The following commands preview one page, or every page of an edited export:

```bash
python3 automation/scripts/form-preview.py --page "Form page 5" --out /tmp/form-preview
python3 automation/scripts/form-preview.py --export /path/to/edited.json --all
```

Each run also writes the text of each page to a `.txt` file beside its PNG. It
writes an `index.html` into `--out` that shows every PNG there.
`--serve 8765` serves it on `127.0.0.1:8765` after the run, and `--serve-only`
serves an existing folder without a new run.

It needs Docker and a network, and it never touches the live instance. The
start page, `Form page 1`, cannot be previewed this way.

## Previewing Slack messages and emails

[`scripts/message-preview.py`](scripts/message-preview.py) shows the Slack
messages and emails the workflows send. Each one is built by a Code node, so the
export holds the code and not the message. The script runs every node that feeds
a Slack post or an email send in the n8n image production runs. Stand-in
upstream nodes return the invented rows in
[`test/fixtures/message-preview.json`](test/fixtures/message-preview.json), and
the script sends nothing.

The following commands render the changed messages, or every message:

```bash
python3 automation/scripts/message-preview.py --out /tmp/message-preview
python3 automation/scripts/message-preview.py --all --out /tmp/message-preview
```

With no node named, it renders the messages whose node the branch changed,
before and after, with before taken from where the branch left `origin/main`. It
writes an `index.html`. An email shows the subject and body the applicant gets,
rendered as if `DRY_RUN` were `false`, which is safe because nothing after the
render node runs. A Slack message shows its raw text and a link that opens it in
Slack's Block Kit Builder. Builder renders it the way Slack does for anyone
signed in to Slack. A message whose render node also returns `blocks`, such as
the Approve and Reject buttons, opens in Builder with those blocks, so the
buttons show too. The same links, one per Slack message, go into
`builder-links.txt` beside the page, and the previews themselves into
`messages.json`, which the review page below draws. CI renders every message
with `--all`, so a new one needs a fixture entry in the same pull request. It
needs Docker.

## Review the messages and form of a branch on one page

[`scripts/review-preview.py`](scripts/review-preview.py) shows on one page what a
branch changes in the text that the pipeline sends to people. The page shows the
following items before and after the change:

- Slack messages
- Emails
- Form pages

The script runs `message-preview.py` and `form-preview.py` for what the branch
changed. Then it serves the result on 127.0.0.1 only:

```bash
python3 automation/scripts/review-preview.py --out /tmp/review-preview --serve 8777
```

It needs Docker, like the two scripts it runs. It compares with your local
`origin/main`, so run `git fetch origin` first.

A sidebar lists every item by group. A colored dot gives the status of each
item, such as new, changed, or failed. The page shows one item at a time. Move
with **Previous** and **Next**, or with the `j` and `k` keys. A reviewed mark
stays in the browser until a later run changes the item.

The page draws a Slack message from the blocks that Slack shows. It shows an
email as the applicant reads it, and a form page as a screenshot. The page marks
the changes as follows:

- In a message, an email, or the text of a form page, green marks added words
  and red marks removed words.
- On a form screenshot, colored bands show the parts that changed.
- Under a card, a note names any changed field that the card does not draw.

Each Slack card keeps its Block Kit Builder link for the exact Slack picture. A
changed node often renders some messages that did not change. The page hides
them behind a button that shows them.

## Testing the admin nodes

[`test/admin-details.py`](test/admin-details.py) runs the nodes that carry a
Collective's admins through the pipeline, inside the n8n image production runs.
The nodes are `Extract new applications` in intake,
`Render admin details thread reply` in apply 2, `Collect admin countries` and
`Render submission thread reply` in the form, and `Render summary request` in
apply 5. The test reads every node out of the exports. The form's admin page
builds its labels from the row, so a typo in one label is invisible to
`check-workflows.py`, and this test is what catches it. It also checks that
admin names and countries never reach the summary model's request, and that
Slack escapes what admins wrote on their profiles.

Run it with the following command:

```bash
python3 automation/test/admin-details.py
```

It needs Docker and no network beyond pulling the image. CI runs it after the
import check.

## Testing the Slack decision path

[`test/slack-decision.py`](test/slack-decision.py) runs apply 6's Confirm path,
from `Won the claim?` to `Pending on Open Collective?`, inside the n8n image
production runs. It takes the committed nodes, their positions, and the
connections between them out of the export, and swaps each node that calls Open
Collective or the data table for a stand-in of the same name. Which items reach
a node, and what `$('Some node').first()` returns, depend on that wiring and on
n8n's execution order, which no static check sees. A node wired to both
outputs of another reads the branch that connects them directly unless it names
one, so it can get an empty error branch where the answer was meant. The cases cover a rejection, an approval with and
without every legal name, the final call override, and the failed lookups.

Run it with the following command:

```bash
python3 automation/test/slack-decision.py
```

It needs Docker. CI runs it after the admin nodes test.

[`test/public-webhooks.py`](test/public-webhooks.py) sends real, forged, stale,
oversized and malformed requests at Open Collective's and Slack's webhooks, through the real
Caddy into a real n8n. It fails when a request without the key or a valid
signature gets an answer, when a malformed one fails a run, which would post an
alert to Slack, or when the form's second page is linked away from the applicant
hostname:

```bash
python3 automation/test/public-webhooks.py
```

It needs Docker. CI runs it after the Slack decision path test.

## Testing the sanctions screening

[`test/sanctions-screening.py`](test/sanctions-screening.py) runs apply 3b's
nodes and apply 6's sanctions nodes inside the n8n image production runs, with
stand-ins for Open Collective, OpenSanctions, and the data table. It checks
that only the legal name is sent, how each answer is read, a real OpenSanctions
answer included, which applications are due, the Approve gate on the click and
on Confirm, and the Not the same person dialog.

Run it with the following command:

```bash
python3 automation/test/sanctions-screening.py
```

It needs Docker. CI runs it after the Slack decision path test.

## Testing the payment check

[`test/payment-check.mjs`](test/payment-check.mjs) runs the Code nodes of the
payments workflows on made-up expenses. It checks the rules, the Slack links, and
that no text from a document reaches Slack:

```bash
node automation/test/payment-check.mjs
```

[`test/payment-decision.py`](test/payment-decision.py) runs apply 6's Mark as paid and
Request changes nodes inside the n8n image production runs, with stand-ins for
Slack, Open Collective, and the data table. It needs Docker:

```bash
python3 automation/test/payment-decision.py
```

[`test/payment-reader.py`](test/payment-reader.py) runs a whole morning in the same image,
from no server to a deleted one, with one local program in place of Scaleway, Open
Collective, and Slack. It also checks that n8n keeps nothing of the runs.
[`test/read-one.py`](test/read-one.py) opens real PDF, photo, and HEIC files in the
container the GPU server uses. Both need Docker:

```bash
python3 automation/test/payment-reader.py
python3 automation/test/read-one.py
```

After a change in [`gpu-reader/`](gpu-reader/), copy the files into `payments 2`:

```bash
python3 automation/scripts/embed-gpu-reader.py
```

## Testing the README fetch

[`test/readme-fetch.py`](test/readme-fetch.py) runs the two README nodes of
apply 5, `Choose the repository URL` and `Fetch the README`, inside a real n8n
Code node sandbox and checks what they bring back.

The test needs that sandbox. A Code node has no `URL` global, so `new URL()`
throws a `ReferenceError` there, while the same line parses correctly under
plain `node`. The parser caught that error together with a malformed URL and
refused the repository either way. No README was ever fetched, and nothing
failed anywhere to say so. Only a test that runs the code where n8n runs it
sees that.

It reads both node bodies out of `n8n/summary.json` rather than keeping a copy,
so it tests what is committed and cannot drift from it. Some fixtures reach
GitHub, GitLab, and Codeberg over the network on purpose. A candidate URL that
no longer matches a repository host's API is the other half of what this test
catches. The rest must come back empty. Most of those are refusals: `http`, a
port, a userinfo prefix, an IP literal, `localhost`, a `.local` and an
`.internal` name, an encoded slash, and a `..` segment. Others name no
repository at all: an owner with no repository after it, an empty answer set,
and answers that are not JSON. The last is a community whose link is a website
rather than a repository, which is followed no further.

Run it with the following command:

```bash
python3 automation/test/readme-fetch.py
```

It needs Docker and a network, and it never touches the live instance. It prints
one line per case and exits non-zero if any case failed. CI does not run it,
because each run calls three repository hosts.

[`test/licence-check.py`](test/licence-check.py) does the same for the license
check. It runs `Check the licence against the OSI and Open Definition lists` and
`Render summary request` in the same kind of container, against the live lists
at opensource.org and opendefinition.org. It checks what each license answer
matched, and the line the model is shown. It does so for the form answer and
for the license the repository host reported. A changed API turns every answer
into "the list could not be read", and this test is where that shows.

The two lists mark approval differently. The OSI list's own `approved` field is
not used. It reads `false` for MIT and Apache-2.0. The node therefore treats
being on the list as being approved. That matches how the API behaves: a license
OSI never approved returns "License not found". The Open Definition list carries rejected
licenses too, CC BY-NC among them. On that list, an entry therefore counts only when its
`od_conformance` reads `approved`.

Run it with the following command:

```bash
python3 automation/test/licence-check.py
```

## Configuration

[`.env.example`](.env.example) documents every variable, with its production
default and the value to use while testing. Copy it to `.env`, fill it in,
and keep it gitignored. The repository `.gitignore` already excludes `.env`.

SMTP, Slack, and Open Collective credentials are deliberately not in there.
They live in n8n's own credential store, referenced by name from the nodes,
so they are never in a file and never in git. The runbook covers generating
and storing
[the Open Collective token](infra/README.md#the-open-collective-host-admin-credential),
[the Slack bot token](infra/README.md#the-slack-credential), and
[the SMTP relay](infra/README.md#the-smtp-credential).

### Providing the n8n API key to Claude Code

The repository enables the `n8n-skills` Claude Code plugin. Its MCP server
configuration passes `N8N_API_URL` and `N8N_API_KEY` to the n8n MCP server
as `${N8N_API_URL}` and `${N8N_API_KEY}`. Claude Code expands those from
the environment of its own process when it launches the server. Without
them the server still starts and offers the read-only node and documentation
tools, but not the `n8n_*` workflow management tools.

An `env` block in a settings file does not work for this. Values from
`.claude/settings.local.json` reach the Bash tool and hooks, but not the
launch of the MCP server. The server then receives the literal text
`${N8N_API_URL}`, fails its URL check, and hides the management tools. Reading
the environment of the running server process confirmed this failure.

Export both variables in the shell that Claude Code starts from instead. Keep
the key itself in a mode-600 file and read it from there. The following
commands create that file:

```bash
# once: create the empty file with the right permissions (both commands are silent)
touch ~/.n8n-api-key && chmod 600 ~/.n8n-api-key
# paste the key from the n8n UI (Settings, n8n API) as one line, no quotes:
nano ~/.n8n-api-key
# check the length, not the content: expect the key length plus one for the newline
wc -c ~/.n8n-api-key
```

Then add two lines to `~/.zprofile`, the file every login shell reads on
macOS, so the shell startup file holds no secret:

```bash
printf '\nexport N8N_API_URL="http://localhost:5678"\nexport N8N_API_KEY="$(cat ~/.n8n-api-key 2>/dev/null)"\n' >> ~/.zprofile && tail -3 ~/.zprofile
```

The `tail` shows the two lines as written. They name the file, not the key.

Then quit and restart the client. The terminal `claude` picks the values up
from the shell it runs in. The VS Code extension gets them because VS Code
runs a login shell at startup to collect the environment. For that reason, quit VS Code
itself fully and reopen it, not only the window.

Confirm by effect: in the new session, ask Claude Code to run the n8n
`n8n_health_check` tool. If it reports the tool does not exist, the
variables did not reach the server. `claude mcp list` in a terminal shows
the same thing as a `Missing environment variable` warning next to the
server.

The URL is your end of the SSH tunnel, because the internet cannot reach the API.
The tools work while [the tunnel](infra/README.md#opening-the-editor) is open, and
report a refused connection while it is not. The key grants create,
modify, and execute on an instance that sends applicant email. Treat it like
the other secrets in this repository, and revoke it in the n8n UI when the
workflows no longer need programmatic changes.

### Testing safely

`DRY_RUN` protects real applicants during any test, and it fails safe. Every
email node is fed by a render step that reads `DRY_RUN`. Applicant email is
suppressed unless the variable is explicitly and exactly `false`, after
trimming and lowercasing. A suppressed message goes to `DRY_RUN_RECIPIENT`
instead, with the intended recipient named in the subject, and the row is
marked `dry_run`. Unset, empty, `1`, `yes`, and `true ` with a trailing space
all suppress. As a result, a dropped or mistyped line in `.env` cannot quietly start
mailing real applicants. Going live is the deliberate act of writing
`DRY_RUN=false`.

Slack is not redirected. Its messages are internal, and they carry no applicant
address. A rehearsal is only worth watching if its thread is the thread a
reviewer would really see. Slack messages therefore post to `SLACK_CHANNEL` in a dry
run as well, and payment checks to `SLACK_PAYMENTS_CHANNEL`. `DRY_RUN` does not hold back Request
changes on a payment check: it changes the real expense, and Open Collective emails the
submitter.

`DRY_RUN` is not a control on state. A test run still advances real rows, so
an application marked `form_invited` during a test never receives a real
invitation afterwards. Clear the timestamps of any row a test touched, or
delete the row.

Timers fire only when apply 3 runs, on `FOLLOWUP_CRON`. A threshold shorter
than that interval still waits for the next run. Shorten `FOLLOWUP_CRON`
together with the thresholds, or click Execute on apply 3 in the n8n UI.

## Checking the pull request description

[`.github/scripts/check-pr-body.py`](../.github/scripts/check-pr-body.py) fails a
pull request whose description is missing or over 350 prose words. It runs on
edit as well as open, so a shorter description clears it without a new push.

It counts prose only. Fenced code blocks, tables, headings, URLs, and the AI
disclosure line are all excluded. Putting detail into a table or a code block
therefore costs nothing, and is the intended way to keep a long change readable.
The limit was calibrated against every description in this repository. It
passes the ones that were useful and fails the three that sprawled.

Run it locally with the body in a file:

```bash
python3 .github/scripts/check-pr-body.py my-description.md
```

## Payout countries

Reviewers need to know early whether OSE can pay an applicant's admins and
payees where they live. This section explains where that knowledge is kept,
where it comes from, how it stays current, and how the pipeline uses it.

### Where the list lives

| File | What it is |
|---|---|
| [`data/payout-countries.yaml`](data/payout-countries.yaml) | The list. Country by country, each payout route (Wise, PayPal, a manual transfer from OSE's bank) with a status, its evidence and a date. People edit this file, and its header explains every field |
| [`data/payout-countries.json`](data/payout-countries.json) | A generated copy that apply 5 reads from `main` on GitHub. Never edit it by hand |
| [`data/countries.json`](data/countries.json) | The countries the application form offers, with the names the YAML must use |

A merged change to the list reaches the next application without any workflow
change. The file also names each route and the label reviewers read in Slack,
so a new route needs no workflow change either.

### How we know where money can go

Each route of a country carries its evidence:

- **Confirmed.** OSE knows the route works there, with the date it was
  checked.
- **A public source.** A page that says it, with a link, such as a Wise help
  page.
- **Untried.** A way OSE could pay that nobody has tried or confirmed, such as
  PayPal or a bank transfer to a country Wise refuses. Its status is always
  unknown, and its note gives its conditions or cost.

The Slack message groups each country's routes by what they mean: works, works
with limits, works by hand, may work but OSE has not tried it, and does not
work. A country where every route is blocked or untried is a payout problem.
The message names those countries first and asks the reviewer to tell the
applicant before deciding. Wise refuses OSE in India, because OSE is a
non-profit, and in Bangladesh, because a payout from OSE is a business transfer.

The list holds only countries with something to tell reviewers: a route that
does not simply work, or a risk list. A country that is not listed shows in
Slack in green, as having no payout problem we know of, and the check refuses a
country whose every route works. Nothing with any doubt is green. A country on
a risk list, or with a working route beside one that is limited, untried or
blocked, shows in yellow. The colour only helps reviewers read the message. It
is not a verdict, and only a payout problem reaches an applicant.

Countries on the FATF or EU risk lists carry tags for reviewers. A tag never
becomes a verdict or a message to an applicant on its own. Sanctions are not in
this list. "Sanctions screening" below covers the admins of each applicant.

### Sources

| Source | What it tells us | How it is read |
|---|---|---|
| [Wise: countries it does not serve](https://wise.com/help/articles/2978049/which-countries-can-i-send-to) | Countries Wise refuses outright | A full browser on a virtual screen, [`read-wise-pages.py`](scripts/read-wise-pages.py), because Wise refuses plain requests from GitHub's runners |
| Other Wise help pages the YAML cites, such as the India and Bangladesh guides | Restrictions on one country | The same browser, then the pipeline's model says whether the page still supports the YAML's note, quoting the page. A quote the page does not hold counts as not checked |
| EU list of high-risk third countries, Delegated Regulation 2016/1675 as amended | The `eu-high-risk` tag | The Publications Office's own copy of the latest consolidated text |
| FATF lists, grey (increased monitoring) and black (call for action) | The `fatf-monitoring` and `fatf-call-for-action` tags | The FATF's own pages, read from the Internet Archive's copy, because the FATF site answers scripts with a Cloudflare challenge that the check never tries to get past. HM Treasury's advisory notice on GOV.UK, which repeats both lists after each FATF plenary, is read too. Only the notice changes the list, and a person decides what the archived page alone shows or where the two disagree. The YAML links the archive's newest copy, which anyone can open. The countries come from the page's headings and bold names, since its country field also names countries just removed |
| OSE's maintainers | Confirmed evidence | A person, in a pull request |

Wikipedia is never used. In December 2026 its FATF lists were wrong in both
directions.

### How often it is checked

[`check-payout-sources.yml`](../.github/workflows/check-payout-sources.yml)
runs every Monday and compares the list with every public source above. It can
also be started by hand from the Actions tab. Nothing reaches `main` without a
person.

- **What it can fix safely, it fixes in one pull request** from the branch
  `automation/payout-list-sync`. That covers Wise's unsupported countries and
  the EU and FATF tags. The pull request also moves the source's `checked` date
  and `reviewed_at`, since merging is a person reviewing the change against the
  linked sources. The edits go through
  [`payout_list_edit.py`](scripts/payout_list_edit.py), which changes only
  countries written on one line and never a country Wise would stop serving
  while the list gives it another route. A country the list leaves out has no
  route listed, so when Wise stops serving it, the pull request marks it as a
  payout problem. Its reviewer adds any other way OSE pays there before
  merging. An edit that leaves a country with nothing to say, no tag and only
  working routes, removes its line.
- **Everything else goes into one open issue**, "Payout countries differ from
  their sources". That covers anything a model judged, a source that could not
  be read, a country the editor will not touch, a FATF list on which the
  archived page and HM Treasury's notice disagree or that only the archived
  page shows yet, a source that looks misread because it names far fewer
  countries than before, and a new FATF plenary that
  neither has caught up with within a month.
- **Every report ends with what was read**: each source, its date, and how many
  countries the check recognised in it, or that it could not be used. It is in the run summary
  even when nothing differs. An Internet Archive copy that does not exist yet
  is shown there and is not a difference, because that is usual for a few days
  after a FATF plenary.
- The workflow closes the pull request and the issue itself once nothing
  differs.
- The Slack message warns reviewers when the list has not been reviewed for 120
  days.

The workflow keeps no long-lived write key. The job that reads outside pages
may only read the repository. A second job, which runs no outside code,
regenerates the JSON, runs the list's check and tests, and opens the pull
request with the workflow's own token, which expires with the job. A pull
request opened that way starts no other checks until someone pushes to it or
closes and reopens it. The repository setting "Allow GitHub Actions to create
and approve pull requests" must stay on.

The model calls use the repository secret `AI_API_KEY`. That key is not the
box's. It belongs to its own Scaleway IAM application,
`github-payout-sources-check`, whose one policy grants
`GenerativeApisModelAccess` in the pipeline's project, so a leak exposes model
calls and nothing else. To replace it, delete the application's old key, create
a new one, and run `gh secret set AI_API_KEY`, which asks for the value. Without
the secret the issue lists those pages as not checked.

Run the comparison locally, without changing anything:

```bash
python3 automation/scripts/check-payout-sources.py
```

### How the pipeline uses it

apply 5 posts a payout country check in each application's Slack thread. It is
advisory and tells the applicant nothing.

- Each admin's country comes from a dropdown on the form's admin page and is
  matched exactly. "Other or not sure" shows as unknown. When Open Collective
  listed no admins, the form asks one free-text question instead. Those
  answers name people, so no model reads them, and the check asks a person to
  read them in the submission reply.
- The payee countries are free text. A model reads the country codes out of
  the answer, only that answer, through `redactAddresses`. A code that is not a
  country the form knows, or an answer the model cannot read, shows as
  unknown, never as payable. A real country the list leaves out shows as having
  no payout problem we know of. A model call that fails, or a list that cannot
  be read, posts nothing, and a later sweep tries again. The prompt is
  [`prompts/payee-countries.system.md`](prompts/payee-countries.system.md).
- Only forms submitted since the admin dropdowns shipped get a check.

### Changing the list by hand

When a country changes, such as Wise paying India again, edit the YAML in a pull
request. Change the route, give its evidence and date, and move `reviewed_at`.
Then regenerate the JSON and commit both:

```bash
python3 automation/scripts/check-payout-countries.py --write
```

[`scripts/check-payout-countries.py`](scripts/check-payout-countries.py) checks
the file on every pull request, from
[`.github/workflows/check-payout-countries.yml`](../.github/workflows/check-payout-countries.yml).
It refuses, among other things:

- An unquoted `NO`, which YAML reads as false.
- A repeated country.
- A number YAML would misread, such as `010`.
- A public-source entry without a link.
- A date later than `reviewed_at`.
- A `payout-countries.json` not regenerated after a YAML change.
- A form whose country lists differ from `countries.json`.

It needs PyYAML, `python3-yaml` on Debian and Ubuntu:

```bash
python3 automation/scripts/check-payout-countries.py
python3 -B automation/test/check-payout-countries.py
python3 -B automation/test/check-payout-sources.py
```

## Sanctions screening

OSE does not approve a Collective whose admin is on a sanctions list. apply 3b
screens every admin against all sanctions lists that OpenSanctions collects,
and apply 6 blocks the Slack Approve button until each admin is clear or
each possible match has been looked at by a person. It is a check before an
approval and does nothing else. Payees are covered by country, in "Payout countries".

### What is screened

- Every admin of the Collective as Open Collective lists them when the screen
  runs, so an admin who joins later is screened too. A second admin or other
  admins named only on the form are screened once they join on Open
  Collective.
- Each admin's legal name, read on the admin's own account, sent as a person or,
  for an organisation, as a legal entity. Nothing else is sent: no slug, no
  address, no other answer, and no country. The applicant picks the country on
  the form, and OpenSanctions lowers the score of a listing in another country,
  so a country could only hide a match.
- The request goes to OpenSanctions' matching API for its `sanctions`
  collection, by POST, so no name lands in a URL. A result that reaches the
  score threshold in the request is a possible match. `check-workflows.py`
  check 12 fails any change that sends more.

### When it runs

apply 3b runs every ten minutes. It takes an application waiting for a
decision once apply 3 has found a legal name for every admin, since Approve
waits for that anyway, and an escalated application without waiting. It reads
the admins on Open Collective at most every `SANCTIONS_CHECK_MINUTES` and
screens only when an admin or a legal name changed since the last screen. Each
screen costs one OpenSanctions credit per admin. The `opensanctions-api`
credential holds the key, as "The OpenSanctions credential" in
[`infra/README.md`](infra/README.md) describes.

Confirm in apply 6 screens the admins once more, as Open Collective lists them
at that moment, before it asks Open Collective to approve. A match that only
this screen found makes apply 3b screen again on its next run and post it in
the thread, so it can be marked like any other.

### What reviewers see

apply 3b replies in the application's thread when the result changes:

- Every admin is clear, so sanctions no longer block Approve.
- A possible match names the admin by public name and links the listed entry
  on OpenSanctions with its score. The legal name never reaches Slack. A
  reviewer compares the two on Open Collective, where OSE's admins see the legal
  name, and on the OpenSanctions page, which shows the entry's dates of birth,
  nationality and sources. The reply carries a Not the same person button.
- A screen that failed runs again on its own and keeps Approve blocked.
- On an escalated application, the reply says when an admin has no legal name.
  On any other application apply 3's legal name replies already say so.

Not the same person opens a dialog listing the open matches and asks for a
reason. Anyone in `SLACK_DECIDERS` may mark a match, the same people who may
approve. The mark holds only for that admin, that listed entry, and that legal
name, so an edited name or a new listing needs a new look. The thread shows who
marked what and why.

If it is the same person, do not approve. Talk to a lawyer before rejecting or
telling the applicant anything. Nothing in the pipeline rejects, decides, or
emails anyone because of a match.

### What it does not cover

- A host admin can still approve on the Open Collective dashboard. The gate
  binds the Slack buttons only. A dashboard approval whose screen was not clear
  gets an alarm in the decision reply, so a person checks it at once.
- People the Collective pays are not screened by name. Their countries are
  checked in "Payout countries".
- The weekly digest flags an application waiting on a possible match or on a
  screen that keeps failing.

## Email templates

Files in `automation/emails/` are plain text email templates, one file per
message. The first line is `Subject: ` followed by the subject. After a blank
line, the rest of the file is the body.

Subject and body support `{{ placeholder }}` interpolation. The available
placeholders are `collective_name`, `collective_url`, `org_name`, `form_url`,
`ai_applicant_message`, `one_admin_note`, `legal_name_note`, and `admin_list`.
`ai_applicant_message` arrives already quoted, each line prefixed with `> `, so
an applicant can see where OSE's words stop and the automated read begins.
`one_admin_note` and `legal_name_note` are the placeholders that may be empty,
and an empty one's line goes with it. The invitations fill `one_admin_note`
when the Collective has a single admin, saying a second admin is needed before
an admin invoices paid work. They fill `legal_name_note` with a request that
names the admins who have no legal name on Open Collective.
`legal-name-reminder.md`, which apply 3 sends after the form while an admin
still lacks a legal name, fills `admin_list` with those admins' public names,
one per line, each with a link to that admin's own Open Collective settings
page. See "Filling the
email and prompt templates" in [`docs/data-tables.md`](docs/data-tables.md) for
where each value comes from.

Which invitation an applicant receives depends on the verdict, and the mapping
is not one template per verdict:

| Verdict | Template | Carries the AI note |
|---|---|---|
| `fits` | `step2-invite.md` | no |
| `wrong_host` | `advised-wrong-host.md` | yes |
| `not_open_source` | `advised-not-open-source.md` | yes |
| `unclear` | `advised-unclear.md` | yes |

A `fits` verdict still
produces an `ai_applicant_message`, but nothing sends it. That template exists
to get the applicant to the form without a machine's opinion in the way.

While the form is missing, apply 3 sends `reminder.md` first, or
`reminder-started.md` when the applicant submitted at least one page but never
the last one. Every later reminder is `reminder-again.md`. An applicant who
submitted a page within the last day is still at work, so no reminder or
escalation goes out until a day has passed since the row last changed. Reminders
go to the address the invitation went to, not to the contact address from an
unfinished form, which nobody has confirmed. The closing email and a question from
Slack follow the same rule, and use the contact address once the form is submitted.

The closing email follows the decision on Open Collective. Open Collective
reports every rejection the same way, so the row sets which rejection email the
applicant reads:

| Decision | Row | Template |
|---|---|---|
| approved or rejected | `form_invited_at` and `form_submitted_at` empty | none |
| approved | one of them set, the payout check found a payout problem | `decision-approved-payout-problem.md` |
| approved | one of them set, anything else | `decision-approved.md` |
| rejected | `form_invited_at` set, `form_submitted_at` empty | `decision-rejected-no-response.md` |
| rejected | anything else | `decision-rejected.md` |

A payout problem is a country where apply 5's payout check found nothing known
to work, read from the `Payout problem:` line of `payout_country_check`. Both
payout problem emails link the source of each problem, from the
`Payout source for` lines below it, and ask the applicant to pay people there
less often and to accept delays while OSE finds a way to send the money. Ask the
applicant in apply 6 sends `question.md` or, with a payout problem,
`question-payout-problem.md`, as the person edited it.

The no-response email is for an applicant who was invited to the form and never
sent it back. The pipeline never rejects anything itself. A person rejects on
Open Collective, usually after the escalation in Slack. The email then tells
the applicant that OSE closed the application for lack of a response. A
decision before any invitation or submitted form sends no email at all. The pipeline never wrote
to that applicant, and Open Collective tells the Collective about the decision
itself. The usual case is a Collective moving from another host, agreed with
OSE in advance and approved within a minute of applying. apply 3 checks Open
Collective once more right before it invites, so such an applicant is not asked
to fill in the form either. The Slack reply in the application's thread says
which email went out, or that none did.

An applicant who withdraws on Open Collective leaves the same public fields as
a rejection. The decision branch counts a rejection only when OSE has marked
this application `REJECTED`, not an earlier one, so a withdrawal is closed as
`resigned` and gets no email.

The rule reads only the row. An applicant who answered by replying to an email
instead of using the form still looks silent to it. A reviewer who rejects such an application
should therefore expect the no-response email to go out.

These files are the source of truth. The workflow that sends each message
embeds it verbatim. An edit here also means updating that workflow and its
export, and check 10 fails a pull request that changes only one of them.
`scripts/message-preview.py` shows the email as the applicant gets it, with
the placeholders filled.
