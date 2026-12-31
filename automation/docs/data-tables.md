# Data tables

## `ose_applications`

`ose_applications` is the n8n data table that holds every application's
state, from intake through decision. Its key is `slug`, the Collective's slug
on Open Collective, and it has one row for each application. n8n data tables
live inside the same Postgres as everything else
n8n stores, so the backup procedure in `automation/infra/README.md` covers
this table too.

Data tables support only `Boolean`, `Date`, `Number`, and `String` columns.
Structured values, such as the AI verdict fields and the form answers, are
stored as a JSON string, and the node that reads one parses it.

Column names are final. The workflows in `automation/n8n/` use them verbatim.
"Written by" names the workflow that owns each column.

The column tables on this page also build the data tables on a new instance.
`automation/scripts/create-data-table.py` reads the column names and types
from it and adds whatever the instance lacks. The deploy on the box runs that
script before every workflow sync, so a column added here reaches the live
table before the workflow that writes it does. A new column goes into this
table in the same pull request as the workflow that writes it. Its type cell
starts with one of the supported types: `Boolean`, `Date`, `Number`, or
`String`.

The following table lists the columns of `ose_applications`:

| Column | Type | Written by | Notes |
|---|---|---|---|
| `slug` | String | intake | The Collective's slug on Open Collective. Primary key. |
| `org` | String | intake | Always `OSE`, the only organization this automation serves. Kept as a column so the `org_name` derivation stays data driven. See "Filling the email and prompt templates". |
| `host_slug` | String | intake | The Open Collective host account the application targets. Always `europe`, the OSE host slug on Open Collective. The decision check queries the application's status against exactly this host. |
| `collective_name` | String | intake | Display name, from the host admin API. |
| `collective_url` | String | intake | Public Open Collective page of the Collective. |
| `description` | String | intake | The Collective's public one-line description. An input to the AI review. |
| `long_description` | String | intake | The Collective's public long description. An input to the AI review. |
| `repository_url` | String | intake | First GitHub or GitLab social link on the Collective, if any. An input to the AI review, and the first place it looks for something to fetch. |
| `website_url` | String | intake | First website social link on the Collective, if any. An input to the AI review. |
| `application_message` | String | intake | The message the applicant wrote when applying on Open Collective. Posted into the application's Slack thread by intake, in as many replies as its length needs, and an input to the AI review. When the Collective's page carries no repository link, apply 2 also takes a GitHub or GitLab repository link out of it to fetch a README and a license. |
| `applicant_email` | String | intake | The application's `customData` contact email when present, otherwise the first Collective admin email visible to the host admin. The `collective.apply` webhook payload carries no application data, so intake reads all of this from the API. Personal data. |
| `oc_admins` | String | intake | The Collective's admins as Open Collective shows them publicly, a JSON array of `{slug, name, description, company, socialLinks: [{type, url}], createdAt, adminOfOthers}` taken when the application arrives. `company` is `null` for an organization. `createdAt` is when the admin's profile was made and `adminOfOthers` how many other Collectives they administer, `null` for an organization, so the thread can say how established each admin is. Rows stored before those two existed lack them. Empty when the Collective lists no admins. apply 2 posts it in the Slack thread, the form builds one country question per admin from it, and apply 3 looks up each admin's legal name from its slugs before the invitation. apply 6 asks for the same slugs' legal names on the Approve click, in one request to fit Slack's three seconds, because Open Collective shows an applicant's legal name to the host only on an account the query names directly, and a request through the Collective's members list reads null whether the name is set or not. An admin missing from this list leaves the click to the row's verdict, which apply 3 and Confirm take from the live members list. Never holds an email address. Personal data. |
| `stage` | String | every workflow, as the application progresses | One of the values in "The `stage` values". |
| `applied_at` | Date | intake | The application's `createdAt` on Open Collective. |
| `ai_review_claimed_at` | Date | AI review | When apply 2 took this row to work on. A claim, not a result. See "The claim columns". |
| `ai_verdict` | String | AI review | One of `fits`, `wrong_host`, `not_open_source`, `unclear`. See `automation/prompts/verdict.schema.json`. |
| `ai_confidence` | Number | AI review | 0 to 1, from the verdict object. |
| `ai_reasoning` | String | AI review | Reviewer-facing explanation from the model. Never shown to the applicant. |
| `ai_applicant_message` | String | AI review | Applicant-facing text from the model. Used in the `advised-wrong-host` and `advised-not-open-source` email templates. Never presented as a decision. |
| `ai_model` | String | AI review | The model identifier used for this review (`AI_MODEL`), so old verdicts stay traceable after a model or prompt change. |
| `ai_reviewed_at` | Date | AI review | When the review ran. |
| `contact_email` | String | form workflow | Given by the applicant on form page 1. Distinct from `applicant_email`. This is who the applicant says to contact, which may differ from the address the Open Collective application came from. Nobody has confirmed it, so the invitation and the form reminders go to `applicant_email` when there is one. So do a closing email and a question from Slack, until the form is submitted. Personal data. |
| `alternative_admin_name` | String | form workflow | Optional, asked on form page 5 and shown again on page 6: someone else who could also administer the Collective. Empty when the applicant left it blank. Personal data. |
| `alternative_admin_email` | String | form workflow | Optional, asked on form page 5 and shown again on page 6: that second admin's email address. Empty when the applicant left it blank. Personal data. |
| `admin_countries` | String | form workflow | Where each admin lives, as the applicant answered on the admin page after page 4 and again on page 6. One line per admin, `Name (@slug): Country`, then `Other admins: ...` when the applicant named admins the list lacked. On a row whose `oc_admins` is empty it holds the applicant's free-text answer instead. Posted in the Slack thread, never sent to the model. Personal data. |
| `form_invite_claimed_at` | Date | follow-up | When apply 3 took this row to work on. A claim, not a result. See "The claim columns". |
| `form_invite_skipped_at` | Date | follow-up | When apply 3 found the application already decided on Open Collective and sent no invitation. It only stops apply 3 from claiming the row again. The stage stays where it was until the decision branch records the decision, and because `form_invited_at` is empty that sends no closing email. |
| `form_invited_at` | Date | follow-up | When the invitation email was sent. The template varies by verdict, and every reviewed application still pending on Open Collective is invited. Empty at decision time, with `form_submitted_at` empty too, means the applicant never heard from the pipeline, so the decision is recorded without a closing email. On a rejection, this column and `form_submitted_at` choose the closing email: invited and never submitted gets the no-response rejection. |
| `form_reminded_at` | Date | follow-up | When the last form reminder was sent, while the form is not submitted: `reminder` the first time, or `reminder-started` when the stage is `form_started`, and `reminder-again` every later time. The next reminder is due `FORM_REMINDER_EVERY_MINUTES` later. Driven by `FOLLOWUP_CRON`. |
| `form_reminders` | Number | follow-up | How many form reminders went out, at most `FORM_REMINDERS`. Empty on a row reminded before this column existed, which counts as one when `form_reminded_at` is set. |
| `form_page` | Number | form workflow | Which page of the multi-page form the applicant has reached. Answers are saved after each page. |
| `answers` | String (JSON) | form workflow | Form responses so far. See "Shape of `answers`". |
| `form_submitted_at` | Date | form workflow | When the final form page was submitted. On a rejection, see `form_invited_at`. |
| `slack_notified_at` | Date | form workflow and follow-up | When the pipeline reached a stage that tells Slack about this row, either ready for evaluation or an escalation. It records the attempt, not the delivery: a Slack post that failed or was skipped for a row with no thread still stamps it, because the stage advanced either way. Nothing reads it. |
| `decision` | String | intake (decision branch) | `approved`, `rejected`, or `resigned`. The first two are the human decision made on Open Collective. The third is read off the same query and is not a decision at all. See "What the status query can return". |
| `decided_at` | Date | intake (decision branch) | When that decision was recorded. |
| `dry_run` | Boolean | every workflow that emails an applicant | Set when an applicant-facing email for this row went to `DRY_RUN_RECIPIENT` instead of the applicant, so a row that advanced during a rehearsal is visibly a rehearsal. Slack messages are internal and always send, so they never set it. |
| `freshdesk_ticket_id` | String | none | Reserved for a possible future Freshdesk integration. No workflow writes it. |
| `slack_channel_id` | String | intake | The channel holding this application's Slack thread. Written once, by whichever intake workflow created the row. |
| `slack_thread_ts` | String | intake | The parent message's timestamp, which is the thread anchor. A Slack identifier, not a number: stored as a number it rounds and every reply fails. |
| `ai_summary_claimed_at` | Date | apply 5 | When apply 5 took this row to work on. A claim, not a result. See "The claim columns". |
| `ai_summary` | String | apply 5 | The summary posted to the thread: the verdict line, the description, then the open points, what the model found unclear or could not check, when there are any. Empty means apply 5 has not succeeded for this row, which is what makes its sweep idempotent. |
| `ai_summary_verdict` | String | apply 5 | One of `fits`, `wrong_host`, `not_open_source`, `unclear`, the same values as `ai_verdict`. apply 2 reads the public Open Collective page and apply 5 reads the answered form, so the two can differ. It is advisory, and nothing acts on it. |
| `ai_summary_confidence` | Number | apply 5 | 0 to 1, how sure the model is of `ai_summary_verdict`. |
| `ai_summary_model` | String | apply 5 | The model that produced it, so a summary stays traceable across a model change. |
| `ai_summarised_at` | Date | apply 5 | When the summary was written. |
| `readme_source` | String | apply 5 | `github`, `gitlab`, `generic`, or `none`, so a reviewer can see whether the summary had a README to work from. |
| `payout_check_claimed_at` | Date | apply 5 | When apply 5 took this row to check its countries against the payout list. A claim, not a result. See "The claim columns". |
| `payout_country_check` | String | apply 5 | The payout country check posted to the thread, as plain text: each admin's country and the payee countries, with what the payout list says about each. A `Payout problem:` line names the countries where nothing known works, and a `Payout source for` line under it links each problem's source, which the payout problem emails read. Advisory. Empty means no check was posted, which is what makes the sweep idempotent. Only forms submitted since the admin country dropdowns shipped get one. |
| `payout_checked_at` | Date | apply 5 | When the payout country check was posted. |
| `slack_decision_claimed_at` | Date | apply 6 | When a person's Confirm in the Slack decision dialog took this row to decide on. A claim, not a result. See "The claim columns". |
| `slack_decided_by` | String | apply 6 | The Slack user who confirmed a decision in the dialog, as `<@USERID> (name)`. Set right before apply 6 asks Open Collective to decide. |
| `decision_email_body` | String | apply 6 | The body of the closing email as the person edited it in the Slack dialog, for this application only. Empty means the decision branch uses the template. |
| `decision_email_for` | String | apply 6 | `approved` or `rejected`, the decision `decision_email_body` was written for. The decision branch uses the edited body only when this equals the decision Open Collective reports, so a body written for an approval never goes out with a rejection. |
| `last_question_at` | Date | apply 6 | When a person last emailed the applicant with Ask in the Slack thread. Set only once the email was sent. The thread shows what was asked. |
| `last_question_by` | String | apply 6 | The Slack user who sent that email, as `<@USERID> (name)`. |
| `legal_name_check` | String | follow-up | What apply 3 last found when it checked the admins' legal names on Open Collective after the form: `complete` when every admin has one, `missing` when at least one has none, `failed` when no check of this row has ever been able to tell. A check that fails after one that could tell keeps the earlier answer. Empty before the first check. apply 6 opens Approve when this is `complete`, or as an override once `legal_name_final_call_at` is set or the stage is `escalated`. That override covers this check alone: `sanctions_check` needs every legal name and has no override. Otherwise a click by a person in `SLACK_DECIDERS` asks Open Collective at once and opens Approve when every admin has a legal name now, without writing this column, and Confirm asks again. The thread hears about each change once, and on a row with a thread, a change other than a reminder is recorded only once its thread reply landed, so a failed post is retried on the next check. A reminder is recorded once the email went out. |
| `legal_names_missing` | Number | follow-up | How many admins had no legal name at the last check that could tell. The weekly digest shows it. No column stores the admins' names or legal names, but each check's Open Collective response, legal names included, stays in that execution's saved data, and so in backups, until n8n prunes it. The same holds for apply 6's checks on the Approve click and on Confirm. |
| `legal_names_checked_at` | Date | follow-up | When apply 3 last took this row to check its admins' legal names. A claim as well as a throttle: a row is checked again only after `LEGAL_NAME_CHECK_MINUTES`. See "The claim columns". |
| `legal_name_open_since` | Date | follow-up | When the admins' legal names stopped being complete: the first check of the row, or a later check that found a name missing again after a complete one, which also starts a fresh round of reminders. Empty while every admin has one. The first reminder is due `LEGAL_NAME_FIRST_REMINDER_MINUTES` after it, and the final call at the latest `LEGAL_NAME_FIRST_REMINDER_MINUTES` plus `LEGAL_NAME_REMINDERS` times `LEGAL_NAME_REMINDER_EVERY_MINUTES` after it, even when no reminder could be sent or no check succeeded. |
| `legal_name_reminders` | Number | follow-up | How many legal name reminder emails went out in the current round, at most `LEGAL_NAME_REMINDERS`. A row with no address gets none, and reaches the final call by the time limit instead. |
| `legal_name_reminded_at` | Date | follow-up | When the last legal name reminder went out. The next one, or the final call, is due `LEGAL_NAME_REMINDER_EVERY_MINUTES` later. |
| `legal_name_final_call_at` | Date | follow-up | When apply 3 posted the final call, with the Approve and Reject buttons, one `LEGAL_NAME_REMINDER_EVERY_MINUTES` after the last reminder or at the time limit `legal_name_open_since` describes. From then on the legal name check lets Approve through as an override, but the sanctions screen still needs every legal name, so Approve stays blocked until they are all there. |
| `sanctions_check` | String | apply 3b, apply 6 | What apply 3b last found when it screened the admins against the sanctions lists. `clear`: no admin matched any list. `possible_match`: at least one admin did. `missing_name`: an admin has no legal name on Open Collective, so nobody was screened. apply 3b posts no thread reply for it on a row waiting for a decision, because apply 3 already says so, and posts one on an escalated row, which apply 3 does not check. `failed`: the screen returned no result, such as on an error from Open Collective or OpenSanctions or an answer that lacked one admin. Empty before the first screen, and empty counts as not screened. apply 3b screens a row waiting for a decision only once `legal_name_check` is `complete`, and an escalated row without waiting. apply 6 opens Approve only when this is `clear`, or `possible_match` with every match in `sanctions_clearances`, and Confirm screens the admins again before deciding. There is no override. Never sent to the model. |
| `sanctions_check_reason` | String | apply 3b | Why the last screen was `failed` or `missing_name`, in a few words, such as the error Open Collective gave or the HTTP status code OpenSanctions answered with. An OpenSanctions error body is never kept, because it can echo the legal name. Never a name. Empty otherwise. |
| `sanctions_checked_at` | Date | apply 3b, apply 6 | When apply 3b last took this row to screen its admins. A claim as well as a throttle: a row is read from Open Collective again only after `SANCTIONS_CHECK_MINUTES`. See "The claim columns". Reading Open Collective costs nothing. A screen, which costs an OpenSanctions credit per admin, runs only when an admin or a legal name changed since the last screen that could tell, or when the row was never screened. |
| `sanctions_screened_at` | Date | apply 3b | When the last screen that could tell ran. |
| `sanctions_screened` | String | apply 3b, apply 6 | What the last screen that could tell sent, as a JSON object from each admin's Open Collective slug to a fingerprint: the SHA-256 of the admin's legal name, normalised (Unicode NFKC, lower case, spaces collapsed). apply 3b compares it with the admins now, to screen again only on a change. apply 6 empties it, with `sanctions_check` and `sanctions_checked_at`, when Confirm's own screen finds a match the row does not list, such as a new listing, so apply 3b screens again on its next run and posts that match with its button. A clearance names the fingerprint it was given for. The fingerprint holds no name, but it has no secret key, so anyone who can read the table can test a guessed name against it. It is pseudonymous personal data, not anonymous. Each screen's request, legal names included, stays in that execution's saved data, and so in backups, until n8n prunes it, as for the legal name checks. Never sent to the model. |
| `sanctions_matches` | String | apply 3b | The possible matches of the last screen that could tell, as a JSON array of `{admin, entity_id, caption, also_listed_as, born, datasets, score}`: the admin's Open Collective slug, the OpenSanctions id and name of the listed person or entity, up to five of its other listed names, its listed birth date and place, every source OpenSanctions has it from, sanctions lists and others such as PEP lists, and the match score. Never the admin's legal name. `[]` when the screen was clear. Never sent to the model. |
| `sanctions_clearances` | String | apply 6 | The possible matches a person in `SLACK_DECIDERS` marked as not the same person, as a JSON array of `{admin, entity_id, fingerprint, by, reason, at}`, written by the Not the same person dialog in the Slack thread. A clearance counts only while the match, the admin, and the fingerprint are all unchanged, so a new listing, another admin, or an edited legal name needs a new one. The reason is the reviewer's own text. It stays here and in the thread, never in `customData`, the private note, or the model's input. |

