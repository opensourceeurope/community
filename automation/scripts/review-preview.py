#!/usr/bin/env python3
"""One page to review what a branch changes in the Slack messages, emails and form.

It runs message-preview.py for the messages this branch changed and form-preview.py for the
form pages it changed, before and after, then lays everything out in one page with a list
of items to step through. Slack messages are drawn from the blocks Slack shows, with emoji,
bold, links, quotes and buttons, and each keeps its Block Kit Builder link for the exact
picture. What changed is marked inside each message and email, in the text of each form
page, and on the form screenshots. Messages a change left as they were are folded away.

    python3 automation/scripts/review-preview.py --serve 8777
    python3 automation/scripts/review-preview.py --out /path/to/out --no-form

Needs docker and git, like the two scripts it runs. Writes index.html into --out and prints
its path. --serve PORT then serves it on 127.0.0.1 until interrupted, and --serve-only
serves an existing --out without a new run. Nothing is posted or sent anywhere.
"""
import argparse
import difflib
import functools
import hashlib
import html
import http.server
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPTS = os.path.join(ROOT, "automation", "scripts")
FORM_EXPORT = "automation/n8n/form-ose.json"

# message-preview.py, loaded as a module, so a Builder link here is built the same way as there.
_spec = importlib.util.spec_from_file_location("message_preview", os.path.join(SCRIPTS, "message-preview.py"))
MESSAGE_PREVIEW = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(MESSAGE_PREVIEW)

# The emoji the workflows post, and a few close relatives. Any other shortcode is shown as
# its name in a pill, so a typo stays visible rather than turning into a picture.
EMOJI = {
    "warning": "⚠️", "x": "❌", "white_check_mark": "✅", "no_entry": "⛔",
    "rotating_light": "🚨", "speech_balloon": "💬", "mag": "🔍", "incoming_envelope": "📨",
    "fast_forward": "⏩", "large_yellow_circle": "🟡", "large_blue_circle": "🔵",
    "large_green_circle": "🟢", "red_circle": "🔴", "information_source": "ℹ️",
    "grey_question": "❔", "question": "❓", "envelope_with_arrow": "📩", "clipboard": "📋",
    "email": "📧", "envelope": "✉️", "hourglass": "⌛", "hourglass_flowing_sand": "⏳",
    "globe_with_meridians": "🌐", "busts_in_silhouette": "👥", "bust_in_silhouette": "👤",
    "ballot_box_with_check": "☑️", "alarm_clock": "⏰", "heavy_check_mark": "✔️",
    "bell": "🔔", "memo": "📝", "lock": "🔒", "link": "🔗", "tada": "🎉", "eyes": "👀",
    "thumbsup": "👍", "+1": "👍", "pencil": "📝", "calendar": "📅", "money_with_wings": "💸",
    "bank": "🏦", "scales": "⚖️", "robot_face": "🤖", "arrows_counterclockwise": "🔄",
}

# Private-use characters, which no message contains, stand for where a mark starts and ends
# while the text is still plain, so the mrkdwn parser can carry them through. BLOCK stands
# between two blocks of one Slack message while the message is diffed as one text.
INS, DEL, END, BLOCK = "\ue000", "\ue001", "\ue002", "\ue003"
# Stands, inside a mark, for a change that is only whitespace, which would otherwise mark
# nothing visible.
SPACE = "\ue004"
MARKS = INS + DEL + END + SPACE
# Around the index of a link while the rest of its line is styled.
HOLD, RELEASE = "\ue005", "\ue006"


def git(*args):
    return subprocess.run(["git", "-C", ROOT, *args], capture_output=True, text=True,
                          check=True).stdout


# ---------------------------------------------------------------- what changed, marked

# A Slack link or mention, an entity, an emoji shortcode, a URL and a run of bold, italic,
# struck or code text are each one token, so a mark never lands inside one, where it would
# break the emoji or the link, or mark the asterisk of a word that turned bold and not the
# word.
TOKEN = re.compile(r"<[^<>\n]+>|&(?:amp|lt|gt);|:[a-z+][a-z0-9_+\-]*:|https?://[^\s<>]+"
                   r"|`[^`\n]+`"
                   r"|(?<![\w*])\*(?!\s)[^*\n]{1,200}?(?<!\s)\*(?![\w*])"
                   r"|(?<!\w)_(?!\s)[^_\n]{1,200}?(?<!\s)_(?!\w)"
                   r"|(?<![\w~])~(?!\s)[^~\n]{1,200}?(?<!\s)~(?![\w~])"
                   r"|\s+|\w+|[^\w\s]")


def tokens(text):
    """Atoms, words, runs of spaces and single punctuation, so a diff marks whole words."""
    return TOKEN.findall(text)


def opcodes(before, after):
    a, b = tokens(before), tokens(after)
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        yield op, "".join(a[i1:i2]), "".join(b[j1:j2])


def marked(before, after):
    """Both texts with sentinels around what the other side lacks."""
    left, right = [], []
    for op, old, new in opcodes(before, after):
        if op == "equal":
            left.append(old)
            right.append(new)
            continue
        if old:
            left.append(spans(old, DEL))
        if new:
            right.append(spans(new, INS))
    return "".join(left), "".join(right)


def unified(before, after):
    """One text holding both sides: what went is marked removed, what came marked added."""
    out = []
    for op, old, new in opcodes(before, after):
        if op == "equal":
            out.append(new)
            continue
        if old:
            out.append(spans(old, DEL))
        if new:
            out.append(spans(new, INS))
    return "".join(out)


def spans(text, mark):
    """A mark per line, so one never runs across a line break, a quote marker or a block.
    A change of whitespace alone gets a visible sign, or nothing would show it."""
    if not text.replace(BLOCK, "").strip():
        # The sign goes after the whitespace, so a block boundary inside it stays whole.
        return f"{text}{mark}{SPACE}{END}"
    return "\n".join(f"{mark}{line}{END}" if line.strip() and line != BLOCK else line
                     for line in text.split("\n"))


