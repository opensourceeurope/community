#!/usr/bin/env python3
"""Opens real files with the committed read-one, in the container the GPU server uses.

A made-up model answers on the socket and keeps what it was sent. The test checks that a
PDF, a photo and an iPhone picture arrive as pages, that a broken or hostile file fails
without a word about it, and that a model that fails is not blamed on the document. It also
checks that the committed read-documents ends the container of a document that hangs.

    python3 automation/test/read-one.py

Needs docker. Prints one line per case and exits non-zero if any case failed.
"""
import importlib.machinery
import importlib.util
import json
import os
import re
import subprocess
import sys
import uuid

READER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "gpu-reader")
IMAGE = re.search(r"PYTHON_IMAGE=(\S+)", open(os.path.join(READER, "cloud-init.yaml")).read())[1]
# This machine's own kind, even when another one is already pulled.
PLATFORM = "--platform=linux/" + subprocess.run(["docker", "version", "-f", "{{.Server.Arch}}"],
                                                capture_output=True, text=True).stdout.strip()
VOLUME = "ose-read-one-" + uuid.uuid4().hex[:8]

# Runs in one container: the made-up model, the files, and read-one as a child process.
INSIDE = r'''
import base64, http.server, io, json, os, socket, socketserver, subprocess, sys, threading
sys.path.insert(0, "/python")
import pillow_heif, pypdfium2
from PIL import Image
sent, reply = [], {}
class Model(http.server.BaseHTTPRequestHandler):
    def address_string(self): return "model"
    def log_message(self, *a): pass
    def do_POST(self):
        sent.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        first = reply["first"] if len(sent) == 1 and reply["first"] else reply["value"]
        data = json.dumps(first).encode()
        self.send_response(reply["status"]); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
os.makedirs("/run/reader", exist_ok=True)
server = socketserver.ThreadingUnixStreamServer("/run/reader/api.sock", Model)
threading.Thread(target=server.serve_forever, daemon=True).start()
def picture(kind, size=(2400, 1200)):
    out = io.BytesIO(); image = Image.new("RGB", size, "white")
    if kind == "HEIF": pillow_heif.from_pillow(image).save(out)
    else: image.save(out, kind)
    return out.getvalue()
def pdf(pages, size=(595, 842)):
    out = io.BytesIO(); document = pypdfium2.PdfDocument.new()
    for _ in range(pages): document.new_page(*size)
    document.save(out); return out.getvalue()
def filled_form():
    """A page whose only ink is the value of a form field, as a black box."""
    draw = b"0 0 0 rg 0 0 400 300 re f"
    parts = [b"<</Type/Catalog/Pages 2 0 R/AcroForm<</Fields[4 0 R]>>>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
             b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Annots[4 0 R]>>",
             b"<</Type/Annot/Subtype/Widget/FT/Tx/T(total)/V(42)/F 4/P 3 0 R/Rect[50 300 450 600]/AP<</N 5 0 R>>>>",
             b"<</Type/XObject/Subtype/Form/BBox[0 0 400 300]/Length %d>>stream\n%s\nendstream" % (len(draw), draw)]
    out, places = b"%PDF-1.7\n", []
    for number, part in enumerate(parts, 1):
        places.append(len(out)); out += b"%d 0 obj%s\nendobj\n" % (number, part)
    table = b"".join(b"%010d 00000 n \n" % place for place in places)
    return out + b"xref\n0 6\n0000000000 65535 f \n" + table + b"trailer<</Size 6/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % len(out)
def run(data, finish="stop", status=200, first=None):
    sent.clear(); reply["status"] = status; reply["first"] = first and {"choices": [{"finish_reason": first, "message": {"content": "{"}}]}
    reply["value"] = {"choices": [{"finish_reason": finish, "message": {"content": json.dumps({"seller": "S"})}}]}
    done = subprocess.run([sys.executable, "/read-one"], input=data, capture_output=True, env={**os.environ, "PYTHONPATH": "/python"})
    images = [Image.open(io.BytesIO(base64.b64decode(c["image_url"]["url"].split(",")[1])))
             for m in sent for c in m["messages"][0]["content"] if c["type"] == "image_url"]
    return {"asked": [m["temperature"] for m in sent], "apple": ["apple_serial" in m["response_format"]["json_schema"]["schema"]["properties"] for m in sent],
            "same": all(("apple_serial" in p) == ("apple_serial" in m["response_format"]["json_schema"]["schema"]["properties"]) and "{" not in p
                        for m in sent for p in [m["messages"][0]["content"][-1]["text"]]), "out": done.stdout.decode(), "err": done.stderr.decode()[-300:], "pages": [i.size for i in images],
            "darkest": min([i.convert("L").getextrema()[0] for i in images], default=255)}
cases = {"png": run(picture("PNG")), "jpeg": run(picture("JPEG")), "heic": run(picture("HEIF")), "pdf": run(pdf(2)), "filled form": run(filled_form()),
         "long pdf": run(pdf(6)), "huge page": run(pdf(1, (14400, 14400))), "text": run(b"Secrettext"), "nothing": run(b""),
         "broken pdf": run(b"%PDF-1.7 Secrettext"), "cut off": run(picture("PNG"), "length"),
         "bomb": run(picture("PNG", (20000, 20000)))}
cases["second try"] = run(picture("PNG"), first="length")
cases["model error"] = run(picture("PNG"), status=500)
os.remove("/run/reader/api.sock")
cases["no model"], cases["no model, broken pdf"] = run(picture("PNG")), run(b"%PDF-1.7 Secrettext")
print(json.dumps(cases))
'''