### The claim columns

`ai_review_claimed_at`, `form_invite_claimed_at`, `ai_summary_claimed_at`,
`payout_check_claimed_at`, `legal_names_checked_at`, `sanctions_checked_at`,
and `slack_decision_claimed_at` record that a workflow run has taken a row to
work on. Every other timestamp here records something that happened to the
application. These columns record an intention, so read them as a lock and never
as evidence that a review, an invitation, a summary, or a decision exists.
`ai_reviewed_at`, `form_invited_at`, `ai_summarised_at`, and `decided_at` are
the columns that say the work was done.

apply 2, apply 3, apply 3b, apply 5, and apply 6 each stamp their column
before the expensive step. That step is the model call in apply 2 and apply 5,
the email in apply 3 (the invitation, or the legal name lookup that may send a
reminder), the OpenSanctions screen in apply 3b, and the call that asks Open Collective to decide in apply 6. The
stamp is a conditional update. Its filter names the value that the run has
read, null included, so the update is a compare and swap: it matches only if
no other run changed the value first. Of several runs that start at the same
moment, exactly one matches the row. The rest get an empty result back and
skip that row. apply 2, 3, 3b, and 5 skip in silence. apply 6 tells the person in
the thread that the application was already being decided. The claim stops
the following:

- Two sweeps paying for the same model call
- Two people deciding the same application
- A second copy of the same message in a thread