def close_marks(rendered):
    """Turns the sentinels, now inside rendered HTML, into ins and del elements."""
    out, stack = [], []
    for part in re.split(f"([{MARKS}])", rendered):
        if part == INS:
            out.append("<ins>")
            stack.append("ins")
        elif part == DEL:
            out.append("<del>")
            stack.append("del")
        elif part == END:
            if stack:
                out.append(f"</{stack.pop()}>")
        elif part == SPACE:
            out.append('<span class="ws" title="whitespace or a line break changed here">↵</span>')
        else:
            out.append(part)
    out.extend(f"</{tag}>" for tag in reversed(stack))
    return "".join(out)


# ---------------------------------------------------------------- Slack's mrkdwn

LINK = re.compile(r"<([^<>\n]+)>")
URL = re.compile(r"https?://[^\s<>" + MARKS + HOLD + RELEASE + r"]+")
HELD = re.compile(HOLD + r"(\d+)" + RELEASE)


def inline(text):
    """One line of mrkdwn, as Slack-escaped text, as HTML. Links and mentions are held
    aside while the line is styled, so bold around a link still reads as bold."""
    text = text.replace(HOLD, "").replace(RELEASE, "")
    held = []

    def hold(match):
        held.append(control(match.group(1)))
        return f"{HOLD}{len(held) - 1}{RELEASE}"
    styled = plain(LINK.sub(hold, text), held)
    return HELD.sub(lambda match: held[int(match.group(1))], styled)


def control(inner):
    """A Slack control sequence: a link, a mention or a channel ping."""
    target, _, label = inner.partition("|")
    if target.startswith("@"):
        return f'<span class="mention">@{html.escape(label or "reviewer")}</span>'
    if target.startswith("#"):
        return f'<span class="mention">#{html.escape(label or "channel")}</span>'
    if target.startswith("!"):
        return f'<span class="mention">@{html.escape(target[1:].split("^")[0])}</span>'
    return anchor(unescape(target), style(entities(label)) if label else html.escape(unescape(target)))


def unescape(text):
    """Slack text as the characters it stands for."""
    return text.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


def anchor(target, shown):
    """A link, only to the web or a mail address, as Slack links nothing else."""
    if not re.match(r"(?i)(https?://|mailto:)", target):
        return shown
    return f'<a href="{html.escape(target, quote=True)}" target="_blank" rel="noopener">{shown}</a>'


def entities(text):
    """Slack text escapes only &, < and >. Anything else raw is escaped for the page."""
    text = re.sub(r"&(?!amp;|lt;|gt;)", "&amp;", text)
    return text.replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def plain(text, held):
    """Text outside a control sequence. Slack links a bare URL itself, so this does too.
    The URL is held aside like a link, so an underscore in it trips no italics, and bold
    around it still reads as bold."""
    def hold(match):
        url = match.group(0).rstrip(".,;:!?)*_~")
        held.append(anchor(unescape(url), html.escape(unescape(url))))
        return f"{HOLD}{len(held) - 1}{RELEASE}" + match.group(0)[len(url):]
    return style(entities(URL.sub(hold, text)))


def style(text):
    """Bold, italic, strike, code and emoji, on escaped text."""
    text = re.sub(r"`([^`\n]+)`", r'<code>\1</code>', text)
    text = re.sub(r"(?<![\w*])\*(?!\s)([^*\n]+?)(?<!\s)\*(?![\w*])", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<![\w])_(?!\s)([^_\n]+?)(?<!\s)_(?![\w])", r"<em>\1</em>", text)
    text = re.sub(r"(?<![\w~])~(?!\s)([^~\n]+?)(?<!\s)~(?![\w~])", r"<s>\1</s>", text)

    def emoji(match):
        name = match.group(1)
        if name in EMOJI:
            return f'<span class="emoji" title=":{name}:">{EMOJI[name]}</span>'
        return f'<span class="emoji-name">:{name}:</span>'
    return re.sub(r":([a-z+][a-z0-9_+\-]*):", emoji, text)


QUOTE_ALL = re.compile(f"^([{MARKS}]*)(?:&gt;|>){{3}} ?")
QUOTE = re.compile(f"^([{MARKS}]*)(?:&gt;|>) ?")


def mrkdwn(text):
    """A whole mrkdwn text: quotes, then each line inline. Slack reads a line starting with
    > as a quote, and one starting with >>> as quoting the rest of the message, whether the
    node wrote the character or its entity."""
    lines, quoting_rest = [], False
    for line in text.split("\n"):
        if not quoting_rest and QUOTE_ALL.match(line):
            quoting_rest = True
            lines.append(("q", QUOTE_ALL.sub(r"\1", line, count=1)))
        elif quoting_rest:
            lines.append(("q", line))
        elif QUOTE.match(line):
            lines.append(("q", QUOTE.sub(r"\1", line, count=1)))
        else:
            lines.append(("p", line))
    out, current = [], None
    for kind, line in lines:
        rendered = inline(line) or "&nbsp;"
        if kind != current:
            if current == "q":
                out.append("</blockquote>")
            if kind == "q":
                out.append("<blockquote>")
        out.append(f"<div>{rendered}</div>")
        current = kind
    if current == "q":
        out.append("</blockquote>")
    return close_marks("".join(out))


# ---------------------------------------------------------------- Slack blocks

def blocks_of(item):
    """The blocks Slack shows. A message posted as text alone shows as one section."""
    blocks = item.get("blocks")
    if isinstance(blocks, list) and blocks:
        return blocks
    return [{"type": "section", "text": {"type": "mrkdwn", "text": str(item.get("text", ""))}}]


def block_text(block):
    """The text a block shows, or None for a block that shows none, such as buttons."""
    kind = block.get("type")
    if kind in ("section", "header"):
        parts = [(block.get("text") or {}).get("text", "")]
        parts += [field.get("text", "") for field in block.get("fields") or []]
        return "\n".join(part for part in parts if part)
    if kind == "context":
        return " ".join(element.get("text", "") for element in block.get("elements", [])
                        if isinstance(element, dict) and "text" in element)
    return None


def texts(item):
    return [text for text in (block_text(block) for block in blocks_of(item)) if text is not None]


