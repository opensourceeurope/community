#!/usr/bin/env python3
"""Checks how review-preview.py draws and marks messages, without docker or n8n.

The page is how a reviewer judges a change to what the pipeline says, so a mark that lands
inside an emoji or a link, a quote drawn wrong, or a changed message filed as unchanged
would mislead them quietly. Each case feeds the script's own functions a message and
asserts on the HTML they return.

    python3 -B automation/test/review-preview.py

Prints one line per case and exits non-zero if any case failed.
"""
import importlib.util
import json
import os
import re
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
spec = importlib.util.spec_from_file_location(
    "review_preview", os.path.join(ROOT, "automation", "scripts", "review-preview.py"))
rp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rp)

PRIVATE = re.compile("[\ue000-\ue006]")
failures = []


def case(name, condition, detail=""):
    print(("ok   " if condition else "FAIL ") + name)
    if not condition:
        failures.append(name)
        if detail:
            print("     " + detail[:600])


def slack(text, blocks=None):
    item = {"text": text}
    if blocks:
        item["blocks"] = blocks
    return item


def buttons(*labels):
    return {"type": "actions", "elements": [{"type": "button", "text": {"type": "plain_text", "text": label}}
                                            for label in labels]}


# A changed emoji is marked whole and still drawn as an emoji.
_, cells = rp.pair_cards(slack(":warning: Check this"), slack(":white_check_mark: Check this"))
case("a changed emoji is drawn and marked whole",
     '<ins><span class="emoji" title=":white_check_mark:">' in cells[1]
     and '<del><span class="emoji" title=":warning:">' in cells[0], cells[1])

# A changed link never carries a mark inside its href.
_, cells = rp.pair_cards(slack("See <https://example.org/a|the docs>."),
                         slack("See <https://example.org/b|the docs>."))
hrefs = re.findall(r'href="([^"]*)"', "".join(cells))
case("a mark never lands inside an href",
     all(not PRIVATE.search(href) and "<" not in href for href in hrefs)
     and '<ins><a href="https://example.org/b"' in cells[1], " ".join(hrefs))

# >>> quotes the rest of the message, written raw or as an entity.
for prefix in (">>>", "&gt;&gt;&gt;"):
    drawn = rp.mrkdwn(f"Intro\n{prefix} Hi,\n\nBye")
    case(f"{prefix} quotes every line after it",
         drawn.startswith("<div>Intro</div><blockquote><div>Hi,</div>")
         and drawn.endswith("<div>Bye</div></blockquote>") and "&gt;" not in drawn, drawn)

drawn = rp.mrkdwn("&gt; quoted\nnot quoted")
case("> quotes one line",
     drawn == "<blockquote><div>quoted</div></blockquote><div>not quoted</div>", drawn)

# An added quote line keeps its quote and its mark.
_, cells = rp.pair_cards(slack("Hello"), slack("Hello\n> new line"))
case("an added quote line is quoted and marked",
     "<blockquote><div><ins>new line</ins></div></blockquote>" in cells[1], cells[1])

# Applicant text stays text: an escaped ping is not a mention.
drawn = rp.mrkdwn("&lt;!channel&gt; and <!here>")
case("an escaped ping stays text, a real one is a mention",
     drawn.startswith("<div>&lt;!channel&gt; and ") and '<span class="mention">@here</span>' in drawn,
     drawn)

# A bare URL is linked, and an underscore in it does not turn into italics.
drawn = rp.mrkdwn("Book: https://cal.example/b#a_b_c_d. Done _now_")
case("a bare URL is linked and keeps its underscores",
     '<a href="https://cal.example/b#a_b_c_d"' in drawn and "<em>now</em>" in drawn
     and drawn.count("<em>") == 1, drawn)

# The blocks are drawn, not the fallback text, and a new button is marked.
before = slack("fallback", [{"type": "section", "text": {"type": "mrkdwn", "text": "*Ready*"}},
                            buttons("Approve", "Reject")])
after = slack("fallback", [{"type": "section", "text": {"type": "mrkdwn", "text": "*Ready* now"}},
                           buttons("Approve", "Reject", "Ask")])
_, cells = rp.pair_cards(before, after)
case("blocks are drawn instead of the fallback text",
     "fallback" not in cells[1] and "<strong>Ready</strong>" in cells[1], cells[1])
case("an added button is marked and the others are not",
     '<span class="btn  ins">Ask</span>' in cells[1] and "btn  ins\">Approve" not in cells[1]
     and " del\"" not in cells[0], cells[1])
case("a message whose buttons changed is not the same",
     not rp.same(before, after) and rp.same(before, json.loads(json.dumps(before))))

# A block added between two kept ones is marked and the others are not.
before = slack("", [{"type": "section", "text": {"type": "mrkdwn", "text": "One"}},
                    {"type": "section", "text": {"type": "mrkdwn", "text": "Three"}}])
