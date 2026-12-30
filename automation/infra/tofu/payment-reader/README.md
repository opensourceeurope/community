# Payment reader: the project of the temporary GPU server

`payments 2` creates a GPU server on working days while expenses wait for a check, and
deletes it when it has read their documents. This OpenTofu module creates what that server
needs around it, in an existing Scaleway Organization:

- A project, `ose-payment-reader`, that holds only the server. `payments 2` deletes
  its own leftovers there, and reports anything it did not create.
- A firewall that lets nothing in. The server calls n8n, and nobody connects to it.
- An IAM application, `ose-payment-reader-n8n`, with a policy that reaches servers and
  disks in this project and nothing else in the Organization.

Nothing in this module costs money. The server does, from the moment `payments 2` is
activated: `Choose a GPU` in that workflow holds the highest hourly price, and `Decide what
the server needs` holds how long a server may live and how many may start in a day.

## Create it

You need OpenTofu 1.8 or later and a Scaleway API key for your own account in
`~/.config/scw/config.yaml`:

```bash
cd automation/infra/tofu/payment-reader
tofu init
tofu apply
```

1. Copy `project_id` and `security_group_id` from the output into `.env` on the box, as
   `SCALEWAY_GPU_PROJECT_ID` and `SCALEWAY_GPU_SECURITY_GROUP_ID`.
2. In the Scaleway console, create an API key for the application
   `ose-payment-reader-n8n`, with this project as the preferred one.
3. In n8n, create a **Header Auth** credential named exactly `scaleway-gpu`, with the header
   name `X-Auth-Token` and the secret key as its value. Type it there and nowhere else.
   Allow it for the domain `api.scaleway.com` only.
4. In the console, set a budget alert on the Organization. While n8n itself is down, nothing
   deletes a server that is still running.

The state file stays local and is gitignored. It holds no key.