A claim older than `STALE_CLAIM_MINUTES`, 30 minutes when the variable is
unset, is treated as abandoned and may be claimed again. A run that stops
partway through therefore delays its application by that window, and never
leaves it unprocessed for good.

Two claims are ever cleared. When the lookup or the decision call to Open
Collective fails, apply 6 clears `slack_decision_claimed_at`. The update is
filtered on the value that run stamped, so no run clears another's claim. The
person can then try again at once. The saved email stays, because a decision call that
failed may still have taken effect, and `decision_email_for` keeps the email
from going out with the other decision. When Confirm's own screen finds a
match the row does not list, apply 6 clears `sanctions_checked_at`, filtered on
the value it read before Confirm, so apply 3b screens the row on its next run
and posts that match. Every other claim stays, so a row that
has been through every stage keeps its timestamps, and `stage` remains the
record of where the application is.

### The `stage` values

Every reviewed application is invited to the form unless Open Collective
already shows a decision when apply 3 reaches it. apply 3 waits until the
application is `INVITE_AFTER_MINUTES` old, five when unset, so a decision made
right after the application has time to reach Open Collective before apply 3
checks. apply 3
runs every five minutes, on `FOLLOWUP_CRON`, so the invitation follows the
wait within minutes. The AI verdict changes only which email carries the
invitation, never whether it is sent. An `unclear` or adverse first read gives
the applicant a hint in the email and never stops the invitation. The
applicant uses the form to add what a short Open Collective description
leaves out.

