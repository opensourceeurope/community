# Infra: n8n on Postgres behind Caddy

This document covers the Scaleway instance that runs the application
automation. The instance runs three containers: `postgres` (n8n's database, not
the default SQLite), `n8n` itself, and `caddy` as a reverse proxy that
terminates TLS and gets certificates automatically.

Throughout this document, "the box" means this instance, the one machine that
runs all three containers.

## Quick facts

The following table lists the facts you need most often:

| Fact | Value |
|---|---|
| Host | the Scaleway instance `ose-n8n-automation` in `pl-waw-1`, project `ose-resources`. Its IP is in the shared vault, with the SSH access notes |
| Log in as | `ssh debian@{VPS_IP}`, key only, passwordless sudo. Not root |
| Checkout on the box | `~/community` on `main`, kept current by the deploy timer |
| Compose directory | `~/community/automation/infra` |
| Config | `~/community/automation/infra/.env` (mode 600, never committed) |
| Webhook host | https://automation.opensourceeurope.org, for Open Collective and Slack only |
| Editor | `http://localhost:5678` through [the SSH tunnel](#opening-the-editor) |
| Applicant URL | https://apply.opensourceeurope.org |
| Backups | `~/backups/n8n-*.sql.gz.age`, daily, encrypted, 3 days. The same file in the `ose-n8n-backups` bucket at Scaleway `pl-waw`, 90 days |
| Deploys | `ose-deploy.timer`, every 10 minutes, from `origin/main` |
| Failure alerts | the reviewers' Slack channel, from `ose-alert@.service` |

## Find the section for your task

The following table links each task to the section that covers it:

| Task | Section |
|---|---|
| Install this from nothing, or a copy of it elsewhere | [First install](#first-install-from-nothing) |
| Open the n8n editor | [Opening the editor](#opening-the-editor) |
| Start, stop, look at logs | [Day to day](#day-to-day) |
| Take or verify a backup | [Backup](#backup) |
| Put a backup back | [Restore](#restore) |
| Upgrade n8n | [Upgrading n8n](#upgrading-n8n) |
| Give the workflows Open Collective access | [The Open Collective host-admin credential](#the-open-collective-host-admin-credential) |
| Let the workflows post to Slack | [The Slack credential](#the-slack-credential) |
| Let reviewers approve or reject from Slack | [Deciding from Slack](#deciding-from-slack) |
| Let the workflows send email | [The SMTP credential](#the-smtp-credential) |
| Ship a workflow or infra change from `main` | [Deploying on merge](#deploying-on-merge) |
| Find out when a deploy or backup fails | [Alerts when the box fails](#alerts-when-the-box-fails) |
| Copy backups off the box | [The copy off the box](#the-copy-off-the-box) |
| Build a new box with OpenTofu | [`tofu/scaleway-box/README.md`](tofu/scaleway-box/README.md) |
| Move the stack to another box | [Moving to a new box](#moving-to-a-new-box) |
| Find out when a workflow breaks | [Alerts when a workflow fails](#alerts-when-a-workflow-fails) |
| Find out when the whole box is down | [The external uptime monitor](#the-external-uptime-monitor) |
| Something is broken | [Troubleshooting](#troubleshooting) |
| Get in when SSH refuses you | [Getting into the box](#getting-into-the-box) |
| Change the image people see when they share the form link | [The form's link preview image](#the-forms-link-preview-image) |
| Point Open Collective at this box | [Registering the Open Collective webhook](#registering-the-open-collective-webhook) |

## The box

A Scaleway `DEV1-S`: two shared vCPUs, 2 GB of RAM, a 20 GB local SSD, in Warsaw
(`pl-waw-1`), running Debian 13, with a 2 GB swap file. OpenTofu describes it
in [`tofu/scaleway-box/`](tofu/scaleway-box/).

The stack needs about 750 MB: n8n 450 to 600 MB, Postgres about 180 MB, and
Caddy about 40 MB, for a few workflow executions a day. n8n grows past 1 GB for
a moment during a busy run, and the swap file takes that peak. CPU stays near
1%. What fills the disk is execution history, the daily dumps, and old images,
not load. `EXECUTIONS_DATA_PRUNE`, in the table under [Variables this compose
file needs](#variables-this-compose-file-needs), bounds the history. Every
deploy run removes the images no container uses, which an n8n upgrade leaves
behind. A backup refuses to write past the last gigabyte, which stays free for
Postgres.

## Where each secret lives

Each store holds its own secrets, and nothing crosses between them. People mix
up the stores easily, and that mix-up has already caused a mistake. The
following table lists each store:

| Store | Where | Holds | Not this |
|---|---|---|---|
| `.env` | on the box, in `automation/infra/`, mode 600 | `POSTGRES_PASSWORD`, `N8N_ENCRYPTION_KEY`, `AI_API_KEY`, and all non-secret configuration | not Scaleway account credentials, and not SMTP, Slack, or Open Collective credentials |
| n8n's credential store | inside the Postgres database, encrypted with `N8N_ENCRYPTION_KEY` | SMTP, Slack and Open Collective credentials, referenced by name from nodes | anything that has to exist before n8n starts |
| `~/.n8n-api-key`, `~/.slack-bot-token`, `~/.config/ose-backup/backup.env` | on the box, mode 600 each | the scoped n8n API key the deploy uses, the Slack bot token the failure alert uses, and the write-only bucket key and age public key the backup uses | not the compose `.env`, which the container receives. None of these is needed inside n8n |
| `~/.config/scw/config.yaml` | the operator's own laptop, mode 600 | the Scaleway API key the `scw` CLI and OpenTofu use for the instance, its DNS records and the backup bucket | not the bucket upload key, which lives only on the box |
| `~/.n8n-api-key` on the operator's machine | mode 600, read by the shell profile into `N8N_API_KEY` | the n8n API key that exports and edits workflows, as [`automation/README.md`](../README.md) describes | not the compose `.env` on the box, which the container receives, and not the box's own deploy key, which has fewer scopes |

The password vault holds a copy of what cannot be regenerated, as separate
entries in a vault shared with more than one admin. See
[the encryption key section](#n8n_encryption_key-back-it-up-off-this-box-before-anything-else).
Recovering this box means finding these entries, so they are named here for
whoever searches the vault later:

- `OSE automation — n8n encryption key` (unrecoverable if lost)
- `OSE automation — Postgres (n8n db)` (resettable)
- `OSE automation — backup decryption key` (unrecoverable if lost: every dump in the bucket becomes unreadable)

The Open Collective webhook key is not among them, because a new one takes a minute
to make. See [The webhook key](#the-webhook-key).

## Variables this compose file needs

The compose file reads two sets of variables from one `.env` in this
directory:

- Infra variables, in the following table. They belong to this directory, not to
  the workflows. `bootstrap.sh` writes all of them.
- Application variables (`DRY_RUN`, `AI_API_KEY`, `FORM_URL_OSE`, and the rest),
  documented in [`automation/.env.example`](../.env.example) and not repeated
  here, so the two lists cannot drift apart.

The following table lists the infra variables:

| Variable | What it is |
|---|---|
| `N8N_HOST` | The admin hostname, `automation.opensourceeurope.org`: where Open Collective, Slack, and the payment check's GPU server call. Caddy serves it as a TLS site, and it serves no editor. |
| `APPLY_HOST` | The applicant hostname, `apply.opensourceeurope.org`, whose bare URL is the application form. n8n builds `WEBHOOK_URL` from it. See [Two hostnames](#two-hostnames). |
| `ROOT_REDIRECT_HOST` | Optional. The bare domain Caddy redirects to `https://www.opensourceeurope.org`, `opensourceeurope.org` when unset. A copy of this setup sets its own. |
| `OC_WEBHOOK_KEY` | The key in Open Collective's webhook URL, from `openssl rand -hex 32`. Only Caddy gets it. See [The webhook key](#the-webhook-key). |
| `EXECUTIONS_DATA_PRUNE` | `true`. Without it n8n keeps the full payload of every execution forever. |
| `EXECUTIONS_DATA_MAX_AGE` | Hours of execution history to keep: `336`, which is 14 days. That is long enough to debug what happened to an applicant. |
| `POSTGRES_PASSWORD` | Password for the `n8n` role in the bundled Postgres, from `openssl rand -hex 24`. |
| `N8N_ENCRYPTION_KEY` | Encrypts every credential n8n stores, from `openssl rand -hex 32`. Losing it makes every stored credential unrecoverable. See [the encryption key section](#n8n_encryption_key-back-it-up-off-this-box-before-anything-else). |

## Two hostnames

Both hostnames point at this box, each gets its own automatic certificate, and
one n8n container serves both. The following table lists who uses each one:

| Name | Who sees it | What it serves |
|---|---|---|
| `apply.opensourceeurope.org` | applicants | the Open Source Europe (OSE) application form, at the bare URL, and nothing else |
| `automation.opensourceeurope.org` | Open Collective, Slack, and the payment check's GPU server | the webhooks they call, and nothing else |

The box also answers the organization's bare domain, `ROOT_REDIRECT_HOST`,
with a permanent redirect to `https://www.opensourceeurope.org` and the same
path. The website is hosted elsewhere, and no path on the bare domain reaches
n8n.

The applicant's link is `https://apply.opensourceeurope.org`, with no
`/form/...` path. n8n serves forms at `/form/<path>` and keeps the editor at
`/`, so the bare URL is a Caddy rewrite of `/` alone. After page one, n8n sends
the browser to an absolute link that it builds from `WEBHOOK_URL`, so the compose
file sets that to the applicant hostname. `automation/test/public-webhooks.py`
fails if page two is ever linked anywhere else.

The admin name is not `n8n.` on purpose. Every hostname issued a certificate is
published in Certificate Transparency logs, so a host named after its software
advertises what runs there.

### What each name lets through

The database behind n8n holds every applicant's email address and the Open
Collective host-admin token, so the internet reaches neither the editor, nor
n8n's login page, nor its API. The Caddyfile sets a rule for each path, as the
following table shows:

| Path | `apply.` | `automation.` |
|---|---|---|
| `/`, `/form/*` | the form | 404 |
| `/form-waiting/*` | the form | redirects to `apply.` |
| `/static/og_image.png` | served by Caddy | 404 |
| `POST /webhook/oc-events` | 404 | open with [the webhook key](#the-webhook-key), for Open Collective |
| `POST /webhook/slack-interactions` | 404 | open to a request signed the way Slack signs, which apply 6 then checks |
| everything else: the editor, `/signin`, `/rest/*`, `/api/v1/*`, `/healthz` | 404 | 404 |
| a path with `..`, an encoded `.` or `\`, `//` or `;` | 400 | 400 |

The last row exists because Caddy matches the cleaned path but hands n8n the
raw one. Without that row, `/webhook-test/x/../../form/x` would pass the
`/form/*` rule and still reach n8n's test-webhook router. No real link or API
call needs such a path.

Each webhook takes at most 128 KB, and the form at most 1 MB. n8n stores the body
of each call that reaches it, so the limits slow down anyone who tries to fill the
disk. They do not stop a determined one: a request that only looks signed by Slack
still reaches apply 6, which refuses it, and a form submission needs no account.

`automation/test/caddy-routes.sh` runs the real Caddyfile in Docker and checks
every row of this table. `automation/test/public-webhooks.py` puts a real n8n
behind it and sends Open Collective's and Slack's webhooks forged, stale, oversized and malformed
requests. CI runs both on each pull request. A path a new n8n version adds is
closed on both names until someone opens it here.

### The webhook key

Open Collective signs nothing it sends, so a key in the webhook's URL proves
that a call comes from it. Caddy checks the key and removes it, so n8n never
sees it and the access log shows `REDACTED`. The key is `OC_WEBHOOK_KEY` in
`.env`. It must be 64 characters of `0-9` and `a-f`, and Caddy refuses every
call while it is anything else.

`bootstrap.sh` generates the key on a new box. To set or replace it:

1. Generate it on the box. The command replaces a key that is there, shows none,
   and must print `1`:

   ```bash
   ssh debian@{VPS_IP} 'F=~/community/automation/infra/.env; K=$(openssl rand -hex 32); [ -f $F ] && [ ${#K} = 64 ] && sed -i "/^OC_WEBHOOK_KEY=/d" $F && { [ -z "$(tail -c1 $F)" ] || echo >> $F; } && echo "OC_WEBHOOK_KEY=$K" >> $F && grep -c -E "^OC_WEBHOOK_KEY=[0-9a-f]{64}$" $F'
   ```

2. When you replace a key that is in use, recreate Caddy, and expect
   `Recreated`:

   ```bash
   ssh debian@{VPS_IP} 'cd ~/community/automation/infra && docker compose up -d caddy'
   ```

3. Only once Caddy runs with the key, put the new URL into each webhook on Open
   Collective. A box that does not check the key yet would log it. This puts the
   whole URL on your clipboard, and must print `126`, or `64` for the key plus the
   length of the rest when your hostname differs:

   ```bash
   ssh debian@{VPS_IP} 'grep ^OC_WEBHOOK_KEY= ~/community/automation/infra/.env | cut -d= -f2' | tr -d '\n' | sed 's#^#https://automation.opensourceeurope.org/webhook/oc-events?key=#' | pbcopy; pbpaste | wc -c
   ```

   The URL holds the key, so paste it nowhere else. Follow
   [Registering the Open Collective webhook](#registering-the-open-collective-webhook).

Between steps 2 and 3 Open Collective's calls get a 404. None of them is lost,
because the catch-up reads the same applications and decisions on its next
sweep.

## Opening the editor

The editor and the API listen on the box itself, at `127.0.0.1:5678`, and an SSH
tunnel brings that port to your machine. You need an SSH key the box accepts,
loaded in your agent, and your own n8n account.

1. In a terminal, from your checkout of this repository, run the following
   command, and leave it running:

   ```bash
   automation/scripts/n8n-tunnel.sh
   ```

   The first time, SSH shows the box's fingerprint and asks whether to go on.
   It is the box you already know by its IP address, so the fingerprint must
   be the one in your `known_hosts` for that address.
2. Once it prints `connected`, open `http://localhost:5678` in Chrome or Firefox
   and log in. Safari does not keep n8n's login cookie on a plain `http` address.
3. Press `Ctrl+C` in the terminal when you are done. That closes the tunnel.

Your tools use the same address while the tunnel is open: `N8N_API_URL` is
`http://localhost:5678`, as in
[Providing the n8n API key to Claude Code](../README.md#providing-the-n8n-api-key-to-claude-code).

To give someone else access, add their public key to
`/home/debian/.ssh/authorized_keys`. That gives them the whole box and not only
n8n, so do it only for a person who should have both.

## The form's link preview image

The image a chat or a social post shows for the application link comes from an
Open Graph tag that n8n writes into every form page:

```html
<meta property="og:image" content="/static/og_image.png" />
```

n8n hardcodes that path in its form template. No node parameter and no
environment variable changes it, and the file behind it carries n8n branding.
Caddy therefore serves this one path itself, from
`automation/infra/public/static/og_image.png`, and proxies everything else to
n8n. The form page loads no other `/static/` asset, so Caddy intercepts nothing
else that n8n serves.

The image is the Open Source Europe logo on the brand background, sized
1200x630, the same as the file it replaces.

To change the image, replace that file in a pull request. The deploy pulls it
onto the box, and Caddy reads it from a mounted directory on every request, so
nothing restarts. Confirm the change by comparing the byte count of the served file
with the file in git:

```bash
curl -s https://apply.opensourceeurope.org/static/og_image.png | wc -c
```

Social platforms cache what they scraped, so a link someone already shared
keeps the old image until that cache expires.

## Registering the Open Collective webhook

Open Collective calls
`https://automation.opensourceeurope.org/webhook/oc-events?key={KEY}` when a Collective
applies to the host and when a host admin approves or rejects an application.
The `apply 1a — intake` workflow serves that URL. `{KEY}` is
[the webhook key](#the-webhook-key), which stays in the box's `.env`.

The webhook belongs on the `europe` host account. On Open Collective the slug
`europe` is Open Source Europe, and it is the only account the automation
watches.

Set up two things before you give Open Collective the URL:

- The `oc-host-admin` credential exists in n8n's credential store.
  [The Open Collective host-admin credential](#the-open-collective-host-admin-credential)
  says how to generate and store it. Intake confirms every delivery against the
  Open Collective GraphQL API with that credential.
- `apply 1a — intake` is active. n8n serves the production `/webhook/` path
  only while the workflow is active, and an inactive workflow answers 404.
  Open Collective sends each delivery once, so one that lands on a 404 is
  lost until the catch-up finds it.

Keep `DRY_RUN=true` throughout, so a real applicant cannot receive a test
message while you wire this up.

Then register the webhooks:

1. Log in to opencollective.com as an admin of the `europe` host account.
2. Open the account's settings and go to **Webhooks**
   (`https://opencollective.com/dashboard/europe/webhooks`).
3. Add one webhook with the `oc-events` URL from the start of this section for
   the activity `collective.apply`,
   and a second one with the same URL for `collective.approved`. Each
   webhook carries exactly one activity, and the picker shows display
   names, so match them to these types.

The picker has no entry for `collective.rejected`. The API sends that activity
to webhooks, but the dashboard does not offer it. You can cover rejections in
two ways:

- Leave it to the catch-up. It reads each open application's current status
  from the API, so a rejection is recorded and the closing email goes out on
  the next sweep, up to one sweep interval after the decision.
- Create the third webhook through the `createWebhook` GraphQL mutation.
  It needs a personal token with the `webhooks` scope from an admin of
  `europe`. Issue one for this, run the command in your own terminal, and
  revoke the token afterwards. `$TOKEN` holds the token and `$KEY` the webhook
  key. Fill each with `read -rs`, so neither lands in your shell history:

  ```bash
  curl -s https://api.opencollective.com/graphql/v2 \
    -H 'Content-Type: application/json' \
    -H "Personal-Token: $TOKEN" \
    -d '{"query":"mutation($w: WebhookCreateInput!) { createWebhook(webhook: $w) { id activityType webhookUrl } }","variables":{"w":{"account":{"slug":"europe"},"activityType":"COLLECTIVE_REJECTED","webhookUrl":"https://automation.opensourceeurope.org/webhook/oc-events?key='"$KEY"'"}}}'
  ```

  If the account has two-factor authentication, the API answers with a
  two-factor challenge. Repeat the request with an
  `x-two-factor-authentication: totp <code>` header. A webhook created
  this way appears in the dashboard's webhook list, and you can delete it
  there like any other.

Webhooks fire only from the account they are attached to. The dashboard
opens on whichever profile you managed last, so you can easily register them
on your personal account by accident. Before you create one, check that the
URL bar shows the `europe` slug. Afterwards, verify the result by listing
what `europe` carries, with the same token as the previous command:

```bash
curl -s https://api.opencollective.com/graphql/v2 \
  -H 'Content-Type: application/json' \
  -H "Personal-Token: $TOKEN" \
  -d '{"query":"{ host(slug: \"europe\") { webhooks(limit: 200, offset: 0) { totalCount nodes { id activityType webhookUrl } } } }"}'
```

Query through `host(slug: ...)`, not `account(slug: ...)`. The `europe`
account is an Organization, and that type carries no `webhooks` field. An
`... on Host` fragment on it silently matches nothing and returns an empty
object that reads like zero webhooks.

The response is noisy, and that is normal. The endpoint returns every
notification subscription on the account, not only webhooks. So expect the
following:

- A `totalCount` far above three.
- Rows with a null `webhookUrl` from email subscriptions.
- An `errors` array about legacy activity names the v2 enum cannot represent.

 Check that three rows carry the intake URL as their
`webhookUrl`, one per activity. A missing row means
that webhook was created on another account: find it under that account's
webhook settings, delete it there, and recreate it on `europe`.

A decision webhook makes a decision arrive sooner. The catch-up makes sure the
decision arrives at all, because it asks the API for the status of every
application still open in the data table.

Nothing else needs configuring on either side. Open Collective sends no
signature, so Caddy lets a delivery in by [the webhook key](#the-webhook-key), and
intake still never acts on a payload alone. A `collective.apply` delivery carries no application data and intake
re-fetches the pending applications. A decision delivery names the Collective,
and intake confirms the decision with one API call for that Collective before
writing anything. So even someone who learned the key could not record a decision
that Open Collective does not confirm.

After the first real delivery, open the execution list of
`apply 1a — intake` and confirm the delivery arrived and wrote its row.

## The n8n community license is optional

n8n mails a free activation key (**Settings** → **Usage and plan**) that
unlocks workflow history, folders, and debugging in the editor. Nothing in this
automation depends on it.

An activated key lives in the database (`settings`, key `license.cert`), not in
`.env`, so the dump covers it and a restore brings it back. Keep a copy in the
vault for a rebuild with no dump to hand.

To check whether one is active:

```bash
docker compose exec -T postgres psql -U n8n -d n8n -tAc "select key from settings order by key"
```

## Sending mail: not from this box

`opensourceeurope.org` publishes `v=spf1 include:_spf.protonmail.ch -all`, a
hard fail for any sender that is not Proton. This box is not an authorized
sender, so receiving servers reject mail sent directly from it as
`@opensourceeurope.org`, or file it as spam.

The workflows therefore send through an authenticated relay at an authorized
sender.
Keep the box out of SPF: adding it would let a box running arbitrary workflows
send as the whole domain.
[The SMTP credential](#the-smtp-credential) describes the relay in use.

## Getting into the box

The following causes explain almost every failed login on this box:

- The login user is `debian`, not `root`. Scaleway's Debian image logs in as
  `root`, and the module's cloud-init creates `debian` with passwordless sudo
  and your key, then turns root login off. `ssh root@…` therefore fails
  whatever is configured.
- A passphrase-protected key with an empty `ssh-agent` looks like a missing
  key. `ssh -o BatchMode=yes` cannot ask for the passphrase, so it reports
  `Permission denied (publickey)`. Check the local side first: `ssh-add -l`
  lists the key, and `ssh-keygen -y -f ~/.ssh/{KEY}` proves the passphrase.

Run commands on the box from your own machine as one-shot
`ssh debian@{VPS_HOST} '...'`. A block pasted into an open session is risky:
while SSH still asks for the passphrase, the paste lands in that prompt and
the rest runs on your own machine.

When SSH is out of reach, the instance's page in the Scaleway console opens a
serial console, but `debian` has no password, so the console cannot log in as
it. The way back in is Scaleway's rescue mode: boot into it, mount the disk and
fix `/home/debian/.ssh/authorized_keys`, then boot normally. Follow Scaleway's
documentation for rescue mode, because its steps change with the instance
range.

Never remove one way into a machine before its replacement is proven. Turning
off passwords before a key login works leaves no way in.

### The `scw` CLI and OpenTofu need a working API key

The `scw` CLI and OpenTofu read a Scaleway API key from
`~/.config/scw/config.yaml`. A key that has expired fails with
`denied authentication: API key is expired`. Generate a new one in the console
under **IAM**, **API keys**, then run `scw init` and override the `default`
profile.

## First install, from nothing

To rebuild this box after losing it, restore a dump onto a fresh install, as
[Which backup to restore, when](#which-backup-to-restore-when) describes. The
dump brings back the workflows with their ids, the credentials, the data table
and every application. The rest of this section builds an instance with none of
that: a copy of this system somewhere else, or a rebuild with no dump.

### Tools on your machine

Install these tools on the machine you run the install from, before anything
that costs money. Otherwise you find a missing tool halfway through, when the
bucket already costs money. The following table lists the tools:

| Tool | What for | Get it |
|---|---|---|
| OpenTofu 1.8 or later | creating the backup bucket and the box, from [`tofu/`](tofu/) | `brew install opentofu`, or the OpenTofu install guide |
| The Scaleway CLI, `scw` | `scw init` writes the API key to `~/.config/scw/config.yaml`, which OpenTofu reads, and `scw config get default-project-id` names the project that is billed | `brew install scw`, or the Scaleway CLI documentation |
| `age` | generating the backup key pair with `age-keygen` | `brew install age` or `sudo apt-get install age` |
| Docker, running | every preview and node test | Docker Desktop, or Docker Engine on Linux |
| An SSH key pair, loaded in `ssh-agent` | the bootstrap logs into the box with it, and every command on the box runs over it | `ssh-keygen -t ed25519`, then `ssh-add` |
| Git and the `gh` CLI, signed in | the repository the box deploys from, and every change after | `brew install git gh`, then `gh auth login` |
| Python 3.9 or newer | creating the data table with `create-data-table.py` after the script, and the checks. The standard library is enough | preinstalled on Debian. On macOS, `brew install python`, or the Xcode Command Line Tools |
| `shellcheck` | checking a changed script before you push, as CI does | `brew install shellcheck` or `sudo apt-get install shellcheck` |

Changing the workflows needs a few more, listed in
[What you need on your machine](../README.md#what-you-need-on-your-machine).

The repository the box deploys from must be public. The bootstrap clones
`repo_url` over HTTPS with no credentials, and the deploy fetches it the same
way every 10 minutes, so a private one fails at the clone.

### Accounts you need first

Set up an account with each of the following services before you start:

| Service | What it is for | Where its secret ends up |
|---|---|---|
| Scaleway, in a verified Organization | the instance, the DNS zone for both hostnames, the backup bucket, and the model behind the review and the summary. An unverified Organization cannot send mail from an instance | `AI_API_KEY` in `.env`, a second model key in the repository's `AI_API_KEY` secret for the payout source check, and `~/.config/scw/config.yaml` on your own machine |
| Open Collective | an admin of the host account, for its API tokens | the n8n credential `oc-host-admin` |
| Slack | an app with a bot token, invited to the reviewers' channel | the n8n credentials `slack-bot` and `slack-signing-secret`, and `~/.slack-bot-token` on the box |
| Proton Mail | an SMTP token for the sending address | the n8n credential `smtp-proton` |
| Open Collective, for the payment check | a separate token of a host admin with the scopes `expenses` and `account`, pre-authorized for 2FA when that account uses it. It can also approve and pay expenses, because Open Collective has no narrower scope, and its owner shows as the author of comments | the n8n credential `oc-expenses` |
| Scaleway, for the payment check | an API key of the application `ose-payment-reader-n8n`, which reaches one project and nothing else | the n8n credential `scaleway-gpu` |
| OpenSanctions | an API key with credits, for screening admins and payees against the sanctions lists | the n8n credential `opensanctions-api` |
| a shared password vault | the encryption key, the backup decryption key and the bucket key | the vault |
| an uptime service | an outside check on the applicant hostname | that service's account |

### Install the box

[`bootstrap.sh`](bootstrap.sh) installs the box. To create the Scaleway
instance and its DNS records and run the script in one step, use the OpenTofu
module in [`tofu/scaleway-box/`](tofu/scaleway-box/) with `dns_zone` set and
`run_bootstrap = true`. To install onto a Debian 13 machine you already have,
log in as `debian` and run the script yourself, as follows.

The script needs `git` and `sudo`. A minimal Debian 13 image lacks `git`, so
install it first:

```bash
sudo apt-get update -qq && sudo apt-get install -y -qq git
```

The following commands clone the repository and run the script. Pass the two
hostnames the box serves. `{REPO_URL}` is the public repository the box
deploys from, OSE's or a copy's own, and the script needs it again:

```bash
git clone {REPO_URL} ~/community
~/community/automation/infra/bootstrap.sh all --n8n-host {ADMIN_HOSTNAME} --apply-host {APPLY_HOSTNAME} --repo-url {REPO_URL}
```

Each step checks first and skips work that is already done. A second run
changes nothing, and the script never edits an existing `.env`. In order, it:

1. Installs `git`, `ufw`, `unattended-upgrades`, `ca-certificates`, `curl`,
   `openssl`, `python3`, and `age`.
2. Allows ports 22, 80, and 443 in `ufw`, then enables the firewall. Postgres is
   never published to the host. Only the compose network reaches it.
3. Turns off password login for SSH. It skips this step and warns you when
   `~/.ssh/authorized_keys` holds no key, because turning passwords off without
   a key locks you out.
   Then it switches on daily security updates, Docker's own packages included,
   with a reboot at 04:30 when a kernel update needs one. See
   [Keeping the box patched](#keeping-the-box-patched).
4. Adds a 2 GB swap file, unless the box already has swap, so a short n8n
   peak on a 2 GB box swaps instead of the kernel killing a container.
   `SWAP_SIZE` changes the size.
   Then it installs Docker and adds `debian` to the `docker` group.
5. Clones the repository into `~/community`.
6. Writes `.env` from `automation/.env.example`, with the hostnames you passed
   and a generated `POSTGRES_PASSWORD` and `N8N_ENCRYPTION_KEY`. The script
   generates the secrets on the box, so they never leave the box, and the
   script never prints them.
   `DRY_RUN` stays at its safe default.
7. Checks that `docker compose config` reports no unset variable, then starts
   the stack.
8. Adds `debian` to `systemd-journal` so the failure alert can read other units'
   logs, installs every unit in [`systemd/`](systemd/), and enables the backup
   timer. It enables the deploy timer only once `~/.n8n-api-key` exists, because
   without the key every run fails.

### After the script

The script ends with the steps it cannot do for you. Do them in this order:

1. Copy `N8N_ENCRYPTION_KEY` from `.env` into the password vault. See
   [the encryption key section](#n8n_encryption_key-back-it-up-off-this-box-before-anything-else).
2. Open the tunnel, as in [Opening the editor](#opening-the-editor), and create
   the n8n owner account. On a copy of this setup, pass your own hostname with
   `--host {ADMIN_HOSTNAME}`.
3. Create two n8n API keys. Your own key stays on your own machine, as
   [`automation/README.md`](../README.md#providing-the-n8n-api-key-to-claude-code)
   describes. The box's deploy key goes in `~/.n8n-api-key`, as in
   [The API key the box uses](#the-api-key-the-box-uses).
4. Create the `ose_applications` data table from your own machine, with your own
   key in `N8N_API_URL` and `N8N_API_KEY` or `N8N_API_KEY_FILE`. The script
   reads the columns from [`automation/docs/data-tables.md`](../docs/data-tables.md),
   only ever adds, and a second run changes nothing:

   ```bash
   python3 automation/scripts/create-data-table.py --dry-run
   python3 automation/scripts/create-data-table.py
   ```

5. Create the n8n credentials `oc-host-admin`, `slack-bot`,
   `slack-signing-secret`, `smtp-proton`, `opensanctions-api`, `oc-expenses`, and `scaleway-gpu`, as the credential sections later
   in this README describe. The workflows find them by those names.
6. Set `AI_API_KEY`, `SLACK_CHANNEL`, `SMTP_FROM`, and `DRY_RUN_RECIPIENT` in
   `.env`, as in
   [Setting the credentials that are not generated here](#setting-the-credentials-that-are-not-generated-here).
   The deploy refuses to run while any of them is empty. Leave `DRY_RUN` alone,
   so it stays at `true`.
7. Write the Slack bot token, as in [The token](#the-token), and run
   `bootstrap.sh units`. Then stop the deploy timer with
   `sudo systemctl stop ose-deploy.timer` until step 9 is merged.
8. Create the workflows with `deploy.sh`. On an empty instance every export is
   new, so each one is created, inactive, as in
   [An export the instance does not have](#an-export-the-instance-does-not-have).
9. Point the workflows at each other. The exports carry no workflow id, so the
   new instance gave every workflow a new one, and the exports still name the
   old ids in the following places. Nothing reports an error for them, apart from a
   warning for the first:
   - Each Execute Workflow node's target, which is the workflow it hands off to
   - Every `apply` workflow's and the weekly digest's `errorWorkflow` setting,
     which names `ops — alert Slack when any apply workflow fails`
   - The id map at the top of [`automation/scripts/export-workflows.py`](../scripts/export-workflows.py)

   Read each new id from the workflow's URL in the editor, replace every old id
   in a branch, and merge it. Fixing them only in the editor does not last,
   because the next deploy pushes the exported ids back. Then start the timer
   again with `sudo systemctl start ose-deploy.timer`.
10. Ask whoever owns the instance before you activate anything. Activate each
    callee before its caller, because n8n refuses to save an active workflow
    whose callee has never been active. Activate apply 5 and apply 3 first,
    then apply 2 and apply 4, then apply 1a and apply 1b. Activate
    `ops — alert Slack when any apply workflow fails` as well, or no failure
    reaches Slack, and `ops — weekly digest of open applications in Slack` if
    reviewers want the Monday, Wednesday, and Friday overview.
11. [Register the Open Collective webhook](#registering-the-open-collective-webhook).
12. Set up [the copy off the box](#the-copy-off-the-box) and
    [the external uptime monitor](#the-external-uptime-monitor).
13. Rehearse with `DRY_RUN=true`, as the
    [testing section](../README.md#testing-safely) describes, then delete every
    row the rehearsal touched. Going live is a decision, not a setup step, and
    [Going live](#going-live) lists what to check first.

The unit files run as `debian` out of `/home/debian/community`, which the
module's cloud-init creates. On another account, change those lines in git
first. The script stops when the account or the path does not match.

### Verify the install

Run these checks in order. The first proves Postgres is the backend: if the
table list is empty, n8n fell back to SQLite, so stop and fix `DB_TYPE` before
anything is stored.

```bash
cd ~/community/automation/infra
docker compose exec -T postgres psql -U n8n -d n8n -c "\dt" | head
docker compose logs n8n | grep -ci sqlite      # expect 0
```

Then check the certificates and both hostnames from outside the box. The
admin hostname must answer `404` always, because it serves only the webhooks,
and the applicant hostname `404` until the form workflow is active:

```bash
curl -sS -o /dev/null -w '%{http_code}\n' https://{ADMIN_HOSTNAME}/
curl -sS -o /dev/null -w '%{http_code}\n' https://{APPLY_HOSTNAME}/
```

A 404 on the applicant hostname is correct until the form workflow is active.
Caddy rewrites `/` to `/form/apply-ose`, and n8n answers 404 while no active
workflow serves that path. An n8n-rendered 404 page proves the rewrite works.

Then prove the box can reach the mail relay. Scaleway blocks outbound SMTP
until the Organization is verified. On the box, with your relay's host in
place of Proton's, the answer must be `open`:

```bash
timeout 5 bash -c '</dev/tcp/smtp.protonmail.ch/587' && echo open || echo blocked
```

If the owner account was created with the wrong email, change it under
**Settings → Personal** in n8n. If that field is unavailable without SMTP,
update the `user` table in Postgres instead. As a last resort,
`docker compose exec -T n8n n8n user-management:reset` deletes the account and
brings the setup screen back. Check first that there is nothing to lose:

```bash
for t in workflow_entity credentials_entity; do
  printf "%-20s " "$t"
  docker compose exec -T postgres psql -U n8n -d n8n -tAc "select count(*) from $t"
done
```

Zero in both means a reset costs nothing but the account itself.

## Day to day

The following commands cover everyday work with the stack:

```bash
cd ~/community/automation/infra
docker compose ps                  # what is running
docker compose logs -f n8n         # follow n8n
docker compose logs --tail=50 caddy
docker compose exec caddy tail -n 20 /data/logs/webhook-access.log
docker compose restart n8n
docker compose down                # stop everything; named volumes survive
docker compose up -d               # back up
```

Caddy keeps an access log of `/webhook/*` on the admin host, and of nothing
else, in the `caddy_data` volume. When a decision on Open Collective never
reached n8n, the log tells the two cases apart. No line at that time means Open
Collective sent nothing. A line means the request arrived, and its status says
what happened to it: a 404 means Caddy refused it, usually because the key in the
URL is missing or wrong. Each line holds the caller's address, user agent,
headers and query string, never the body. Caddy redacts only `Authorization`,
`Cookie` and the webhook key, so a webhook caller must not put a secret
anywhere else. The
file rolls at 5 MiB, and Caddy deletes old files after 30 days.

After editing `.env`, `restart` is not enough. `docker compose restart` reuses
the container with its old environment, and only a recreated container reads
`.env` again:

```bash
docker compose up -d n8n           # recreates with the new .env values
```

Change `docker-compose.yml`, the `Caddyfile`, and the units in git, never on the
box. The deploy stops when the checkout has local changes, and it applies the
merged version within ten minutes.

### Reading the data table from Postgres

The data table lives in the same database, under a name built from its id.
That name has capital letters, so it needs double quotes, or Postgres folds it
to lower case and finds nothing. On the box, the following commands count rows
by stage and print no applicant data:

```bash
cd ~/community/automation/infra
T=$(docker compose exec -T postgres psql -U n8n -d n8n -tAc "select id from data_table where name = 'ose_applications'")
docker compose exec -T postgres psql -U n8n -d n8n -c "select stage, dry_run, count(*) from \"data_table_user_$T\" group by 1, 2 order by 1"
```

Read it, never write to it here. A row changes through the workflows, or is
deleted so the sweep recreates it.

### Going live

While `DRY_RUN` is not `false`, every applicant email goes to
`DRY_RUN_RECIPIENT`. Rows keep moving, so switching it off does not resend
anything. Before you switch, do the following:

1. Check that every link in `automation/emails` points at your own pages: docs,
   terms, and the onboarding booking page.
2. Count the rows by stage and `dry_run`, as in
   [Reading the data table from Postgres](#reading-the-data-table-from-postgres). Decided rows need nothing.
   A `form_invited` row never reached its applicant. It gets real reminders,
   which carry the form link, only until `form_reminders` reaches
   `FORM_REMINDERS`, and after that only escalation. Delete such a row for a
   fresh invitation, which the sweep sends with a new review and a new Slack
   thread, or contact the applicant yourself. Delete any row a rehearsal touched, because it may hold
   a tester's address in `contact_email`.
3. Write `DRY_RUN=false` into `.env`, run `docker compose up -d n8n`, and expect
   `Recreated`. Then `docker exec infra-n8n-1 printenv DRY_RUN` prints `false`.

## Deploying on merge

A merge to `main` reaches the box because the box pulls it. No n8n API key sits
in a GitHub secret, and nothing is opened inbound for a deploy.

`ose-deploy.timer` runs [`deploy.sh`](deploy.sh) every 10 minutes. Each run
does the following:

1. Fast-forwards `~/community` to `origin/main`.
2. Applies what changed in `automation/infra/`, then records the commit it
   applied.
3. Runs the same export checks that CI runs on every pull request, then
   pushes each file in `automation/n8n/` into the running n8n over the public
   API.

Infra comes before workflows because a workflow change can depend on an
environment variable that only a recreated n8n container carries.

### What an infra change does

The script compares the commit it last applied with the new one. It records
that commit in `~/.local/state/ose-deploy/infra-applied` after a successful
apply, so the next run retries a failed apply. The following table lists what
each changed path triggers:

| Changed path | What the run does |
|---|---|
| `docker-compose.yml` | Checks the file, then runs `docker compose up -d` |
| `Caddyfile` | Checks the file, then recreates the `caddy` container |
| `systemd/*` | Copies each changed unit into `/etc/systemd/system/`, reloads systemd, and enables and starts each timer it copied |
| `apt/*` | Installs `unattended-upgrades` if it is missing, then copies each changed file into `/etc/apt/apt.conf.d/` |
| `public/*` | Nothing. The directory is mounted, so the pull alone makes it live |
| a script | Nothing. The units run the scripts out of the checkout |

Every run checks two things, changed or not, because a run can miss them: each
timer in `systemd/` must be enabled, and each file in `apt/` must match the
copy in `/etc/apt/apt.conf.d/`. A run fixes whichever one is not.
`ose-deploy.timer` is the exception: switching it off is how a person pauses
deploys, so the deploy never switches it back on.

When a fast-forward changes `deploy.sh` itself, the run starts again as the new
version before it applies anything. Bash has already read the old script.
Without the restart, the old version would apply the new commit and record it,
so whatever the new version does differently would never happen.

The Caddyfile needs a new container rather than a restart. Git replaces a file
with a new one, and a mount of a single file keeps showing the old one.

Every run first checks that `.env` sets the values the stack cannot work
without:

- `N8N_HOST`
- `APPLY_HOST`
- `POSTGRES_PASSWORD`
- `N8N_ENCRYPTION_KEY`
- `AI_API_KEY`
- `SLACK_CHANNEL`
- `SMTP_FROM`
- `OC_WEBHOOK_KEY`, which must also be 64 characters of `0-9` and `a-f`
- `DRY_RUN_RECIPIENT`, while `DRY_RUN` is anything but `false`

An empty one stops the run and names it, without printing any value.

Before it changes a running container, the run checks two more things. Compose
must report no variable missing from `.env`. Compose only warns about a missing
variable and passes an empty string, which is how a new variable would reach
production empty. When the Caddyfile changed, `caddy validate` must accept it.

A failed check stops the run before anything changes, workflow updates
included, and posts an alert. Fix `.env` or the file, and the next run applies
the change. CI makes the compose check cover every variable a workflow reads:
check 8 of `check-workflows.py` fails a pull request whose workflow reads a
variable the compose file does not pass to n8n.

Sometimes the n8n image in the compose file differs from the image the running
container uses. Then the run calls `backup.sh` first, and stops if the backup
fails. That covers a version bump merged to `main`, and a box whose n8n never
matched the compose file.

Every run waits up to two minutes for n8n's public API to answer, with the
deploy key, before it reads the data table or syncs the workflows. A recreated
n8n takes 30 to 60 seconds to boot, and until then nothing answers. The run asks
n8n on the box itself, at `http://127.0.0.1:5678`. The run
may have restarted it itself, or unattended-upgrades may have restarted Docker
and every container with it when it updated Docker's packages. The deploy unit
`Wants` Docker rather than `Requires` it, so a Docker restart does not kill a
run in progress either.

The run waits for the API rather than `/healthz`, because n8n answers `/healthz`
a few seconds before it mounts `/api/v1`, and a sync started in that gap fails with
`Cannot GET /api/v1/workflows`. The run also waits for the data table route.
Right after a restart, that route can answer 200 with a body that is not JSON
while the workflow route already works. So the run checks both routes for a
JSON answer.

Before it syncs the workflows, every run adds any column that
[`automation/docs/data-tables.md`](../docs/data-tables.md) lists and the
`ose_applications` table lacks, with `create-data-table.py`. A pull request
that adds a column ships the workflow that writes it, and that workflow would
fail on every row it touched against a table without the column. So a run
that cannot add a column stops before the workflows change, and posts an
alert. The script only adds. It never removes, renames, or retypes a column,
and it does not create a missing table: that is step 4 of the rebuild, with
your own key.

A run never stops or removes a container, never pulls an image whose tag did
not change, and never edits `.env`. Deleting a unit file in git does not remove
it from the box. The run warns, and you remove it by hand.

### What it never does to a workflow

Each export goes to the workflow of the same name, updated in place. The
workflow keeps its id, so every Execute Workflow node that calls it keeps
working, and a second run in a row changes nothing. The following table lists
what the deploy never does to a workflow, and what stops it:

| It never | What stops it |
|---|---|
| Activates or deactivates a workflow | `active` is read-only in the public API, and the deploy key needs no activation scope |
| Adds a second workflow under a name the instance already has | It matches by name and updates the workflow it matched |
| Creates a second copy of a workflow renamed in git | It follows a rename through the id map, and otherwise creates a new export only while every live workflow has an export, as in [An export the instance does not have](#an-export-the-instance-does-not-have) |
| Reads or writes a credential | An export names a credential by id, and the script never calls the credential endpoints |
| Deploys a branch or local edits | It stops unless the checkout is on `main` and clean |

### The API key the box uses

The deploy calls n8n's API on the box itself, so the key belongs there,
in `~/.n8n-api-key`, mode 600. Keep it out of `.env`: every variable in that
file is injected into the n8n container, and nothing in the container reads
this key.

Create the key in the n8n UI under **Settings**, **n8n API**. Where the dialog
offers scopes, give it the following scopes and nothing else:

- `workflow:list`
- `workflow:read`
- `workflow:create`
- `workflow:update`
- `dataTable:list`
- `dataTable:read`
- `dataTable:create`
- `dataTableColumn:read`
- `dataTableColumn:create`
- `execution:list`

`workflow:create` lets the deploy add a
workflow a merge brings, inactive. `dataTable:list`, `dataTable:read`, and
`dataTableColumn:read` let it compare the live tables with the documentation.
`dataTableColumn:create` lets it add the columns a merge brings, and
`dataTable:create` a table that does not exist yet, as
[What an infra change does](#what-an-infra-change-does) describes.
`execution:list` lets the recovery check read whether a run failed, as
[When it works again](#when-it-works-again) describes. A key
without `workflow:activate` cannot start a workflow even if something asks it
to. A key without `dataTable:create` stops every deploy while a documented table
is missing.

The following commands create the file with mode 600 before the key goes in,
then check its length rather than its content:

```bash
touch ~/.n8n-api-key && chmod 600 ~/.n8n-api-key
nano ~/.n8n-api-key    # paste the key as one line, no quotes
wc -c ~/.n8n-api-key   # the key length plus one for the newline
```

### Install the timer

[`bootstrap.sh`](bootstrap.sh) installs the units. On a box that already runs
the stack, follow this order. Nothing in it changes a running container until
the first real deploy.

1. Take a dump and get a verified copy off the box, either in the bucket or as
   in [Take a verified copy by hand](#take-a-verified-copy-by-hand).
2. Bring the checkout up to date, because the scripts arrive with it:

   ```bash
   cd ~/community && git checkout main && git pull --ff-only
   ```

3. Put the deploy key in `~/.n8n-api-key`, as in
   [The API key the box uses](#the-api-key-the-box-uses), and the Slack token in
   `~/.slack-bot-token`, as in [The token](#the-token).
4. Install the units, then stop the deploy timer at once, so that nothing
   deploys before you have read a dry run:

   ```bash
   ~/community/automation/infra/bootstrap.sh units
   sudo systemctl stop ose-deploy.timer
   ```

5. Send a test alert, as in [Test the alert](#test-the-alert).

`units` installs `python3`, `curl`, and `age`, adds `debian` to
`systemd-journal`, copies every file in [`systemd/`](systemd/) into
`/etc/systemd/system/`, and enables the backup timer. It enables the deploy
timer only when `~/.n8n-api-key` exists, which is why step 4 stops it. The
`systemd-journal` group applies from the next login, so until then read the
journal with `sudo journalctl`.

Prove the deploy works before the timer runs it. The dry run reads the
instance, prints the commits it would fast-forward past, the infra actions and
the workflows it would change, and changes nothing:

```bash
~/community/automation/infra/deploy.sh --dry-run
```

The dry run checks the compose file and the Caddyfile from `origin/main`, not
the checkout, so a check that fails here fails the real run too. A variable
the compose file names but `.env` lacks stops it. Add each one it names. To
keep today's behavior for a variable whose workflows fall back to a default,
write that default explicitly, with the value in `automation/.env.example`.

An error names the assumption that is wrong, which is one of the following:

- The key file
- The mode of the key file
- `N8N_HOST` in `.env`
- A required value that is empty
- A variable missing from `.env`
- A checkout on another branch or with local changes

The export checks run from `origin/main`
as well, against the compose file they will deploy with.

> [!CAUTION]
> Read the `n8n image` line of the dry run before the first real run. When it
> shows a running image that differs from the configured one, the real run
> backs up the database and then upgrades n8n. Read
> [Upgrading n8n](#upgrading-n8n) first if you did not plan that upgrade.

The following commands deploy by hand, twice:

```bash
~/community/automation/infra/deploy.sh
~/community/automation/infra/deploy.sh
```

The first run of a full apply recreates n8n and Caddy, so the form and the
editor are unavailable for about a minute. The second run must report
`no infra changes` and every export as unchanged. Anything else means the
comparison is wrong, and the timer would rewrite those workflows every ten
minutes for as long as it is enabled. Stop here if that happens.

Then start the timer, and watch its first run:

```bash
sudo systemctl start ose-deploy.timer
sudo journalctl -u ose-deploy.service -f
```

A merge to `main` is the end-to-end test. Within about ten minutes the journal
shows the fast-forward to the merge commit, followed by the same report.

### See what it did

The following commands show when the timer fires next, start one run now, and
print what the last runs did:

```bash
systemctl list-timers ose-deploy.timer
sudo systemctl start ose-deploy.service
journalctl -u ose-deploy.service -n 50
```

A run prints the commits it fast-forwarded past, the infra actions, then one
line per export. An updated export names the nodes that changed, and every line
says whether that workflow is active.

### Turn it off

The following command stops the timer:

```bash
sudo systemctl disable --now ose-deploy.timer
```

Merges to `main` stop reaching the box, and nothing else changes. Deploy by
hand with `~/community/automation/infra/deploy.sh` whenever you want one. To
remove it completely, delete `ose-deploy.service` and `ose-deploy.timer` from
`/etc/systemd/system/` and run `sudo systemctl daemon-reload`.

### An export the instance does not have

The deploy creates it, inactive, with an id of its own. The operator still
decides in the n8n UI whether it runs.

So that nobody forgets this decision, `ose-inactive-workflows.timer` runs
[`check-inactive-workflows.py`](check-inactive-workflows.py) every hour. It
lists each workflow that has an export and is inactive on the instance, with
its id. While the list is not empty the unit fails, and
`ose-alert@` posts it to the alerts channel, once. It posts that every
workflow is active again once none is left. A workflow that goes inactive while an alert
is still open therefore posts nothing new, so run the check by hand after you
activate one. The error handler is checked like the rest, because n8n runs it only once
it has been activated. To keep a workflow switched off on purpose, archive it
and delete its export.

To run the same check by hand on the box:

```bash
python3 ~/community/automation/infra/check-inactive-workflows.py ~/community
```

A rename is the one case where an export looks new but is not. Change a
workflow's `name` in git and the export matches nothing on the instance, while
the old workflow keeps running under the old name. Creating the export then
would leave two copies of one stage, both on their schedules. So the deploy
looks the export's file up in the id map in
[`automation/scripts/export-workflows.py`](../scripts/export-workflows.py). When
the map names a live workflow that no export names, the deploy gives that
workflow the new name and updates it in place. It keeps its id, its webhook, and
whether it runs.

A rename the map does not cover still leaves a live workflow that no export
names. While the instance has one, the deploy creates nothing, reports the
export as failed, and names the workflows it could not match. So every workflow
on the instance must have an export or be archived, and outside such a rename
that list is empty. To fix one, add the workflow's id to the map, or give the
old workflow its new name in the n8n UI. The next run updates it in place. Or
archive a workflow nobody needs.

An Execute Workflow node names its target by id, and so does each workflow's
`errorWorkflow` setting. A new workflow that something calls therefore needs
that id in git. Read the id from the workflow's URL in the editor, put it in
the caller's export, and add it to the map in
[`automation/scripts/export-workflows.py`](../scripts/export-workflows.py).
Otherwise the next export skips the file, and a later rename stops the deploy.
A workflow nothing calls only needs the map. Until the deploy has created a
new workflow, list its file in `NOT_YET_DEPLOYED` in the same file. Check 11 of
`check-workflows.py` fails an export in neither list.

## Alerts when the box fails

Every unit in `systemd/` that runs a task names `ose-alert@.service` in
`OnFailure=`. When one fails, [`alert-slack.sh`](alert-slack.sh) posts to
`SLACK_CHANNEL`, the channel the application threads and the workflow failure
alerts use. The message opens with what the failure means in plain words and
what to do about it, then shows the output of the run that failed, then names
the unit and the host. A reply in the alert's thread holds a prompt to paste
into a coding agent: the failed run's output and what to do, such as opening the
upgrade pull request for an advisory. A check that could not run at all, which it reports by
exiting 2, or that crashed, says so instead of claiming what it would have found. A unit the
script has no wording for still alerts, under its own name. Add the wording to
`MEANING` in the script along with a new unit, which
`automation/test/alert-slack.sh` enforces.
Text from the log is escaped, so a line containing `<!channel>` cannot notify
the channel.

The deploy timer fires every ten minutes, and some failures last until a person
acts. So a failure alerts once. The script records a delivered alert and its
kind in `~/.local/state/ose-alert/`, and the next successful run of the unit
posts that it recovered and clears the note. A check that could not run and
then finds a real problem alerts again. Every other repeat stays silent. An alert that Slack refused is retried on the
next failure.

### The token

The script posts with the Slack bot token that n8n uses for the `slack-bot`
credential. n8n's API never returns a credential's value, so take it from the
source: the **Bot User OAuth Token** on the Slack app's **OAuth & Permissions**
page. Paste it into a file that is already mode 600, and check its length rather
than its content:

```bash
touch ~/.slack-bot-token && chmod 600 ~/.slack-bot-token
nano ~/.slack-bot-token    # paste the xoxb- token as one line
wc -c ~/.slack-bot-token
```

The token reaches `curl` on its standard input, never as an argument, so it
does not appear in a process list. The script refuses a token file that other
users can read.

### Test the alert

The following command sends a test alert for a unit named `test`:

```bash
sudo systemctl start ose-alert@test.service
```

The channel shows `test failed on` the host name. A second start posts nothing,
because the alert for `test` is already delivered. The following command clears
it and posts the recovery:

```bash
~/community/automation/infra/alert-slack.sh --recovered test
```

When nothing arrives, read `journalctl -u ose-alert@test.service`. The script
names the reason: a missing or readable token file, no `SLACK_CHANNEL`, or the
error Slack returned. `not_in_channel` means the bot was never invited to that
channel.

## Setting the credentials that are not generated here

Compose passes into the container only the variables that its compose file
names. Compose silently ignores a value in `.env` for a variable that the box's
compose file does not name yet. The deploy timer keeps the checkout current. Without it,
bring the checkout up to date before changing `.env`:

```bash
ssh debian@{VPS_IP} 'git -C ~/community checkout main && git -C ~/community pull --ff-only'
```

`Already up to date.` or a fast-forward are both fine. Anything else means the
box has local changes. Check them before you go on.

### Setting a plain configuration value

Most variables in `automation/.env.example` are not secrets: `DRY_RUN`,
`DRY_RUN_RECIPIENT`, the `*_AFTER_MINUTES` timers, `SWEEP_CRON`, `FOLLOWUP_CRON`,
`FORM_URL_OSE`, `AI_MODEL`, `AI_BASE_URL`, `SMTP_FROM`, `SLACK_CHANNEL`,
`SLACK_DECIDERS`, `SLACK_PAYMENTS_CHANNEL`, `SCALEWAY_GPU_PROJECT_ID`, and
`SCALEWAY_GPU_SECURITY_GROUP_ID`. You can set any of them directly over `ssh`. Replace `{VAR}`
with the variable name and `{VALUE}` with the value:

```bash
ssh debian@{VPS_IP} 'cd ~/community/automation/infra
  grep -q "^{VAR}=" .env || echo "{VAR}=" >> .env
  sed -i "s|^{VAR}=.*|{VAR}={VALUE}|" .env
  grep "^{VAR}=" .env
  docker compose up -d n8n
  docker compose exec -T n8n printenv {VAR}'
```

The first line appends an empty `{VAR}=` when the variable is missing,
because `sed` replaces only a line that exists, and otherwise does nothing without
saying so. The second `grep` must print the line as written.
`docker compose up -d n8n` must print `Recreated`, not `Running`: the
container reads `.env` only when it is created, and `Running` means the value
inside it is still the old one. The final `printenv` shows what the workflows
read. A value containing `#` needs double quotes, as in
`SLACK_CHANNEL=\"#{CHANNEL}\"`, because an unquoted `#` can start a comment
in a compose `.env`. Spaces and angle brackets need no quoting.

#### Knowing when a value is due

The deploy never edits `.env`, so a merged pull request that changes a value,
such as `AI_MODEL`, switches nothing until someone sets it here. To keep that
from going unnoticed, `automation/.env.example` marks the values the box must
run exactly as written with a `# box: must match` line above them.
`ose-env-drift.timer` runs [`check-env-drift.py`](check-env-drift.py) every
hour. It compares each marked value with this `.env` and with the running n8n,
which reads `.env` only when it is created. When one differs, the unit fails
and `ose-alert@` posts which value and what git expects to the alerts channel,
once. It posts that the settings match git again once they do. A second value that drifts
while the first alert is still open posts nothing new. So when you fix one
value, run the check by hand to see whether it lists another.

A value set in `.env` but not yet in n8n gets its own line in the alert, which
means the `docker compose up -d n8n` step in the previous command was skipped or printed
`Running`. Shortening a marked timer for a test alerts too, until it is put
back. `DRY_RUN`, `DRY_RUN_RECIPIENT`, `SMTP_FROM`, `SLACK_CHANNEL`, and the
secrets are not marked, because each box sets its own value for them. Never mark a secret: the
alert prints the value, so the check refuses a name that looks like a
credential and a URL with a login in it. It also refuses a marked value
containing `$`, which compose would expand, and a marker that is not written
exactly or not directly above its variable. `STALE_CLAIM_MINUTES` left empty
on the box counts as different from git, even though n8n reads empty as 30, so
write the value out.

To run the same check by hand on the box:

```bash
python3 ~/community/automation/infra/check-env-drift.py ~/community
```

Set `DRY_RUN_RECIPIENT` to a real mailbox this way before activating any
workflow. While applicant email is suppressed, which is any value of `DRY_RUN`
other than `false`, every render step throws when it is empty.

### Setting the AI key

`AI_API_KEY` (Scaleway inference) is the one secret this box needs that it
cannot generate for itself.

Use a key dedicated to this automation, not the one `ose-knowledge-mcp` uses.
Separate keys rotate independently, limit what a leak exposes, and show which
system spent what.

Two files carry these variable names, and only one takes real values.
`automation/infra/.env` on the box is the real config. `automation/.env.example`
is a committed template whose secret values are empty on purpose. A key
written there is published in a public repository. Check the path, not the
contents.

Set it by editing the file on the box, and watch what you type. The following
commands open the file in `nano`, then recreate n8n so that it reads the new
value:

```bash
ssh -t debian@{VPS_IP} 'nano ~/community/automation/infra/.env'
ssh debian@{VPS_IP} 'cd ~/community/automation/infra && docker compose up -d n8n'
```

In `nano`, follow these steps before you run the second command:

1. Press `Ctrl+W` and search for `AI_API_KEY`.
2. Paste the key after the `=`, with no spaces and no quotes.
3. Save with `Ctrl+O` and `Enter`, then leave with `Ctrl+X`.

Expect `Recreated`, not `Running`. Compose recreates the container only when
the resolved environment differs, so `Running` means the value did not change.

Then check lengths, never values. Use an explicit `if`: an expansion such as
`${V:+set}` resolves to the value itself whenever the variable is set.

```bash
ssh debian@{VPS_IP} 'cd ~/community/automation/infra
  awk -F= "/^AI_API_KEY=/{print \"env file:\", (length(\$2)?\"set\":\"EMPTY\")}" .env
  V=$(docker compose exec -T n8n printenv AI_API_KEY | tr -d "\r\n")
  if [ -n "$V" ]; then echo "container: set, ${#V} chars"; else echo "container: EMPTY"; fi'
```

If your terminal does not paste into `nano`, use the following command instead.
It prompts for the key on the box with a TTY, so the paste goes straight to
the place that reads it. It refuses to write an empty value:

```bash
ssh -t debian@{VPS_IP} 'printf "paste key then Enter: "; IFS= read -r K; \
  [ -n "$K" ] && sed -i "s|^AI_API_KEY=.*|AI_API_KEY=$K|" ~/community/automation/infra/.env \
    && echo "written, ${#K} chars" || echo "EMPTY, nothing written"'
```

Avoid a piped one-liner such as `read -rs KEY` into `ssh … sed`. When the read
captures nothing, `sed` writes an empty value, compose prints `Running`, and
every step reports success while the key is missing.

## The Open Collective host-admin credential

The two intake workflows, `apply 1a — intake` and `apply 1b — catch-up`,
read pending applications and decisions from the Open Collective GraphQL API.
`apply 6 — decision from Slack` approves or rejects through the same API. They
authenticate with a personal token, stored in n8n's credential store
under the name `oc-host-admin`.

### Generate the token

The API returns host applications only to an admin of the host. So the token
must come from an Open Collective user account that is an admin of Open Source
Europe (host slug `europe`). A token from any other account
authenticates fine and then every fetch fails with an authorization error.

1. Log in to opencollective.com with that account.
2. Open the personal **Dashboard**, then **For developers**, then
   **Personal tokens**, and create a token.
3. Select the scopes **host**, **applications**, **email**, and **account**,
   and leave every other scope unselected. A token permits only the scopes
   selected on it. These scopes cover what the workflows need:

   - `host` covers fiscal-host data, and approving or rejecting from Slack.
   - `applications` covers the host's list of applications that intake and
     apply 6 read, and the rejected applications the decision branch checks
     to tell a rejection from a withdrawal.
   - `email` covers the applicant admin addresses that intake stores as the
     contact address.
   - `account` lets apply 3 see whether each admin of an applying Collective
     has a legal name on their profile. Without `account`, the invitation
     leaves out the legal name request, and the Slack thread says the check
     did not run.

   The host admin role, described at the start of this section, controls access to
   application data, so additional scopes add exposure without adding
   capability.
4. An expiration date is optional. If you set one, put a reminder on it: an
   expired token fails exactly like a revoked one, and every sweep run fails
   until the token is replaced.

### Store the Open Collective token in n8n

The token lives in n8n's credential store and nowhere else. You can re-issue
it at any time from the same dashboard page, so it needs no vault entry.

The credential dialog contains two different names. The credential's own
name is the title at the top of the dialog, which opens as
"Header Auth account" and is renamed by clicking it. The **Name** field in
the form is the HTTP header name that n8n sends with every request. Putting
the credential name in the **Name** field makes every API call anonymous.

1. In the n8n editor, open **Credentials** and create a credential of type
   **Header Auth**.
2. Click the title at the top of the dialog and rename the credential to
   exactly `oc-host-admin`. The workflow nodes reference it by that name.
3. In the form, set **Name** to `Personal-Token` and **Value** to the
   token.
4. Change **Allowed HTTP Request Domains** from **All** to
   `api.opencollective.com`, so n8n refuses to attach this header to a
   request going anywhere else. Save.
5. Attach the credential to the workflow nodes that use it. These HTTP
   Request nodes call the Open Collective API, and they are the only places
   the pipeline calls it:

   | Workflow | Node |
   |---|---|
   | `apply 1a — intake` | **Fetch pending applications** |
   | `apply 1a — intake` | **Fetch application status** |
   | `apply 1b — catch-up` | **Fetch pending applications** |
   | `apply 1b — catch-up` | **Fetch application status** |
   | `apply 3 — follow-up` | **Fetch application status before inviting** |
   | `apply 3 — follow-up` | **Fetch admin legal names** |
   | `apply 6 — decision from Slack` | **Find the pending application** |
   | `apply 6 — decision from Slack` | **Decide on Open Collective** |
   | `apply 6 — decision from Slack` | **Post the private note** |

   The workflows reference the credential by name, so once a credential
   named exactly `oc-host-admin` exists, n8n resolves the reference on its
   own. Open each workflow from the workflow list, open the node, and
   confirm that **Credential for Header Auth** shows `oc-host-admin`
   without an error marker. An empty or red credential field on a node means
   the name does not match. Fix the credential name rather than picking the
   credential by hand, or the next re-import breaks the same way.

### Confirm the Open Collective token by effect

Open `apply 1b — catch-up` in the editor and execute the
**Fetch pending applications** node. Use `apply 1b` for this test, not
`apply 1a`: the intake workflow starts from the webhook trigger, so an
execution there waits for a webhook call instead of running. To test inside
`apply 1a` anyway, pin an output on the **OC events webhook** node with a
body of `{ "type": "collective.apply" }` first.

A working token returns `data.host` containing a `hostApplications` object,
and a `totalCount` of zero is a valid answer. A missing, mis-scoped, or
non-admin token returns an `errors` array instead, and the Code node that
follows throws with the response text.

### Rotate the Open Collective token

Create a new token on the same dashboard page, replace the **Value** in the
existing `oc-host-admin` credential, and delete the old token on
opencollective.com. The nodes reference the credential by name, so nothing
else changes.

## The Slack credential

Every application gets a parent message in the reviewers' channel, each stage
replies in its thread, and a failed workflow posts an alert. All of it goes
through n8n Slack nodes, which authenticate with a Slack app's bot token. An
incoming-webhook URL does not work: the node offers only **Access Token** and
**OAuth2**. The box's own failure alert, in
[Alerts when the box fails](#alerts-when-the-box-fails), posts with the same
token.

The token lives in n8n's credential store under the name `slack-bot`. The
channel is not part of the credential: it comes from `SLACK_CHANNEL` in the
compose `.env`, so the same token can post anywhere the app is a member.

### Create the Slack app and its token

Anyone who can install apps in the OSE Slack workspace can do this.

1. Open api.slack.com/apps while logged in to the OSE workspace, choose
   **Create New App**, then **From scratch**. Name it for what it does, for
   example `OSE applications`, and pick the OSE workspace.
2. Under **Settings**, open **Collaborators** and add at least one other
   admin. A Slack app belongs to the accounts listed here. If the only
   collaborator leaves the workspace, nobody can rotate or reinstall the app,
   and the token has to be recreated under a new app.
3. Under **Features**, open **OAuth & Permissions**, scroll to **Scopes**,
   and add two **Bot Token Scopes**: `chat:write` and `reactions:write`.
   The pipeline needs these two scopes and no others. It posts a message per
   application and a reply per stage, and marks the parent message with a
   reaction as each stage completes. n8n's documentation suggests a much longer
   list for general use. Do not add it: every extra scope widens what a
   leaked token can do without adding anything the pipeline uses.
4. At the top of the same page, choose **Install to Workspace** and allow
   the request. The page then shows a **Bot User OAuth Token**, starting
   with `xoxb-`. That is the value n8n needs. Treat it like a password from
   this point on: do not paste it into chat, an issue, or a commit.
5. In Slack, open the channel the notifications should reach and invite the
   app with `/invite @{BOT_USERNAME}`. The username is the one shown under
   **App Home** for the app's bot user, not the app's display name. A bot
   can post only into channels it is a member of. Posting without
   membership fails with `not_in_channel`. The fix is to invite the app, not
   to add scopes.

### Store the Slack token in n8n

The token lives in n8n's credential store and in `~/.slack-bot-token` on the
box. Any collaborator can re-issue it from the app's **OAuth & Permissions**
page, so it needs no vault entry. Record in the vault, as one line, that the
app exists and who its collaborators are. The next person then knows that the
app already exists and does not create a second one.

1. In the n8n editor, open **Credentials** and create a credential of type
   **Slack API**.
2. Click the title at the top of the dialog and rename the credential to
   exactly `slack-bot`, the name this runbook uses.
3. Paste the `xoxb-` token into **Access Token**. Paste the signing secret
   from the Slack app's **Basic Information** page into **Signature Secret**.
   n8n requires the field from version 3. Only the Slack Trigger node uses it,
   and no workflow here has one.
4. Set **Allowed HTTP Request Domains** to **Specific domains** and enter
   `slack.com`. This setting limits where n8n may send the credential when an
   HTTP Request or GraphQL node uses it. The weekly digest and apply 6 use
   such nodes to call Slack methods that the Slack node lacks. The list stops
   an HTTP Request node with a wrong URL from sending this token to another
   host.
   Do not choose **None**. n8n's own connection test runs through the same
   path. With **None**, the test fails with "This credential is configured to
   prevent use within an HTTP Request node", even though the token is fine.
   Save.
5. n8n checks the token against Slack when the credential is saved and
   shows the result in the dialog. A failure here means the token was pasted
   incompletely or the app was not installed to the workspace. A success
   proves only that the token is valid. The scope and the channel are
   proven in [Confirm the Slack token by effect](#confirm-the-slack-token-by-effect).
6. Attach the credential to every Slack node, and to the HTTP Request nodes
   that call Slack. They are the only places the workflows talk to Slack, and
   every one of them needs it:

   | Workflow | Node |
   |---|---|
   | `apply 1a — intake` | **Post application parent message to Slack** |
   | `apply 1a — intake` | **Reply with the application message in thread** |
   | `apply 1a — intake` | **Reply with the decision in thread** |
   | `apply 1a — intake` | **React with the decision on the parent** |
   | `apply 1a — intake` | **Reply that the applicant went elsewhere** |
   | `apply 1a — intake` | **React with an amber light on the parent** |
   | `apply 1b — catch-up` | **Post application parent message to Slack** |
   | `apply 1b — catch-up` | **Reply with the application message in thread** |
   | `apply 1b — catch-up` | **Reply with the decision in thread** |
   | `apply 1b — catch-up` | **React with the decision on the parent** |
   | `apply 1b — catch-up` | **Reply that the applicant went elsewhere** |
   | `apply 1b — catch-up` | **React with an amber light on the parent** |
   | `apply 2 — AI review` | **Reply with the AI review in thread** |
   | `apply 2 — AI review` | **React with eyes on the parent** |
   | `apply 3 — follow-up` | **Reply that the invitation was sent** |
   | `apply 3 — follow-up` | **Reply that the reminder was sent** |
   | `apply 3 — follow-up` | **Reply that the applicant went silent** |
   | `apply 3 — follow-up` | **React with an alarm on the parent** |
   | `apply 4 — application form` | **Reply that the form was submitted** |
   | `apply 4 — application form` | **React that a decision is needed** |
   | `apply 4 — application form` | **Post the decision buttons** |
   | `apply 5 — application summary` | **Reply with the summary in thread** |
   | `apply 6 — decision from Slack` | **Open the decision dialog** |
   | `apply 6 — decision from Slack` | **Reply with the Slack decision in thread** |
   | `ops — weekly digest of open applications in Slack` | **Look up the Slack workspace** |
   | `ops — weekly digest of open applications in Slack` | **Post weekly digest to Slack** |
   | `ops — alert Slack when any apply workflow fails` | **Post failure alert to Slack** |

   Open each workflow, open the node, pick `slack-bot` under
   **Credential to connect with**, and save the workflow. Then export every
   changed workflow into `automation/n8n/` so the exports carry the
   reference. From then on a re-import resolves the credential by name, as
   the Open Collective nodes already do.

   Compare the table with the nodes you attached before you go on. A node
   without the credential shows no error. Every Slack node carries
   `onError: continueRegularOutput`, so one unreachable row cannot abort a
   run. With the same setting, a missing credential gives a green execution
   that posted nothing.

### Set the channel

Set `SLACK_CHANNEL` with the recipe in
[Setting a plain configuration value](#setting-a-plain-configuration-value).
Keep the `#` and wrap the value in double quotes, as in `"#{CHANNEL}"`. An
unquoted `#` can start a comment in a compose `.env`, and compose strips the
quotes before the container sees the value.

For a public channel the name works, written with a leading `#`. The node
passes the value straight to Slack's `chat.postMessage`, which resolves
public channel names itself. For a private channel use the channel ID
instead, a string starting with `C` shown at the bottom of the channel's
details pane in Slack. A bot cannot resolve a private channel's name, and the
post fails with `channel_not_found`.

### Confirm the Slack token by effect

`DRY_RUN` does not hold back Slack. The thread is the reviewers' own log. It is
internal to the team and carries no applicant address. So every message and
reaction posts to `SLACK_CHANNEL` for real, in a dry-run rehearsal too. That
makes the rehearsal the test. Let one application through intake and watch the channel: a
parent message appears, and each stage that follows replies in its thread and
marks the parent with a reaction. That proves the token, both scopes, and the
channel membership together.

Watch for the silent case. Every Slack node carries
`onError: continueRegularOutput`, so a missing credential, a revoked token, or a
channel the bot was never invited to fails without failing the run. The
execution is green and the channel is empty. An application that reached a
stage with no message in Slack shows this problem. Open the execution: the
Slack node shows the real error, usually `not_in_channel`, `invalid_auth`, or
`missing_scope`.

To test before an application exists, follow these steps:

1. Create a temporary workflow in n8n with a **Manual Trigger** and one
   **Slack** node.
2. Set the Slack node to resource **Message** and operation **Send**, with
   credential `slack-bot`, the channel set to the same value as
   `SLACK_CHANNEL`, and any text.
3. Execute the workflow once. A message in the channel is the confirmation.
4. Delete the temporary workflow, so it never shows up in the workflow list as
   a real one.

### Rotate the Slack token

On the app's **OAuth & Permissions** page choose **Revoke All OAuth
Tokens**, then **Install to Workspace** again. Slack issues a new
`xoxb-` token. Replace the **Access Token** in the existing `slack-bot`
credential in n8n and save, and write it into `~/.slack-bot-token` on the box.
The nodes reference the credential by name, so nothing else changes. The old
token stops working the moment it is revoked, so do these steps together.

## Deciding from Slack

Once an applicant submits the form, apply 4 posts **Approve…** and
**Reject…** buttons in the application's thread. apply 3 posts the same
buttons with its escalation, when an applicant stops responding after the
reminder. A rejection there starts from the email that closes an application
for lack of a response. A click opens a dialog with the closing email,
prefilled for editing, and a field for a private note. A second view then
shows both for confirmation. Confirm then does the following:

- Asks Open Collective to approve or reject.
- Saves the applicant's form answers on the application, where host admins
  and the Collective's admins can read them.
- Posts the note on the application, for host admins only.
- Replies in the thread.

apply 1a or 1b then records the decision and sends the email, as for a
decision made on Open Collective.

Slack sends every click and dialog to `apply 6 — decision from Slack`, at
`https://{N8N_HOST}/webhook/slack-interactions`. The webhook is public, and the
signature keeps it safe. Caddy turns away a request that carries none. Before apply 6 reads anything else, it
refuses every request whose `X-Slack-Signature` does not match the app's
signing secret, or whose timestamp is more than five minutes old.

Set up the following parts in this order, because the Slack app should point
at apply 6 only once apply 6 can check what Slack sends.

### The signing secret credential

The signing secret is on the Slack app's **Basic Information** page, under
**App Credentials**, as **Signing Secret**. It is not the bot token and not
the client secret.

1. In the n8n editor, open **Credentials** and create a credential of type
   **Crypto**.
2. Rename it, by its title, to exactly `slack-signing-secret`.
3. Paste the signing secret into **Hmac Secret**. Leave every other field
   empty. Save.

The node **Sign with the Slack secret** in apply 6 uses it. Nothing else does.

### The Open Collective credential

apply 6 calls Open Collective through `oc-host-admin`, the credential intake
already uses,
in **Find the pending application**, **Decide on Open Collective** and
**Post the private note**. Its token needs the `host` and `applications`
scopes, as in [Generate the token](#generate-the-token).

Open Collective shows the token's owner as the person who approved or rejected
and as the author of the note, whoever pressed Confirm. That is why the note
and the thread reply name the person who pressed it. To have decisions appear
under a different account, mint the token from that account.

### Who may decide

`SLACK_DECIDERS` in `.env` lists the Slack user IDs allowed to decide, comma
separated. An empty or unset value lets nobody decide from Slack, and a click
then gets a reply that only the clicker sees. Set it with the recipe in
[Setting a plain configuration value](#setting-a-plain-configuration-value). A
person's ID is in their Slack profile, behind the three dots, as
**Copy member ID**.

### Point the Slack app at apply 6

Do this after apply 6 is active, and not before: until then n8n answers the
webhook with an error and every click fails.

1. On api.slack.com/apps, open the app. If **Settings**, **Socket Mode** is on,
   switch it off. Socket Mode delivers clicks over a connection the app holds
   open, which n8n never does, and it hides the Request URL field. Nothing else
   here needs it, because every workflow only posts.
2. Open **Interactivity & Shortcuts**, switch **Interactivity** on and set
   **Request URL** to `https://{N8N_HOST}/webhook/slack-interactions`. Save.

No new scope is needed. Opening a dialog with `views.open` needs none, and the
bot already posts the buttons with `chat:write`.

### Confirm Slack decisions by effect

There is no dry run of a decision. `DRY_RUN` holds back the closing email, but
the approval or rejection and the note are real. Rehearse on a test
Collective's application to the host, never on a real one.

1. Click **Approve…** in the test application's thread. The dialog opening
   proves the bot token and the Request URL. If nothing happens and the
   failure workflow sends an alert, the dialog took longer than Slack's three
   seconds, or Slack refused the token.
2. Press **Continue**, then **Approve**. The thread gets a reply naming you, and
   the application shows as approved on Open Collective with the private note
   on it. That proves the signing secret, `SLACK_DECIDERS`, and the decision
   token together.
3. A warning reply carries Open Collective's reason. A refused lookup usually
   means the token lacks a scope or its owner is not a host admin. After a
   failed decision call, look at the application on Open Collective before
   trying again, because a call that timed out may still have succeeded.

Delete the test application's row afterwards, as for any rehearsal.

### Rotate the signing secret

Regenerate the signing secret on the app's **Basic Information** page and
replace **Hmac Secret** in `slack-signing-secret` at once, because every click
fails between the two. The Open Collective token rotates as in
[Rotate the Open Collective token](#rotate-the-open-collective-token).

## The payment check credential

`payments 1` reads expenses with the credential `oc-expenses`, `payments 2` asks with it which
are still approved, `payments 3` gets the links
to their documents with it, `payments 4` reads the payee's legal name with it, and apply 6 uses it to
mark an expense Incomplete or to comment on it. It is separate from `oc-host-admin`,
so the token that can change expenses is used nowhere else.

1. On Open Collective, as a host admin, create a personal token with the scopes `expenses`
   and `account`. `payments 4` needs `account` to read a payee's legal name for the sanctions
   screen, and without it every message says that the payee was not compared. The account that owns it is the author the submitter sees.
2. If that account uses two-factor authentication, pre-authorize the token for it.
   Open Collective otherwise refuses Request changes, and the Slack thread says so.
3. In n8n, create a **Header Auth** credential named exactly `oc-expenses`, with the
   header name `Personal-Token` and the token as its value. Under **Allowed HTTP Request
   Domains**, allow only `api.opencollective.com` and `opencollective.com`, because this
   token can also approve and pay expenses.

`payments 2` and `payments 3` also need the credential `scaleway-gpu` and two ids in `.env`.
[`tofu/payment-reader/`](tofu/payment-reader/README.md) creates the project they belong to
and says where each goes.

## The OpenSanctions credential

apply 3b and apply 6 screen the admins of each Collective that applies against the
sanctions lists through the OpenSanctions matching API, with the credential
`opensanctions-api`. `payments 4` screens the payee of each expense with it. Each
request sends legal names, or a payee's display name when no legal name is set, and
nothing else. Screening counts as commercial use under the OpenSanctions licence, so the
account needs paid credits. An admin costs one credit. An expense costs one, or two when
the payee is an individual, because a personal profile can carry a company's name.
A request that fails costs nothing.

1. Create an account on opensanctions.org with an OSE address, and buy
   credits. Switch on the email alert for a low balance and, if offered,
   automatic top-up. Without credits every screen fails, and Approve stays
   blocked for every application until the balance is back. Every payment message then
   says that the payee was not compared.
2. Create an API key in the account. OpenSanctions shows it once. Copy it
   straight into n8n in the next step, and never into chat, an issue, or a
   commit.
3. In the n8n editor, open **Credentials**, **Create credential**, and pick
   **Header Auth**. Rename it, by its title, to exactly `opensanctions-api`.
   Set **Name** to `Authorization` and **Value** to `ApiKey ` followed by the
   key, with one space between. Save. The workflows find it by that name.

Confirm it by effect: the next apply 3b run that screens a row replies in its
thread with the result, not with `Sanctions screening failed`.

## The SMTP credential

Every applicant email leaves through one SMTP credential in n8n's credential
store, named `smtp-proton`. The relay is Proton Mail, because
`opensourceeurope.org` is hosted there and its SPF record authorizes no other
sender, as [Sending mail: not from this box](#sending-mail-not-from-this-box)
explains. The From address on every email is `SMTP_FROM` from the compose
`.env`. A Proton token sends as its own address only, so the two must name
the same mailbox.

### Create the sending address and its token

Proton attaches an SMTP token to an address on a user account. A Proton
group is a forwarding list, and nobody can authenticate as it. So the sending
address has to be a real address on the account of the person who runs this
setup, even if a group with a similar purpose exists.

1. In Proton Mail, open **Settings**, **All settings**, **Identity and
   addresses**, and add `home@opensourceeurope.org` as an additional address
   on your account. The emails carry no Reply-To, so replies from applicants
   arrive in this mailbox. Add a filter that forwards them if other people
   should read them too.
2. Open **IMAP/SMTP**, then **SMTP tokens**, and choose **Generate token**.
   Name it for what uses it, for example `n8n applications`, and select
   `home@opensourceeurope.org` as the address. Proton shows the token once.
   Copy it straight into the n8n credential in the next section. Treat it
   like a password: do not paste it into chat, an issue, or a commit.
3. SMTP tokens exist on all paid Proton Mail plans with a custom domain. If
   the **SMTP tokens** page is missing, the account is on a plan without
   them. The options are to change the plan or to use a different relay.

### Store the SMTP token in n8n

The token lives in n8n's credential store and nowhere else. You can re-issue
it at any time from the same Proton page, so it needs no vault entry.
One line in the vault saying which Proton account owns the address is enough
for the next person to find it.

1. In the n8n editor, open **Credentials** and open the existing **SMTP**
   credential, or create one if none exists.
2. Click the title at the top of the dialog and rename the credential to
   exactly `smtp-proton`, the name this runbook uses.
3. Fill in the form:

   | Field | Value |
   |---|---|
   | **User** | `home@opensourceeurope.org` |
   | **Password** | the SMTP token |
   | **Host** | `smtp.protonmail.ch` |
   | **Port** | `587` |
   | **SSL/TLS** | off |
   | **Disable STARTTLS** | off |
   | **Client Host Name** | empty |

   Proton serves port 587 with STARTTLS, so **SSL/TLS** stays off and
   **Disable STARTTLS** stays off. Turning **SSL/TLS** on with port 587
   fails with a TLS handshake error before authentication is attempted.
   Save. n8n then connects to the relay and logs in with these values, and
   shows the result in the dialog. A green result proves the host, port,
   STARTTLS setting, and token. It does not send anything, so the From
   address and actual delivery are proven in
   [Confirm the SMTP credential by effect](#confirm-the-smtp-credential-by-effect).
4. Attach the credential to every Send Email node in the following table.
   They are the only places the pipeline sends mail:

   | Workflow | Node |
   |---|---|
   | `apply 1a — intake` | **Send decision email** |
   | `apply 1b — catch-up` | **Send decision email** |
   | `apply 3 — follow-up` | **Send form invitation** |
   | `apply 3 — follow-up` | **Send reminder** |
   | `apply 4 — application form` | **Send confirmation email** |

   Open each workflow, open the node, pick `smtp-proton` under
   **Credential to connect with**, and save the workflow. Then export the
   changed workflows into `automation/n8n/` so the exports carry the
   reference.

### Set the From address

Set `SMTP_FROM` with the recipe in
[Setting a plain configuration value](#setting-a-plain-configuration-value), to
`Open Source Europe <home@opensourceeurope.org>`. The angle brackets and spaces
need no quoting.

The address part must be the address the token was generated for. Proton
issues one token per address and documents that a token sends as that
address. A From header that names another address is not covered by the
token. The send then fails or Proton rewrites the header. Proton does not
silently accept such a header.

### Confirm the SMTP credential by effect

A dry run exercises SMTP for real: while applicant email is suppressed, which
is any value of `DRY_RUN` other than `false`, every message still goes out, to
`DRY_RUN_RECIPIENT` instead of the applicant. So the first dry-run rehearsal is
the test. A message arriving at `DRY_RUN_RECIPIENT` from
`home@opensourceeurope.org` proves the token, the port settings, and the From
address together.

To test earlier, follow these steps:

1. Create a temporary workflow with a **Manual Trigger** and one
   **Send Email** node that uses `smtp-proton`.
2. Set the **From Email** to the same value as `SMTP_FROM`. Set the
   **To Email** to your own address, and enter any subject.
3. Execute the workflow once, then delete it.
4. Check the received message's headers. `spf=pass` and `dkim=pass` show that
   Proton signed it and that the domain's policy was met.

### Rotate the SMTP token

Generate a new token on Proton's **SMTP tokens** page, replace the
**Password** in the existing `smtp-proton` credential in n8n, save, and
delete the old token on the same Proton page. The nodes reference the
credential by name, so nothing else changes.

## N8N_ENCRYPTION_KEY: back it up, off this box, before anything else

`N8N_ENCRYPTION_KEY` encrypts every credential n8n stores: SMTP, Slack, Open
Collective, and every other credential that workflow nodes reference by name.
If this key is lost, every stored credential is unrecoverable, and each one has
to be re-entered by hand. Store it in the vault the moment `bootstrap.sh` generates it, and never
regenerate it against an existing database, because a different key does not
decrypt what is already there.

Use a vault shared with at least one other admin. A key in one person's
password manager makes recovering this instance depend on that person. Store
`POSTGRES_PASSWORD` as a separate entry, not a field on the same item. You
rotate the Postgres password by resetting the role, and the encryption key
must never change. With separate entries, routine rotation never touches the
entry that must stay fixed. You can also share the database password without
the key that decrypts every credential.

To read the values back off the box:

```bash
ssh debian@{VPS_IP} 'grep -E "N8N_ENCRYPTION_KEY|POSTGRES_PASSWORD" ~/community/automation/infra/.env'
```

Run that in your own terminal. Do not paste either value into a chat, an
issue, a commit, or an agent transcript, because anything that records it
becomes another copy to protect.

## Backup

A dump is the whole database written out as one compressed and encrypted SQL
file, `n8n-{STAMP}.sql.gz.age` in `~/backups/`. Restoring means decrypting that
file on your own machine and feeding it back to Postgres.

The box encrypts the dump while it writes it, so no readable copy ever reaches
the disk, and it cannot open the file again. Only the key in the vault entry
`OSE automation — backup decryption key` can. Losing that key loses every backup.
A box without [the settings for the copy off the box](#the-copy-off-the-box) has
no key to encrypt to, so it writes a readable `n8n-{STAMP}.sql.gz` and warns. Once
it has them, the next run encrypts the readable dumps it finds.

n8n's own tables (workflows, credentials, and execution history) and the
`ose_applications` data table live in the same Postgres database. So one
`pg_dump` of `n8n` is the entire backup, covering applicant stage, AI verdicts,
form answers, and decisions.

The backup of record is this repository's own: `backup.sh` and the systemd
units in [`systemd/`](systemd/). `bootstrap.sh` installs the units, and the
deploy copies a unit again whenever it changes in git. The service runs the
script out of the checkout, so a pull alone updates it.

Scaleway takes no automatic snapshot of the instance, so the dump is the only
backup. Before a risky change to the machine itself, take a snapshot of its
volume in the console. Scaleway bills a snapshot by the GB until you delete it.

[`backup.sh`](backup.sh) writes the dump and refuses to leave a useless file
behind. It fails in any of the following cases:

- The dump is under 10 KiB.
- `pg_dump`, the compression, or the encryption fails.
- The settings file exists but names no key to encrypt to.
- The dump contains no `CREATE TABLE`.
- Writing the dump would leave less than `MIN_FREE_MB`
  free on the disk, 1024 by default. Postgres shares that disk. The size of the
  newest dump stands in for the next one, so the first dump on an empty
  directory is checked against the headroom alone.

It keeps 3 days of dumps on the box, and the bucket keeps 90. It deletes expired ones before it writes
a new one, but never the newest, so backups that keep failing never leave the
box with none. To take one by hand, run:

```bash
~/community/automation/infra/backup.sh
```

`ose-backup.timer` runs it at 03:17 UTC daily. Debian 13 minimal ships no cron
package, and a timer is the better fit anyway: `Persistent=true` runs a backup
that was missed while the box was down, which cron silently skips.

The following commands show when the timer fires next, start one backup now,
and print what the last runs did:

```bash
systemctl list-timers ose-backup.timer
sudo systemctl start ose-backup.service
journalctl -u ose-backup.service -n 20
```

The script also appends every run to `~/backups/backup.log`, which keeps the
history longer than the journal does. A failed backup posts to Slack, as in
[Alerts when the box fails](#alerts-when-the-box-fails).

Dumps contain applicant personal data. `ose_applications` holds applicant
email addresses and the free text of their form answers, so every dump carries
both. That is why it is encrypted, and why a decrypted copy never stays on a disk.

### The copy off the box

A backup that exists only on the machine it protects does not survive that
machine. After the checks in [Backup](#backup) pass, `backup.sh` uploads the encrypted
dump to a Scaleway Object Storage bucket in Warsaw (`pl-waw`), in a
project of its own with a write-only key. It survives losing the box. It does
not survive losing the Scaleway account or the whole region, because the box
lives there too. The local dump is written first and kept either way, so a
failed upload costs the off-box copy and nothing else. It fails the run, which
posts an alert.

The bucket holds the same encrypted file as the box, so nothing in it is
readable.

The upload key can create objects and cannot delete them. Writing over an
existing name would also delete the old object, so the bucket keeps every
version. A lifecycle rule deletes dumps after 90 days, and replaced versions 90
days after that. The bucket, its project, the rule, and the key's permissions
are in [`tofu/backup-storage/`](tofu/backup-storage/).

To set it up, follow the steps in order:

1. Create the bucket with the steps in
   [`tofu/backup-storage/README.md`](tofu/backup-storage/README.md).
2. In the Scaleway console, open **IAM**, **Applications**, choose
   `ose-n8n-backups-uploader`, and generate an API key. Choose
   `ose-n8n-backups` as its preferred Object Storage project. Scaleway runs an
   Object Storage request in the key's preferred project, so a key that names
   another project gets `AccessDenied` on this bucket.
3. On the box, create the settings file with mode 600 before anything goes in,
   then type the values in an editor:

   ```bash
   mkdir -p ~/.config/ose-backup
   touch ~/.config/ose-backup/backup.env && chmod 600 ~/.config/ose-backup/backup.env
   nano ~/.config/ose-backup/backup.env
   ```

   The file holds these settings. The next step fills in the key, and until then
   every backup fails rather than write a readable dump. `BACKUP_S3_REGION` is
   optional and defaults to `pl-waw`:

   ```bash
   BACKUP_S3_BUCKET=ose-n8n-backups
   BACKUP_S3_ACCESS_KEY={ACCESS_KEY}
   BACKUP_S3_SECRET_KEY={SECRET_KEY}
   BACKUP_AGE_RECIPIENT=
   ```

4. On your own machine, make the key pair, with `age` installed
   (`brew install age` on macOS):

   ```bash
   automation/scripts/backup-key.sh --host {ADMIN_HOSTNAME} replace
   ```

   It puts the private key on your clipboard to save in the vault entry
   `OSE automation — backup decryption key`, asks you to paste it back out of the
   vault, and only then gives the box the public half. Before DNS points at a new
   box, pass its IP address as the host. Without `--host` the script reaches OSE's
   own box. A key starting with
   `age1` is the public half, which cannot open a backup, so the script refuses it.

5. Start one backup and read its last line:

   ```bash
   sudo systemctl start ose-backup.service
   journalctl -u ose-backup.service -n 3
   ```

   `ok uploaded n8n-{STAMP}.sql.gz.age to ose-n8n-backups` confirms the copy. The
   object also appears in the bucket in the Scaleway console. The console lists
   buckets per project, so switch to the `ose-n8n-backups` project to see it.

6. Prove the copy restores. Download that object from the console, then open it
   with the key from the vault. Nothing decrypted is written to disk:

   ```bash
   automation/scripts/backup-key.sh --host {ADMIN_HOSTNAME} check ~/Downloads/n8n-{STAMP}.sql.gz.age
   ```

   The number of tables must match the `ok` line on the box. Then delete the
   download.

The `check` also deletes the copy of the key that `replace` kept on your machine.
Without a file it only asks whether the vault's key opens what
the box writes. Run it after any change to the vault entry or to `backup.env`. If
the private key is lost, `backup-key.sh replace` makes a new pair. No backup from
before that opens with it, so take one right away.

Without `~/.config/ose-backup/backup.env`, the script skips the upload with a
warning, and the dumps stay only on the box, readable.

### Take a verified copy by hand

Before a change to the box, or while the bucket is not set up, copy a fresh
dump to your own machine and prove it arrived whole. On the box, take the dump
and print its checksum. `{DUMP_PATH}` is the file its `ok` line names:

```bash
~/community/automation/infra/backup.sh
sha256sum {DUMP_PATH}
```

On your own machine, copy that file and compare. The two checksums must match
character for character, and the table count must match the `ok` line.
`{KEY_FILE}` holds the backup decryption key from the vault, mode 600. Delete it
afterwards:

```bash
mkdir -p ~/ose-backups && chmod 700 ~/ose-backups
scp "debian@{VPS_HOST}:{DUMP_PATH}" ~/ose-backups/
shasum -a 256 ~/ose-backups/n8n-{STAMP}.sql.gz.age
age -d -i {KEY_FILE} ~/ose-backups/n8n-{STAMP}.sql.gz.age | gunzip | grep -c '^CREATE TABLE'
```

Without the settings for the bucket, the file ends in `.sql.gz` and is readable. Use
`cat` in place of `age -d -i {KEY_FILE}`, and delete the copy when you no longer need
it.

## Which backup to restore, when

The nightly dump copies the database only. A data problem needs the dump. A
machine problem needs a volume snapshot, if you took one, or a rebuild.

| What happened | Restore what | How |
|---|---|---|
| Bad data: an n8n upgrade broke things, workflows or rows were deleted or mangled, but the machine itself is fine | The most recent dump from before the damage | The steps in [Restore](#restore), on this box |
| Only one thing is lost (a single workflow, a few rows) and everything else moved on since | The dump, into a scratch database | [The rehearsal](#rehearse-it-without-risking-the-live-database), then copy what you need out of `restoretest` instead of rolling the whole database back |
| The machine is broken (filesystem damage, a failed OS change) | A volume snapshot taken before the change, if there is one. Otherwise as in the next row | A snapshot comes back as a new volume, so build an instance on it in the console and point DNS at it. Then check the stack (`docker compose ps`), and run `backup.sh` once so a fresh dump exists |
| The box is gone entirely: deleted, broken beyond repair, or an account problem | The latest dump from the bucket, plus this repository | Build a new box as in [Moving to a new box](#moving-to-a-new-box), with `.env` rebuilt around the vault's key. Then decrypt the dump and load it. This needs `N8N_ENCRYPTION_KEY` and the backup decryption key from the vault. The vault keeps them for this case |

The following constraints hold in every row:

- A dump only yields working credentials under the original
  `N8N_ENCRYPTION_KEY`. The snapshot keeps it in `.env` on the restored disk.
  The last row is why the vault copy matters.
- The last row works only once [the copy off the box](#the-copy-off-the-box)
  is set up. Without it, losing the box loses the dumps with it.

## Restore

The key that opens a dump stays off the box, so you decrypt on your own machine
and stream the result to Postgres over SSH. No readable copy touches a disk on
either side. You need `age` (`brew install age` on macOS), the dump, and the key:

1. Write the key from the vault entry `OSE automation — backup decryption key`
   into a file with mode 600. It is `{KEY_FILE}` in the following commands.
   Delete it after the restore.
2. Get the dump onto your machine. A recent one is on the box:

   ```bash
   scp "debian@{VPS_HOST}:backups/n8n-{STAMP}.sql.gz.age" .
   ```

   An older one is in the bucket. Download it in the Scaleway console.

> [!CAUTION]
> The following commands drop the live `n8n` database, with every workflow,
> credential, and application row in it, and replace it with the dump. Anything
> written after the dump was taken is lost. Run the
> [rehearsal](#rehearse-it-without-risking-the-live-database) on the same dump
> first, and confirm `N8N_ENCRYPTION_KEY` in `.env` is the key the dump was
> taken under.

Stop both timers first. A deploy that fires mid-restore runs
`docker compose up -d` and starts n8n against a half-loaded database:

```bash
sudo systemctl stop ose-deploy.timer ose-backup.timer
cd ~/community/automation/infra
docker compose stop n8n
docker compose exec -T postgres psql -U n8n -d postgres -c "DROP DATABASE n8n;"
docker compose exec -T postgres psql -U n8n -d postgres -c "CREATE DATABASE n8n OWNER n8n;"
```

Then load the dump from your own machine:

```bash
age -d -i {KEY_FILE} n8n-{STAMP}.sql.gz.age | ssh debian@{VPS_HOST} 'set -o pipefail; gunzip | docker compose --project-directory ~/community/automation/infra exec -T postgres psql -U n8n -d n8n -q -v ON_ERROR_STOP=1'
```

Check that it worked before you go on. It must print no error, and `echo $?` right
after it must print `0`. A wrong key or a file that was cut off fails here, and may
have loaded only part of the data. In that case, drop and create the database again
and repeat the load with a good file.

A dump whose name ends in `.sql.gz` was written before the box had a key and is not
encrypted. Load it with `cat` in place of `age -d -i {KEY_FILE}`, and delete your copy
afterwards.

On the box, start n8n again:

```bash
docker compose start n8n
docker compose logs -f n8n
```

To undo an n8n upgrade, the old tag has to come back too. Started on the new
version, n8n migrates the restored dump forward again. After you stop the
timers, merge a pull request that puts the old tag back, and run
`git pull --ff-only` on the box. Then run the same commands with
`docker compose up -d n8n` in place of `docker compose start n8n`, because
`start` keeps the container on the new version.

When n8n is up and the workflows look right, start the timers again:

```bash
sudo systemctl start ose-deploy.timer ose-backup.timer
```

### What each secret means for a rebuild

The dump contains database objects, not roles: it has no `CREATE ROLE` or
`ALTER ROLE` statement. So a rebuild treats the two secrets very differently,
as the following table shows:

| Scenario | `POSTGRES_PASSWORD` | `N8N_ENCRYPTION_KEY` |
|---|---|---|
| Restart, reboot, `down` + `up -d`, n8n upgrade | unchanged, because the volumes persist | unchanged |
| `docker compose down -v`, box rebuilt, new box | gone with the filesystem, so pick a new one freely | gone, and it must be the original or credentials are unreadable |
| Deliberate rotation on a live box | two steps, in the paragraph after this table | never rotate against an existing database |

Rotating `POSTGRES_PASSWORD` takes two steps. The compose variable only
initializes an empty data directory, so editing `.env` alone does not change the
role, and n8n stops being able to connect. Change the role first:

```bash
docker compose exec -T postgres psql -U n8n -d postgres -c "ALTER ROLE n8n PASSWORD 'newvalue';"
# then update .env to match, and recreate so it is re-read
docker compose up -d n8n
```

### Rehearse it without risking the live database

On your own machine, with the key from the vault at hand:

```bash
automation/scripts/backup-key.sh --host {ADMIN_HOSTNAME} rehearse
```

It loads the box's newest dump into a scratch database, `ose_restore_check`,
compares its counts of tables, keys, workflows, credentials, and applications with the
live database, and drops the scratch one. The dump passes through your machine to be
decrypted and is not stored there. It stops first when the box lacks the disk space or the newest dump is older than
two days. One person at a time can run it.
`OK` proves that the dump loads and that the vault's key opens it. Run it after a
change to `backup.sh`, or after a change of the backup key and a fresh backup.

To rehearse an older dump, or to keep the restored data and copy something out of it,
use a scratch database by hand. On the box:

```bash
cd ~/community/automation/infra
docker compose exec -T postgres psql -U n8n -d postgres -qc "CREATE DATABASE restoretest OWNER n8n;"
```

From your own machine, with the dump and the key as in [Restore](#restore). It
must print nothing, and `echo $?` right after it must print `0`:

```bash
age -d -i {KEY_FILE} n8n-{STAMP}.sql.gz.age | ssh debian@{VPS_HOST} 'set -o pipefail; gunzip | docker compose --project-directory ~/community/automation/infra exec -T postgres psql -U n8n -d restoretest -q -v ON_ERROR_STOP=1 >/dev/null'
```

On the box again, compare and clean up:

```bash
# the two table counts should match
for db in restoretest n8n; do
  echo -n "$db: "
  docker compose exec -T postgres psql -U n8n -d "$db" -tAc \
    "select count(*) from information_schema.tables where table_schema = current_schema()"
done
docker compose exec -T postgres psql -U n8n -d postgres -qc "DROP DATABASE restoretest;"
```

A restore only produces a working instance under the `N8N_ENCRYPTION_KEY` the
dump was taken with. Under any other key the credentials are in the database
but unreadable.

## Moving to a new box

A move keeps the database, the encryption key, and both hostnames. Only the
machine and its addresses change. The old box stays as it is, with n8n
stopped, so going back is a DNS change and nothing more.

> [!CAUTION]
> Never run n8n on both boxes against the same data. Both would run every
> sweep, post every Slack message, and send every email twice.

### Before the move, with no downtime

1. Create the new box, a Debian 13 machine with a `debian` user, for example
   with [`tofu/scaleway-box/`](tofu/scaleway-box/). Do not run
   `bootstrap.sh` yet.
2. On the new box, clone the repository:

   ```bash
   sudo apt-get update -qq && sudo apt-get install -y -qq git
   git clone https://github.com/opensourceeurope/community.git ~/community
   ```

3. Copy `.env` from the old box before anything starts n8n on the new one.
   n8n stores the key it first starts with in its own volume and refuses to
   start under a different one later. From your own machine:

   ```bash
   scp -3 debian@{OLD_IP}:community/automation/infra/.env debian@{NEW_IP}:community/automation/infra/.env
   ssh debian@{NEW_IP} chmod 600 community/automation/infra/.env
   ```

4. On the new box, run the install. It keeps the copied `.env` and starts the
   stack on an empty database. The deploy timer stays off, because the box has
   no `~/.n8n-api-key` yet:

   ```bash
   ~/community/automation/infra/bootstrap.sh all
   ```

   Skip the list of manual steps it prints at the end. They are for an empty
   instance, and this one gets the old box's database. Log out and back in, so
   the new `docker` group membership applies.

5. Copy Caddy's certificates, so the new box serves valid ones before DNS
   points at it. The archive holds the certificates' private keys, so it is
   readable only by `debian` and deleted on both boxes afterwards. The keys
   belong to root inside the volume, so `tar` runs as root and hands the
   archive over. On the old box:

   ```bash
   docker run --rm -e OWNER="$(id -u):$(id -g)" -v infra_caddy_data:/data:ro -v "$HOME":/out alpine sh -c 'umask 077 && tar czf /out/caddy-data.tgz -C /data . && chown "$OWNER" /out/caddy-data.tgz'
   ```

   From your own machine:

   ```bash
   scp -3 debian@{OLD_IP}:caddy-data.tgz debian@{NEW_IP}:
   ```

   On the new box:

   ```bash
   cd ~/community/automation/infra
   docker compose stop caddy
   docker run --rm -v infra_caddy_data:/data -v "$HOME":/in alpine sh -c 'rm -rf /data/* && tar xzf /in/caddy-data.tgz -C /data'
   docker compose start caddy
   rm ~/caddy-data.tgz
   ```

   Then `rm ~/caddy-data.tgz` on the old box too. From your own machine, the
   new box must answer `404` under the real name, with no certificate error:

   ```bash
   curl -sS -o /dev/null -w '%{http_code}\n' --resolve {ADMIN_HOSTNAME}:443:{NEW_IP} https://{ADMIN_HOSTNAME}/
   ```

6. Take last night's dump and
   [rehearse the restore](#rehearse-it-without-risking-the-live-database)
   on the new box. It loads into a scratch database, which n8n never reads.
7. Prove the new box can send mail through the relay. Scaleway blocks outbound
   SMTP unless the security group allows it and the account is cleared for it.
   On the new box, the answer must be `open`:

   ```bash
   timeout 5 bash -c '</dev/tcp/smtp.protonmail.ch/587' && echo open || echo blocked
   ```
8. Lower the TTL of the `A` and `AAAA` records of both hostnames to 300
   seconds, then wait at least the old TTL before the move, so no resolver
   still holds the old address with the old lifetime.

### The move, with downtime

From the first command to the DNS change, the form and the webhooks are down.
The next apply 1b sweep picks up the Open Collective events missed meanwhile,
and every timer catches up from its timestamps. Pick a quiet hour.

1. On the old box, disable every timer, so neither a deploy nor the nightly
   reboot brings n8n back, and wait until no `ose-` service is still running.
   Then stop n8n and take the final dump:

   ```bash
   sudo systemctl disable --now $(systemctl list-unit-files 'ose-*.timer' --no-legend | awk '{print $1}')
   systemctl list-units 'ose-*.service' --state=active --no-legend
   ```

   The second command must print nothing. Then:

   ```bash
   cd ~/community/automation/infra
   docker compose stop n8n
   ./backup.sh
   sha256sum {DUMP_PATH}
   ```

   `{DUMP_PATH}` is the file the `ok` line of `backup.sh` names.

2. Copy the dump to your own machine. Run `shasum -a 256` on it there, and
   compare it with the old box's checksum character for character:

   ```bash
   scp "debian@{OLD_IP}:{DUMP_PATH}" .
   ```

3. On the new box, make room for it:

   ```bash
   cd ~/community/automation/infra
   docker compose stop n8n
   docker compose exec -T postgres psql -U n8n -d postgres -c "DROP DATABASE n8n;"
   docker compose exec -T postgres psql -U n8n -d postgres -c "CREATE DATABASE n8n OWNER n8n;"
   ```

   From your own machine, load it, with the key as in [Restore](#restore):

   ```bash
   age -d -i {KEY_FILE} n8n-{STAMP}.sql.gz.age | ssh debian@{NEW_IP} 'set -o pipefail; gunzip | docker compose --project-directory ~/community/automation/infra exec -T postgres psql -U n8n -d n8n -q -v ON_ERROR_STOP=1'
   ```

   It must print no error, and `echo $?` right after it must print `0`. Then start
   n8n on the new box with `docker compose start n8n`.

   Then compare the counts with the old box:

   ```bash
   for t in workflow_entity credentials_entity; do
     printf "%-20s " "$t"
     docker compose exec -T postgres psql -U n8n -d n8n -tAc "select count(*) from $t"
   done
   ```

4. Point the `A` records of both hostnames and of the bare domain the box
   redirects (`ROOT_REDIRECT_HOST`) at the new IPv4 address, and their `AAAA`
   records at the new IPv6 address. The bare domain matters to the website,
   not to the timers in the next step. The downtime ends as the old records
   expire.
5. Switch the timers on only once the new box resolves both names to itself, so
   that nothing deploys to it before it serves the traffic. `getent` prints each address once per
   socket type, so each count must be above `0`, usually `3`:

   ```bash
   ssh debian@{NEW_IP} 'getent ahostsv4 {ADMIN_HOSTNAME} | grep -c {NEW_IP}; getent ahostsv4 {APPLY_HOSTNAME} | grep -c {NEW_IP}'
   ```

   Then, from your own machine, copy the files the timers need, with the
   state the failure alert and the recovery check keep, and switch the timers
   on. A state directory the old box never created is reported missing, which
   is harmless:

   ```bash
   ssh debian@{NEW_IP} 'mkdir -p ~/.config/ose-backup ~/.local/state && chmod 700 ~/.config/ose-backup'
   scp -3 debian@{OLD_IP}:.n8n-api-key debian@{NEW_IP}:.n8n-api-key
   scp -3 debian@{OLD_IP}:.slack-bot-token debian@{NEW_IP}:.slack-bot-token
   scp -3 debian@{OLD_IP}:.config/ose-backup/backup.env debian@{NEW_IP}:.config/ose-backup/backup.env
   scp -3 -r debian@{OLD_IP}:.local/state/ose-workflow-recovery debian@{OLD_IP}:.local/state/ose-alert debian@{NEW_IP}:.local/state/
   ssh debian@{NEW_IP} 'chmod 600 ~/.n8n-api-key ~/.slack-bot-token ~/.config/ose-backup/backup.env && ~/community/automation/infra/bootstrap.sh units'
   ```

### Check it

The move worked when all of the following hold:

- `https://{ADMIN_HOSTNAME}/` answers `404` without a certificate error, and
  `https://{APPLY_HOSTNAME}` shows the form.
- The n8n API lists the same active workflows as before.
- A dry-run email reaches `DRY_RUN_RECIPIENT`, or a live one reaches its
  applicant.
  Every email goes through the relay on port 587.
- `curl -6 -sS -o /dev/null -w '%{http_code}\n' https://{APPLY_HOSTNAME}` from
  a machine with IPv6 answers `200`.
- The next apply 1b sweep succeeds. It reads Open Collective with a stored
  credential, which proves the encryption key is the right one.
- `sudo systemctl start ose-backup.service`, then
  `journalctl -u ose-backup.service -n 3` ends with `ok uploaded`.
- `journalctl -u ose-deploy.service -n 20` shows a deploy run that changed
  nothing.
- The external uptime monitor reports the applicant hostname up.

### Going back

1. On the new box, disable the timers as in step 1 of the move, then
   `docker compose stop n8n` in `~/community/automation/infra`.
2. If the new box has handled anything since the move, take a dump there and
   load it on the old box as in [Restore](#restore).
3. On the old box, `docker compose start n8n`, then
   `sudo systemctl enable --now` the timers you disabled.
4. Point the records back at the old addresses.

Cancel the old machine only once the new one has run its sweeps, a deploy and
an uploaded backup without a failure.

## Upgrading n8n

The version this box runs is the `image:` line of
[`docker-compose.yml`](docker-compose.yml), pinned to an `x.y.z` release. That
line is also what `automation/test/n8n-import-check.sh` boots in CI, so a bump
changes the build the exports are checked against in the same commit.

> [!CAUTION]
> Merging a new tag upgrades production within ten minutes. The deploy timer
> sees the changed image, runs `backup.sh`, and recreates n8n on the new
> version. The first boot of a new tag runs n8n's database migrations. To undo
> them, you restore the dump from before the upgrade and lose everything written
> since. Merge a tag bump when someone can watch the first boot.

Change the tag in a pull request, the way every other change to this repository
goes. CI then imports all the exports into the new build, which is what catches
a node type or a `typeVersion` the new version dropped.

After the merge, the next deploy run backs up the database and stops if the
backup fails, then recreates n8n. Watch it happen:

```bash
journalctl -u ose-deploy.service -f
```

The run prints the running and the configured image, then the backup, then
`Recreated` for the n8n container. The first boot takes noticeably longer than
a normal start. Without the deploy timer, run the same thing by hand with
`~/community/automation/infra/deploy.sh`.

An upgrade can also move the path the form page asks for. Caddy serves
`/static/og_image.png` because that is the path n8n's form template requests,
and a new version that renames it brings the n8n card back without any error.
Read the tag after a bump, and update the Caddyfile if the path changed:

```bash
curl -s https://apply.opensourceeurope.org/ | grep og:image
```

The table in [Which backup to restore, when](#which-backup-to-restore-when)
treats a bad upgrade as a restore from the dump the deploy took before it.

### Knowing when an upgrade is due

Nobody has to remember to look. `ose-n8n-advisories.timer` runs
[`check-n8n-version.py`](check-n8n-version.py) on this box every morning. It
compares the n8n tag in `docker-compose.yml` with n8n's published security
advisories. When an advisory with a fix affects that version, the unit fails.
`ose-alert@` then posts "n8n needs a security upgrade" with the report to the
alerts channel once, as it does for a failed deploy or backup. The report names
the worst advisories and the stable release to move to, and the thread holds a
prompt that has a coding agent open the upgrade pull request. It posts that the
upgrade is live once a merged upgrade clears it.

The check runs here rather than in GitHub Actions. That way it reuses the alert
path and the Slack token the box already has, and no Slack token sits in a
GitHub secret. It runs outside n8n so that it still reports when n8n itself has
a problem. The deploy installs and enables the units from git like any
other.

To run the same check by hand, on the box or anywhere with a checkout:

```bash
python3 automation/infra/check-n8n-version.py
```

Upgrade to the newest release that n8n does not mark as a prerelease. n8n
tags its newest minor as a prerelease for about a week, and `2.44.x` next to a
stable `2.43.x` is that. The check names the right one.

How fast to act depends on the advisory:

| Advisory | Upgrade within |
|---|---|
| Critical, or high and reachable without logging in | a day |
| Any other high | a week |
| Medium or low | the next routine bump, at least monthly |

An advisory with no patched version, such as the one about the Execute
Command node, never fails the check. No upgrade fixes it. That node is
excluded by n8n's default `NODES_EXCLUDE`, so keep it excluded.

Also watch the source. On `github.com/n8n-io/n8n`, choose **Watch**,
**Custom**, **Security alerts**, so an advisory reaches you the day it is
published rather than the next morning.

### The other two images

Postgres and Caddy are pinned to exact versions too. A floating tag such as
`caddy:2-alpine` is never refreshed here, because the deploy only acts on a tag
that changed in git, so it would stay at whatever was pulled on install day.
Dependabot, configured in `.github/dependabot.yml`, opens a pull request for
each new version. Merging it recreates that container within ten
minutes. A Postgres major version is excluded, because moving from 16 to 17
needs a dump and restore, not a new tag.

### Keeping the box patched

The box installs security updates daily, from Debian and from Docker's
repository. Debian's default covers only Debian, so without the second origin
the Docker engine, containerd, and runc never update. The engine, containerd,
and runc are the parts that keep a container isolated. When an update needs a reboot, the box reboots at
04:30, after the backup, and every container starts again by itself.

The settings are the files in [`apt/`](apt/). The deploy installs them into
`/etc/apt/apt.conf.d/` whenever they change in git, and installs
`unattended-upgrades` first if it is missing, the same way it installs the
systemd units. `bootstrap.sh` installs them on a new box. Nobody configures
this by hand.

To see what it installed and whether a reboot is waiting:

```bash
sudo tail -n 30 /var/log/unattended-upgrades/unattended-upgrades.log
[ -f /var/run/reboot-required ] && cat /var/run/reboot-required.pkgs
```

## Alerts when a workflow fails

`ops — alert Slack when any apply workflow fails` posts to the reviewers'
channel whenever a workflow stops on an unhandled error. It covers each
workflow that names it as its error workflow: every `apply` workflow, and the
weekly digest.
Without it a failure is silent. The execution turns red in a list nobody
watches, and the pipeline looks healthy from the outside while it does nothing.

In the handler, an Error Trigger receives the failure, a Code
node builds the message, and a Slack node posts it. The alert names the
workflow that failed, the node inside it that threw, and the error text, and
ends with the workflow's id and the execution's id. Paste them into a coding
agent, with [the tunnel](#opening-the-editor) open, to have it read the run. There
is no link, because nobody could open one without the tunnel.

A workflow that keeps failing posts in the channel once. Each later failure of
the same workflow within 15 minutes of its previous alert replies in that
alert's thread, and each reply moves the 15 minutes on, so an outage that fails
every five minutes stays in one thread however long it lasts. apply 1b, which
retries a failed run every five minutes, is the case this is for. A reply in a
thread does not show in the channel, and the handler never hears of a
recovery, which is why the window is short: a workflow that recovered and
failed again later alerts in the channel, and one failing once an hour alerts
there each time. Do not delete an alert while its workflow is still failing,
because the replies go to its thread. The handler keeps one thread per workflow in
its static data, written by `Remember the alert thread` after the post.
`automation/test/failure-alert-thread.py` runs both nodes in the production
image and checks where each alert goes.

Slack messages are internal and carry no applicant address, so the handler
ignores `DRY_RUN` and posts during a dry run as well. It posts to
`SLACK_CHANNEL`, the same channel the application threads use.

### How a workflow is wired to it

Each workflow names the handler in its own **Error Workflow** setting, which
the exports carry as `settings.errorWorkflow`. To read back what the instance
holds for one workflow, run:

```bash
curl -s -H "X-N8N-API-KEY: $N8N_API_KEY" \
  "$N8N_API_URL/api/v1/workflows/{WORKFLOW_ID}" \
  | python3 -c "import json,sys; print(json.load(sys.stdin)['settings'])"
```

A new workflow does not inherit the setting. Set it when you add one, or that
workflow fails silently.

The handler itself must be active. n8n only publishes a workflow the first
time it is activated, and an error workflow with no published version never
runs, however many workflows name it. This one sat inactive with no execution
at all while apply 1b failed every hour for a week. To check it, read
`active` from the same endpoint, or list the handler's executions after any
failure: none at all means it is not running.

The handler itself has no **Error Workflow**. If it pointed at itself, a Slack
outage would make it fail while handling its own failure.

The failing workflow must be active too, because only an automatic run
reaches the handler.

### When it works again

The handler fires on a failure and on nothing else, so it cannot say that the
next run worked. `ose-workflow-recovery.timer` does, every ten minutes, from
the box. It runs [`check-workflow-recovery.py`](check-workflow-recovery.py).
The script reads the recent executions of every exported workflow that names
the handler, through the public API with the deploy's key. When a workflow that
failed has a later run that succeeded, the script posts to `SLACK_CHANNEL`:

```text
:white_check_mark: apply 1b — catch-up: fetch applications and decisions the webhook missed recovered
Succeeded 12 Nov 08:00 after 2 failed runs since 12 Nov 06:01
Workflow ID: {WORKFLOW_ID}
Execution ID: {EXECUTION_ID}
```

Slack shows both times in each reader's own timezone. One recovery closes every
failure before it, so an outage that failed five runs posts five alerts
and one recovery. apply 1b retries a failed run every five minutes, so an hour
of Open Collective outage posts one alert in the channel, a reply in its
thread for each failed retry, and one recovery in the channel. A workflow that fails, works and fails again between two
checks posts no recovery, since the newer alert is the one that holds.

A test run from the editor counts neither way, the same as for the handler. A
retry from the executions list counts, since a retry that succeeds is a
recovery. The first run on a new box records where each history ends and posts
nothing, so installing it never replays old failures. The check keeps its state
in `~/.local/state/ose-workflow-recovery/state.json`. Deleting the file costs at
most the recovery message of a failure open at that moment.

When n8n does not answer, answers too slowly, or answers 5xx, as it can during
an upgrade, the check skips the run and reads the same history next time.

The unit fails when the check cannot do any of the following:

- Read from n8n at all, such as with a key that lacks `execution:list`.
- Save its state file.
- Post to Slack.

`ose-alert@` then posts that failure once, as for the other timers. The check
records a recovery before it posts it, so a state file that cannot be written
stops the check rather than repeating a message. To run it by hand on the box:

```bash
python3 ~/community/automation/infra/check-workflow-recovery.py ~/community
```

It reads the latest 100 executions of each workflow per check. A workflow that
ran more often than that between two checks has its older runs skipped.

### What it does not catch

The handler fires on an unhandled error. It stays quiet when a node returns a
wrong answer, and it stays quiet when a node handles its own error and
continues. A Code node that returns an empty list instead of throwing leaves
the run green and sends nothing.

It also stays quiet for a run you started by hand. Testing a workflow from the
editor never produces an alert, however it ends.

It cannot report this box going down. The handler runs inside n8n, so when the
box stops, the thing that reports failures stops with it.
[The external uptime monitor](#the-external-uptime-monitor) covers that case.

An alert therefore means something broke. Silence does not mean everything
works.

## The external uptime monitor

[Phare](https://phare.io), an Estonian uptime service, sends a GET to
`https://apply.opensourceeurope.org` and posts to Slack when it stops
answering.

It covers the one failure the alert handler cannot. The handler runs inside
n8n, so the handler stops when the box stops.

The check and its Slack destination are configured in the Phare account, not
in this repository. Put the account credentials in the shared vault.

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `ssh root@…` refused, any credential | Cloud-init's `disable_root` turns root logins away, by design | Log in as `debian` |
| `Permission denied (publickey)` with the right key | The key is passphrase-protected and `ssh-agent` is empty, so `BatchMode` cannot sign | `ssh-add ~/.ssh/{KEY}`, then confirm with `ssh-add -l` |
| `REMOTE HOST IDENTIFICATION HAS CHANGED` | The box was reinstalled | `ssh-keygen -R {VPS_IP}`, and only when you know why it changed |
| Certificate not issued | DNS for the hostname does not resolve to this box, or ports 80 and 443 are blocked | Check `dig`, `sudo ufw status` and `docker compose logs caddy` |
| Caddy 502 for a few seconds after start | n8n is still booting, and Caddy has no healthcheck to wait on | Wait. The error clears itself |
| `apply.` returns 404 | No active workflow serves `/form/apply-ose` | Activate `apply 4 — application form` |
| n8n log mentions SQLite | The `DB_TYPE` block is not taking effect | Fix it before storing anything. Moving data out of SQLite later is hard |
| `.env` has the variable, `docker compose up -d n8n` says `Running`, `printenv` in the container prints nothing | The compose file on the box predates the variable, so compose never passes it. `docker compose config \| grep {VAR}` prints nothing | `git pull --ff-only` in `~/community`, then `docker compose up -d n8n` and expect `Recreated` |
| `deploy.sh` stops with `the checkout is on ...` | The box was left on a feature branch, so the deploy refuses to fast-forward it | `git -C ~/community checkout main`, then run the deploy again |
| `deploy.sh` stops with `the checkout has local changes` | A file in the checkout was edited on the box | Read `git -C ~/community status`, move the change into a pull request, then `git -C ~/community checkout -- {FILE}` |
| `deploy.sh` stops with `variable(s) missing from .env` | A merged compose file names a variable the box's `.env` lacks. Workflow deploys stop too until it is fixed | Add the variable to `.env`. The next run applies the change |
| `deploy.sh` stops with `empty or missing in .../.env: …` | A value the stack needs is empty, often right after `bootstrap.sh all`, which leaves `AI_API_KEY`, `SLACK_CHANNEL`, `SMTP_FROM` and `DRY_RUN_RECIPIENT` for you | Set each named variable in `.env` |
| `deploy.sh` stops with `the Caddyfile does not validate` | A merged Caddyfile has a syntax error | Fix it in a pull request. The running Caddy is untouched |
| The deploy fails on an export with `Cannot publish workflow`, or says it `still runs the old version` | n8n saved the update but could not publish it, most often because a credential the workflow names is missing. The old version keeps running | Create what the message names in n8n. For a credential, the id in the export must match the one in n8n. The next run publishes the workflow |
| `deploy.sh` stops with `the n8n API at … did not answer` | n8n took longer than two minutes to boot after a restart, by the deploy or by an update to Docker, or failed to start | Read `docker compose logs --tail=50 n8n`. Any infra change is already applied, so the next run only syncs the workflows |
| A backup prints `backup.log is not writable` | The old backup unit left a log owned by root | `sudo chown debian: ~/backups/backup.log`, or run `bootstrap.sh units`, which fixes it |
| A backup stops with `Nothing was dumped, because the dump would be readable` | `backup.env` names no `BACKUP_AGE_RECIPIENT`, or `age` is missing | Fix the file or install `age`, then run `backup.sh` again |
| Backup log ends with `upload ... failed` | The upload key, the bucket name or its preferred project is wrong in `backup.env` | Check the settings in `~/.config/ose-backup/backup.env`. `AccessDenied` means the key's preferred project is not `ose-n8n-backups` |
| `deploy.sh` reports `no workflow named … and it was not created` | The instance has a workflow no export names, usually one whose `name` changed in git and whose id is not in the map in `export-workflows.py` | Add its id to the map, give it the new name in the n8n UI, or archive it, as in [An export the instance does not have](#an-export-the-instance-does-not-have) |
| The same workflow reports `updated` on every deploy run | It is being edited in the n8n UI, and each run puts the exported version back over the edit | Make the edit in the export on a branch and open a pull request. To see what was edited, run `automation/scripts/export-workflows.py` there and read `git diff` |
| A backup stops with `must stay free for Postgres` | The disk is nearly full. The backup refuses to write a dump that would leave less than `MIN_FREE_MB` (1024 by default) for Postgres | Run `df -h / ; du -sh ~/backups ; docker system df`. Old n8n images go on the next deploy run. Local dumps are the next largest, and every one uploaded is also in the bucket |
| Disk filling | Execution history unpruned, or old n8n images. Each deploy run removes every image no container uses | Check `EXECUTIONS_DATA_PRUNE=true` and `EXECUTIONS_DATA_MAX_AGE`, and `docker system df` |
| A deploy or backup failed and no Slack alert arrived | `~/.slack-bot-token` is missing or readable by others, or the bot is not in `SLACK_CHANNEL` | Read `journalctl -u ose-alert@{UNIT}.service` |
| Credentials all broken after a restore | `N8N_ENCRYPTION_KEY` differs from the one in use when the dump was taken | Restore the original key. There is no recovery without it |
| `scw` or `tofu` fails with `API key is expired` | The Scaleway API key in `~/.config/scw/config.yaml` expired | Create a new key in the console under **IAM**, **API keys**, then run `scw init` |
| `tofu apply` stops at the security group with `your account is not trusted` | The Scaleway Organization is not verified, so Scaleway does not allow it to unblock outbound SMTP | Verify the Organization in the console, then apply again. The addresses created before the error already bill |
| Stray `.*.swp` in `automation/infra/`, or an editor process nobody remembers | A dropped `ssh -t` session left an editor open on `.env`. The swap file holds a copy of the secrets, and a stale editor that saves later overwrites a rotated key with the old one | `pgrep -a 'vim|nano'`, kill the orphan (editors do not save on a plain kill), delete the swap file, then check `.env` by length |
| Applicant emails rejected or spam-filed | Mail sent from this box, while the domain's SPF allows Proton only | Send through the relay in [The SMTP credential](#the-smtp-credential) |
| A workflow failed, then worked, and no recovery arrived | `ose-workflow-recovery.timer` is not running, or the deploy key lacks `execution:list` | Read `systemctl status ose-workflow-recovery.timer` and `journalctl -u ose-workflow-recovery.service` |
| A workflow failed and no Slack alert arrived | The workflow has no **Error Workflow** set, or a node handled the error and let the run finish green | Read back `settings.errorWorkflow`. For a handled error, make the node throw instead |
| Workflow fails with `access to env vars denied` | The running container predates `N8N_BLOCK_ENV_ACCESS_IN_NODE: "false"` in `docker-compose.yml`, so n8n blocks the `$env` expressions the workflows are built on | `git pull` in `~/community`, then `docker compose up -d n8n` and expect `Recreated` |

## Notes

- `.env` stays out of git. `automation/.env.example` lists the application
  variables, and [the variables table](#variables-this-compose-file-needs)
  lists the infra ones.
- Caddy issues and renews the certificates for `N8N_HOST`, `APPLY_HOST` and
  `ROOT_REDIRECT_HOST` itself, which works once DNS for each name resolves to
  this box. Caddy sees these names only because the `caddy` service passes
  them in its own `environment:` block. Compose's `${VAR}` interpolation of the
  YAML does not put a variable inside a container by itself.
