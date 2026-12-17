#!/usr/bin/env python3
"""Tests for automation/scripts/check-payout-countries.py.

Each case breaks one rule of the payout country list and expects the check to
name it. The committed file must pass.

    python3 -B automation/test/check-payout-countries.py
"""
from __future__ import annotations

import copy
import datetime as dt
import importlib.util
import pathlib
import sys

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "check_payout_countries", ROOT / "automation/scripts/check-payout-countries.py"
)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

TODAY = dt.date(2026, 12, 15)

BASE_YAML = """
reviewed_at: 2026-12-15
reviewed_by: maintainers
routes: {wise: {label: Wise}, paypal: {label: PayPal}, kbc: {label: Bank transfer}}
sources:
  fatf-call-for-action: {url: "https://example.org/a", checked: 2026-12-14}
  fatf-monitoring: {url: "https://example.org/b", checked: 2026-12-14}
  eu-high-risk: {url: "https://example.org/c", checked: 2026-12-14}
countries:
  "DE":
    name: Germany
    routes:
      wise: {status: ok, evidence: confirmed, checked: 2026-12-15}
      paypal: {status: restricted, evidence: source-only, source: "https://example.org/pp", checked: 2026-12-14}
  "IN":
    name: India
    routes:
      wise: {status: blocked, evidence: source-only, source: "https://example.org/inr", checked: 2026-12-14}
  "BD": {name: Bangladesh, routes: {kbc: {status: manual, evidence: confirmed, checked: 2026-12-15}}}
  "KE": {name: Kenya, risk_lists: [fatf-monitoring]}
"""


def base():
    return mod.load(BASE_YAML)


failures = 0


def expect(label, doc, needle, today=TODAY):
    global failures
    errors = mod.check(doc, today=today)
    if needle is None:
        ok = not errors
    else:
        ok = any(needle in e for e in errors)
    print(f"{'ok  ' if ok else 'FAIL'} {label}" + ("" if ok else f": got {errors}"))
    if not ok:
        failures += 1


def mutate(fn):
    doc = copy.deepcopy(base())
    fn(doc)
    return doc


expect("a valid file passes", base(), None)

doc = mod.load(BASE_YAML.replace('"KE":', "NO:"))
expect("an unquoted NO is read as false and refused", doc, "quote the code")