The following list gives the values in the order of a normal application,
then the escalation branch:

1. `applied`: intake has created the row.
2. `reviewed`: the AI review has run.
3. `form_invited`: the form invitation has been sent.
4. `form_started`: the applicant was invited and has submitted at least one form
   page. The form is public, so page 1 can arrive before the invitation. The row
   then keeps `applied` or `reviewed`, so the review and the invitation still
   happen, and apply 3 moves it here instead of to `form_invited`. Until
   the last page arrives, an invited row gets the same reminders and escalation as
   `form_invited`, counted from the invitation, but never within a day of the
   row's last change, so nobody is reminded while filling in the form.
5. `form_submitted`: the applicant has submitted the final form page.
6. `awaiting_decision`: Slack has been notified, and a human needs to decide.
7. `approved`: the terminal decision, recorded from Open Collective.
8. `rejected`: the terminal decision, recorded from Open Collective.
9. `resigned`: terminal, and not a decision. The Collective is hosted
   somewhere other than OSE, withdrew its application, or no longer exists on
   Open Collective, so the application can end in neither an approval nor a
   rejection here.
10. `escalated`: no submitted form `FORM_FIRST_REMINDER_MINUTES` plus `FORM_REMINDERS`
    times `FORM_REMINDER_EVERY_MINUTES` after the invitation, one interval
    after the last reminder, so the sweep flags it for a human. It is not terminal. An escalated row
    resumes its normal path once the applicant acts.