failures = 0


def check(name, passed, detail=""):
    global failures
    print(("ok   " if passed else "FAIL ") + name + ("" if passed else ": %s" % (detail,)))
    failures += not passed


def hanging():
    """read-documents with a program that never ends in place of read-one."""
    sys.dont_write_bytecode = True
    loader = importlib.machinery.SourceFileLoader("read_documents", READER + "/read-documents")
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("read_documents", loader))
    loader.exec_module(module)
    check("a document cannot write beside the model's socket", "/run/reader:/run/reader:ro" in module.READER, module.READER)
    label = "ose-hanging=" + VOLUME
    module.READER = ["docker", "run", "--rm", "-i", PLATFORM, "--network", "none", "--label", label]
    os.environ["PYTHON_IMAGE"] = IMAGE
    real, seen = subprocess.run, []

    def run(command, **options):
        if command[:2] == ["docker", "run"]:
            command = command[:-1] + ["-c", "import time; time.sleep(120)"]
            options["timeout"] = 8
            try:
                return real(command, **options)
            finally:
                seen.append(real(["docker", "ps", "-q", "--filter", "label=" + label], capture_output=True, text=True).stdout.strip())
        return real(command, **options)

    module.subprocess.run = run
    try:
        result = module.read(b"document")
    finally:
        module.subprocess.run = real
    left = real(["docker", "ps", "-aq", "--filter", "label=" + label], capture_output=True, text=True).stdout.strip()
    check("a document that hangs fails, and its container is gone", result == {"status": "failed"} and seen[0] and not left, (result, seen, left))
    check("a document that never arrived is our fault", module.read(None) == {"status": "unavailable"})


def main():
    setup = open(os.path.join(READER, "prepare-reader")).read()
    install = re.search(r"  (pip install .*) -r /requirements\.txt", setup)[1].split()
    try:
        subprocess.run(["docker", "run", "--rm", PLATFORM, "-e", "HOME=/tmp", "-v", VOLUME + ":/python",
                        "-v", READER + "/requirements.txt:/requirements.txt:ro", IMAGE, *install, "-r", "/requirements.txt"],
                       check=True, stdout=subprocess.DEVNULL)
        done = subprocess.run(["docker", "run", "--rm", "-i", PLATFORM, "--network", "none", "--read-only", "--cap-drop", "ALL",
                               "--security-opt", "no-new-privileges", "--memory", "4g", "--tmpfs", "/tmp", "--tmpfs", "/run/reader",
                               "-v", VOLUME + ":/python:ro", "-v", READER + "/read-one:/read-one:ro", "-e",
                               "PYTHONDONTWRITEBYTECODE=1", IMAGE, "python", "-"], input=INSIDE.encode(), capture_output=True)
    finally:
        subprocess.run(["docker", "volume", "rm", "-f", VOLUME], capture_output=True)
    if done.returncode:
        raise SystemExit(done.stderr.decode()[-1500:])
    cases = json.loads(done.stdout)
    results = {name: json.loads(case["out"]) for name, case in cases.items()}
    for name in ("png", "jpeg", "heic"):
        check("a %s is read, at a size the model takes" % name, results[name]["status"] == "read" and cases[name]["pages"] == [[1600, 800]], cases[name])
    check("each page of a pdf is sent", results["pdf"] == {"seller": "S", "status": "read", "pages_left_out": 0} and len(cases["pdf"]["pages"]) == 2, cases["pdf"])
    check("what somebody typed into a form is seen", cases["filled form"]["darkest"] < 50 and cases["pdf"]["darkest"] > 200, cases["filled form"])
    check("a long pdf says how much was left out", results["long pdf"]["pages_left_out"] == 2 and len(cases["long pdf"]["pages"]) == 4, cases["long pdf"])
    check("a huge page does not fill the memory", results["huge page"]["status"] == "read" and max(cases["huge page"]["pages"][0]) <= 1600, cases["huge page"])
    for name in ("text", "nothing", "broken pdf", "cut off", "bomb", "no model, broken pdf"):
        check("%s fails, and says nothing else" % name, cases[name]["out"].strip() == '{"status": "failed"}' and "Secret" not in cases[name]["err"], cases[name])
    check("an unusable answer is asked for once more", results["second try"]["status"] == "read" and cases["second try"]["asked"] == [0, 0.3], cases["second try"])
    check("the second question leaves out the Apple fields", cases["second try"]["apple"] == [True, False] and cases["second try"]["same"], cases["second try"])
    check("and not a third time", cases["cut off"]["asked"] == [0, 0.3] and cases["png"]["asked"] == [0], cases["cut off"])
    for name in ("model error", "no model"):
        check("%s is our fault" % name, results[name] == {"status": "unavailable"}, cases[name])
    check("a model that fails is asked once more without the Apple fields", cases["model error"]["apple"] == [True, False], cases["model error"])
    hanging()
    print("read-one: %s" % ("%d failure(s)" % failures if failures else "all checks passed"))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