def button_labels(item):
    labels = []
    for block in blocks_of(item):
        if block.get("type") != "actions":
            continue
        for element in block.get("elements", []):
            text = element.get("text", {})
            labels.append(text.get("text", "") if isinstance(text, dict) else str(text))
    return labels


def draw_blocks(item, shown, others):
    """The message's blocks as HTML. shown holds each text block's text, already marked, and
    a button whose label is missing from others is marked with mark."""
    shown, out = list(shown), []
    for block in blocks_of(item):
        kind = block.get("type")
        if kind == "divider":
            out.append("<hr>")
        elif kind == "actions":
            out.append(draw_buttons(block, others))
        elif block_text(block) is not None:
            text = shown.pop(0)
            if kind == "header":
                out.append(f'<div class="header">{close_marks(html.escape(text))}</div>')
            elif kind == "context":
                out.append(f'<div class="context">{mrkdwn(text)}</div>')
            else:
                out.append(f'<div class="section">{mrkdwn(text)}</div>')
    return "".join(out)


def draw_buttons(block, others):
    labels, mark = others if others else (None, None)
    out = []
    for element in block.get("elements", []):
        text = element.get("text", {})
        label = text.get("text", "") if isinstance(text, dict) else str(text)
        kind = html.escape(element.get("style", ""))
        changed = f" {mark}" if labels is not None and label not in labels else ""
        out.append(f'<span class="btn {kind}{changed}">{html.escape(label)}</span>')
    return f'<div class="buttons">{"".join(out)}</div>'


def builder_url(item):
    """The same Builder link message-preview.py writes to builder-links.txt."""
    return MESSAGE_PREVIEW.builder_url(str(item.get("text", "")), item.get("blocks"))


# ---------------------------------------------------------------- cards

def slack_card(item, shown, others=None, note=""):
    """One Slack message drawn as Slack draws it, its texts already carrying marks."""
    if not str(item.get("text", "")).strip() and not item.get("blocks"):
        return f'<div class="card slack empty">Empty message{note}</div>'
    return (f'<div class="card slack"><div class="who"><span class="avatar">OSE</span>'
            f'<strong>OSE automation</strong><span class="app">APP</span></div>'
            f'<div class="body">{draw_blocks(item, shown, others)}</div>'
            f'<a class="builder" href="{html.escape(builder_url(item))}" target="_blank" '
            f'rel="noopener">Open in Block Kit Builder for the exact picture</a>{note}</div>')


def email_card(item, to, subject, body, note=""):
    return (f'<div class="card email"><div class="meta">To: {close_marks(html.escape(to, quote=False))}'
            f'</div><div class="subject">{close_marks(html.escape(subject, quote=False))}</div>'
            f'<div class="mail">{close_marks(html.escape(body, quote=False))}</div>{note}</div>')


# What a card draws. Any other field that differs, such as thread_ts or a button's value,
# is listed under the card, so a change the picture cannot show is still seen.
DRAWN = {"text", "blocks", "subject", "body", "to"}


def other_fields(before, after):
    """A note naming every field outside the picture that differs, with both values."""
    lines = []
    for key in sorted(set(before) | set(after)):
        if key in DRAWN or before.get(key) == after.get(key):
            continue
        old, new = (json.dumps(side.get(key), ensure_ascii=False)[:120] if key in side else "absent"
                    for side in (before, after))
        lines.append(f"<li><code>{html.escape(key)}</code>: {html.escape(old)} → {html.escape(new)}</li>")
    if "subject" not in after and before.get("blocks") != after.get("blocks") \
            and texts(before) == texts(after) and button_labels(before) == button_labels(after):
        lines.append("<li>The blocks changed beyond their text, such as a block type or a "
                     "button's style or value. Open both in Builder to compare.</li>")
    if "subject" not in after and button_labels(before) != button_labels(after) \
            and sorted(button_labels(before)) == sorted(button_labels(after)):
        lines.append("<li>The buttons changed order.</li>")
    if "subject" not in after and after.get("blocks") and before.get("text") != after.get("text"):
        lines.append("<li>The fallback <code>text</code>, which notifications show, changed.</li>")
    return f'<ul class="fields">{"".join(lines)}</ul>' if lines else ""


def pair_cards(before, after, missing=("Not posted before", "No longer posted")):
    """Cards for one message before and after, with what changed marked on both."""
    kind = "email" if "subject" in (after or before or {}) else "slack"
    note = other_fields(before, after) if before and after else ""
    cells = []
    if kind == "email":
        fields = [(str((before or {}).get(key, "")), str((after or {}).get(key, "")))
                  for key in ("to", "subject", "body")]
        if before and after:
            fields = [marked(old, new) for old, new in fields]
        missing = [text.replace("posted", "sent") for text in missing]
        cells.append(email_card(before, *(old for old, _ in fields)) if before
                     else f'<div class="card none">{missing[0]}</div>')
        cells.append(email_card(after, *(new for _, new in fields), note=note) if after
                     else f'<div class="card none">{missing[1]}</div>')
        return kind, cells
    bt, at = (texts(before) if before else []), (texts(after) if after else [])
    if before and after:
        # The texts are diffed as one, so a block added or dropped is marked as such.
        left, right = marked(f"\n{BLOCK}\n".join(bt), f"\n{BLOCK}\n".join(at))
        bt, at = left.split(f"\n{BLOCK}\n"), right.split(f"\n{BLOCK}\n")
        bo, ao = (button_labels(after), "del"), (button_labels(before), "ins")
    else:
        bo = ao = None
    cells.append(slack_card(before, bt, bo) if before else f'<div class="card none">{missing[0]}</div>')
    cells.append(slack_card(after, at, ao, note) if after else f'<div class="card none">{missing[1]}</div>')
    return kind, cells


def same(before, after):
    """Whether the two are the same message in every field, drawn or not."""
    if before is None or after is None:
        return False
    return json.dumps(before, sort_keys=True) == json.dumps(after, sort_keys=True)


# ---------------------------------------------------------------- items