### What the status query can return

The decision branch of apply 1a and apply 1b asks Open Collective for the
applicant's own public account fields, and reads `host` and `isApproved` off
the answer. In the same query it asks the host, with the host-admin token,
for the `REJECTED` applications of that slug, `hostApplications` searched by
`@slug`. The following table lists the shapes that come back. Every shape but
one ends the application:

| `host` | A `REJECTED` application from this application | Outcome |
|---|---|---|
| the row's `host_slug`, `isApproved` false | any | still pending, the row is left alone |
| the row's `host_slug`, `isApproved` true | any | `approved` |
| `null` | yes | `rejected` |
| `null` | no | `resigned` |
| any other host | any | `resigned` |
| no Collective with that slug | any | `resigned` |

A null `host` alone does not tell a rejection from a withdrawal, and a
withdrawal fires no webhook, so the sweep finds it. A rejection marks the
application `REJECTED` on the host. A withdrawal does not. The query must name
that status: without it Open Collective lists only applications from
Collectives the host still hosts, which hides every rejection. A `REJECTED`
application created more than a day before `applied_at` belongs to an earlier
application and does not count, and a row without a readable `applied_at`
counts none. The day of slack absorbs a stored date that lost its precision or
timezone. A withdrawal never gets the closing email, and its Slack reply
says the applicant most likely withdrew.

