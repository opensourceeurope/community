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

Show the reviewer one page on localhost. It holds every message, email and form
page the branch changed, so they need no Builder tab per message:

1. Read the messages yourself first and fix anything wrong.
2. Start the review page in the background (Bash `run_in_background`). It runs
   this script and `form-preview.py` for whatever the branch changed, then serves
   the result on 127.0.0.1 only:
   ```bash
   python3 automation/scripts/review-preview.py --out /path/to/out --serve 8777
   ```
3. Wait until it prints `serving http://127.0.0.1:8777/`, then run
   `open http://127.0.0.1:8777/` and give the user the URL. If the port is taken
   it says so: pick another, with `--serve-only` to skip the rerun.
4. Tell them which items changed and what to look at, one line each. Quote the
   changed line in your reply when the change is easy to miss.
5. Leave the server running while they review, and stop it when they are done.

The page draws each Slack message from the blocks Slack shows, with emoji, bold,
links, quotes and buttons. It marks added and removed words, and an added or
removed button, on the before and after cards. Rows of a changed node that render
the same are folded behind a toggle. Each Slack card keeps its Block Kit Builder
link, which is the exact Slack picture. Point the user at it when a message's
look matters, such as a long one or one with blocks the page does not draw, and
not as the default. `builder-links.txt` still lists every link.

Run this script alone, with `--node` or `--all`, for a message the branch did not
change, or to check output in the terminal. Its own `index.html` shows raw text
only. The review page reads the `messages.json` it writes beside it.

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
- The review page draws Slack's markup itself. It knows the emoji the workflows
  use and shows any other shortcode by name in a grey pill, so a typo stays
  visible. Builder is the reference when the two disagree.
- A section holds 3000 characters, so a longer Slack message appears as several
  sections in Builder. It still posts as one message.
- Thread links and mentions point at sample IDs and go nowhere.