def message_items(previews):
    """One review item per render node, its messages paired before and after."""
    items = []
    for preview in previews:
        sides = preview["sides"]
        before_side, after_side = (None, sides[0]) if len(sides) == 1 else (sides[0], sides[1])
        befores = (before_side or {}).get("messages") or []
        afters = after_side.get("messages") or []
        if before_side and not before_side.get("present"):
            befores = None
        errors = [side.get("error") for side in sides if side.get("error")]
        # A side that failed to render is not a side that posts nothing.
        missing = ("Could not render before, see the error above"
                   if (before_side or {}).get("error") else "Not posted before",
                   "Could not render after, see the error above"
                   if after_side.get("error") else "No longer posted")
        rows, changed, kinds = [], 0, set()
        unchanged_only = len(sides) == 1 and after_side.get("title") == "unchanged"
        for index in range(max(len(befores or []), len(afters))):
            before = befores[index] if befores and index < len(befores) else None
            after = afters[index] if index < len(afters) else None
            if unchanged_only:
                before = after
            kind, cells = pair_cards(before, after, missing)
            kinds.add(kind)
            is_same = same(before, after)
            changed += not is_same
            rows.append({"same": is_same, "cells": cells})
        if errors:
            status = "error"
        elif befores is None:
            status = "new"
        elif not after_side.get("present", True):
            status = "removed"
        elif changed:
            status = "changed"
        else:
            status = "same"
        items.append({"group": "Emails" if kinds == {"email"} else "Slack messages",
                      "title": preview["name"], "files": preview["files"], "status": status,
                      "errors": errors, "rows": rows, "extra": "", "fingerprint": ""})
    return items


def form_nodes(text):
    """Every node an applicant sees a page of: the start page, each page and each ending."""
    export = json.loads(text)
    return {node["name"]: node for node in export["nodes"]
            if node["type"] in ("n8n-nodes-base.form", "n8n-nodes-base.formTrigger")}


def previewable(node):
    """form-preview.py renders a page, not the start page or an ending."""
    return (node["type"] == "n8n-nodes-base.form"
            and node["parameters"].get("operation", "page") == "page")


def changed_form_pages(base):
    """Form nodes whose parameters differ between the fork point and the checkout, those
    the branch removed included, with both sides."""
    try:
        old = form_nodes(git("show", f"{base}:{FORM_EXPORT}"))
    except subprocess.CalledProcessError:
        old = {}
    new = form_nodes(open(os.path.join(ROOT, FORM_EXPORT)).read())
    names = [name for name in new if (old.get(name) or {}).get("parameters") != new[name]["parameters"]]
    names += [name for name in old if name not in new]
    return names, old, new


