#!/usr/bin/env python3
"""Tests for the parsers in automation/scripts/check-payout-sources.py, on text shaped like the sources.

    python3 -B automation/test/check-payout-sources.py
"""
from __future__ import annotations

import datetime as dt
import importlib.util
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("sources", ROOT / "automation/scripts/check-payout-sources.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
names = json.loads((ROOT / "automation/data/countries.json").read_text(encoding="utf-8"))["countries"]
by_name = {name.lower(): code for code, name in names.items()}
failures = 0


def expect(label, got, want):
    global failures
    if got == want:
        print(f"ok   {label}")
    else:
        print(f"FAIL {label}: got {got!r}, want {want!r}")
        failures += 1


wise = ("Countries and regions we don't support There are some places where we don’t offer our services: "
        "Afghanistan, Congo, Democratic Republic of the Congo, Republic of South Sudan, Sudan, Yemen, and the "
        "Ukraine regions: Crimea, Donetsk. If you're in one of the places")
listed, occupied = mod.wise_unsupported(wise)
expect("Wise names every unsupported country", {mod.code_for(n, by_name) for n in listed},
       {"AF", "CG", "CD", "SS", "SD", "YE"})
expect("Wise names the occupied regions of Ukraine", occupied, True)
try:
    mod.wise_unsupported("A page that changed its wording.")
    print("FAIL a missing Wise sentence is reported: it parsed")
    failures += 1
except ValueError:
    print("ok   a missing Wise sentence is reported")

eu = ("ANNEX High-risk third countries I. High-risk third countries which have ... No High-risk third country "
      "1 Afghanistan 2 Côte d’Ivoire 3 Democratic Republic of the Congo 4 Monaco ▼B II. High-risk "
      "third countries ... No High-risk third country 1 Iran III. High-risk ... No High-risk third country "
      "1 Democratic People's Republic of Korea (DPRK) ▼M12 IV. High-risk third countries ... "
      "No High-risk third country 1 Russian Federation")
expect("the EU annex names every country", {mod.code_for(n, by_name) for n in mod.eu_annex_names(eu)},
       {"AF", "CI", "CD", "MC", "IR", "KP", "RU"})

notice = """<h4 id="jurisdictions-under-increased-monitoring">Jurisdictions under Increased Monitoring</h4>
<ul>
  <li>Angola</li>
  <li>British Virgin Islands</li>
  <li>Lao PDR</li>
  <li>South Sudan</li>
</ul>
<h4 id="high-risk-jurisdictions-subject-to-a-call-for-action">High-Risk Jurisdictions subject to a Call for Action</h4>
<ul>
  <li>Democratic People’s Republic of Korea</li>
  <li>Iran</li>
</ul>
<p>The following are also subject to financial sanctions measures:</p>
<ul>
  <li>Haiti</li>
</ul>"""
lists = mod.notice_lists(notice)
expect("the notice's grey list, aliases included", {mod.code_for(n, by_name) for n in lists["grey"]},
       {"AO", "VG", "LA", "SS"})
expect("the notice's black list, and not the sanctions list after it",
       {mod.code_for(n, by_name) for n in lists["black"]}, {"KP", "IR"})
try:
    mod.notice_lists("<p>A notice laid out differently.</p>")
    print("FAIL a notice without its lists is reported: it parsed")
    failures += 1
except ValueError:
    print("ok   a notice without its lists is reported")

# The FATF's own pages, laid out as the Internet Archive saved them: countries in headings
# or in bold, a heading of the section, and the countries just removed further down.
grey_page = """<html><head><title>Jurisdictions under Increased Monitoring \u2013 30 October 2026</title></head>
<body><p>Country <a href="/c/Angola.html">Angola</a>, <a href="/c/Monaco.html">Monaco</a></p>
<h3><i><b>angola</b></i></h3><p>Angola made progress.</p>
<h2>Kuwait</h2><p>Kuwait committed to an action plan, unlike Iran.</p>
<h3>virgin islands (uk)</h3><b>Statement from June 2026</b>
<h3>Jurisdictions No Longer subject to Increased Monitoring By The FATF</h3>
<h3>Monaco</h3><h3>Related materials</h3><h3>Bolivia</h3></body></html>"""
date, listed = mod.fatf_page_lists(grey_page)
expect("the FATF grey list page gives its date", date, dt.date(2026, 10, 30))
expect("the FATF grey list is read from headings, not body text, and stops before the removed",
       {mod.code_for(n, by_name) for n in listed} - {None}, {"AO", "KW", "VG"})
black_page = """<title>High-Risk Jurisdictions subject to a Call for Action - 30 October 2026</title>
<h2>Jurisdictions subject to a FATF call on its members to apply countermeasures</h2>
<h3>&nbsp;</h3><h3><i><b>Democratic People&#39;s Republic of Korea (DPRK)</b></i></h3><h3><i><b>Iran</b></i></h3>
<p><i style="font-size: 28.0px;"><b>Myanmar</b></i></p><p>In February 2020, Myanmar committed.</p>
<h3>Related materials</h3><b>Albania</b>"""
date, listed = mod.fatf_page_lists(black_page)
expect("the FATF black list includes a jurisdiction named only in bold",
       {mod.code_for(n, by_name) for n in listed} - {None}, {"KP", "IR", "MM"})
for label, page in (("without a date", "<title>Jurisdictions</title><h3>Related materials</h3>"),
                    ("without a place to stop", "<title>List - 30 October 2026</title><h3>Kenya</h3>")):
    try:
        mod.fatf_page_lists(page)
        print(f"FAIL a FATF page {label} is reported: it parsed")
        failures += 1
    except ValueError:
        print(f"ok   a FATF page {label} is reported")

# The YAML editor, on a copy of the committed list.
import yaml  # noqa: E402

sys.path.insert(0, str(ROOT / "automation/scripts"))
from payout_list_edit import Editor  # noqa: E402

TODAY = dt.date(2027, 1, 4)
original = (ROOT / "automation/data/payout-countries.yaml").read_text(encoding="utf-8")


def edited(method, source=None, **kwargs):
    editor = Editor(original if source is None else source)
    ok = getattr(editor, method)(**kwargs)
    return ok, editor.text(), yaml.safe_load(editor.text())


ok, text, doc = edited("set_risk", code="KE", name="Kenya", tag="fatf-monitoring", present=False)
expect("a tag leaves a country with other tags", (ok, doc["countries"]["KE"].get("risk_lists")), (True, ["eu-high-risk"]))
expect("only that line changes", sum(a != b for a, b in zip(original.split("\n"), text.split("\n"))), 1)
expect("every comment stays", [l for l in text.split("\n") if l.lstrip().startswith("#")],
       [l for l in original.split("\n") if l.lstrip().startswith("#")])
ok, text, doc = edited("set_risk", code="BA", name="Bosnia and Herzegovina", tag="fatf-monitoring", present=False)
expect("a country left with nothing is removed", (ok, "BA" in doc["countries"]), (True, False))
ok, text, doc = edited("set_risk", code="ZM", name="Zambia", tag="fatf-monitoring", present=True)
lines = text.split("\n")
expect("a new country is added to the risk section, in code order",
       (ok, doc["countries"]["ZM"], lines[lines.index('  "ZM": {name: Zambia, risk_lists: [fatf-monitoring]}') - 1]),
       (True, {"name": "Zambia", "risk_lists": ["fatf-monitoring"]}, '  "VU": {name: Vanuatu, risk_lists: [eu-high-risk]}'))
ok, text, doc = edited("set_risk", code="CI", name="Côte d'Ivoire", tag="fatf-monitoring", present=True)
expect("tags keep their order and names with an apostrophe survive",
       (ok, doc["countries"]["CI"]), (True, {"name": "Côte d'Ivoire", "risk_lists": ["fatf-monitoring", "eu-high-risk"]}))
ok, text, doc = edited("set_risk", code="IN", name="India", tag="eu-high-risk", present=True)
expect("a country written as a block is left for a person", (ok, text == original), (False, True))
ok, text, doc = edited("set_wise_blocked", code="KE", name="Kenya", present=True, today=TODAY)
expect("Wise stops serving a risk-listed country: it moves to the Wise section with its tags",
       (ok, doc["countries"]["KE"]["routes"]["wise"]["checked"], doc["countries"]["KE"]["risk_lists"],
        text.index('"KE"') < text.index("# On a risk list only")),
       (True, TODAY, ["fatf-monitoring", "eu-high-risk"], True))
# The committed list holds no country with another route on one line, so the case adds one.
with_route = original.replace(
    "countries:\n",
    'countries:\n  "FR": {name: France, routes: {paypal: {status: restricted, evidence: confirmed, checked: 2026-12-15}}}\n', 1)
ok, text, doc = edited("set_wise_blocked", source=with_route, code="FR", name="France", present=True, today=TODAY)
expect("Wise stops serving a country with another route: left for a person", (ok, text == with_route), (False, True))
# An edit that leaves a country with nothing to say removes its line, since the check refuses
# a country whose every route works.
ok_and_tagged = original.replace(
    "countries:\n",
    'countries:\n  "FR": {name: France, routes: {paypal: {status: ok, evidence: confirmed, checked: 2026-12-15}}, risk_lists: [eu-high-risk]}\n', 1)
ok, text, doc = edited("set_risk", source=ok_and_tagged, code="FR", name="France", tag="eu-high-risk", present=False)
expect("a working country that loses its last tag is removed", (ok, "FR" in doc["countries"]), (True, False))
ok_beside_wise = original.replace(
    "countries:\n",
    'countries:\n  "FR": {name: France, routes: {wise: {status: blocked, evidence: source-only, source: wise-unsupported, checked: 2026-12-14}, paypal: {status: ok, evidence: confirmed, checked: 2026-12-15}}}\n', 1)
ok, text, doc = edited("set_wise_blocked", source=ok_beside_wise, code="FR", name="France", present=False, today=TODAY)
expect("Wise serves a country again whose other route works: the line goes", (ok, "FR" in doc["countries"]), (True, False))
ok, text, doc = edited("set_wise_blocked", code="IS", name="Iceland", present=True, today=TODAY)
expect("Wise stops serving an unlisted country: it is added to the Wise section",
       (ok, doc["countries"]["IS"]["routes"]["wise"]["status"], text.index('"IS"') < text.index("# On a risk list only")),
       (True, "blocked", True))
ok, text, doc = edited("set_wise_blocked", code="SY", name="Syria", present=False, today=TODAY)
expect("Wise serves a country again: it keeps its tags and moves to the risk section",
       (ok, doc["countries"]["SY"], text.index('"SY"') > text.index("# On a risk list only")),
       (True, {"name": "Syria", "risk_lists": ["fatf-monitoring", "eu-high-risk"]}, True))
ok, text, doc = edited("set_wise_blocked", code="CU", name="Cuba", present=False, today=TODAY)
expect("Wise serves an untagged country again: the line goes", (ok, "CU" in doc["countries"]), (True, False))
ok, text, doc = edited("set_wise_blocked", code="UA-OCCUPIED", name="Ukraine (occupied regions)", present=False,
                       today=TODAY)
expect("the occupied regions, a block, are left for a person", ok, False)
ok, text, doc = edited("set_wise_blocked", code="VN", name="Vietnam", present=True, today=TODAY)
lines = text.split("\n")
at = next(i for i, l in enumerate(lines) if l.startswith('  "VN"'))
expect("a code after a block entry goes after the whole block",
       (ok, doc["countries"]["UA-OCCUPIED"]["routes"]["wise"]["status"], lines[at - 1].strip().startswith("note:"),
        lines[at + 1].startswith('  "YE"')), (True, "blocked", True, True))
editor = Editor(original)
expect("reviewed_at moves", (editor.set_reviewed(TODAY), yaml.safe_load(editor.text())["reviewed_at"]), (True, TODAY))
editor = Editor(original)
moved = editor.set_source("fatf-monitoring", TODAY, "https://www.fatf-gafi.org/x.html")
source = yaml.safe_load(editor.text())["sources"]["fatf-monitoring"]
expect("a source moves its date and link, and keeps its note",
       (moved, source["url"], source["checked"], source["note"].startswith("The Internet Archive's newest copy")),
       (True, "https://www.fatf-gafi.org/x.html", TODAY, True))

# The whole check, on sources that agree with the committed list, then with one missing.
import contextlib  # noqa: E402
import io  # noqa: E402
import os  # noqa: E402
import tempfile  # noqa: E402

doc = mod.load_yaml()
# The stubs give the lists of October 2026, whichever plenary the committed list follows by now.
for tag, slug in mod.FATF_SLUG.items():
    doc["sources"][tag]["url"] = mod.WAYBACK_LATEST + mod.FATF_PAGE.format(slug, "october", 2026)
doc["reviewed_at"] = dt.date(2026, 12, 15)
guides = sum(1 for entry in doc["countries"].values() for route in (entry.get("routes") or {}).values()
             if (route.get("source") or "").startswith("https://wise.com/") and route.get("note"))


def tagged(tag):
    return [names[code] for code, entry in doc["countries"].items() if tag in (entry.get("risk_lists") or [])]


def fatf_copy(page):
    tag = "fatf-monitoring" if "increased-monitoring" in page else "fatf-call-for-action"
    return page, ("<title>List - 30 October 2026</title>" + "".join(f"<h3>{n}</h3>" for n in tagged(tag))
                  + "<h3>Related materials</h3>")


def run(call=lambda: mod.check(doc, dt.date(2026, 12, 21)), **stubs):
    unsupported = [names[code] for code, entry in doc["countries"].items() if code != "UA-OCCUPIED"
                   and ((entry.get("routes") or {}).get("wise") or {}).get("source") == "wise-unsupported"]
    defaults = {
        "wise_page": lambda url: f"we don't offer our services: {', '.join(unsupported)}, and the Ukraine regions: Crimea. ",
        "ask_model": lambda statement, text: {"supported": "yes", "quote": "x"},
        "eu_latest": lambda: ("02016R1675-20260129", "ANNEX No High-risk third country " + " ".join(
            f"{i} {name}" for i, name in enumerate(tagged("eu-high-risk"), 1))),
        "fatf_notice": lambda: ("https://www.gov.uk/n", dt.date(2026, 10, 30),
                                {"grey": tagged("fatf-monitoring"), "black": tagged("fatf-call-for-action")}),
        "fatf_archived": fatf_copy,
        "load_yaml": lambda: doc,
    }
    kept = {name: getattr(mod, name) for name in defaults}
    key = os.environ.get("AI_API_KEY")
    os.environ["AI_API_KEY"] = "test"
    try:
        for name, stub in {**defaults, **stubs}.items():
            setattr(mod, name, stub)
        return call()
    finally:
        for name, value in kept.items():
            setattr(mod, name, value)
        if key is None:
            del os.environ["AI_API_KEY"]
        else:
            os.environ["AI_API_KEY"] = key


def refuse(*_):
    raise ValueError("refused")


def results(found, part):
    return [row[3] for row in found.reads if part in row[0]]


found = run()
expect("sources that agree give no finding", list(found), [])
expect("each source read has a row with its count", [row[3] for row in found.reads],
       [mod.count([c for c in doc["countries"].values()
                   if ((c.get("routes") or {}).get("wise") or {}).get("source") == "wise-unsupported"]),
        *["still supports our note"] * guides, mod.count(tagged("eu-high-risk")),
        mod.count(tagged("fatf-monitoring")), mod.count(tagged("fatf-monitoring")),
        mod.count(tagged("fatf-call-for-action")), mod.count(tagged("fatf-call-for-action"))])
expect("the EU row gives the date of the version read", [r[2] for r in found.reads if "EU" in r[0]], ["2026-01-29"])
table = mod.reads_table(found.reads)
expect("every row of the table has its three cells", {line.count("|") for line in table[2:]}, {4})
found = run(fatf_archived=lambda page: None)
expect("a FATF page the archive has no copy of is shown, and is no finding",
       (list(found), results(found, "Internet Archive's copy")), ([], ["**no copy saved**"] * 2))
for stub, part, rows in (("wise_page", "Wise", 1 + guides), ("ask_model", "Wise page", guides), ("eu_latest", "EU", 1),
                         ("fatf_notice", "HM Treasury", 1), ("fatf_archived", "Internet Archive's copy", 2)):
    found = run(**{stub: refuse})
    bad = [result for result in results(found, part) if result.endswith("see above")]
    expect(f"a failing {stub} is a finding and has its rows", (len(found) >= rows, len(bad)), (True, rows))
found = run(eu_latest=lambda: ("02016R1675-20260129", "ANNEX No High-risk third country 1 Iran"))
expect("a misread list has one row, and it says so", results(found, "EU"), ["**not usable**, see above"])
found = run(fatf_notice=lambda: ("https://www.gov.uk/n", dt.date(2026, 10, 30), {"grey": ["Angola"], "black": ["Iran"]}))
expect("a misread notice is not shown as read", results(found, "HM Treasury"), ["**not usable**, see above"] * 2)
for label, body in (("too few countries", "<h3>Iran</h3>"), ("no country", "")):
    found = run(fatf_archived=lambda page: (page, f"<title>List - 30 October 2026</title>{body}<h3>Related materials</h3>"))
    expect(f"an archived page naming {label} is not shown as read", results(found, "archived"
           if body else "Internet Archive's copy"), ["**not usable**, see above"] * 2)


def written_report():
    """The report main() writes to --out, with nothing printed or handed to a workflow."""
    argv, output = sys.argv, os.environ.pop("GITHUB_OUTPUT", None)
    with tempfile.TemporaryDirectory() as folder:
        sys.argv = ["check-payout-sources.py", "--out", f"{folder}/report.md"]
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                mod.main()
            return pathlib.Path(folder, "report.md").read_text(encoding="utf-8")
        finally:
            sys.argv = argv
            if output is not None:
                os.environ["GITHUB_OUTPUT"] = output


report = run(call=written_report)
expect("the written report ends with the table", report.rstrip().split("\n")[-len(table):][:4], table[:4])

if failures:
    print(f"{failures} case(s) failed")
    sys.exit(1)