expect("an unknown country code", mutate(lambda d: d["countries"].update({"XX": {"name": "Nowhere", "risk_lists": ["eu-high-risk"]}})), "not a code in countries.json")
expect("a name that differs from countries.json", mutate(lambda d: d["countries"]["DE"].update(name="Deutschland")), "countries.json")
expect("an unknown status", mutate(lambda d: d["countries"]["DE"]["routes"]["wise"].update(status="fine")), "status must be one of")
expect("a route with no label", mutate(lambda d: d["routes"].update(cash={})), "label")
expect("a route used but not defined", mutate(lambda d: d["routes"].pop("kbc")), "unknown route")
expect("an unknown route", mutate(lambda d: d["countries"]["DE"]["routes"].update(cash={"status": "ok", "evidence": "confirmed", "checked": "2026-12-01"})), "unknown route")
expect("an unknown top-level key", mutate(lambda d: d.update(sanctions=[])), "unknown top-level keys")
expect("an unknown key on a source", mutate(lambda d: d["sources"]["eu-high-risk"].update(mirror="https://example.org")), "takes only url")
expect("routes: false is not an empty mapping", mutate(lambda d: d["countries"]["KE"].update(routes=False)), "routes must be a mapping")
expect("a risk list that is not text", mutate(lambda d: d["countries"]["KE"].update(risk_lists=[[1]])), "unknown risk list")
expect("a confirmed route marked unknown", mutate(lambda d: d["countries"]["DE"]["routes"]["wise"].update(status="unknown")), "cannot be unknown")
expect("a source on an IP address", mutate(lambda d: d["countries"]["IN"]["routes"]["wise"].update(source="https://127.0.0.1/x")), "needs source")
expect("a source with user@", mutate(lambda d: d["countries"]["IN"]["routes"]["wise"].update(source="https://user@example.org/x")), "needs source")
expect("a status that is a list", mutate(lambda d: d["countries"]["DE"]["routes"]["wise"].update(status=["ok"])), "status must be one of")
expect("confirmed evidence with a source", mutate(lambda d: d["countries"]["DE"]["routes"]["wise"].update(source="https://example.org")), "takes checked, not source")
expect("a name used twice", mutate(lambda d: d["countries"].update({"AT": {"name": "Germany", "risk_lists": ["eu-high-risk"]}})), "already used")
expect("a source named under sources", mutate(lambda d: d["countries"]["IN"]["routes"]["wise"].update(source="eu-high-risk")), None)
expect("a source naming nothing", mutate(lambda d: d["countries"]["IN"]["routes"]["wise"].update(source="wise-help")), "needs source")
expect("Kosovo is accepted", mutate(lambda d: d["countries"].update({"XK": {"name": "Kosovo", "risk_lists": ["eu-high-risk"]}})), None)
expect("confirmed evidence without a date", mutate(lambda d: d["countries"]["DE"]["routes"]["wise"].pop("checked")), "needs checked")
expect("a route confirmed blocked", mutate(lambda d: d["countries"]["DE"]["routes"]["wise"].update(status="blocked")), None)
expect("an unknown evidence type is refused", mutate(lambda d: d["countries"]["DE"]["routes"]["wise"].update(evidence="hearsay")), "evidence must be one of")
expect("a key outside the rules is refused", mutate(lambda d: d["countries"]["DE"]["routes"]["wise"].update(count=3)), "unknown keys")
expect("source-only without a source", mutate(lambda d: d["countries"]["IN"]["routes"]["wise"].pop("source")), "needs source")
expect("source-only with a non-https source", mutate(lambda d: d["countries"]["IN"]["routes"]["wise"].update(source="http://example.org")), "needs source")
expect("confirmed evidence on another route without a date", mutate(lambda d: d["countries"]["BD"]["routes"]["kbc"].pop("checked")), "needs checked")
untried = {"status": "unknown", "evidence": "untried", "note": "Slow."}
expect("an untried route", mutate(lambda d: d["countries"]["IN"]["routes"].update(paypal=dict(untried))), None)
expect("an untried route marked ok", mutate(lambda d: d["countries"]["IN"]["routes"].update(paypal=dict(untried, status="ok"))), "unknown, not ok")
expect("an untried route with a source", mutate(lambda d: d["countries"]["IN"]["routes"].update(paypal=dict(untried, source="https://example.org"))), "no source or checked")
expect("an untried route without a note", mutate(lambda d: d["countries"]["IN"]["routes"].update(paypal={"status": "unknown", "evidence": "untried"})), "needs a note")
expect("a check dated after reviewed_at", mutate(lambda d: d["countries"]["BD"]["routes"]["kbc"].update(checked=dt.date(2026, 12, 16))), "move reviewed_at")
expect("reviewed_at in the future", mutate(lambda d: d.update(reviewed_at=dt.date(2027, 1, 1))), "in the future")
expect("an unknown risk list", mutate(lambda d: d["countries"]["KE"].update(risk_lists=["grey"])), "unknown risk list")
expect("a country with nothing to say", mutate(lambda d: d["countries"].update({"FR": {"name": "France"}})), "at least one route")
expect("a country whose every route works", mutate(lambda d: d["countries"].update({"FR": {"name": "France", "routes": {"wise": {"status": "ok", "evidence": "confirmed", "checked": dt.date(2026, 12, 15)}}}})), "leave the country out")
expect("a country whose every route works, on a risk list", mutate(lambda d: d["countries"].update({"FR": {"name": "France", "routes": {"wise": {"status": "ok", "evidence": "confirmed", "checked": dt.date(2026, 12, 15)}}, "risk_lists": ["eu-high-risk"]}})), None)
expect("an unknown key on a country", mutate(lambda d: d["countries"]["KE"].update(sanctions=["eu"])), "unknown keys")
expect("a missing risk list source", mutate(lambda d: d["sources"].pop("eu-high-risk")), "sources must include eu-high-risk")

try:
    mod.load(BASE_YAML + '  "DE": {name: Germany again, risk_lists: [eu-high-risk]}\n')
    print("FAIL a repeated country is refused: it loaded")
    failures += 1
except yaml.YAMLError:
    print("ok   a repeated country is refused")

import json

countries_list, other = mod.load_countries()
form = json.loads(mod.FORM_PATH.read_text(encoding="utf-8"))
if mod.check_form(form, countries_list, other):
    print(f"FAIL the committed form passes: {mod.check_form(form, countries_list, other)}")
    failures += 1
else:
    print("ok   the committed form passes")
broken = copy.deepcopy(form)
for node in broken["nodes"]:
    if node["name"] == "Form page 6":
        node["parameters"]["jsonOutput"] = node["parameters"]["jsonOutput"].replace('"Germany",', "", 1)
got = mod.check_form(broken, countries_list, other)
if got == ["Form page 6: its COUNTRIES list differs from countries.json"]:
    print("ok   a form missing a country is refused")
else:
    print(f"FAIL a form missing a country is refused: got {got}")
    failures += 1

committed = mod.load((ROOT / "automation/data/payout-countries.yaml").read_text(encoding="utf-8"))
expect("the committed file passes", committed, None, today=dt.date.today())

if failures:
    print(f"{failures} case(s) failed")
    sys.exit(1)
