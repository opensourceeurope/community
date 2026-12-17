#!/usr/bin/env python3
"""Check automation/data/payout-countries.yaml.

Reviewers see what this file says about each admin's and payee's country, so a
mistake in it reaches people as a confident wrong answer. This check fails a
pull request that breaks the file's rules, rather than letting the deploy or
the application review trip over it.

Needs PyYAML (python3-yaml on Debian and Ubuntu). Everything else is stdlib.

    python3 automation/scripts/check-payout-countries.py          check everything
    python3 automation/scripts/check-payout-countries.py --write  also regenerate payout-countries.json

It also checks that payout-countries.json, which apply 5 fetches, was generated
from the current YAML, and that the application form offers exactly the
countries in countries.json.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import re
import sys

import yaml

DEFAULT_PATH = pathlib.Path(__file__).resolve().parents[1] / "data" / "payout-countries.yaml"

STATUSES = {"ok", "restricted", "manual", "blocked", "unknown"}
EVIDENCE = {"confirmed", "source-only", "untried"}
RISK_LISTS = {"fatf-call-for-action", "fatf-monitoring", "eu-high-risk"}

DATA = pathlib.Path(__file__).resolve().parents[1] / "data"
COUNTRIES_PATH = DATA / "countries.json"
GENERATED_PATH = DATA / "payout-countries.json"
FORM_PATH = DATA.parent / "n8n" / "form-ose.json"


def load_countries() -> tuple[dict[str, str], dict[str, str]]:
    """The form's country list, {code: name}, and its two other options."""
    doc = json.loads(COUNTRIES_PATH.read_text(encoding="utf-8"))
    return doc["countries"], doc["other_options"]


class UniqueKeyLoader(yaml.SafeLoader):
    """A safe loader that refuses a repeated key. PyYAML keeps the last one silently."""

    def construct_mapping(self, node, deep=False):
        seen = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if key in seen:
                raise yaml.constructor.ConstructorError(
                    None, None, f"repeated key {key!r}", key_node.start_mark
                )
            seen.add(key)
        return super().construct_mapping(node, deep)


