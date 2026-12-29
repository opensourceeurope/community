---
name: message-preview
description: Use when a change touches the text of a Slack message or an email the pipeline sends, such as a "Render ..." Code node that feeds a Slack or email node, a file in automation/emails, its wording, emoji, placeholders, or escaping, or when someone asks what a message or email looks like. Use it also before calling such a change done, because nobody can judge a message from the code that builds it.
---

# Preview Slack messages and emails

Every Slack post and email in `automation/n8n/` is fed by a Code node that builds
it. The export shows the template, never the message. The following appear only
when the node runs:

- Placeholders
- Escaping
- Emoji
- The prefilled form link
- The continuation of long replies

`automation/scripts/message-preview.py` runs the committed nodes in a throwaway
container on the n8n image that production runs, with sample input from
`automation/test/fixtures/message-preview.json`. Nothing is posted or sent.

## Run it

Edit the export in your worktree first, then:

```bash
python3 automation/scripts/message-preview.py --out /path/to/out
python3 automation/scripts/message-preview.py --node "Render reminder" --out /path/to/out
python3 automation/scripts/message-preview.py --all --out /path/to/out
```

Put `--out` in your scratchpad. With no `--node`, it renders every message whose
node this branch changed, before and after. The before version is `origin/main`
at the point where the branch left it, so changes merged since then are not shown as yours. If it prints
`no message differs`, nothing changed and it writes no page. `--node` takes the
render node or the Slack or email node it feeds. The run writes `index.html` into
`--out`, and `builder-links.txt` with one Block Kit Builder link per Slack message, in
the order it printed them. It also writes `messages.json`, the same
previews as data, which `review-preview.py` draws. It exits 1 if a node threw or
sent nothing for its sample.

## Show it

Show the reviewer one page on localhost. The page holds every message, email,
and form page that the branch changed. The reviewer opens no Builder tab per
message. Follow these steps:

1. Read the messages yourself first, and fix anything wrong.
2. Run `git fetch origin`. The page compares with your local `origin/main`. An
   old copy shows changes from `main` as changes of the branch.
3. Start `review-preview.py` in the background (Bash `run_in_background`). It
   runs this script and `form-preview.py` for what the branch changed. Then it
   serves the result on 127.0.0.1 only:
   ```bash
   python3 automation/scripts/review-preview.py --out /path/to/out --serve 8777
   ```
   The script takes the port before it starts the containers. If the port is
   busy, the script stops at once and says so. Pick another port.
4. Wait for the line `serving http://127.0.0.1:8777/`. Then run
   `open http://127.0.0.1:8777/` and give the user the URL.
5. Tell the user which items changed and what to look at, one line each. Quote
   the changed line in your reply when the change is easy to miss.
6. After the next change, run the script again with the same `--out` and without
   `--serve`. The server that still runs shows the new page when the user
   reloads it.
7. Stop the server when the user is done.

The user then reviews every change of the branch on one page.

The page draws each Slack message from the blocks that Slack shows. It draws the
following parts of a message:

- Emoji
- Bold and italics
- Links
- Quotes
- Buttons

The before and after cards mark the following changes:

- Added words are green, and removed words are red. The page marks a bold,
  italic, or code span as one piece.
- An added or removed button has a colored outline. A note says when the buttons
  only changed order.
- A note under the card names a field that the card does not draw, such as
  `thread_ts` or the style of a button, with both values.

A changed node often renders some messages that did not change. The page hides
them behind a button that shows them. Each Slack card keeps its Block Kit
Builder link, which is the exact Slack picture. Point the user to the link when
the look of a message matters. Two examples are a long message and blocks that
the page does not draw.

To show a message that the branch did not change, run this script alone with
`--node` or `--all`. Give the user each Slack message as its labeled Builder
link from `builder-links.txt`. Never give the user the script's own
`index.html`, which shows raw text only.

## Change the samples

Follow these rules for the sample data:

- A new message needs a fixture entry, or the script stops and names it. An entry
  lists its `feeds` in order: one per `$('...')` the node reads, and the last one
  is the node's input. CI runs `--all`, so a missing entry fails the pull request.
- To show a variant, such as another verdict or an empty description, add a row
  to that entry's input rather than a new entry. Each row renders as a message.
- The data is invented and this repository is public. Never put a real
  Collective, person, or address in it. Keep the hostile samples such as `<!channel>`: they
  show that `escapeSlack` still works.

## What the preview does not show exactly

The preview differs from the real message in the following ways:

- Emails render as if `DRY_RUN` were `false`, so the subject is the applicant's.
  In a dry run, when `DRY_RUN` is anything but `false`, the subject names the
  intended recipient instead and the mail goes to `DRY_RUN_RECIPIENT`. Line
  breaks in the body are the ones the template has.
- The workflows post Slack text, and Builder only renders blocks, so each message
  is shown as `section` blocks. Bold, italics, emoji, links, and line breaks match.
  Builder drops leading spaces that indent a line, so judge indentation from the
  raw text on this script's own page.
- The review page draws the Slack markup itself. It has a picture for each
  emoji that the workflows use. It shows any other shortcode by name in a gray
  box, so a typo stays visible. When the review page and Builder differ, Builder
  is right.
- A section holds 3000 characters, so a longer Slack message appears as several
  sections in Builder. It still posts as one message.
- Thread links and mentions point at sample IDs and go nowhere.
- The dialogs of apply 6 are not covered, because an HTTP Request or Respond to
  Webhook node sends them. To see one, run the Code node that builds it with
  `run_all()` from the script. Point the script's `ENV_EXAMPLE` at a copy of
  `automation/.env.example` with `SLACK_DECIDERS` set to the ID in your sample
  click. An empty list renders a refusal, and the shell's environment is not read.
  Give a feed for every node the code reads by name. Then open
  `https://app.slack.com/block-kit-builder/#` followed by the URL-encoded view.
