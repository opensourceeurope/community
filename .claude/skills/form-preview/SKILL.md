---
name: form-preview
description: Use when a change touches the application form (form-ose.json, apply 4) and someone wants to see a page as an applicant would, or before calling a form change done. It takes screenshots of form pages in a local, throwaway n8n with a headless browser, without touching the production instance or opening a browser.
---

# Preview form pages

The form is client-rendered and n8n filters its custom HTML and CSS, so reading
the export or fetching the live form proves nothing about what an applicant
sees. `automation/scripts/form-preview.py` renders the pages in n8n itself. It
starts a throwaway container from the same n8n image that production runs, and
imports one preview workflow per page. A Playwright container then takes a
screenshot of each page. The script removes both containers and their network
afterwards. Nothing reaches the production instance.

## Run it

The following commands preview one page, every page, and one page from an
edited export:

```bash
python3 automation/scripts/form-preview.py --page "Form page 5" --out /path/to/out
python3 automation/scripts/form-preview.py --all --out /path/to/out
python3 automation/scripts/form-preview.py --export /path/to/edited.json --page "Form page 6"
```

It prints one PNG path per page, then the path of an `index.html` in `--out`
that shows every PNG there. Use the scratchpad for `--out` and for edited
exports.

It also writes the text of each page to a `.txt` file beside the PNG, with the
same name. Each field appears as what it shows, such as
`[choice: Germany, of {N} options]`.

## Share them

Read the PNGs yourself first, and fix anything wrong before the user sees it.

For a change on a branch, show the one review page. The page also holds the
Slack messages and emails of the branch. Follow "Show it" in the
`message-preview` skill:

```bash
python3 automation/scripts/review-preview.py --out /path/to/out --serve 8777
```

The page shows every form page that the branch changed or removed. The before
side comes from where the branch left `origin/main`, and the after side from the
checkout. The page marks the changes as follows:

- In the text of the page, green marks added words and red marks removed words.
- On the screenshots, a green band marks what is new or different on the after
  page, and a red band marks what the before page had and the after page lost.

A block that an insertion pushes down gets no band. Two blocks that swap places
show as one block lost and one block added. The script cannot screenshot the
start page or an ending, so the page compares their settings in the export.
`--no-messages` leaves out the messages.

For pictures the branch does not hold as a change, such as a page with a variant
fixture, serve this script's own gallery instead:

1. Put the pictures the user should see into one `--out` folder, with names
   that say what each one shows and number them in reading order, for example
   `1-admin-page.png` and `2-admin-page-no-admin-list.png`. Several runs can
   write into the same folder, or you can copy the PNGs in afterwards.
2. Start the server in the background (Bash `run_in_background`). It rebuilds
   the gallery and serves it on 127.0.0.1 only:
   ```bash
   python3 automation/scripts/form-preview.py --serve-only --serve 8765 --out /path/to/out
   ```
   Passing `--serve 8765` to a normal run serves straight after it.
3. Wait until `http://127.0.0.1:8765/` answers, then run
   `open http://127.0.0.1:8765/` to show it to the user. Give them the URL as
   well, along with one line per picture saying what to look at.
4. If the port is taken, pick another. Leave the server running while the user
   reviews, and stop it when they are done.

The script reads the following inputs:

- `--export` defaults to `automation/n8n/form-ose.json`. To preview a change
  before it is in the export, write an edited copy of the export and point
  `--export` at it.
- `--fixture` defaults to `automation/test/fixtures/form-preview.json`. It
  holds the sample data, keyed by node name. A page whose expressions read
  `$('Some node')` gets a stub node of that name returning the fixture entry.
  The script stops and names any node the fixture lacks. To show a variant,
  such as a row with an empty column, copy the fixture and change that entry.

The fixture's data is invented. Never put a real Collective, person, or address
in it. This repository is public.

## What it does not cover

The preview has the following limits:

- `Form page 1` is the start page and cannot be previewed this way. To see it, copy
  that node alone into a workflow with a fixed id. In a container of the n8n image
  that production runs, import it, publish it with `n8n publish:workflow`, and then
  start n8n, with `WEBHOOK_URL` set to the address the browser uses. Then take a
  screenshot of `/form/apply-ose`.
- The script renders one page in isolation. It does not walk the branches,
  check that answers are stored, or run the persist nodes. Those need their own tests.
- Fields come out empty unless the page itself sets `defaultValue`, as
  `Form page 6` does.

## When it fails

A failed page is saved as `failed-<page>.png` and the last n8n log lines are
printed. The usual causes are an expression that does not parse, often
adjacent `}}` inside the expression, and a fixture entry with the wrong shape,
such as an `answers` column that is not a JSON string.

The script needs Docker. The first run pulls the Playwright image, which takes
a few minutes.