# YAML 1.1 reads 010 as 8 and 1:30 as 90. Only plain decimal digits are numbers here,
# so anything else stays a string and fails the type checks below.
UniqueKeyLoader.yaml_implicit_resolvers = {
    first: [(tag, rx) for tag, rx in resolvers if tag != "tag:yaml.org,2002:int"]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
UniqueKeyLoader.add_implicit_resolver(
    "tag:yaml.org,2002:int", re.compile(r"^(?:0|[1-9][0-9]*)$"), list("0123456789")
)


def load(text: str):
    return yaml.load(text, Loader=UniqueKeyLoader)  # noqa: S506 - a SafeLoader subclass


def as_date(value) -> dt.date | None:
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            return dt.date.fromisoformat(value)
        except ValueError:
            return None
    return None


def is_https(value) -> bool:
    """An https URL on a named host: no user@, no port, no IP literal."""
    if not isinstance(value, str):
        return False
    match = re.fullmatch(r"https://([a-z0-9.-]+\.[a-z]{2,})(/\S*)?", value, re.IGNORECASE)
    return match is not None



def check(doc, today: dt.date | None = None, countries_list: dict[str, str] | None = None) -> list[str]:
    """Return every problem found, as one readable line each."""
    today = today or dt.date.today()
    known = countries_list if countries_list is not None else load_countries()[0]
    errors: list[str] = []
    if not isinstance(doc, dict):
        return ["the file is not a mapping"]
    top = {"reviewed_at", "reviewed_by", "routes", "sources", "countries"}
    if set(doc) - top:
        errors.append(f"unknown top-level keys {sorted(map(str, set(doc) - top))}")

    reviewed_at = as_date(doc.get("reviewed_at"))
    if reviewed_at is None:
        errors.append("reviewed_at must be a date, YYYY-MM-DD")
    elif reviewed_at > today:
        errors.append(f"reviewed_at {reviewed_at} is in the future")
    if not isinstance(doc.get("reviewed_by"), str) or not doc["reviewed_by"].strip():
        errors.append("reviewed_by must name a role")

    # The ways OSE pays, each with the words reviewers read. A new route is a new entry
    # here, never a code change.
    route_defs = doc.get("routes")
    known_routes: set[str] = set()
    if not isinstance(route_defs, dict) or not route_defs:
        errors.append("routes must name every way OSE pays, each with a label")
    else:
        for name, definition in route_defs.items():
            if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9-]*", name):
                errors.append(f"route {name!r}: use a lowercase name")
                continue
            if not isinstance(definition, dict) or set(definition) != {"label"} \
                    or not isinstance(definition["label"], str) or not definition["label"].strip():
                errors.append(f"route {name}: needs exactly one key, label, a non-empty text")
                continue
            known_routes.add(name)

    sources = doc.get("sources")
    if not isinstance(sources, dict):
        errors.append("sources must be a mapping")
        sources = {}
    for name, source in sources.items():
        if not isinstance(source, dict) or not is_https(source.get("url")):
            errors.append(f"source {name}: url must be an https URL")
            continue
        if set(source) - {"url", "checked", "note"}:
            errors.append(f"source {name}: takes only url, checked and note")
        checked = as_date(source.get("checked"))
        if checked is None:
            errors.append(f"source {name}: checked must be a date")
        elif reviewed_at and checked > reviewed_at:
            errors.append(f"source {name}: checked {checked} is after reviewed_at, move reviewed_at")
    for risk in RISK_LISTS:
        if risk not in sources:
            errors.append(f"sources must include {risk}")

    countries = doc.get("countries")
    if not isinstance(countries, dict) or not countries:
        errors.append("countries must be a non-empty mapping")
        return errors

    names: dict[str, str] = {}
    for code, entry in countries.items():
        where = f"country {code!r}"
        name = entry.get("name") if isinstance(entry, dict) else None
        if isinstance(name, str) and name.strip():
            if name.strip().lower() in names:
                errors.append(f"{where}: name {name!r} is already used by {names[name.strip().lower()]}")
            names[name.strip().lower()] = str(code)
        if not isinstance(code, str):
            errors.append(f"{where}: quote the code, YAML read it as {type(code).__name__}")
            continue
        if code not in known:
            errors.append(f"{where}: not a code in countries.json")
        if not isinstance(entry, dict):
            errors.append(f"{where}: must be a mapping")
            continue
        unknown = set(entry) - {"name", "routes", "risk_lists"}
        if unknown:
            errors.append(f"{where}: unknown keys {sorted(map(str, unknown))}")
        if not isinstance(entry.get("name"), str) or not entry["name"].strip():
            errors.append(f"{where}: name is required")
        elif code in known and entry["name"] != known[code]:
            errors.append(f"{where}: name must be {known[code]!r}, as in countries.json")
        routes = entry.get("routes", {})
        risks = entry.get("risk_lists", [])
        if not isinstance(routes, dict):
            errors.append(f"{where}: routes must be a mapping")
            routes = {}
        if not isinstance(risks, list):
            errors.append(f"{where}: risk_lists must be a list")
            risks = []
        if not routes and not risks:
            errors.append(f"{where}: give at least one route or risk list")
        # The file lists problems only. A country it leaves out shows reviewers no payout
        # problem we know of, so a country whose every route works says nothing more.
        statuses = [route.get("status") for route in routes.values() if isinstance(route, dict)]
        if routes and not risks and statuses and all(status == "ok" for status in statuses) and len(statuses) == len(routes):
            errors.append(f"{where}: every route is ok, leave the country out: an unlisted country has no payout problem we know of")
        for risk in risks:
            if not isinstance(risk, str) or risk not in RISK_LISTS:
                errors.append(f"{where}: unknown risk list {risk!r}")
        if len(set(map(str, risks))) != len(risks):
            errors.append(f"{where}: a risk list is repeated")

        for route_name, route in routes.items():
            rwhere = f"{where} route {route_name}"
            if route_name not in known_routes:
                errors.append(f"{rwhere}: unknown route, add it under routes or use one of {sorted(known_routes)}")
            if not isinstance(route, dict):
                errors.append(f"{rwhere}: must be a mapping")
                continue
            allowed = {"status", "evidence", "note", "source", "checked"}
            if set(route) - allowed:
                errors.append(f"{rwhere}: unknown keys {sorted(map(str, set(route) - allowed))}")
            status = route.get("status")
            if not isinstance(status, str) or status not in STATUSES:
                errors.append(f"{rwhere}: status must be one of {sorted(STATUSES)}")
                status = None
            evidence = route.get("evidence")
            if not isinstance(evidence, str) or evidence not in EVIDENCE:
                evidence = None
                errors.append(f"{rwhere}: evidence must be one of {sorted(EVIDENCE)}")
            if evidence == "confirmed" and "source" in route:
                errors.append(f"{rwhere}: confirmed evidence takes checked, not source")
            if "note" in route and (not isinstance(route["note"], str) or not route["note"].strip()):
                errors.append(f"{rwhere}: note must be text")

            if evidence == "confirmed" and status == "unknown":
                errors.append(f"{rwhere}: a confirmed route cannot be unknown")
            if evidence == "untried":
                if status != "unknown":
                    errors.append(f"{rwhere}: an untried route is unknown, not {status}")
                if {"source", "checked"} & set(route):
                    errors.append(f"{rwhere}: an untried route has no source or checked")
                if "note" not in route:
                    errors.append(f"{rwhere}: an untried route needs a note, such as its conditions or cost")
            elif evidence:
                checked = as_date(route.get("checked"))
                if checked is None:
                    errors.append(f"{rwhere}: {evidence} evidence needs checked, a date")
                elif reviewed_at and checked > reviewed_at:
                    errors.append(f"{rwhere}: checked {checked} is after reviewed_at, move reviewed_at")
                source = route.get("source")
                named = isinstance(source, str) and source in sources
                if evidence == "source-only" and not (named or is_https(source)):
                    errors.append(f"{rwhere}: source-only evidence needs source, an https URL or a name under sources")
    return errors