after = slack("", [{"type": "section", "text": {"type": "mrkdwn", "text": "One"}},
                   {"type": "section", "text": {"type": "mrkdwn", "text": "Two"}},
                   {"type": "section", "text": {"type": "mrkdwn", "text": "Three"}}])
_, cells = rp.pair_cards(before, after)
case("an added block is marked and the kept ones are not",
     cells[1].count('<div class="section">') == 3 and "<ins>Two</ins>" in cells[1]
     and "<ins>One" not in cells[1] and not PRIVATE.search(cells[1]), cells[1])

# Emails are marked in subject and body.
_, cells = rp.pair_cards({"to": "a@example.org", "subject": "Hello", "body": "Dear you,\nBye"},
                         {"to": "a@example.org", "subject": "Hello there", "body": "Dear you,\nSee you"})
case("an email is marked in subject and body",
     "<ins> there</ins>" in cells[1] and "<del>Bye</del>" in cells[0]
     and "<ins>See you</ins>" in cells[1], cells[1])

# What message-preview.py writes becomes items with the right status, folding the rest.
previews = [
    {"name": "Render new", "files": ["a.json"], "sides": [
        {"title": "before", "present": False, "error": None, "messages": []},
        {"title": "after", "present": True, "error": None, "messages": [slack("hi")]}]},
    {"name": "Render changed", "files": ["a.json"], "sides": [
        {"title": "before", "present": True, "error": None, "messages": [slack("a"), slack("b")]},
        {"title": "after", "present": True, "error": None, "messages": [slack("a"), slack("c")]}]},
    {"name": "Render same", "files": ["a.json"], "sides": [
        {"title": "before", "present": True, "error": None, "messages": [slack("a")]},
        {"title": "after", "present": True, "error": None, "messages": [slack("a")]}]},
    {"name": "Render broken", "files": ["a.json"], "sides": [
        {"title": "before", "present": True, "error": None, "messages": [slack("a")]},
        {"title": "after", "present": True, "error": "boom", "messages": []}]},
    {"name": "Render new broken", "files": ["a.json"], "sides": [
        {"title": "before", "present": False, "error": None, "messages": []},
        {"title": "after", "present": True, "error": "boom", "messages": []}]},
    {"name": "Render mail", "files": ["a.json"], "sides": [
        {"title": "before", "present": True, "error": None,
         "messages": [{"to": "x@example.org", "subject": "s", "body": "b"}]},
        {"title": "after", "present": True, "error": None,
         "messages": [{"to": "x@example.org", "subject": "s", "body": "c"}]}]},
]
items = {item["title"]: item for item in rp.message_items(previews)}
case("statuses: new, changed, output unchanged, failed",
     [items[name]["status"] for name in ("Render new", "Render changed", "Render same", "Render broken")]
     == ["new", "changed", "same", "error"],
     json.dumps({name: item["status"] for name, item in items.items()}))
case("an unchanged message of a changed node is folded",
     [row["same"] for row in items["Render changed"]["rows"]] == [True, False])
case("an email node is filed under Emails", items["Render mail"]["group"] == "Emails")
case("a new node that fails is failed, not new", items["Render new broken"]["status"] == "error")
case("a side that failed is not shown as a message no longer posted",
     "Could not render after" in "".join(items["Render broken"]["rows"][0]["cells"]))

# A word that turned bold is marked, and the marks nest inside the page's HTML.
_, cells = rp.pair_cards(slack("hello world"), slack("*hello* world"))
case("a word that turned bold is marked whole",
     "<ins><strong>hello</strong></ins>" in cells[1] and "<del>hello</del>" in cells[0], cells[1])

# A change of whitespace alone shows a sign where it happened.
_, cells = rp.pair_cards({"to": "a@example.org", "subject": "s", "body": "Dear,\n\nBye"},
                         {"to": "a@example.org", "subject": "s", "body": "Dear,\nBye"})
case("a whitespace-only change is visible", 'class="ws"' in cells[0], cells[0])
drawn = rp.text_diff("Name\nEmail\nSubmit", "Name\n\nEmail\nSubmit")
case("a blank line added to a form page is marked", 'class="ws"' in drawn, drawn)

# Only web and mail links are links, and Slack's &amp; is an ampersand in the href.
drawn = rp.mrkdwn("<javascript:alert(1)|click> <https://x.org/?a=1&amp;b=2|go> https://y.org/?c=1&amp;d=2")
case("a javascript: target is not a link",
     "javascript:" not in drawn and "click" in drawn, drawn)
case("&amp; in a link target is an ampersand",
     'href="https://x.org/?a=1&amp;b=2"' in drawn and 'href="https://y.org/?c=1&amp;d=2"' in drawn
     and ">https://y.org/?c=1&amp;d=2<" in drawn, drawn)

# Bold around a link reads as bold, as in Slack.
drawn = rp.mrkdwn("*see <https://x.org|docs>*")
case("bold around a link is bold", drawn.startswith("<div><strong>see <a href"), drawn)

