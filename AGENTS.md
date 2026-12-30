# OSE community repository: agent instructions

This repository holds community discussions, governance processes, and shared
resources for projects within Open Source Europe (OSE). Content is
CC-BY-4.0, except `automation/`, which is MIT-licensed software.

## Authorship rules

- Never add `Co-Authored-By:` with yourself as a co-author of any commit. Agents
  are tools. Only humans author commits.
- Keep the pull request description under 350 prose words. CI enforces it
  (`.github/scripts/check-pr-body.py`). Code blocks, tables, headings, and URLs
  do not count, so move detail there rather than cutting evidence. An empty or
  near-empty description fails too.
- Disclose AI assistance in the pull request description, never in commit
  metadata, in exactly this format:
  ```
  Generated-by: <Agent Name and Version> following [AI Policy](https://github.com/opensourceeurope/.github/blob/main/AI-POLICY.md)
  ```

## Development workflow

- Never edit or develop on `main`. Every change goes through a topic branch
  and a pull request. A `PreToolUse` hook makes the shared main checkout
  read-only and denies edits on `main`/`master` in any worktree.
- Work in a worktree per topic. `.claude/scripts/worktree.sh new <branch-name>`
  creates `.worktrees/<branch-name>` from a freshly fetched `origin/main`, so
  concurrent sessions do not share one `HEAD`. `list` and `rm <branch-name>`
  manage them. `.worktrees/` is gitignored.
- A squash merge ends the branch. Check before you push to it again.
  `git log origin/main..HEAD` still lists a squash-merged branch's commits, and
  later pushes belong to no open pull request. Run `gh pr view <n> --json state`
  first, and open a new pull request rather than pushing into a merged one.
  Compare content, not commits.
- Judge what the repository holds from `origin/main`, never from the shared main
  checkout, which can be many commits behind. Fetch before you call a file
  missing or stale.
- Give every CI job a name no other workflow uses. GitHub requires a check by its
  job name, and two jobs with one name cannot be told apart. Renaming or removing a
  required job, or putting a `paths` filter on its workflow, leaves pull requests
  waiting for a check that never reports, until the branch protection of `main`
  changes too. Say so in the pull request.
- Have a fresh agent try to break a change before you call it ready to merge. Give
  it the diff and not your conclusion. The author's own tests share the author's
  blind spots.
- A pull request description says why and what changes. Leave out test logs and
  open questions. Settle a question in the session.
- Never name a real Collective in a commit, pull request, issue, or file. The
  repository is public. Describe the shape of the case instead.
- Never write that someone still has to confirm something unless they were asked.
  Say what is known and what is untried.

## Handling secrets

- Never print a secret to check it. Print its length with an explicit `if`.
  `${V:+set}${V:-EMPTY}` and similar expansions print the *value* whenever the
  variable is set. Use
  `if [ -n "$V" ]; then echo "set, ${#V} chars"; else echo EMPTY; fi`.
- Never paste a secret into a chat, issue, commit, or agent transcript. A secret
  that lands there is exposed. Rotate it.
- Set a secret where it is read, by a TTY prompt on the target host or an
  editor on the file, never through a pipeline you cannot see. A piped `read`
  that captures nothing writes an empty value and still reports success.
- A key that only the vault holds is read back from the vault before anything
  depends on it, as `automation/scripts/backup-key.sh` does.
- Confirm by effect, not by echo, for example `docker compose up -d`
  printing `Recreated` rather than `Running`.
- A secret must never be tracked by git. That is the hard rule. `.env`,
  `.env.*`, and `*.tfstate` are gitignored, and `.env.example` holds names only.
- Acceptable places are `.env` on the host (mode 600), n8n's credential store,
  the shared password vault, or a mode-600 file on the machine that uses it:
  `~/.config/scw/config.yaml`, `~/.n8n-api-key`, or a gitignored `.env` in a
  local checkout. Any tool that reads a whole repo tree sees a gitignored file
  in it. A file in `$HOME` avoids that.
- Never put a credential in the compose `.env` unless the container needs
  it. Every variable there reaches n8n's environment.
- A credential belongs on the machine that uses it. Do not move one onto a
  server for a feeling of safety. TLS protects the calls either way.
- An agent never fetches a secret for the operator. n8n's API does not
  return a credential's value, and what an agent reads lands in its
  transcript. Point the operator at the source, such as the Slack
  app page or the Scaleway console, to type it into the file on the machine that
  reads it. An agent may create a short-lived test key, written straight to a
  mode-600 file and never printed, and must delete it afterwards even when the
  test fails.
- Never write the box's IP address or provider hostname into this
  repository. It is public. Use `{VPS_IP}` or `{VPS_HOST}`. The vault holds
  the real values.
- Applicant data stays in the operator's terminal. A query an agent writes for
  the operator selects counts, stages, and slugs, never an address column or
  form answers. When the operator needs addresses, the agent says so and asks
  them not to paste the output back, because what lands in a transcript is
  another copy to protect.

## Shell scripts