`resigned` is never emailed to the applicant. `approved` and `rejected` each
send the applicant an email when `form_invited_at` or `form_submitted_at` is set,
because OSE made a decision and owes them the answer. With both empty the pipeline
never wrote to the applicant, Open Collective tells the Collective itself, and
the decision is recorded with no email. A Collective hosted elsewhere has
already moved to another host, so the branch writes the row, replies in the Slack thread
with the host it found, and marks the parent message with an amber light.
Nothing on that path can send mail, so a wrong reading costs one edit of the
row and never sends a message to an applicant.

A Collective that no longer exists is closed as `resigned` too, on the same
branch, and its Slack reply says the Collective was deleted or changed its slug
instead of naming a host. Open Collective reports it as an `errors` array
saying `No collective found with slug <slug>`, and that exact message for the
row's own slug is the only error the decision branch accepts. Any other error
fails the run. An error thrown for this one used to fail every sweep, because a
single deleted applicant aborted the batch and no other row got its decision.

### Shape of `answers`

The `answers` column holds a JSON object of the following shape:

```json
{
  "page": 3,
  "submitted_at": "2026-09-01T10:04:00Z",
  "responses": { "question_id": "answer" }
}
```

`page` is the last page these responses cover, 1 to 6. `responses`
accumulates across pages as the applicant progresses, keyed by question ID.

The following paragraphs give the question IDs of `form-ose` in page order.
Page 1 contributes
`applicant_type`, the answer to `What are you applying as?`, which is asked on
every path.

Page 2 depends on that answer, and there are three branches. A single
project, or a group of projects, is asked `repository_url`,
`project_website`, `licence`, and `open_development`. A community, meetup, or
events Collective is asked `community_home`, `community_open`, and
`project_website` instead, because it has no codebase to name. Infrastructure
or a service run for a community is asked `service_home`,
`service_software`, `service_open`, and `project_website`. These questions fit a
service, which runs open source software rather than writing any. OSE asks it
for no repository and no license. A key the applicant was never asked is stored
empty. On a row written before its question existed, the key is missing
altogether. Anything that reads `repository_url`, `licence`,
`open_development`, `community_home`, `community_open`, `service_home`,
`service_software`, `service_open`, or `project_website` has to handle both
cases.
Page 3 has `legal_entity` and `operating_duration`.

Page 4 depends on the `legal_entity` answer, the way page 2 depends on the
applicant type. An applicant who answered `Yes` is asked
`legal_entity_detail` first, and is required to answer it. Everyone else gets
a page that does not carry the question at all, so on that branch
`legal_entity_detail` is stored empty. Both branches then ask
`fundraising_to_date`, `fundraising_goal`, `funding_sources`,
`expected_expenses`, `commercial_ties`, `commercial_payments`, and
`payee_countries`.

