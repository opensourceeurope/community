#!/usr/bin/env python3
"""Runs apply 1b's retry-after-failure nodes in a real n8n and checks what they remember.

apply 1b runs hourly. When a run fails, a five-minute tick runs it again, and keeps
doing so until a run succeeds. Three Code nodes carry that: Mark the sweep started
notes the start time, Mark the sweep finished records it as lastOkStartedAt from the
lowest branch, which n8n runs last, and Retry only after a failed run lets a tick
through only when no sweep has succeeded within the last hour.

Two things only a real n8n can show. Static data must be saved from a Code node
that runs in the task runner, and a failed run must leave the last success alone.
And the lowest branch must run after the branches above it, and not at all once one
of them throws. Plain node can show neither.

A run that n8n kills partway saves no static data at all, so it leaves the store as
the last success left it. The case seeded with a success two hours old is that run,
as well as a failed one.

The three node bodies are read out of automation/n8n/intake-sweep.json, so the test
exercises what is committed. A stand-in node in the top branch throws when the
container has FAIL=1, in place of the Open Collective call that fails in production.

    python3 automation/test/sweep-retry.py

Needs docker. Prints one line per step and exits non-zero if any step failed.
"""
import json
import os
import re
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
EXPORT = os.path.join(ROOT, "automation", "n8n", "intake-sweep.json")
COMPOSE = os.path.join(ROOT, "automation", "infra", "docker-compose.yml")
WORKFLOW_ID = "sweepretrytest"
GATE, START, FINISH = ("Retry only after a failed run", "Mark the sweep started",
                       "Mark the sweep finished")
WORK = "Work that may fail"


def image():
    """The pinned n8n image production runs, unless the caller overrides it."""
    override = os.environ.get("N8N_TEST_IMAGE")
    if override:
        return override
    for line in open(COMPOSE):
        match = re.match(r"^\s*image:\s*(docker\.n8n\.io/n8nio/n8n:\S+)\s*$", line)
        if match:
            return match.group(1)
    raise SystemExit(f"{COMPOSE}: no n8n image line found")


def committed():
    """The three nodes as committed, and the positions of the start marker's children."""
    export = json.load(open(EXPORT))
    nodes = {node["name"]: node for node in export["nodes"]}
    children = [c["node"] for c in export["connections"][START]["main"][0]]
    lowest = max(children, key=lambda name: nodes[name]["position"][1])
    if lowest != FINISH:
        raise SystemExit(f"{EXPORT}: {FINISH} is not the lowest child of {START}, {lowest} is")
    return {name: nodes[name]["parameters"]["jsCode"] for name in (GATE, START, FINISH)}


def build(workdir, static_data):
    """Manual trigger, the gate, the start marker, a branch that may throw, the finish marker."""
    js = committed()

    def code(name, body, x, y):
        return {"id": name.lower().replace(" ", "-"), "name": name,
                "type": "n8n-nodes-base.code", "typeVersion": 2, "position": [x, y],
                "parameters": {"jsCode": body}}

    work = ("if ($env.FAIL === '1') { throw new Error('stand-in for an Open Collective outage'); }\n"
            "return $input.all();")
    workflow = {
        "id": WORKFLOW_ID,
        "name": "sweep retry test",
        "settings": {"executionOrder": "v1"},
        "nodes": [
            {"id": "trigger", "name": "Manual", "type": "n8n-nodes-base.manualTrigger",
             "typeVersion": 1, "position": [0, 0], "parameters": {}},
            code(GATE, js[GATE], 200, 0),
            code(START, js[START], 400, 0),
            code(WORK, work, 600, -160),
            code(FINISH, js[FINISH], 600, 560),
        ],
        "connections": {
            "Manual": {"main": [[{"node": GATE, "type": "main", "index": 0}]]},
            GATE: {"main": [[{"node": START, "type": "main", "index": 0}]]},
            START: {"main": [[{"node": WORK, "type": "main", "index": 0},
                              {"node": FINISH, "type": "main", "index": 0}]]},
        },
    }
    if static_data is not None:
        workflow["staticData"] = static_data
    with open(os.path.join(workdir, "workflow.json"), "w") as handle:
        json.dump(workflow, handle)


