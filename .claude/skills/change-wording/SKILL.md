---
name: change-wording
description: Use when someone asks to change, reword, shorten, translate, or add a sentence to anything the application pipeline says to people, such as an email to applicants, a Slack message reviewers read, or the text of the application form. Use it especially when the person asking does not work in n8n or code and expects to see the result before it goes live.
---

# Change what the pipeline says

The person asking usually knows the wording they want and nothing about n8n. Your
job is to find every place the text lives, change every copy together, show the
person the result, and ship it through a pull request. They never open n8n, and neither do
you: the live instance is changed only by merging to `main`.

The previews need Docker running and Python 3.9 or newer. If either is missing,
point them at "What you need on your machine" in `automation/README.md` before
you start.

Talk to them in their language and in plain words. Say "the rejection email", not
"Render decision email". Show the message, not the diff.

## 1. Pin down what changes

Restate the request as the message or messages it touches and the new wording, and
get a yes before editing. If it is vague ("make it friendlier"), draft the new text
and let them correct it. If the new wording promises something, such as "reply and
we will help" or "within two days", ask whether OSE will really do it.

Text for applicants follows these rules. Tell the person when their wording breaks
one, and offer another:

- Say only what the applicant needs to know or do. Leave out a check that found
  nothing.
- Before the decision, never sound as if this application will be approved. Write
  "before we can process the application", not "before we can approve it".
  Saying who approves, or how, is fine.
- Ask for a legal name firmly, say why, and say where it goes. Never call it
  optional. AGENTS.md says where it goes.

The following table shows where each kind of text lives:

| They mean | It lives in | Notes |
|---|---|---|
| An email to applicants | `automation/emails/<name>.md` and the same text in the render node that sends it | The README "Email templates" tables map the invitations and closing emails to files. For the rest, search for a phrase. Check 10 fails if the two copies differ. |
| A Slack message | The `Render ...` Code node feeding that Slack node | `message-preview.py --all` lists every message with its node name. |
| Form wording | `automation/n8n/form-ose.json` | Page titles, descriptions, and Custom HTML are wording. A field's label is not wording, as the following list explains. |

Find the node by searching the exports for a phrase from the current text.

These are not wording changes. Say so, and handle them under the AGENTS.md rules
rather than this skill:

- A new label for a form field. The label is the key the answer is stored
  under, and the invitation email's prefill link uses one of the labels.
- A new placeholder in an email. The render node must supply its value.
- A change to who gets an email, or when. That is the pipeline's logic.
- An edit to the model prompts in `automation/prompts/`. They need the model
  tests.

## 2. Edit

1. Work in a worktree: `.claude/scripts/worktree.sh new <branch>`.
2. Invoke the `n8n-skills:n8n` skill, as AGENTS.md requires before touching any
   workflow, even an export you will never upload by hand.
3. Change the exports in `automation/n8n/` with a small Python script, never by
   hand and never on the live instance. Load the JSON, replace the old text in
   the named node, assert it occurred exactly once, and write it back with
   `json.dump(doc, f, indent=2, ensure_ascii=False)` plus a final newline. That
   reproduces the file byte for byte apart from your edit. A node that exists in
   both intake workflows, such as `Render decision email`, changes in both.
4. For an email, make the same change in its `automation/emails/*.md` file.
5. Keep placeholders such as `{{ collective_name }}` exactly as they are.
6. Email copy sits inside a JavaScript template literal, so never put a backtick
   or `${` in it. Check 10 fails either one.
7. Emails go out as plain text with the line breaks the template has. Wrap new
   lines by hand at about the width of the lines around them, as the existing
   copy does.

## 3. Show it, and repeat until they are happy

Show the changes on the one review page. "Show it" in the `message-preview`
skill says how. The page marks what changed, so the person sees the new wording
beside the old without reading code.

- For emails and Slack messages, you must use the `message-preview` skill.
- For form pages, you must use the `form-preview` skill.

Ask whether it reads right. Change and preview again until they say yes.

## 4. Check and ship

Run the workflow check:

```bash
python3 automation/scripts/check-workflows.py
```

It must pass. Then commit, push, and open a pull request. Give it a short
description: why, and what text changed, quoted before and after. Add the
`Generated-by` line from AGENTS.md. Wait for CI, which renders every message
again.

Merge only when they say so. Merging is publishing: within ten minutes the box
deploys `main` to the live instance. The next real applicant reads the new text.

## 5. Confirm it is live

Wait for the deploy, about ten minutes after the merge. Then, in your worktree,
with `N8N_API_URL` and `N8N_API_KEY` set as "Providing the n8n API key to Claude
Code" in `automation/README.md` describes, and the tunnel open, as the `n8n-tunnel`
skill describes:

```bash
git fetch origin && git checkout --detach origin/main
python3 automation/scripts/export-workflows.py
git status --short automation/n8n
```

It reads the live workflows into the exports and changes nothing on the instance.
An empty `git status` means the
live instance runs exactly what was merged. Tell them it is live, or what differs.

Without the API key you cannot check this. Say so rather than claim it is live. A
failed deploy posts an alert to the reviewers' Slack channel, so no alert there
within half an hour is a good sign, not proof.

## Common mistakes

- Changing the `.md` file and not the node, or one intake workflow and not the
  other. Check 10 catches both, but only if you run it.
- Showing the person a code diff instead of the preview.
- Touching `DRY_RUN` or any setting. Wording never needs it.
- Putting a real Collective, person, or address in the preview samples. The
  repository is public.