The admin page follows page 4 on every path. It asks `admins_adult`, whether
all admins of the Collective are at least 18. A `No` is recorded and shown to
reviewers, and the application goes on. The page then asks where each admin
lives. It has one required question for each admin in `oc_admins`, labeled
with that admin's name and slug, and an optional question about any admin the
list missed. A row with
no `oc_admins` gets one required free-text question instead. Those answers are
stored as the column `admin_countries` rather than in `answers`, because they
carry names. The page builds its fields from the row, so its labels differ
from one applicant to the next, and `Collect admin countries` reads them back
under the same computed labels.

Page 5 has `activities`, `mission_fit`, and `notes`. It then advises the
Collective to have more than one admin, and says a second admin is needed before an
admin can invoice the Collective for paid work. It also asks for a second
admin's name and email, and both answers are optional. Those two are stored as
the columns `alternative_admin_name` and `alternative_admin_email` rather than
in `answers`, so like `contact_email` they reach neither the Slack thread nor
the model.

Page 6 shows every answer back for correction, the second admin and the admin
page included. The page ends with one question of its own, `form_feedback`,
where the applicant says how the form could be better. It is optional, and it
is not part of the application. The Slack thread reply carries it so that a
person reads it. The summary prompt in apply 5 names the keys it sends to the
model, and this one is kept out of that list.

Page 1 asks `contact_email` and the Collective URL, which are stored as
columns rather than in `answers`, and the applicant type, which is stored in
`answers` as `applicant_type`. The questions adapt the documented application
questions and add the open source evidence the advisory emails point
applicants at: repository, license, and open development.

## Filling the email and prompt templates

Not every `{{ placeholder }}` used in `automation/emails/*.md` and
`automation/prompts/review.user.md` comes from a column on this table:

- `org_name`: the templates need a display name ("Open Source Europe"), but
  the table only stores the code (`org`: `OSE`). The render step of the
  sending workflow maps the code to the display name at send time. `org_name`
  itself is never stored.
- `form_url`: the form link is static configuration, `FORM_URL_OSE` in the
  n8n environment (see `automation/infra/docker-compose.yml` and
  `automation/infra/README.md`). There is no `form_url` column and no token
  for it in this table.
- `payout_countries`: the countries named on the `Payout problem:` line of
  `payout_country_check`, joined for a sentence, in the payout problem emails.
  No column stores it on its own.
- `payout_sources`: the links on the `Payout source for` lines of
  `payout_country_check`, one line per country, so the payout problem emails
  say where each problem comes from. A row without one gets the link to OSE's
  payout list. No column stores it on its own.
- `legal_name_note`: a paragraph in the form invitation, filled only when an
  admin in `oc_admins` has no legal name on Open Collective, and empty
  otherwise. apply 3 looks each admin up right before sending and passes on
  only their public names. No column stores the result, but the lookup's
  response, legal names included, stays in that execution's saved data, and
  so in backups, until n8n prunes it. The invitation says OSE approves only
  once every admin has a legal name, but the invitation itself never waits for
  one, so a failed lookup or a token without the `account` scope leaves the
  paragraph out and says so in the Slack thread. The check that holds approval
  back runs after the form. See `legal_name_check`.
- `admin_list`: the legal name reminder's list of admins with no legal name
  on Open Collective, one line each, by their public display names. Each line
  links to that admin's own settings page,
  `https://opencollective.com/dashboard/<slug>/info`, where the Legal name field
  is, unless the slug is not plain letters, digits, and hyphens. apply 3 reads
  them from Open Collective at each check, so no column stores them.
- `one_admin_note`: a paragraph in the form invitation, filled only when
  `oc_admins` lists exactly one admin, and empty otherwise. It says one admin is
  fine, but a second is needed before an admin invoices the Collective for paid
  work. An empty `oc_admins` leaves it out, because the empty list may mean
  the admins were not read.
  The Slack thread reply says when the email carried it.
- `collective_name`, `ai_applicant_message`, and the rest of the template
  placeholders come straight from the columns in the column table.