def container(workdir, command, fail):
    state = os.path.join(workdir, "n8n-home")
    os.makedirs(state, exist_ok=True)
    os.chmod(workdir, 0o777)
    os.chmod(state, 0o777)
    return subprocess.run(
        ["docker", "run", "--rm",
         "--user", f"{os.getuid()}:{os.getgid()}",
         "-v", f"{workdir}:/data", "-v", f"{state}:/home/node/.n8n",
         "-e", "HOME=/home/node", "-e", "N8N_DIAGNOSTICS_ENABLED=false",
         "-e", "N8N_RUNNERS_ENABLED=true", "-e", "N8N_BLOCK_ENV_ACCESS_IN_NODE=false",
         "-e", f"FAIL={'1' if fail else '0'}",
         "--entrypoint", "sh", image(), "-c", command],
        capture_output=True, text=True, timeout=900)


def execute(workdir, fail):
    """Runs the imported workflow once and returns which nodes ran and the saved static data."""
    command = (f"n8n execute --id={WORKFLOW_ID} --rawOutput 2>/dev/null; "
               f"echo '@@@'; n8n export:workflow --id={WORKFLOW_ID} 2>/dev/null")
    result = container(workdir, command, fail)
    run_part, _, export_part = result.stdout.partition("@@@")
    if "{" not in export_part:
        raise SystemExit("n8n exported nothing:\n" + (result.stderr or result.stdout)[-2000:])
    start = min(i for i in (export_part.find("["), export_part.find("{")) if i >= 0)
    exported, _ = json.JSONDecoder().raw_decode(export_part[start:])
    workflow = exported[0] if isinstance(exported, list) else exported
    static = workflow.get("staticData") or {}
    if isinstance(static, str):
        static = json.loads(static)
    ran = set()
    if "{" in run_part:
        try:
            execution, _ = json.JSONDecoder().raw_decode(run_part[run_part.index("{"):])
            ran = set(execution.get("data", {}).get("resultData", {}).get("runData", {}))
        except ValueError:
            pass
    return ran, (static.get("global") or {}).get("lastOkStartedAt")


def main():
    import datetime
    failures = 0
    two_hours_ago = (datetime.datetime.now(datetime.timezone.utc)
                     - datetime.timedelta(hours=2)).isoformat()

    def check(step, ok, detail):
        nonlocal failures
        failures += 0 if ok else 1
        print(f"{'pass' if ok else 'FAIL'}  {step}{'' if ok else '   ' + detail}")

    def recent(stamp):
        try:
            then = datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        except (AttributeError, ValueError):
            return False
        return datetime.datetime.now(datetime.timezone.utc) - then < datetime.timedelta(minutes=10)

    import_cmd = "n8n import:workflow --input=/data/workflow.json >/dev/null 2>&1"

    with tempfile.TemporaryDirectory(prefix="ose-sweep-retry-") as workdir:
        build(workdir, None)
        container(workdir, import_cmd, False)
        ran, last = execute(workdir, fail=False)
        check("a fresh install runs once and records the success",
              START in ran and FINISH in ran and recent(last), f"ran={sorted(ran)} last={last}")

    with tempfile.TemporaryDirectory(prefix="ose-sweep-retry-") as workdir:
        # The hourly run failed or was killed: the last success is two hours old.
        build(workdir, {"global": {"lastOkStartedAt": two_hours_ago}})
        container(workdir, import_cmd, False)

        ran, last = execute(workdir, fail=True)
        check("a tick after a failure runs, fails again, and keeps the old success",
              START in ran and FINISH not in ran and last == two_hours_ago,
              f"ran={sorted(ran)} last={last}")

        ran, last = execute(workdir, fail=False)
        check("the next tick runs, succeeds, and records it",
              START in ran and FINISH in ran and recent(last), f"ran={sorted(ran)} last={last}")

        ran, again = execute(workdir, fail=False)
        check("a tick after a recent success is not let through",
              START not in ran and again == last, f"ran={sorted(ran)} last={again}")

    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
