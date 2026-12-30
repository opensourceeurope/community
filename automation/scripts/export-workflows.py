#!/usr/bin/env python3
"""Refresh automation/n8n/*.json from the live instance.

Preserves each file's existing node order and per-node key order, so the diff shows what
changed rather than how the API happened to order its response. Reads N8N_API_URL and
N8N_API_KEY from the environment.

It overwrites every export, so it stops when one has changes that are not committed.
It takes no options but --help.
"""
import collections
import json
import os
import subprocess
import sys
import urllib.request
import urllib.error

MAP = {
    "riA64OvtXf8DuNcN": "oc-events-intake.json",
    "YO86SOJa1iSXNi4D": "intake-sweep.json",
    "yuVFI3fv0U0yxF0k": "review.json",
    "4HTkfX1viOXGmObT": "followup.json",
    "liyDDeSeZGnngb6Z": "form-ose.json",
    "qPEF2ldH8pJXU03N": "summary.json",
    "qWHuHamNdmvfrSRt": "ops-alert-on-failure.json",
    "VmIvEVoGXsD3zP85": "ops-weekly-digest.json",
    "8G9DRzhfQ4cVZTp6": "decide-from-slack.json",
    "qLS8SRYrWnnXL4Ox": "sanctions-screening.json",
    "kf2fdpso5dGgM3rd": "payments-fetch.json",
    "PknaArdxJ0YthAzp": "payments-gpu-server.json",
    "GiDNLWiHAePf5Hcf": "payments-readings.json",
    "i8eIPU5oP3M3IGdu": "payments-report.json",
}
# An export the deploy has not created yet has no id. It waits here, and moves
# into MAP in the pull request after the deploy creates it. check-workflows.py
# check 11 fails an export that is in neither.
NOT_YET_DEPLOYED = set()
OUTDIR = "automation/n8n"


def ordered_like(new, old):
    """new, with old's key order first and any new keys appended."""
    out = collections.OrderedDict()
    for key in old:
        if key in new:
            out[key] = new[key]
    for key in new:
        if key not in out:
            out[key] = new[key]
    return out


def refuse_to_lose_work():
    """Stop when an export has changes that git could not bring back."""
    status = subprocess.run(["git", "status", "--porcelain", "--", OUTDIR],
                            capture_output=True, text=True)
    if status.returncode != 0:
        raise SystemExit(f"cannot tell whether {OUTDIR} has uncommitted changes: {status.stderr.strip()}")
    if status.stdout.strip():
        raise SystemExit("these exports have uncommitted changes, and an export would overwrite them. "
                         f"Commit them first:\n{status.stdout.rstrip()}")


def main():
    if sys.argv[1:]:
        print(__doc__.strip())
        raise SystemExit(0 if sys.argv[1:] in (["-h"], ["--help"]) else 2)
    refuse_to_lose_work()
    base = os.environ["N8N_API_URL"].rstrip("/")
    key = os.environ["N8N_API_KEY"]
    for workflow_id, filename in MAP.items():
        path = os.path.join(OUTDIR, filename)
        # A workflow exported for the first time has no file yet. Treating that as an empty
        # export lets the script bootstrap it instead of failing on the open.
        old = json.load(open(path)) if os.path.exists(path) else {"nodes": []}
        old_nodes = {n["id"]: n for n in old["nodes"]}
        old_order = [n["id"] for n in old["nodes"]]

        url = f"{base}/api/v1/workflows/{workflow_id}"
        req = urllib.request.Request(url)
        req.add_header("X-N8N-API-KEY", key)
        try:
            with urllib.request.urlopen(req) as response:
                raw = response.read().decode('utf-8')
        except urllib.error.HTTPError as e:
            raise SystemExit(f"{workflow_id}: HTTP {e.code}")

        try:
            live = json.loads(raw)
        except json.JSONDecodeError:
            raise SystemExit(f"{workflow_id}: invalid JSON response")

        if not isinstance(live, dict) or "nodes" not in live:
            raise SystemExit(f"{workflow_id}: unexpected response shape")

        by_id = {n["id"]: n for n in live["nodes"]}
        order = ([i for i in old_order if i in by_id]
                 + [n["id"] for n in live["nodes"] if n["id"] not in old_nodes])
        nodes = [ordered_like(by_id[i], old_nodes[i]) if i in old_nodes else by_id[i]
                 for i in order]

        out = collections.OrderedDict()
        out["name"] = live["name"]
        out["nodes"] = nodes
        out["connections"] = ordered_like(live["connections"], old.get("connections", {}))
        out["settings"] = ordered_like(live.get("settings", {}), old.get("settings", {}))
        out["pinData"] = live.get("pinData") or {}
        with open(path, "w") as handle:
            json.dump(out, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        print(f"{filename}: {len(nodes)} nodes")


if __name__ == "__main__":
    main()