A form submission is matched back to its row without a token in the URL. Form
page 1 asks the applicant for the Open Collective URL of their Collective. The
workflow derives the slug from that URL and looks up the row keyed on `slug`.

## Personal data

`applicant_email`, `contact_email`, `alternative_admin_name`,
`alternative_admin_email`, `oc_admins`, and `admin_countries` are the personal
data columns in this table. None of them is ever sent to the model, and
`check-workflows.py` check 9 fails a model request node that names one.
`automation/prompts/review.user.md` sends only `org_name`, `collective_name`,
`collective_slug`, `description`, `long_description`, `repository_url`,
`website_url`, and `application_message`. Those are free text, so before the
request is sent `redactAddresses` replaces every email address in them with
`[email address removed]`. Names, phone numbers, and postal addresses an
applicant writes into them are not removed.

The summary in apply 5 sends a second set: the form answers under the keys
listed in "Shape of `answers`", the Collective's public description, the
repository URL, and the fetched README. It selects them from a fixed list
rather than iterating the row, so the personal data columns stay out of it,
and it passes the message through the same `redactAddresses` helper. See
`automation/prompts/summary.system.md`.

## `ose_payment_checks`

`ose_payment_checks` holds one row for each payment check posted to Slack, and one for each
expense that was approved before the check was switched on, plus the marker row
`switched-on`. Do not empty the table: the next
run would take everything approved by then as such an expense, also one that already has a
message, and post it once it can be paid. It keeps an expense from being checked twice, and it records what a person decided.
Compare `verdict` with `decision` to see how often the check is right.

An expense gets a new `check_id` when its amounts, dates, or documents change, or
when an edit is undone, or when it comes back after Request changes in Slack. It is then checked again and gets a
second row. apply 6 refuses a decision on the older one. One sent back on Open Collective
itself and approved again unchanged keeps its `check_id`, so it is not checked again.

The following table lists the columns of `ose_payment_checks`:

| Column | Type | Written by | Notes |
|---|---|---|---|
| `check_id` | String | payments 4, payments 1 | The expense's id and a fingerprint of its amounts, dates, and documents, then how often changes were requested, if ever, `payable` for an expense that also has a `skipped` row, unless its message was posted without it, and `r` with a number when an edit was undone after its newer version had a message. Primary key. The Slack buttons carry it and nothing else. |
| `expense_id` | String | payments 4, payments 1 | The expense's id in Open Collective's API. |
| `url` | String | payments 4, payments 1 | The expense's page on Open Collective. |
| `collective_name` | String | payments 4, payments 1 | Display name of the Collective that pays. |
| `description` | String | payments 4 | The expense's title, as the submitter wrote it. |
| `verdict` | String | payments 4, payments 1 | `ok`, `check`, or `not_checked`. `skipped` for an expense that was already approved when the check was switched on. Once it can be paid, it is checked and gets a second row. The `skipped` row has no message, and `description`, `findings`, `draft`, and the columns about a message are empty. The row `switched-on` only marks that the check started. |
| `sanctions_check` | String | payments 4 | What the sanctions screen of the payee found: `clear`, `possible_match`, or `failed` when it gave no result. Empty for `skipped` rows and for checks made before the screen existed. The row holds no name and no listed entry. |
| `findings` | String (JSON) | payments 4 | What the check found, as an array of sentences. They name amounts, dates, currencies, and missing parts, never a seller, an address, or a tax number. |
| `draft` | String | payments 4 | The text Request changes starts from. Empty when there is nothing to ask for. |
| `slack_channel_id` | String | payments 4 | The channel of the message. |
| `slack_thread_ts` | String | payments 4 | The message, which replies go under. |
| `checked_at` | Date | payments 4, payments 1 | When the message was posted, or when the row was noted down without one. |
| `decision_claimed_at` | Date | apply 6 | When somebody submitted a decision. A claim: it is released when Open Collective refuses, and is claimable again after `STALE_CLAIM_MINUTES`. |
| `decision` | String | apply 6 | `paid` or `changes_requested`. `paid` is what the reviewer said, not what Open Collective reports. |
| `decided_by` | String | apply 6 | The Slack user id of the person who decided. |
| `decided_at` | Date | apply 6 | When the decision was recorded. |

The table holds no text from a document and not what the person wrote. That text is
on the expense. `description` is the submitter's own text and can name a person, so
treat it as personal data.
