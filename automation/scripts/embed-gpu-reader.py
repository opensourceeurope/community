#!/usr/bin/env python3
"""Copies automation/gpu-reader into payments 2, which gives the files to the GPU server.

n8n cannot read this repository, so the workflow carries its own copy.

    python3 automation/scripts/embed-gpu-reader.py          writes the copy
    python3 automation/scripts/embed-gpu-reader.py --check  fails when it is out of date
"""
import base64
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "gpu-reader"
EXPORT = ROOT / "n8n" / "payments-gpu-server.json"
NODE = "Write the server's setup"
FILES = ("requirements.txt", "read-one", "read-documents", "prepare-reader")


def embedded(code):
    """The node's code with the current files in it."""
    lines = {
        "TEMPLATE": json.dumps((FOLDER / "cloud-init.yaml").read_text()),
        "FILES": json.dumps({name: base64.b64encode((FOLDER / name).read_bytes()).decode() for name in FILES}),
    }
    for name, value in lines.items():
        code, count = re.subn(r"(?m)^const %s = .*;$" % name, lambda _: "const %s = %s;" % (name, value), code)
        if count != 1:
            sys.exit("%s: expected one line `const %s = ...;` in %r" % (EXPORT.name, name, NODE))
    return code


def main():
    export = json.loads(EXPORT.read_text())
    node = next(n for n in export["nodes"] if n["name"] == NODE)
    code = embedded(node["parameters"]["jsCode"])
    if code == node["parameters"]["jsCode"]:
        print("payments 2 carries the current gpu-reader files")
        return
    if "--check" in sys.argv[1:]:
        sys.exit("payments 2 carries old gpu-reader files: run automation/scripts/embed-gpu-reader.py")
    node["parameters"]["jsCode"] = code
    EXPORT.write_text(json.dumps(export, ensure_ascii=False, indent=2) + "\n")
    print("written to " + EXPORT.name)


if __name__ == "__main__":
    main()