# The To line is marked when it changes.
_, cells = rp.pair_cards({"to": "applicant@example.org", "subject": "s", "body": "b"},
                         {"to": "dry-run@example.org", "subject": "s", "body": "b"})
case("a changed recipient is marked", "<ins>dry" in cells[1], cells[1])

# A field the card does not draw still makes the message changed, and is named.
before = dict(slack("same"), thread_ts="1.2")
after = slack("same")
_, cells = rp.pair_cards(before, after)
case("a dropped thread_ts is a change and is named",
     not rp.same(before, after) and "<code>thread_ts</code>" in cells[1], cells[1])
style_before = slack("t", [buttons("Go")])
style_after = json.loads(json.dumps(style_before))
style_after["blocks"][0]["elements"][0]["style"] = "danger"
_, cells = rp.pair_cards(style_before, style_after)
case("a button style change is a change and is named",
     not rp.same(style_before, style_after) and "beyond their text" in cells[1], cells[1])

# A whitespace change right after a block boundary keeps every block in its place.
try:
    _, cells = rp.pair_cards(slack("", [{"type": "section", "text": {"type": "mrkdwn", "text": "one"}},
                                        {"type": "section", "text": {"type": "mrkdwn", "text": "  two"}}]),
                             slack("", [{"type": "section", "text": {"type": "mrkdwn", "text": "one"}},
                                        {"type": "section", "text": {"type": "mrkdwn", "text": "two"}}]))
    case("whitespace at the start of a block does not break the blocks",
         cells[1].count('<div class="section">') == 2 and 'class="ws"' in cells[1], cells[1])
except IndexError as error:
    case("whitespace at the start of a block does not break the blocks", False, repr(error))

# Bold around a bare URL is bold, and the closing asterisk stays out of the link.
drawn = rp.mrkdwn("*see https://x.org/a now* and *https://x.org/b*")
case("bold around a bare URL is bold",
     "<strong>see <a href=\"https://x.org/a\"" in drawn and 'href="https://x.org/b"' in drawn
     and "*" not in drawn, drawn)

# Buttons that only swapped places are named.
before = slack("t", [buttons("Approve", "Reject")])
after = slack("t", [buttons("Reject", "Approve")])
_, cells = rp.pair_cards(before, after)
case("buttons that changed order are named", "changed order" in cells[1], cells[1])

# The Builder link is the one message-preview.py writes.
item = slack("line\n" * 2000)
case("the Builder link matches builder-links.txt",
     rp.builder_url(item) == rp.MESSAGE_PREVIEW.builder_url(item["text"], None))

# A form run that stops on one page is retried page by page, so only that page fails.
calls = []
def fake(command):
    pages = [command[i + 1] for i, arg in enumerate(command) if arg == "--page"]
    calls.append(pages)
    return (1, "no data for X") if "Bad page" in pages else (0, "")
real, rp.run_live = rp.run_live, fake
result = rp.preview_form(["Good page", "Bad page"], "/nowhere")
rp.run_live = real
case("a failed form run is retried page by page",
     result == {"Good page": (0, ""), "Bad page": (1, "no data for X")} and len(calls) == 3,
     json.dumps([calls, result]))

# The form's page text keeps only what changed and a line around it.
drawn = rp.text_diff("a\nb\nc\nd\ne\nf", "a\nb\nc\nD\ne\nf")
case("the page text folds what did not change",
     drawn.count('class="skip"') == 2 and "<del>d</del><ins>D</ins>" in drawn, drawn)

# The page holds every item once, no sentinel, and ids that change with the content.
with tempfile.TemporaryDirectory() as out:
    path = rp.page(list(items.values()), out, "topic/branch", "origin/main at 1234567")
    document = open(path, encoding="utf-8").read()
    ids = json.loads(re.search(r"const ids = (\[.*?\]);", document).group(1))
    case("the page lists every item, failures first",
         len(ids) == 6 and ids[0].startswith("render-broken-") and not PRIVATE.search(document),
         json.dumps(ids))
    unfold = document.count('<button class="unfold"')
    case("only an item with hidden messages gets the button that shows them",
         unfold == sum(1 for item in items.values() if any(row["same"] for row in item["rows"]))
         and unfold > 0, str(unfold))
    hostile = rp.page([], out, "x</script><script>alert(1)</script>", "x")
    case("a branch name cannot end the script element",
         "</script><script>alert(1)" not in open(hostile, encoding="utf-8").read())
    again = rp.page(rp.message_items(previews[:1]), out, "b", "x")
    first = json.loads(re.search(r"const ids = (\[.*?\]);", open(again).read()).group(1))[0]
    previews[0]["sides"][1]["messages"] = [slack("hello")]
    again = rp.page(rp.message_items(previews[:1]), out, "b", "x")
    second = json.loads(re.search(r"const ids = (\[.*?\]);", open(again).read()).group(1))[0]
    case("an item whose content changed gets a new id, so it is reviewed again", first != second)

sys.exit(1 if failures else 0)
