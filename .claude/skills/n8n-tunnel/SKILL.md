---
name: n8n-tunnel
description: Use when someone wants to open the n8n editor or look at a run, pastes a workflow ID and execution ID from a Slack alert, or when the n8n_* tools or export-workflows.py report a refused connection. The editor and API are private, and this walks the person through the SSH tunnel that reaches them.
---

# Reach the private n8n

The internet cannot reach n8n's editor or API. They answer at
`http://localhost:5678` on a laptop, for as long as an SSH tunnel runs there.

1. Check whether the tunnel is open. `200` means yes, so go to step 3:

   ```bash
   curl -s -o /dev/null -w '%{http_code}\n' --max-time 3 http://localhost:5678/healthz
   ```

2. Ask the person to run this in a terminal of their own, from the checkout, and
   to leave it running. Never run it yourself: it is an SSH login to the box.

   ```bash
   automation/scripts/n8n-tunnel.sh
   ```

   It prints `connected` once it works. `Permission denied (publickey)` means
   their key is not loaded (`ssh-add`) or the box does not know it. Then repeat
   step 1.
3. To use the editor, they open `http://localhost:5678` in Chrome or Firefox and
   log in. Safari does not keep the login.
4. To read a run, use the `n8n_executions` tool with the execution ID from the
   alert. If the `n8n_*` tools are missing or still call the old public address,
   `N8N_API_URL` must be `http://localhost:5678`, as "Providing the n8n API key to
   Claude Code" in `automation/README.md` describes, and the client restarted.
   A run can hold an applicant's address and answers, so quote only what the
   question needs.
5. Remind them to press `Ctrl+C` in that terminal when they are done.

Reading is what the tunnel is for. A change to a workflow goes through a pull
request, as AGENTS.md describes.