def generated(doc, countries_list: dict[str, str], other: dict[str, str]) -> str:
    """The JSON apply 5 fetches: the YAML's facts, plus every name the form can send."""

    def plain(value):
        if isinstance(value, dict):
            return {k: plain(v) for k, v in value.items()}
        if isinstance(value, list):
            return [plain(v) for v in value]
        if isinstance(value, (dt.date, dt.datetime)):
            return value.isoformat()
        return value

    out = {
        "_comment": "Generated from payout-countries.yaml by check-payout-countries.py --write. Do not edit.",
        "reviewed_at": plain(doc["reviewed_at"]),
        "routes": plain(doc["routes"]),
        "sources": plain(doc["sources"]),
        "countries": plain(doc["countries"]),
        "names": {name: code for code, name in countries_list.items()},
        "other_options": other,
    }
    return json.dumps(out, ensure_ascii=False, indent=2, sort_keys=False) + "\n"


def js_names(countries_list: dict[str, str], extra: str) -> str:
    """The country list as the JavaScript array literal the JSON-defined form pages embed."""
    return json.dumps(list(countries_list.values()) + [extra], ensure_ascii=False)


def check_form(form: dict, countries_list: dict[str, str], other: dict[str, str]) -> list[str]:
    """The admin dropdowns must offer exactly the names in countries.json, in that order."""
    errors = []
    nodes = {n["name"]: n for n in form.get("nodes", [])}
    literal = "const COUNTRIES = " + js_names(countries_list, other["admin"]) + ";"
    for name in ("Form page admins", "Form page 6"):
        text = json.dumps(nodes.get(name, {}).get("parameters", {}), ensure_ascii=False)
        if json.dumps(literal, ensure_ascii=False)[1:-1] not in text:
            errors.append(f"{name}: its COUNTRIES list differs from countries.json")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("path", nargs="?", default=str(DEFAULT_PATH))
    parser.add_argument("--write", action="store_true", help="rewrite payout-countries.json from the YAML")
    args = parser.parse_args()
    path = pathlib.Path(args.path)
    countries_list, other = load_countries()
    try:
        doc = load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError, TypeError) as exc:
        print(f"FAIL {path}: {exc}")
        return 1
    try:
        errors = check(doc, countries_list=countries_list)
    except (TypeError, ValueError, AttributeError) as exc:
        print(f"FAIL {path}: an entry has an unexpected shape ({exc})")
        return 1
    for error in errors:
        print(f"FAIL {error}")
    if errors:
        return 1
    if path != DEFAULT_PATH:
        print(f"ok {path.name}: {len(doc['countries'])} countries")
        return 0

    fresh = generated(doc, countries_list, other)
    if args.write:
        GENERATED_PATH.write_text(fresh, encoding="utf-8")
    elif not GENERATED_PATH.exists() or GENERATED_PATH.read_text(encoding="utf-8") != fresh:
        print("FAIL payout-countries.json is stale: run check-payout-countries.py --write and commit it")
        return 1
    form_errors = check_form(json.loads(FORM_PATH.read_text(encoding="utf-8")), countries_list, other)
    for error in form_errors:
        print(f"FAIL {error}")
    if form_errors:
        return 1
    print(f"ok {path.name}: {len(doc['countries'])} countries, payout-countries.json and the form match")
    return 0


if __name__ == "__main__":
    sys.exit(main())
