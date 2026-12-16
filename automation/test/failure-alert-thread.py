#!/usr/bin/env python3
"""Runs the failure alert's threading nodes in a real n8n and checks where alerts go.

The first failure of a workflow posts in the channel. A later failure of the same
workflow, within 15 minutes of its previous alert, replies in that alert's thread, so a
workflow that keeps failing, such as apply 1b retrying every five minutes, does not
fill the channel. Render failure alert picks the place from the workflow's static
data, and Remember the alert thread writes it after the post.

Static data is saved only by a real n8n, for a run that is not started from the
editor, so plain node cannot show this. Both node bodies are read out of
automation/n8n/ops-alert-on-failure.json. A stand-in Code node takes the Slack post's
place and answers the way Slack does, with a channel id and the message's ts.

    python3 automation/test/failure-alert-thread.py

Needs docker. Prints one line per step and exits non-zero if any step failed.
"""
import datetime
import json
import os
import re
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
EXPORT = os.path.join(ROOT, "automation", "n8n", "ops-alert-on-failure.json")
COMPOSE = os.path.join(ROOT, "automation", "infra", "docker-compose.yml")
WORKFLOW_ID = "alertthreadtest"
RENDER, REMEMBER = "Render failure alert", "Remember the alert thread"
CHANNEL, CHANNEL_ID = "#alerts", "C0TESTCHAN"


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


def build(workdir, static_data):
    export = json.load(open(EXPORT))
    nodes = {node["name"]: node for node in export["nodes"]}
    after_post = export["connections"]["Post failure alert to Slack"]["main"][0]
    if [edge["node"] for edge in after_post] != [REMEMBER]:
        raise SystemExit(f"{EXPORT}: the Slack post does not lead to {REMEMBER}")

    def code(name, body, x):
        return {"id": name.lower().replace(" ", "-"), "name": name,
                "type": "n8n-nodes-base.code", "typeVersion": 2, "position": [x, 0],
                "parameters": {"jsCode": body}}

    feed = ("return [{ json: { workflow: { id: $env.WF, name: 'apply 1b — catch-up' },"
            " execution: { id: '1', url: 'https://automation.example.org/workflow/x/executions/1',"
            " lastNodeExecuted: 'Fetch application status',"
            " error: { message: 'Service unavailable' } } } }];")
    slack = (f"return $input.all().map(() => ({{ json: {{ ok: true, channel: '{CHANNEL_ID}',"
             " message: { ts: $env.TS } } }));")
    workflow = {
        "id": WORKFLOW_ID,
        "name": "failure alert thread test",
        "settings": {"executionOrder": "v1"},
        "nodes": [
            {"id": "trigger", "name": "Manual", "type": "n8n-nodes-base.manualTrigger",
             "typeVersion": 1, "position": [0, 0], "parameters": {}},
            code("Workflow failed", feed, 200),
            code(RENDER, nodes[RENDER]["parameters"]["jsCode"], 400),
            code("Post failure alert to Slack", slack, 600),
            code(REMEMBER, nodes[REMEMBER]["parameters"]["jsCode"], 800),
        ],
        "connections": {
            "Manual": {"main": [[{"node": "Workflow failed", "type": "main", "index": 0}]]},
            "Workflow failed": {"main": [[{"node": RENDER, "type": "main", "index": 0}]]},
            RENDER: {"main": [[{"node": "Post failure alert to Slack", "type": "main", "index": 0}]]},
            "Post failure alert to Slack": {"main": [[{"node": REMEMBER, "type": "main", "index": 0}]]},
        },
    }
    if static_data is not None:
        workflow["staticData"] = static_data
    with open(os.path.join(workdir, "workflow.json"), "w") as handle:
        json.dump(workflow, handle)


def container(workdir, command, env):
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
         "-e", f"SLACK_CHANNEL={CHANNEL}",
         *[arg for pair in env for arg in ("-e", pair)],
         "--entrypoint", "sh", image(), "-c", command],
        capture_output=True, text=True, timeout=900)


def setup(workdir, static_data):
    build(workdir, static_data)
    container(workdir, "n8n import:workflow --input=/data/workflow.json >/dev/null 2>&1", ())


def alert(workdir, workflow_id, ts):
    """One failure of workflow_id. Returns where Render failure alert sent it."""
    result = container(workdir, f"n8n execute --id={WORKFLOW_ID} --rawOutput 2>/dev/null",
                       (f"WF={workflow_id}", f"TS={ts}"))
    if "{" not in result.stdout:
        raise SystemExit("n8n produced no execution result:\n"
                         + (result.stderr or result.stdout)[-2000:])
    execution, _ = json.JSONDecoder().raw_decode(result.stdout[result.stdout.index("{"):])
    data = execution["data"]["resultData"]
    if data.get("error"):
        raise SystemExit("execution failed: " + json.dumps(data["error"])[:1000])
    out = data["runData"][RENDER][0]["data"]["main"][0][0]["json"]
    return out["channel"], out["thread_ts"]


def main():
    failures = 0

    def check(step, got, want):
        nonlocal failures
        ok = got == want
        failures += 0 if ok else 1
        print(f"{'pass' if ok else 'FAIL'}  {step}{'' if ok else f'   got {got}, want {want}'}")

    with tempfile.TemporaryDirectory(prefix="ose-alert-thread-") as workdir:
        setup(workdir, None)
        check("the first failure posts in the channel", alert(workdir, "wf-a", "100.1"),
              (CHANNEL, ""))
        check("the next failure replies in its thread", alert(workdir, "wf-a", "200.2"),
              (CHANNEL_ID, "100.1"))
        check("a third failure stays in the same thread", alert(workdir, "wf-a", "300.3"),
              (CHANNEL_ID, "100.1"))
        check("another workflow's failure posts in the channel", alert(workdir, "wf-b", "400.4"),
              (CHANNEL, ""))

    with tempfile.TemporaryDirectory(prefix="ose-alert-thread-") as workdir:
        twenty_minutes_ago = (datetime.datetime.now(datetime.timezone.utc)
                              - datetime.timedelta(minutes=20)).isoformat()
        setup(workdir, {"global": {"threads": {
            "wf-a": {"ts": "100.1", "channel": CHANNEL_ID, "lastAt": twenty_minutes_ago}}}})
        check("a failure 20 minutes after the last alert posts in the channel",
              alert(workdir, "wf-a", "500.5"), (CHANNEL, ""))

    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
