"""Small, checked edits to automation/data/payout-countries.yaml, for check-payout-sources.py --fix.

Each edit changes the text of one line, keeping every comment and the order of the
file, and is verified by reading the result back. An edit it cannot make safely
returns False and changes nothing, so the finding stays for a person:

- a country written as a block over several lines, not as one line;
- a country that Wise would stop serving while it has another route listed;
- a country Wise would serve again whose Wise entry is not the plain blocked line.
"""
from __future__ import annotations

import datetime as dt
import re

import yaml

RISK_ORDER = ["fatf-call-for-action", "fatf-monitoring", "eu-high-risk"]
SECTION_WISE = "  # Countries Wise does not serve at all."
SECTION_RISK = "  # On a risk list only, with no confirmed route."
ENTRY = re.compile(r'^  "(?P<code>[A-Z]{2}(?:-[A-Z]+)?)":(?P<rest>.*)$')
PLAIN_UNSAFE = re.compile(r"[,{}\[\]:#&*!|>%@`\"]|^\s|\s$|^'")
YAML_WORDS = {"yes", "no", "on", "off", "true", "false", "null", "y", "n", "~", ""}


def says_nothing(routes: dict, tags: list) -> bool:
    """True when the list has nothing to say: no tag, and no route or only working ones.

    The list holds problems only, and check-payout-countries.py refuses a country whose every
    route is ok, so such a country's line goes."""
    if tags:
        return False
    return all(isinstance(route, dict) and route.get("status") == "ok" for route in routes.values())


def scalar(value) -> str:
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, bool) or value is None:
        raise ValueError(f"unexpected value {value!r}")
    if isinstance(value, int):
        return str(value)
    text = str(value)
    if PLAIN_UNSAFE.search(text) or text.lower() in YAML_WORDS or re.fullmatch(r"[\d.:-]+", text):
        return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return text


def flow(value) -> str:
    """value in the file's one-line style: {name: X, routes: {...}, risk_lists: [a, b]}."""
    if isinstance(value, dict):
        return "{" + ", ".join(f"{key}: {flow(item)}" for key, item in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(flow(item) for item in value) + "]"
    return scalar(value)


class Editor:
    def __init__(self, text: str):
        self.lines = text.split("\n")

    def text(self) -> str:
        return "\n".join(self.lines)

    def _index(self, code: str) -> int | None:
        for index, line in enumerate(self.lines):
            match = ENTRY.match(line)
            if match and match.group("code") == code:
                return index
        return None

    def _one_line(self, index: int) -> dict | None:
        """The entry on that line, or None when the country is a block over several lines."""
        rest = ENTRY.match(self.lines[index]).group("rest").strip()
        if not rest.startswith("{"):
            return None
        return yaml.safe_load(rest)

    def _write(self, index: int | None, code: str, entry: dict | None, section: str) -> bool:
        """Puts the entry on its line, or removes the line, or inserts it in section by code."""
        line = f'  "{code}": {flow(entry)}' if entry is not None else None
        if line is not None and yaml.safe_load(line.split(":", 1)[1]) != entry:
            return False
        if index is not None:
            if line is None:
                del self.lines[index]
            else:
                self.lines[index] = line
            return True
        if line is None:
            return True
        start = self.lines.index(section) if section in self.lines else None
        if start is None:
            return False
        # Step over every entry with a smaller code, and over the body of one written as a block.
        at = start + 1
        while at < len(self.lines):
            match = ENTRY.match(self.lines[at])
            if not (self.lines[at].startswith("    ") or (match and match.group("code") < code)):
                break
            at += 1
        self.lines.insert(at, line)
        return True

    def set_risk(self, code: str, name: str, tag: str, present: bool) -> bool:
        index = self._index(code)
        entry = {"name": name} if index is None else self._one_line(index)
        if entry is None:
            return False
        tags = [t for t in entry.get("risk_lists") or [] if t != tag]
        if present:
            tags.append(tag)
        tags.sort(key=lambda t: RISK_ORDER.index(t) if t in RISK_ORDER else len(RISK_ORDER))
        entry.pop("risk_lists", None)
        if tags:
            entry["risk_lists"] = tags
        if index is not None and says_nothing(entry.get("routes") or {}, tags):
            entry = None
        return self._write(index, code, entry, SECTION_RISK)

    def set_wise_blocked(self, code: str, name: str, present: bool, today: dt.date) -> bool:
        index = self._index(code)
        entry = {"name": name} if index is None else self._one_line(index)
        if entry is None:
            return False
        routes = dict(entry.get("routes") or {})
        wise = routes.get("wise") or {}
        plain = {"status": "blocked", "evidence": "source-only", "source": "wise-unsupported"}
        if present:
            if routes:
                return False
            routes = {"wise": {**plain, "checked": today}}
        else:
            if {k: v for k, v in wise.items() if k != "checked"} != plain:
                return False
            routes.pop("wise")
        tags = entry.get("risk_lists")
        new = {"name": entry["name"]}
        if routes:
            new["routes"] = routes
        if tags:
            new["risk_lists"] = tags
        if says_nothing(routes, tags):
            new = None
        # A country that moves between sections is removed and inserted again.
        if index is not None and new is not None and (bool(routes) != bool(entry.get("routes"))):
            del self.lines[index]
            index = None
        return self._write(index, code, new, SECTION_WISE if routes else SECTION_RISK)

    def set_reviewed(self, today: dt.date) -> bool:
        """Moves reviewed_at, which may not be older than any source's checked date."""
        for index, line in enumerate(self.lines):
            if line.startswith("reviewed_at: "):
                self.lines[index] = f"reviewed_at: {today.isoformat()}"
                return True
        return False

    def set_source(self, key: str, checked: dt.date, url: str | None = None) -> bool:
        try:
            start = self.lines.index(f"  {key}:", self.lines.index("sources:"))
        except ValueError:
            return False
        done = {"checked": False, "url": url is None}
        at = start + 1
        while at < len(self.lines) and self.lines[at].startswith("    "):
            if self.lines[at].startswith("    checked: "):
                self.lines[at] = f"    checked: {checked.isoformat()}"
                done["checked"] = True
            elif url is not None and self.lines[at].startswith("    url: "):
                self.lines[at] = f"    url: {url}"
                done["url"] = True
            at += 1
        return all(done.values())