def slugify(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def text_diff(before, after, context=1):
    """The page's text, both sides in one, unchanged stretches folded to a line."""
    lines = unified(before, after).split("\n")
    keep = set()
    for index, line in enumerate(lines):
        if any(mark in line for mark in (INS, DEL)):
            keep.update(range(index - context, index + context + 1))
    out, skipped = [], 0
    for index, line in enumerate(lines):
        if index in keep:
            if skipped:
                out.append(f'<div class="skip">{skipped} unchanged line{"s" if skipped != 1 else ""}</div>')
                skipped = 0
            out.append(f"<div>{close_marks(html.escape(line)) or '&nbsp;'}</div>")
        else:
            skipped += 1
    if skipped and out:
        out.append(f'<div class="skip">{skipped} unchanged line{"s" if skipped != 1 else ""}</div>')
    if not out:
        return '<p class="folded">The text on the page did not change. Look at the screenshots for the rest.</p>'
    return f'<div class="pagetext">{"".join(out)}</div>'


def run_live(command):
    """Runs a command, printing what it prints as it goes, and returns its exit code and
    the end of its output, which says why it failed."""
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    tail = []
    for line in process.stdout:
        sys.stdout.write(line)
        sys.stdout.flush()
        tail = (tail + [line])[-40:]
    return process.wait(), "".join(tail)[-1500:]


def preview_form(pages, out, export=None):
    """Runs form-preview.py for the pages. It stops before any screenshot when one page
    cannot be built, such as an old page reading a node today's fixture lacks, so a failed
    run is retried one page at a time, and only the page at fault fails."""
    if not pages:
        return {}
    def command(names):
        return ([sys.executable, os.path.join(SCRIPTS, "form-preview.py"), "--out", out,
                 *sum((["--page", name] for name in names), [])]
                + (["--export", export] if export else []))
    code, why = run_live(command(pages))
    if not code or len(pages) == 1:
        return {name: (code, why) for name in pages}
    return {name: run_live(command([name])) for name in pages}


def parameters_text(node):
    return json.dumps(node["parameters"], indent=1, ensure_ascii=False) if node else ""


def form_items(base, out):
    names, old, new = changed_form_pages(base)
    if not names:
        return [], 0
    form_dir = os.path.join(out, "form")
    shutil.rmtree(form_dir, ignore_errors=True)
    os.makedirs(form_dir)
    before_export = os.path.join(form_dir, "form-before.json")
    if old:
        open(before_export, "w").write(git("show", f"{base}:{FORM_EXPORT}"))
    runs = {"after": preview_form([name for name in names if name in new and previewable(new[name])],
                                  os.path.join(form_dir, "after")),
            "before": preview_form([name for name in names if name in old and previewable(old[name])],
                                   os.path.join(form_dir, "before"), before_export)}
    if os.path.exists(before_export):
        os.remove(before_export)
    items = []
    for name in names:
        png = f"{slugify(name)}.png"
        nodes = {"before": old.get(name), "after": new.get(name)}
        cells, shown, errors, fingerprint = [], {}, [], ""
        for side in ("before", "after"):
            node = nodes[side]
            code, why = runs[side].get(name, (0, ""))
            path = os.path.join(form_dir, side, png)
            text = os.path.join(form_dir, side, f"{slugify(name)}.txt")
            shown[side] = open(text, encoding="utf-8").read() if os.path.exists(text) else None
            if os.path.exists(path):
                src = html.escape(f"form/{side}/{png}")
                fingerprint += hashlib.sha1(open(path, "rb").read()).hexdigest()
                cells.append(f'<div class="card shot"><a href="{src}" target="_blank">'
                             f'<img class="{side}" src="{src}" alt=""></a></div>')
            elif node is None:
                cells.append(f'<div class="card none">{"Not on the form before" if side == "before" else "Removed from the form"}</div>')
            elif not previewable(node):
                cells.append('<div class="card none">form-preview.py cannot render the start page '
                             'or an ending. Its settings are compared above.</div>')
            else:
                cells.append(f'<div class="card none">Failed to render {side}</div>')
                errors.append(f"form-preview.py failed on the {side} side (exit {code}):\n{why}")
        lost = [side for side in ("before", "after")
                if nodes[side] is not None and previewable(nodes[side]) and shown[side] is None]
        if lost:
            # Diffing against nothing would mark the whole page as added or removed.
            extra = (f'<p class="folded">The text on the page is not compared, because the '
                     f'{" and ".join(lost)} side could not be rendered.</p>')
        elif shown["after"] is not None or shown["before"] is not None:
            extra = ('<h3>Text on the page</h3>'
                     + text_diff(shown["before"] or "", shown["after"] or ""))
        else:
            # No picture of either side, so the export is all there is to compare.
            extra = ('<h3>The node\'s settings in the export</h3>'
                     + text_diff(parameters_text(nodes["before"]), parameters_text(nodes["after"])))
        status = ("error" if errors else "new" if nodes["before"] is None
                  else "removed" if nodes["after"] is None else "changed")
        items.append({"group": "Form", "title": name, "files": ["form-ose.json"],
                      "status": status, "errors": errors,
                      "rows": [{"same": False, "cells": cells}], "extra": extra,
                      "fingerprint": fingerprint})
    return items, int(any(code for side in runs.values() for code, _ in side.values()))


# ---------------------------------------------------------------- page

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Review: {branch}</title>
<style>
:root {{ --bg:#f4f4f5; --panel:#fff; --fg:#1d1c1d; --muted:#616061; --line:#e3e3e6;
  --accent:#1264a3; --ins:#c9f2d2; --ins-fg:#0b5d1e; --del:#fdd8d6; --del-fg:#8a1c17;
  --side:#19171d; --side-fg:#d1d2d3; --side-active:#1164a3; }}
* {{ box-sizing:border-box; }}
body {{ margin:0; font:15px/1.46 -apple-system, BlinkMacSystemFont, "Segoe UI", Lato, sans-serif;
  color:var(--fg); background:var(--bg); display:grid; grid-template-columns:300px 1fr; height:100vh; }}
aside {{ background:var(--side); color:var(--side-fg); overflow:auto; padding:16px 0; }}
aside h1 {{ font-size:15px; margin:0 16px 4px; color:#fff; overflow-wrap:anywhere; }}
aside .sub {{ font-size:12px; margin:0 16px 12px; color:#9a9b9d; }}
aside .progress {{ margin:0 16px 12px; font-size:12px; }}
aside h2 {{ font-size:12px; text-transform:uppercase; letter-spacing:.06em; color:#9a9b9d; margin:16px 16px 4px; }}
aside a {{ display:flex; gap:8px; align-items:center; padding:5px 16px; color:var(--side-fg); text-decoration:none; font-size:14px; }}
aside a:hover {{ background:#27242c; }}
aside a.active {{ background:var(--side-active); color:#fff; }}
aside a .dot {{ width:8px; height:8px; border-radius:50%; flex:none; }}
aside a .t {{ flex:1; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }}
aside a .tick {{ font-size:12px; opacity:0; }}
aside a.done .tick {{ opacity:1; }}
.dot.new, .badge.new {{ background:#2bac76; }} .dot.changed, .badge.changed {{ background:#e8a723; }}
.dot.same, .badge.same {{ background:#616061; }} .dot.removed, .badge.removed, .dot.error, .badge.error {{ background:#e01e5a; }}
.legend {{ margin:0 16px; font-size:12px; color:#9a9b9d; }}
.legend ins, .legend del {{ padding:0 3px; }}
main {{ overflow:auto; padding:0 32px 48px; }}
.bar {{ position:sticky; top:0; z-index:2; background:var(--bg); display:flex; gap:8px; align-items:center;
  justify-content:flex-end; padding:12px 0; border-bottom:1px solid var(--line); margin-bottom:16px; }}
.bar .where {{ margin-right:auto; color:var(--muted); font-size:13px; }}
.bar button {{ font:inherit; padding:5px 14px; border-radius:6px; border:1px solid var(--line); background:var(--panel); cursor:pointer; }}
.bar button.primary {{ background:#007a5a; color:#fff; border-color:#007a5a; }}
.item {{ display:none; max-width:1400px; }}
.item.show {{ display:block; }}
.head {{ display:flex; gap:12px; align-items:baseline; flex-wrap:wrap; margin-bottom:4px; }}
.head h2 {{ margin:0; font-size:20px; }}
.badge {{ font-size:12px; padding:2px 8px; border-radius:10px; }}
.files {{ color:var(--muted); font-size:13px; margin-bottom:16px; }}
.error {{ color:#e01e5a; white-space:pre-wrap; }}
.head .badge {{ color:#fff; }}
.cols {{ display:grid; grid-template-columns:1fr 1fr; gap:16px; margin-bottom:16px; }}
.colhead {{ font-size:12px; text-transform:uppercase; letter-spacing:.05em; color:var(--muted); margin-bottom:-8px; }}
h3 {{ font-size:12px; text-transform:uppercase; letter-spacing:.05em; color:var(--muted); margin:8px 0; font-weight:600; }}
.row.same {{ display:none; }}
.item.open .row.same {{ display:grid; opacity:.6; }}
.folded {{ color:var(--muted); font-size:13px; margin:0 0 16px; }}
button.unfold {{ font:inherit; font-size:13px; margin-left:8px; padding:2px 10px; border-radius:6px;
  border:1px solid var(--line); background:var(--panel); cursor:pointer; }}
.card {{ background:var(--panel); border:1px solid var(--line); border-radius:8px; padding:12px 16px; min-width:0; }}
.card.none {{ color:var(--muted); font-style:italic; display:flex; align-items:center; justify-content:center; min-height:60px; }}
.slack .who {{ display:flex; gap:8px; align-items:center; margin-bottom:4px; }}
.avatar {{ width:36px; height:36px; border-radius:6px; flex:none; color:#fff; font-size:11px; font-weight:700;
  display:flex; align-items:center; justify-content:center; background:linear-gradient(90deg,#043E5C,#F7AD1A); }}
.app {{ font-size:10px; background:#e8e8e8; color:#616061; padding:0 4px; border-radius:3px; }}
.slack .body {{ overflow-wrap:anywhere; }}
.slack .section div, .slack .context div {{ min-height:1.46em; }}
.slack .section + .section {{ margin-top:8px; }}
.slack .header {{ font-weight:900; font-size:18px; margin:4px 0; }}
.slack .context {{ font-size:12px; color:var(--muted); margin-top:4px; }}
.slack hr {{ border:0; border-top:1px solid var(--line); margin:8px 0; }}
.slack blockquote {{ margin:4px 0; padding-left:12px; border-left:4px solid #ddd; }}
.slack a {{ color:var(--accent); }}
.mention {{ background:#e8f5fa; color:#1264a3; border-radius:3px; padding:0 2px; }}
code {{ font:12px ui-monospace, monospace; background:#f6f6f6; border:1px solid #e3e3e3; color:#c01343; padding:1px 3px; border-radius:3px; }}
.emoji-name {{ font-size:12px; background:#eee; border-radius:3px; padding:0 3px; }}
.buttons {{ display:flex; gap:8px; margin-top:8px; flex-wrap:wrap; }}
.btn {{ border:1px solid #c7c7c7; border-radius:4px; padding:3px 12px; font-weight:700; font-size:14px; background:#fff; }}
.btn.primary {{ background:#007a5a; color:#fff; border-color:#007a5a; }}
.btn.danger {{ color:#e01e5a; }}
.btn.ins {{ outline:3px solid #2bac76; outline-offset:2px; }}
.btn.del {{ outline:3px solid #e01e5a; outline-offset:2px; text-decoration:line-through; }}
a.builder {{ display:inline-block; margin-top:10px; font-size:12px; color:var(--muted); }}
.email .meta {{ font-size:12px; color:var(--muted); }}
.email .subject {{ font-weight:700; font-size:16px; margin:4px 0 12px; padding-bottom:8px; border-bottom:1px solid var(--line); }}
.email .mail {{ white-space:pre-wrap; overflow-wrap:anywhere; }}
.shot {{ padding:0; overflow:hidden; }}
.shot a {{ display:block; position:relative; }}
.shot img {{ display:block; width:100%; height:auto; }}
.band {{ position:absolute; left:0; right:0; pointer-events:none; }}
.band.ins {{ background:rgba(43,172,118,.28); box-shadow:inset 6px 0 0 #2bac76; }}
.band.del {{ background:rgba(224,30,90,.25); box-shadow:inset 6px 0 0 #e01e5a; }}
.pagetext {{ background:var(--panel); border:1px solid var(--line); border-radius:8px; padding:12px 16px;
  white-space:pre-wrap; overflow-wrap:anywhere; margin-bottom:16px; font-size:14px; }}
.pagetext .skip {{ color:var(--muted); font-size:12px; font-style:italic; border-top:1px dashed var(--line);
  border-bottom:1px dashed var(--line); margin:4px 0; }}
.ws {{ font-weight:700; padding:0 2px; }}
ul.fields {{ margin:10px 0 0; padding:8px 8px 8px 24px; font-size:12px; color:var(--muted);
  background:#fff8e6; border:1px solid #f3dfa6; border-radius:6px; overflow-wrap:anywhere; }}
ins {{ background:var(--ins); color:var(--ins-fg); text-decoration:none; border-radius:2px; }}
del {{ background:var(--del); color:var(--del-fg); border-radius:2px; }}
</style></head><body>
<aside>
<h1>Review: {branch}</h1>
<p class="sub">Before is {base_label}. After is this checkout.</p>
<p class="progress"><span id="done">0</span> of {count} reviewed</p>
<p class="legend"><ins>added</ins> <del>removed</del> · j / k or ← → to move, r to mark reviewed</p>
{nav}
</aside>
<main>
<div class="bar"><span class="where" id="where"></span><button id="prev">← Previous</button>
<button id="mark" class="primary">Mark reviewed</button><button id="next">Next →</button></div>
{items}
</main>
<script>
const ids = {ids};
const key = 'review:' + {branch_json};
const done = new Set(JSON.parse(localStorage.getItem(key) || '[]').filter(id => ids.includes(id)));
let at = Math.max(0, ids.indexOf(location.hash.slice(1)));
function show(i) {{
  if (!ids.length) return;
  at = (i + ids.length) % ids.length;
  document.querySelectorAll('.item').forEach(e => e.classList.toggle('show', e.id === ids[at]));
  document.querySelectorAll('aside a').forEach(e => e.classList.toggle('active', e.dataset.id === ids[at]));
  history.replaceState(null, '', '#' + ids[at]);
  document.querySelector('main').scrollTop = 0;
  document.getElementById('where').textContent = (at + 1) + ' of ' + ids.length;
  paint();
  shots(document.getElementById(ids[at]));
}}
function paint() {{
  document.querySelectorAll('aside a').forEach(e => e.classList.toggle('done', done.has(e.dataset.id)));
  document.getElementById('done').textContent = done.size;
  document.getElementById('mark').textContent = done.has(ids[at]) ? 'Reviewed ✓' : 'Mark reviewed';
}}
function mark() {{
  done.has(ids[at]) ? done.delete(ids[at]) : done.add(ids[at]);
  localStorage.setItem(key, JSON.stringify([...done]));
  if (done.has(ids[at])) show(at + 1); else paint();
}}
// What changed on a form screenshot: rows of pixels are hashed and the two lists diffed,
// so a block that only moved down is not marked and one that changed or is new is.
async function rows(img) {{
  await img.decode();
  const canvas = document.createElement('canvas');
  canvas.width = img.naturalWidth; canvas.height = img.naturalHeight;
  const context = canvas.getContext('2d', {{ willReadFrequently: true }});
  context.drawImage(img, 0, 0);
  const data = context.getImageData(0, 0, canvas.width, canvas.height).data;
  const width = canvas.width * 4, out = new Array(canvas.height);
  for (let y = 0; y < canvas.height; y++) {{
    let hash = 2166136261 ^ canvas.width;
    for (let i = y * width, end = i + width; i < end; i += 4)
      hash = Math.imul(hash ^ (data[i] | data[i + 1] << 8 | data[i + 2] << 16), 16777619);
    out[y] = hash >>> 0;
  }}
  return out;
}}
function runs(hashes) {{
  const out = [];
  for (let y = 0; y < hashes.length; y++) {{
    const last = out[out.length - 1];
    if (last && last.hash === hashes[y]) last.end = y + 1;
    else out.push({{ hash: hashes[y], start: y, end: y + 1 }});
  }}
  return out;
}}
function unmatched(a, b) {{
  // Runs of identical rows are one token, keyed by their height too, so a gap that grew is a change.
  const ka = a.map(r => r.hash + ':' + (r.end - r.start)), kb = b.map(r => r.hash + ':' + (r.end - r.start));
  let lo = 0;
  while (lo < ka.length && lo < kb.length && ka[lo] === kb[lo]) lo++;
  let ha = ka.length, hb = kb.length;
  while (ha > lo && hb > lo && ka[ha - 1] === kb[hb - 1]) {{ ha--; hb--; }}
  const n = ha - lo, m = hb - lo, keepA = new Uint8Array(ka.length), keepB = new Uint8Array(kb.length);
  for (let i = 0; i < lo; i++) keepA[i] = keepB[i] = 1;
  for (let i = ha; i < ka.length; i++) keepA[i] = 1;
  for (let j = hb; j < kb.length; j++) keepB[j] = 1;
  if (n && m && n * m > 16e6) {{
    // Too large to align exactly: match each run to the next run with the same key, so a
    // tall page still bands only what it cannot find again rather than its whole middle.
    const where = new Map();
    for (let j = hb - 1; j >= lo; j--) {{ if (!where.has(kb[j])) where.set(kb[j], []); where.get(kb[j]).push(j); }}
    let j = lo;
    for (let i = lo; i < ha; i++) {{
      const list = where.get(ka[i]);
      while (list && list.length && list[list.length - 1] < j) list.pop();
      if (list && list.length && list[list.length - 1] - j < 400) {{
        j = list.pop(); keepA[i] = keepB[j] = 1; j++;
      }}
    }}
  }} else if (n && m) {{
    const table = new Uint16Array((n + 1) * (m + 1));
    for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--)
      table[i * (m + 1) + j] = ka[lo + i] === kb[lo + j] ? table[(i + 1) * (m + 1) + j + 1] + 1
        : Math.max(table[(i + 1) * (m + 1) + j], table[i * (m + 1) + j + 1]);
    let i = 0, j = 0;
    while (i < n && j < m) {{
      if (ka[lo + i] === kb[lo + j]) {{ keepA[lo + i] = keepB[lo + j] = 1; i++; j++; }}
      else if (table[(i + 1) * (m + 1) + j] >= table[i * (m + 1) + j + 1]) i++;
      else j++;
    }}
  }}
  return [a.filter((_, i) => !keepA[i]), b.filter((_, j) => !keepB[j])];
}}
async function shots(item) {{
  const before = item.querySelector('img.before'), after = item.querySelector('img.after');
  if (!before || !after || item.dataset.marked) return;
  item.dataset.marked = '1';
  const note = item.querySelector('.shotnote');
  let a, b;
  try {{
    [a, b] = await Promise.all([rows(before), rows(after)]);
  }} catch (error) {{
    // A page opened as a file cannot read its own images. Served from 127.0.0.1 it can.
    if (note) note.textContent = 'Could not compare the screenshots (' + error.message
      + '). Open the page from its 127.0.0.1 address, not as a file.';
    return;
  }}
  const [gone, added] = unmatched(runs(a), runs(b));
  for (const [img, changed, kind] of [[before, gone, 'del'], [after, added, 'ins']]) {{
    const height = img.naturalHeight, merged = [];
    for (const run of changed) {{
      const last = merged[merged.length - 1];
      if (last && run.start - last.end < 8) last.end = run.end; else merged.push({{ ...run }});
    }}
    for (const run of merged) {{
      const band = document.createElement('div');
      band.className = 'band ' + kind;
      band.style.top = (run.start / height * 100) + '%';
      band.style.height = Math.max((run.end - run.start) / height * 100, .3) + '%';
      img.parentElement.appendChild(band);
    }}
  }}
  if (note) note.textContent = (gone.length || added.length)
    ? 'Green bands on the right are new or changed, red bands on the left are gone or changed. Click a screenshot to open it full size.'
    : 'The screenshots are the same pixel for pixel.';
}}
document.querySelectorAll('aside a').forEach(e => e.addEventListener('click', ev => {{
  ev.preventDefault(); show(ids.indexOf(e.dataset.id)); }}));
document.getElementById('prev').onclick = () => show(at - 1);
document.getElementById('next').onclick = () => show(at + 1);
document.getElementById('mark').onclick = mark;
document.querySelectorAll('button.unfold').forEach(button => button.onclick = () => {{
  const item = button.closest('.item');
  item.classList.toggle('open');
  button.textContent = item.classList.contains('open') ? button.dataset.hide : button.dataset.show;
}});
document.addEventListener('keydown', e => {{
  if (e.target.tagName === 'INPUT' || e.metaKey || e.ctrlKey || e.altKey) return;
  if (e.key === 'j' || e.key === 'ArrowRight') {{ e.preventDefault(); show(at + 1); }}
  if (e.key === 'k' || e.key === 'ArrowLeft') {{ e.preventDefault(); show(at - 1); }}
  if (e.key === 'r') mark();
}});
show(at);
</script>
</body></html>
"""

LABEL = {"new": "new", "changed": "changed", "same": "output unchanged", "removed": "removed",
         "error": "failed"}


def render_item(index, item):
    rows, folded = [], 0
    for row in item["rows"]:
        folded += row["same"]
        rows.append(f'<div class="cols row{" same" if row["same"] else ""}">{"".join(row["cells"])}</div>')
    note = ""
    if folded:
        # Only an item with hidden messages gets the button, so it always shows something.
        plural = "s" if folded != 1 else ""
        button = (f'<button class="unfold" data-show="Show {folded} unchanged message{plural}" '
                  f'data-hide="Hide them">Show {folded} unchanged message{plural}</button>')
        if folded == len(item["rows"]):
            note = (f'<p class="folded rows">The node changed, but every message it renders for the '
                    f'samples is the same.{button}</p>')
        else:
            note = (f'<p class="folded rows">{folded} other message{plural} from this node did not '
                    f'change and {"are" if folded != 1 else "is"} hidden.{button}</p>')
    if item["group"] == "Form" and sum('<img class=' in cell for cell in item["rows"][0]["cells"]) == 2:
        note += '<p class="folded shotnote">Comparing the screenshots…</p>'
    errors = "".join(f'<p class="error">{html.escape(str(e))}</p>' for e in item["errors"])
    head = '<div class="cols"><div class="colhead">Before</div><div class="colhead">After</div></div>'
    body = (f'<div class="head"><h2>{html.escape(item["title"])}</h2>'
            f'<span class="badge {item["status"]}">{LABEL[item["status"]]}</span></div>'
            f'<div class="files">{html.escape(", ".join(item["files"]))}</div>'
            f'{errors}{item["extra"]}{head if rows else ""}{note}{"".join(rows)}')
    # The id carries a hash of what is shown, screenshots included, so an item a new run
    # changed is no longer marked reviewed.
    digest = hashlib.sha1((body + item.get("fingerprint", "")).encode()).hexdigest()[:8]
    ident = f"{slugify(item['title'])}-{digest}"
    return ident, f'<section class="item" id="{ident}">{body}</section>'


def page(items, out, branch, base_label):
    order = {"Slack messages": 0, "Emails": 1, "Form": 2}
    rank = {"error": 0, "new": 1, "changed": 2, "removed": 3, "same": 4}
    items = sorted(items, key=lambda i: (order[i["group"]], rank[i["status"]], i["title"]))
    ids, sections, nav, group = [], [], [], None
    for index, item in enumerate(items):
        ident, section = render_item(index, item)
        ids.append(ident)
        sections.append(section)
        if item["group"] != group:
            group = item["group"]
            nav.append(f"<h2>{html.escape(group)}</h2>")
        nav.append(f'<a href="#{ident}" data-id="{ident}"><span class="dot {item["status"]}"></span>'
                   f'<span class="t">{html.escape(item["title"])}</span><span class="tick">✓</span></a>')
    if not items:
        sections.append('<p>No message, email or form page differs from the base.</p>')
    os.makedirs(out, exist_ok=True)
    path = os.path.join(out, "index.html")
    open(path, "w").write(PAGE.format(
        branch=html.escape(branch), branch_json=script_json(branch), base_label=html.escape(base_label),
        count=len(items), nav="".join(nav), items="".join(sections), ids=script_json(ids)))
    return path


def script_json(value):
    """JSON that cannot end the script element it sits in, whatever a branch is named."""
    return json.dumps(value).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def bind(out, port):
    """The server, bound on 127.0.0.1 only. Bound before the run, so a busy port stops the
    script at once rather than after the containers."""
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=out)
    try:
        return http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    except OSError as error:
        raise SystemExit(f"cannot serve on 127.0.0.1:{port} ({error.strerror}). Pick another "
                         "port, or reload the page that server already shows.")


def serve(server):
    print(f"serving http://127.0.0.1:{server.server_address[1]}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


def messages(base, out):
    """Runs message-preview.py and turns what it wrote into items."""
    target = os.path.join(out, "messages")
    shutil.rmtree(target, ignore_errors=True)
    code, why = run_live([sys.executable, os.path.join(SCRIPTS, "message-preview.py"),
                          "--base", base, "--out", target])
    data = os.path.join(target, "messages.json")
    if os.path.exists(data):
        return message_items(json.load(open(data))), code
    if code:
        # It stopped before rendering anything, such as on a missing fixture entry, which
        # must not read as "no message changed".
        return [{"group": "Slack messages", "title": "message-preview.py failed", "files": [],
                 "status": "error", "errors": [why], "rows": [],
                 "extra": "", "fingerprint": ""}], code
    return [], 0


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--base", default="origin/main", help="git ref to compare against")
    parser.add_argument("--out", default=os.path.join(tempfile.gettempdir(), "review-preview"))
    parser.add_argument("--no-messages", action="store_true", help="skip Slack messages and emails")
    parser.add_argument("--no-form", action="store_true", help="skip the form pages")
    parser.add_argument("--serve", type=int, metavar="PORT",
                        help="after the run, serve the page on 127.0.0.1:PORT until interrupted")
    parser.add_argument("--serve-only", action="store_true",
                        help="skip the run and serve what --out already holds")
    args = parser.parse_args()

    if args.serve_only:
        if not os.path.exists(os.path.join(args.out, "index.html")):
            raise SystemExit(f"{args.out} holds no index.html. Run without --serve-only first.")
        serve(bind(args.out, args.serve or 8777))
        return

    os.makedirs(args.out, exist_ok=True)
    server = bind(args.out, args.serve) if args.serve else None
    try:
        fork = git("merge-base", "HEAD", args.base).strip()
    except subprocess.CalledProcessError as error:
        raise SystemExit(f"cannot find where this branch left {args.base}: {error.stderr.strip()} "
                         "Run git fetch origin first.")
    branch = git("rev-parse", "--abbrev-ref", "HEAD").strip()
    if branch == "HEAD":
        branch = git("rev-parse", "--short", "HEAD").strip()
    items, failed = [], 0
    os.makedirs(args.out, exist_ok=True)
    if not args.no_messages:
        found, code = messages(args.base, args.out)
        items += found
        failed |= code
    if not args.no_form:
        form, form_failed = form_items(fork, args.out)
        items += form
        failed |= form_failed
    print(page(items, args.out, branch, f"{args.base} at {fork[:7]}"))
    if server:
        serve(server)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