- Task scripts use `set -euo pipefail`, hooks only `set -u`. Task scripts are
  `automation/infra/*.sh` and `.claude/scripts/*.sh`. A hook
  (`.claude/hooks/*.sh`) that aborts partway emits a wrong allow/deny decision.
- Under `pipefail`, never use `grep -q` in a pipeline. The upstream command
  dies of SIGPIPE on the first match and the pipeline fails *because* the
  pattern was found. Use `grep -c` and test the count.
- Run `shellcheck` at its default severity before you push. CI does, and
  `-S info` hides notes such as SC2001 and SC2015.
- Commands for the operator's own machine carry no inline `#` comments. Their
  zsh lacks `interactivecomments`, so `grep -c x # expect 3` passes `#`,
  `expect`, and `3` as file names. Put the expectation in the prose. Commands
  run on the box, in bash, may keep comments.

## Automation workflows (`automation/n8n/`)

The n8n instance at automation.opensourceeurope.org runs the application
pipeline for Collectives.

Always invoke the `n8n-skills` plugin's `n8n` skill before touching any
workflow. Never build or edit workflows from memory. If the skill or its
`n8n_*` tools are absent, do not work around it: tell the user the plugin is
missing or not connected, and recommend installing or enabling it and setting
`N8N_API_URL` / `N8N_API_KEY` (see "Providing the n8n API key to Claude Code" in
`automation/README.md`).

The following rules are specific to OSE and add to that skill:

- The AI review is advisory only. No workflow decides on an application. A
  person approves or rejects, on Open Collective or by pressing Confirm in apply
  6's Slack dialog, which calls Open Collective for them, according to the [AI
  policy](https://github.com/opensourceeurope/.github/blob/main/AI-POLICY.md).
  apply 6 is the only caller of `processHostApplication`, and only on a signed
  Confirm from a Slack user in `SLACK_DECIDERS`. Nothing may call it on a
  schedule, a model's output, or any other trigger. The Slack buttons are the
  way OSE decides, since only they save the answers and the edited email, so no
  message, email, or doc may point a reviewer to the dashboard to decide. The
  decision branch still records a dashboard decision if one happens.
- apply 6 trusts nothing it has not checked, in this order. The Slack signature
  over the raw body with the `slack-signing-secret` credential, made less than
  five minutes ago, comes before any other node. The clicker is checked against
  `SLACK_DECIDERS` on the click, the dialog, and Confirm. An empty
  `SLACK_DECIDERS` means nobody. The button carries only the slug and the dialog
  shows only the row. Confirm claims the row and re-checks the application is
  pending on Open Collective before deciding. It asks Open Collective with no
  `message`, so OSE's only decision email is the one apply 1a or 1b sends, and
  that email uses `decision_email_body` only when `decision_email_for` equals the
  decision recorded. `DRY_RUN` holds that email back, never the decision or the
  note, so rehearse apply 6 on a test Collective only. The Ask the applicant
  button is the one email apply 6 sends itself: the text a person in
  `SLACK_DECIDERS` wrote and confirmed, checked against the list again on Send,
  under `DRY_RUN` like every applicant email. It decides nothing.
- A payment check never pays and never decides. Fixed rules in `payments 4`
  compare the expense with what the model read, and a missing or unread part is
  never `ok`. No text from a document goes into a finding, a draft, Slack, or
  `ose_payment_checks`, only amounts, dates, currencies, and missing parts.
  apply 6 answers the buttons for people in `SLACK_DECIDERS`, checked on the click
  and on submit. Request changes marks the expense Incomplete with the text the
  person sent, and Mark as paid posts a comment only when they wrote one. These are the
  only writes, through the `oc-expenses` credential. Its owner is the author the
  submitter sees. Never add a call that pays, approves, or rejects an expense.
  The payments workflows save no execution data, because a run holds what was
  read on documents. n8n still keeps such a run until its next clean-up, which
  `EXECUTIONS_DATA_PRUNE_HARD_DELETE_INTERVAL` sets to one minute.
- A payment document never passes through n8n. `payments 3` hands the temporary
  GPU server a link that Open Collective signs for a limited time, and the server
  fetches the file into memory. n8n never sends the `oc-expenses` token along.
  The server has no open port and no login. It calls `payments 3`, which checks
  the key made for that server, its id at Scaleway, and its address before
  anything else. The files it runs are in `automation/gpu-reader/`, and
  `embed-gpu-reader.py` copies them into `payments 2`. Each document is opened
  in a container without a network. A change there needs a run on made-up
  documents on a real GPU server before a real document is read. Only a new
  field for the model may skip that run, when the operator says so, it uses a
  schema form that has run before, and the second question leaves it out. `payments 2`
  spends money once it is active: a higher price, a longer life, more starts a
  day, or another GPU or zone needs a yes to its price.
  `automation/docs/payment-check.md` tells submitters and reviewers how the AI is
  used and what is kept. Update it in the same pull request as any change to that.
- What apply 6 saves on Open Collective, the applicant can read. The decision
  call stores the applicant's own form answers, contact details, and admin
  details in the application's `customData`, as one text value under
  `applicationForm`, which the dashboard shows as a readable row. A nested
  object would show as raw JSON, and separate keys in a scrambled order. Open
  Collective shows `customData` to the host's admins and to the Collective's own
  admins, and form page 1 tells applicants so. Only what the applicant wrote
  goes there, by named key, never the AI review, the summary, or a reviewer's
  words. Those stay in the thread and in the `PRIVATE_NOTE`, which only host
  admins see.
- No address column is ever given to the model. The intake review sees the
  public Open Collective page. The apply 5 summary also sees the form answers
  and the README. The apply 5 payee country request sees only the payee
  countries answer. Render nodes select a fixed key list, never the whole row, and
  leave out `contact_email`, `applicant_email`, both `alternative_admin_*`
  columns, `oc_admins`, and `admin_countries`. All of them pass the whole user message
  through `redactAddresses`, which strips `@` addresses and their encoded forms
  in any script, and `(at)`, `[at]`, `{at}`, and `<at>`, but not bare-word
  `name at example dot org` or a line-broken address. `check-workflows.py` check
  9 fails a user message that is not one `redactAddresses(...)` call, a node
  naming an address column or reading the row whole, and differing copies of the
  helper. Widening the helper needs a case in
  `automation/test/model-input-redaction.mjs`. Never restate this as "no
  personal data reaches the model": free text can carry a name and phone number.
- A URL an applicant supplied is a request they are asking this server to make.
  apply 2 fetches repository evidence from the Collective's page or application
  message. apply 5 fetches a README from the form's repository. Both go through
  the same `Choose the repository URL` checks, so change both together. `https`
  only. Refused: an IP literal in any spelling the resolver accepts (`127.1`,
  `0x7f.1`, `0177.0.0.1`), `localhost`, `.local` and `.internal` names, a port,
  a `user@host` prefix, a `.` or `..` path segment, and any redirect, since the
  host checks see only the first URL. The body is fetched as text with a
  ten-second timeout, and only its first 8,000 characters reach a model. n8n's
  HTTP helper has no response size option, so that timeout and truncation are
  the only bounds. apply 5 fetches the host's license metadata under the same
  checks and keeps only an SPDX-shaped id. DNS is not checked, which is safe
  only while nothing on the box listens on a private interface over HTTPS. If
  you widen this, redo that reasoning.
- A Code node has no `URL`, no `fetch`, and no `crypto`. It has `Buffer`,
  `require`, `atob`, `TextEncoder`, and the ECMAScript built-ins, but not `URL`,
  `URLSearchParams`, `fetch`, `AbortController`, `structuredClone`, `crypto`,
  `process`, `queueMicrotask`, `performance`, `Blob`, `Headers`, `Request`, or
  `Response`. Each throws `ReferenceError`, so never wrap a global in a
  `try/catch` that also handles bad input, where it becomes a silent wrong
  answer. Parse URLs with a regex, as `Derive slug` (apply 4) and
  `Choose the repository URL` (apply 5) do. Plain `node` and `validate_workflow`
  miss this. `automation/test/readme-fetch.py` runs the node inside n8n in a
  container.
- Test a model-facing change before merge, and keep it out of the pull request
  description. For a change to a prompt, a render node, a license check, or
  `AI_MODEL`, run `licence-check.py`, `readme-fetch.py`, and, with the
  operator's key, `review-eval.mjs`. The eval covers apply 2 only, so check a
  summary change by running sample answers through the committed nodes.
- Every applicant-facing email site checks `DRY_RUN`, and the check fails safe.
  The render Code node feeding each email node mails the applicant only when
  `DRY_RUN` is exactly `false` after trimming and lowercasing. Otherwise the
  message goes to `DRY_RUN_RECIPIENT` with the intended recipient in the
  subject, and the following row update sets `dry_run`. Unset, empty, `1`,
  `yes`, and `true ` with a trailing space all suppress. Going live is
  deliberately writing `DRY_RUN=false`. Copy this pattern, inversion included,
  for every new email send. Slack is internal, carries no applicant address, and
  always posts to `SLACK_CHANNEL`, in a dry run too. The payment checks post to
  `SLACK_PAYMENTS_CHANNEL` instead, also in a dry run.
- Applicant text is data, not Slack markup. Slack reads `<...>` as control
  sequences, so `<!channel>` or
  `<https://evil.example|opencollective.com/theirs>` becomes a mention or masked
  link. Every Code node building Slack text escapes `&` to `&amp;`, `<` to
  `&lt;`, and `>` to `&gt;`, `&` first, on values from an applicant, a
  Collective's public page, or a model. Fixed wording stays unescaped for its
  `*bold*` and emoji. Copy the shared `escapeSlack` helper, never a second
  spelling.
- Never make a Collective's name the text of a Slack link. Slack turns a name with
  a dot in it into a link to that domain, or warns that the link is suspicious.
  Link a fixed word, such as "thread", and put the name beside it in a code span.
  Block Kit Builder shows neither problem.
- Every stage change replies in the application's Slack thread. apply 1a or 1b
  posts the parent, anchored by `slack_channel_id` and `slack_thread_ts` on the
  row. A stage without a reply is invisible to reviewers. A row without an
  anchor is skipped, never posted loose in the channel. Show a new or changed
  message, Slack or email, on the one review page before you call it done.
  `automation/scripts/review-preview.py` serves that page on localhost, with the
  form pages of the branch. The `message-preview` skill says how. A new message
  needs an entry in
  `automation/test/fixtures/message-preview.json`, or CI fails.
- Continuing on a Slack error protects the stage, not whatever follows.
  `onError: continueRegularOutput` keeps one bad row from aborting a run. It is
  not permission to proceed as if the post succeeded. A failed post continues
  with no `message.ts`, so a data table write after a Slack node needs a guard
  that drops those items first, as both intake workflows and apply 5 have.
  Otherwise the row records a post that never happened, and the sweep never
  retries it.
- One refused address must not stop a batch of emails. A send node that throws
  leaves the emails before it sent but not recorded, and the next run sends them
  again. A send that can get several rows uses `onError: continueErrorOutput` and no
  retry, which would resend the whole batch. `Fail the run if an email was refused`
  fails the run once the other branches are done, so the alert still comes. List a
  new send there and in `automation/test/refused-email.py`.
- A continued send counts as sent only when its item has a `messageId`. n8n can put
  a failed one on the success output, with an empty error or, without a credential,
  with the input row. Filter on `messageId` before anything records or reports it.
- The row is the record, and anything triggered directly also has a sweep.
  Workflows coordinate through the `ose_applications` data table, and hand-offs
  pass no data because the callee selects its own rows. apply 1a and 1b call
  apply 2 once the thread anchor exists, apply 2 calls apply 3 after verdicts,
  and apply 4 calls apply 5. Each is an Execute Workflow node with
  `waitForSubWorkflow` false and `onError: continueRegularOutput`, so a failed
  hand-off never fails the caller. n8n refuses to save an active caller whose
  callee was never activated, so the callee must be activated first, which you
  ask for like any activation. Every stage keeps its schedule, so a lost
  hand-off must cost one sweep interval, never an application. Stages move
  forward only. Writes are idempotent: insert only for a new slug, and guard
  terminal updates on the current stage. The form is public, so anyone can send
  page 1 at any stage and with any address. Page 1 never moves a row out of
  `applied` or `reviewed`, where apply 2 and apply 3 look for it, and the
  invitation goes to `applicant_email` first.
- A stage claims its row before it does the work. Before the first expensive
  step (the model call in apply 2 and apply 5, the email in apply 3, the Open
  Collective decision in apply 6), it stamps its claim column with an update
  filtered on the value it just read, null included. A non-empty result means
  this run won the row. An empty one means it is skipped, in silence for a sweep
  and with a thread reply in apply 6, where a person is waiting. Otherwise
  sweeps on one cron work rows twice. A claim older than `STALE_CLAIM_MINUTES`
  is claimable again. Only apply 6 ever clears a claim: its own, when Open
  Collective failed it, and apply 3b's, when Confirm found a match the row does
  not list. It clears only the value it stamped or read. The claim columns are in
  `automation/docs/data-tables.md`.
- The column table in `automation/docs/data-tables.md` builds the data
  table. `automation/scripts/create-data-table.py` creates `ose_applications`
  from it, so document a column a workflow writes in the same change.
- Workflow ids belong to one instance. Execute Workflow targets and
  `settings.errorWorkflow` name workflows by id, and `export-workflows.py` maps
  ids to files. Replace them in git after the first deploy creates the workflows
  on a new instance, following the first-install checklist in
  `automation/infra/README.md`. A new export the deploy creates on the running
  instance gets a new id too: list its file in `NOT_YET_DEPLOYED` in
  `export-workflows.py`, and move it to `MAP` in the next pull request. The
  deploy follows a workflow renamed in git through `MAP`, and check 11 fails an
  export in neither list.
- An active workflow cannot reference an unpublished sub-workflow. n8n
  publishes a workflow only on first activation, and saving an active workflow
  needs every sub-workflow it calls published. Activating a sub-workflow first
  still falls under "never activate a workflow without asking". Ask first,
  every time.
- The table reference in the workflows must always match the live table. Every
  data table node references `ose_applications` the same way, currently by name.
  A rename, a recreation, or a new reference mode must update every data table
  node in every export, and re-validate in one change. A
  half-updated reference fails silently.
- A new form question lands in several places, not one. Storage nodes rebuild
  the answers object from hardcoded keys, so a page 2 field goes into
  `Persist page 2`, `Persist page 3`, and `Record submission`, a page 3 field
  into the last two, or it silently vanishes on the next page. It goes into the
  `Form page 6` field list so the applicant can correct it, and into the label
  lists that silently omit missing keys: `Render submission thread reply` (apply
  4, for Slack), `Render summary request` (apply 5, for the model), and
  `Choose the pending application` (apply 6, for Open Collective). A question
  that is not about the application, today only `form_feedback`, goes in the
  Slack list alone, and `check-workflows.py` fails if the summary list has it. A
  field has no description property, so put the explanation in a Custom HTML
  element after it with an empty `elementName`, which keeps it out of `answers`.
- The admin page builds its labels from the row. `Form page admins` asks where
  each admin in `oc_admins` lives, one field per admin, so its labels differ per
  applicant and check 7 cannot see them. `adminLabel` is spelled identically in
  `Form page admins`, `Form page 6`, and `Collect admin countries`, which reads
  the answers back under those labels, and `automation/test/admin-details.py`
  fails when the three drift apart. The answers name people, so they go into the
  `admin_countries` column, never into `answers`.
- The last page is built from the row, and it is the only way back. n8n forms
  have no back button, so `Form page 6` shows every answer prefilled through
  `defaultValue` for correction. Like `Form page admins` it sets
  `defineForm: json`, its fields an expression over
  `Read the stored answers again`, covering both page 2 variants, both legal
  shapes, and the admin page. These show as text, not fields: the page 1
  dropdown, the Open Collective URL, and the legal entity answer, which earlier
  branches switched on, and the contact address that `Mark form started` wrote.
  `Record submission` reads that page with `??`, not `||`, so a cleared optional
  answer stays cleared and the row fills only fields the page lacked.
- Two form pages are branched, and nothing may reach back past a branch. Page 2
  splits on `What are you applying as?`, page 4 on
  `Is the project already registered as a legal entity?`. One node of each pair
  never runs, so `$('Form page 2')` or `$('Form page 4')` silently resolves to
  nothing. A persist node reads its own page from `$json`. Earlier pages come
  from the row, through `Read the stored answers` before page 3 and
  `Read the stored answers again` before page 5, never by node name. Pages 1, 3,
  and 5 are on every path and may be named. A new question goes on whichever
  variant it belongs to, and its key still lands in every downstream storage
  expression and in the label lists.
- A form field's label is its lookup key. Storage expressions read
  `$json['the exact label']`, so a rename silently drops the answer. Update the
  readers in the same change, checked by walking the connection graph, since
  validation misses this. A label with an apostrophe uses `$json["..."]`.
- You cannot check the form by fetching it, and n8n filters what it renders. The
  served HTML of this client-rendered form holds no questions, styling, or
  custom HTML. n8n filters `customCss` and Custom HTML. It strips a raw `<svg>`,
  which is why the wordmark is a percent-encoded data URI. Only `http` and
  `https` links keep their `href`, so a `mailto:` link does nothing.
  `target="_blank"` is kept, so a link to another site opens in a new tab and
  never takes the applicant off the form. Write an email address as text, in
  `<strong>` if needed. A `class` attribute is stripped too, so style an element
  through the `.form-group.html` wrapper n8n renders around it. Verify anything
  beyond plain text by opening the page. `automation/scripts/form-preview.py`
  renders a page faithfully from a throwaway local container on the production
  image. Saving without an error only proves n8n stored it. n8n serves form pages
  in a browser sandbox with no origin, so test a change to how pages submit or
  redirect in a real browser, and with a page left open across the change. A
  script of your own passes where the browser refuses.
- The form's field labels are part of the emailed link. Prefill parameters are
  keyed on labels, so the invitation and reminder emails embed the page 1 label
  `Your collective's Open Collective URL`, percent-encoded. A rename silently
  loads the form empty. Change the invitation and reminder render nodes in apply
  3 in the same pull request. `check-workflows.py` check 7 catches a missed one,
  and the dropdown options the Switch nodes compare against.
- A decision is read from the applicant's public account fields, never from
  `account.hostApplicationRequests`, which needs Collective admin the host-admin
  token cannot have. `host.slug` matching the row's `host_slug` with
  `isApproved` is an approval, and a different `host` `resigned`. A null `host`
  is a rejection only when the host, asked with the host-admin token for
  `REJECTED` applications of that slug, has one from this application. Otherwise
  it is a withdrawal, which leaves the same public fields, and `resigned`. Any
  node reading an Open Collective response must throw on an `errors` array
  rather than skip the item, except `No collective found with slug <slug>` for
  the row's own slug, which closes that deleted Collective as `resigned`. An
  error about one row must never stop the others, so such an exception is
  matched exactly and covers that row alone. The admin legal name checks are
  exempt from throwing. apply 3's check before the invitation only decides
  whether the invitation asks for legal names: it reports an error in the Slack
  thread and sends the invitation without that request, so asking never holds
  an invitation back. Its check after the form records `failed`, says so in the
  thread, and keeps Approve blocked, so an error fails safe. apply 6's check on
  the Approve click falls back to the row's verdict and tells the clicker, so an
  error there fails safe too.
- Read an admin's legal name on the admin's own account, named at the top of
  the query as `account(slug: <admin>) { legalName }`. Open Collective grants
  the host the right to see an applicant's private profile only there. Through
  `members { account { legalName } }` the API answers null whether the name is
  set or not, which looks exactly like a missing name.
- An outcome the applicant did not ask for tells them nothing. `approved`
  and `rejected` email the applicant, who is owed the answer, but only once the
  pipeline has invited them to the form or they have submitted it. A decision that
  lands before both, such as a move from another host approved on the spot, sends
  neither the invitation nor a closing email. Two things prevent both emails:
  apply 3 checks Open Collective just before inviting, and the decision branch
  routes a row neither invited nor submitted to a record with no email node. `resigned` is not a
  decision, so its branch ends at the data table and Slack thread with no email
  node, and a misread host costs only a row edit. Keep any future outcome
  of this kind on a branch that cannot reach a send.
- Approval waits for every admin's legal name. apply 3 checks the admins on
  Open Collective after the form, reminds the applicant, and ends with a final
  call in the thread, at the latest after a fixed time limit, so a check that
  never succeeds blocks nothing for good. apply 6 refuses Approve until the
  check passes, unless
  the final call was made or the application was escalated, and then says the
  approval was an override. The invitation never waits for a legal name. Any
  form, email, or message asking for one asks firmly and says where it goes on
  Open Collective: Dashboard, Settings, Info, the Legal name field.
- Approval waits for every admin to be screened against the sanctions lists,
  with no override. apply 3b screens each admin's legal name, read on the
  admin's own account, through OpenSanctions, and records `sanctions_check` on
  the row. apply 6 refuses Approve unless every admin is clear or each possible
  match is in `sanctions_clearances`, marked as not the same person by someone
  in `SLACK_DECIDERS` with a reason, for the same admin, listed entry, and name
  fingerprint. Confirm screens the live admins again before deciding. A missing
  legal name, a failed or partial answer, or a new admin blocks, and so the
  legal name final call no longer opens Approve on its own. A match never
  rejects, decides, or emails anyone. Only the legal name goes to
  OpenSanctions, by POST, never a slug, an address, a country, or another
  answer. A country could only hide a match: the applicant picks it, and
  OpenSanctions lowers the score of a listing in another country. No legal
  name goes into a column, a Slack message, or the model's
  input, and an OpenSanctions error is recorded by its status code alone,
  because its body can echo the query. The fingerprint in
  `sanctions_screened` is an unkeyed hash a guessed name can be tested
  against, so treat it as personal data. No `sanctions_*` column reaches the
  model. The gate binds the
  Slack buttons only: a host admin can still approve on the Open Collective
  dashboard, so never describe it as more than that.
- Every payee is screened before the payment message is posted. payments 4 reads
  the payee's legal name through the expense, sends it to OpenSanctions as apply
  3b does, and drops it in the node that reads the answer. The display name is
  sent when no legal name is set, and the message says so. A payee who could not
  be screened is never `ok`. The screen decides nothing: it warns the person who
  pays. No name of a payee goes into a column, a Slack message, or a draft. The
  screening helpers are the same text in apply 3b, apply 6, and payments 4, and
  `check-workflows.py` fails when they differ.
- Timers are derived from timestamps by the scheduled runs, never from Wait
  nodes.
- Config comes from the env vars in `automation/.env.example`. Credentials
  are referenced by name from n8n's credential store, never inline.
- Before any test with shortened timers: keep `DRY_RUN=true`. The instance
  uses production Open Collective data. DRY_RUN protects mail, not state: a test
  still advances real rows, so a row marked `form_invited` never gets its real
  invitation, and a rehearsal submission puts the tester's address in
  `contact_email`, which the closing email after a submitted form prefers over
  `applicant_email`.
  Delete any row a rehearsal touched rather than repairing it. The sweep
  recreates it, and clearing timestamps alone leaves the address behind.
- Email copy lives in `automation/emails/*.md` and is embedded verbatim in the
  sending workflow's render step. Change both in the same pull request, which
  `check-workflows.py` check 10 enforces in both directions. Before a decision,
  never write as if this application will be approved: "before we can process the
  application", not "before we can approve it". Leave out a check that found
  nothing. The `change-wording` skill has the rules for applicant text.
- A system prompt lives in `automation/prompts/*.system.md` and in the node that
  sends it. The workflow uses only its own copy. Change both together. Check 14
  fails when the texts differ, but not when a node joins or picks them wrongly.
- `automation/scripts/export-workflows.py` overwrites every export with the live
  version, in the node and key order of the file. After a deploy, an empty
  `git diff` from it proves that the instance runs `main`.
- Name workflows `apply <step> — <what it does>`, long and descriptive, in
  pipeline order. A workflow that is not a step uses `ops — <what it does>`.
- The Open Collective MCP lists queries and types but no mutations. A mutation it
  does not find can still exist. Ask the public API, which needs no token, for
  `{ __schema { mutationType { fields { name args { name } } } } }`.
- What an Open Collective webhook carries depends on its type.
  `collective.apply` has `data: {}` and only the top-level `CollectiveId`, so
  the application is re-fetched from the GraphQL API. `collective.approved` and
  `collective.rejected` carry `data.collective` (id, slug, name) and
  `data.host`. apply 1a picks the row by that slug and confirms with a single
  API call for that Collective, never acting on the payload alone, because Open
  Collective signs nothing and only the key in the URL vouches for the caller. An
  event naming no Collective matches no row, and the apply 1b sweep catches anything missed. Check a real
  webhook execution before writing a rule about the payload.
- Never write adjacent closing braces inside a `{{ }}` expression. n8n ends
  the expression at the first `}}`, so space them (`} }`) in inline GraphQL or
  nested JSON. The UI shows `[ERROR: invalid syntax]` and `validate_workflow`
  misses it. The expression's own closing delimiter stays `}}`.
- n8n is credited in the documentation, not in every message.
  `appendAttribution` is off on the form, applicant emails, and Slack messages,
  a documented setting and no license breach. n8n's white-labeling agreement
  covers embedding the editor, which this project does not do. Name n8n in the
  public documentation and the AI and tooling policy, kept accurate.
- CI enforces some of these rules. The rest are your responsibility.
  `automation/scripts/check-workflows.py` runs on every pull request and fails
  on any of the following:
  - Disabled nodes
  - Truncated expressions
  - An email render step that does not read `DRY_RUN`
  - Any answer key missing from a label list
  - A data table not referenced by name
  - Workflows with no timezone
  - A stale form label or dropdown option
  - `$env` reads missing from `docker-compose.yml` or `automation/.env.example`
  - Model requests that skip redaction or read an address column
  - Email copy that differs from `automation/emails`
  - An export with no entry in the id map of `export-workflows.py`
  - A model prompt that differs from `automation/prompts`
  - A sanctions screen that sends more than a legal name, or a
    model request that reads a `sanctions_` column
  - A follow-up that skips a started form, reminds someone still filling it in,
    or an email that prefers the contact address before the form is submitted
  - A closing email to an applicant neither invited nor with a submitted form

  `check-workflows.py` reads only the exports. Run it locally before you push.
- Change a workflow in its export, never on the instance. There is no staging:
  the one n8n instance is production, a save there is live at once, and the
  deploy timer puts the version from `main` back within ten minutes. So edit
  `automation/n8n/*.json` on a branch, with a script that asserts each text it
  replaces occurs exactly once, and let the merge deploy it. An agent only reads
  from the instance. Each merged state must be right if a sweep fires that
  minute.
- Name the output when a node reads another that can fail. `$('Node').first()`
  follows the first connection it finds, and with an error output wired to the
  same reader that can be the empty error branch. Write `first(0)`.
  `automation/test/slack-decision.py` runs apply 6 with its real connections,
  because no check of a single node sees this.
- Static data from `$getWorkflowStaticData` is saved when a run ends, failed runs
  included, but not when it is killed or started from the editor. Record that a
  run succeeded, never that it started. A save replaces the whole object, so of two
  runs at once the last one wins. Sibling branches run from the top down, and the
  lowest runs only when every branch above it finished without an error.
- Nothing sensitive may be in the run when it reaches a Wait node, which stores the
  run's data. Send nothing sensitive through the SSH node, which does not check
  which server answers. Use HTTPS.
- Never activate a workflow without asking. A new workflow is deployed
  inactive, and a changed one keeps the state it had. Activation is the user's
  explicit call, every time. A pull request that adds an export says so when it
  is opened and again at the merge, and the agent hands the operator the command
  that publishes it once the deploy has created it, with its live id:
  `ssh debian@{VPS_HOST} 'cd ~/community/automation/infra && docker compose exec -T n8n n8n publish:workflow --id=<id>'`.
  A running n8n applies it within seconds, with no restart. Publish a callee
  before its caller. `ose-inactive-workflows.timer` posts to Slack while one
  waits, but never rely on that alert to tell the user.

## Infra on the box (`automation/infra/`)

The box is one Scaleway instance, built by `tofu/scaleway-box/` and installed
by `bootstrap.sh`. A copy of this setup elsewhere follows the same path, as
the `new-instance` skill in `.claude/skills/` describes.

- The operator runs every command on the box. An agent never logs into it
  with `ssh` or `scp` and never asks for `ssh-add` so it can. It writes
  one-shot `ssh debian@{VPS_HOST} '...'` commands for the operator's laptop,
  says what output to expect, and waits for the pasted result. In the chat the
  command carries the real host when the agent knows it, from the outputs of
  the operator's local tofu state, so it runs as pasted. Only the repository
  keeps `{VPS_HOST}`. The `operator-command` skill says how to write one that
  works the first time. Never a block
  to paste into an open session, and never one ending in `exit`: a passphrase
  prompt swallows the paste, the rest runs on the laptop, and `exit` closes
  the operator's terminal.

- A merge to `main` changes production infra, not only workflows. With
  `ose-deploy.timer` installed, `deploy.sh` applies a changed
  `docker-compose.yml`, `Caddyfile`, unit file, or `apt/` setting within ten
  minutes, switches on every timer in git but `ose-deploy.timer`, then syncs the
  workflows. A new n8n tag upgrades production on the next run, after a backup.
  Write the pull request knowing it deploys itself.
- Nothing is set up on the box by hand. A unit, timer, or setting the box
  needs is a file in `automation/infra/` that `deploy.sh` installs. Never write
  "run this on the box" into a pull request as a step. Prefer a check that runs
  on every deploy over one triggered by a file change, because the run that
  brings a feature still executes the previous `deploy.sh`.
- A new variable in the compose file must reach the box's `.env` before the
  merge. `deploy.sh` never edits `.env`, and a compose file naming a variable
  `.env` lacks stops the whole run. Say so in the pull request. Mark a
  non-secret variable `# box: must match` in `.env.example` when the box must
  run its value, and `ose-env-drift.timer` alerts until it does. Remove a marked
  variable from the box only after the deploy that drops it. When a marked value changes, an alert
  between the edit of `.env` and the deploy is expected and clears itself. A
  workflow reading a new `$env` variable needs it in the compose file and
  `.env.example` too, or CI fails. Read it as `$env.NAME`, because CI fails a
  `$env` use it cannot name, such as destructuring.
- A new data table column is added by the deploy, from the docs. Every run
  calls `create-data-table.py` from `automation/docs/data-tables.md` before the
  workflow sync, and stops if it cannot add one. Never add a column by hand
  ahead of a merge.
- An empty required value stops the deploy too. `REQUIRED_VALUES` in
  `deploy.sh` lists what the stack needs, plus `DRY_RUN_RECIPIENT` while
  `DRY_RUN` is not `false`. A new variable that must never be empty goes in that
  list in the same pull request. The run stops before anything changes.
- The infra marker is what makes a failed apply retry.
  `~/.local/state/ose-deploy/infra-applied` names the last commit whose infra
  was applied, and the next run applies everything after it. It moves as soon as
  the infra apply succeeds, before the workflow sync, so a failing export never
  re-applies the infra. Deleting it
  forces a full apply, which recreates Caddy.
- Run the infra tests before you push a change to a script.
  `automation/test/deploy-infra.sh`, `alert-slack.sh`, `backup-upload.sh`,
  `backup-key.sh`,
  `check-workflows-env.sh`, `check-workflows-email.sh`, `check-workflows-ids.sh`,
  `check-workflows-follow-up.sh`,
  `check-workflows-sanctions.sh`, `check-n8n-version.py`, `check-env-drift.py`,
  `check-inactive-workflows.py`,
  `check-workflow-recovery.py`, and `sync-workflows.py` stub every external
  command. `automation/test/bootstrap-smoke.sh`, `caddy-routes.sh`,
  `public-webhooks.py`, `refused-email.py`, `early-form-start.py`, and
  `restore-rehearsal.sh` need Docker. CI runs all of them and
  `tofu validate`. Each test fails loudly when a helper dies under `set -e`, because a silent stop reads as a pass.
- Back up off the box before a manual change to it. A change the deploy does not
  make, such as moving an existing box onto the timer, starts with a fresh dump
  and a verified off-box copy, as `automation/infra/README.md` describes. Local
  dumps share the database's disk.
- Each hostname lets through only what its users need. The applicant host serves
  the form paths and 404s the rest. The admin host lets in two POST requests,
  `/webhook/oc-events` with the key in `OC_WEBHOOK_KEY` and
  `/webhook/slack-interactions` with a Slack signature, redirects
  `/form-waiting/*` to the applicant host, and 404s the rest. The editor and the
  API listen on `127.0.0.1:5678` on the box, and a person reaches them through
  `automation/scripts/n8n-tunnel.sh`. The bare domain only redirects to the
  website and reaches nothing. Opening a path changes the Caddyfile and
  `automation/test/caddy-routes.sh` in the same pull request, never a catch-all
  `handle`. Caddy matches the cleaned path but forwards the raw one, so
  `clean_path_only` refuses dot segments and encoded separators before any rule
  runs. Keep it first in both sites.
- A public webhook must survive a stranger. A request that fails a run posts an
  alert, so the nodes before the check never throw on a malformed body. A new
  webhook gets an authentication Caddy or its first nodes check, a body limit, and
  hostile cases in `automation/test/public-webhooks.py`.
- The operator opens the tunnel, never an agent, since it is an SSH login. When
  the `n8n_*` tools or `export-workflows.py` report a refused connection, ask for
  it with the `n8n-tunnel` skill. Alerts name a workflow id and an execution id
  and never link to the editor, because nobody else could open the link.
- Nothing that costs money is created without a yes to its price.
  `tofu/backup-storage/` and `tofu/scaleway-box/` are applied from the
  operator's laptop, and only after the operator says yes to the named
  resources and their monthly price. Choosing a direction is not that yes.
  `tofu/scaleway-box/` creates billed resources and a protected instance.
  State for each stays local and gitignored. Keep a copy of the production
  state outside any worktree, because removing a worktree deletes it.
- Scaleway blocks outbound SMTP until the Organization is verified. n8n
  sends every email through the relay on port 587, so a box in an
  unverified Organization sends nothing. The apply then stops at the security
  group with `your account is not trusted`, after the addresses exist and
  bill. Verify the Organization (identity verification, KYC) before ordering.

## Writing docs

- Never write a count of things that change. "Nine checks" goes stale when
  one is added. Name what the things do, or say "every check" or "the rest". A
  number that names something, such as "check 9" or "apply 5", is fine.

## Commit conventions

- Use conventional commits: `feat:`, `fix:`, `docs:`, `ci:`, `chore:`.
- Two licenses apply by path. `automation/` is MIT (software), everything else
  CC-BY-4.0 (content). Do not introduce material incompatible with the license
  of the path you are touching.
