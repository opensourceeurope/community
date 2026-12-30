---
name: operator-command
description: Use before giving a person a command to run on the box, or a step with a key, the vault, .env, Scaleway, Slack, or Open Collective settings, and when such a step did not work for them. An agent never logs into the box, so these commands are the only way it changes, and this says how to write one that works the first time.
---

# Give the operator a command

The operator is often busy, on a phone, or not looking at code. A step that needs
care from them is a step that fails. Put the care into the command.

## Before you write it

1. Look for a script that does it already, and hand over that:
   - the backup key: `automation/scripts/backup-key.sh check` or `replace`
   - whether a backup really restores: `automation/scripts/backup-key.sh rehearse`
   - the editor or a run: the `n8n-tunnel` skill
   - the webhook key: "The webhook key" in `automation/infra/README.md`
2. Ask whether a person has to do it at all. What `deploy.sh` can create from git
   belongs there. A secret no person needs is generated on the box.
3. If the same step will come up again, write a script with a test, not a longer
   command.

## The command

- One step per message, and wait for the result. Say first what is done, what is
  not, and whether anything breaks if they stop here.
- One line that runs as pasted, from their own machine:
  `ssh debian@{VPS_HOST} '...'` with the real host filled in. No inline `#`
  comments, no `exit`, nothing to paste into an open SSH session.
- It checks itself and prints one plain word, such as `OK` or `STOP`, and it
  changes nothing before its checks pass. An empty value must never count as a
  match: compare only after testing that both sides hold something.
- It never prints a secret. It prints a length or a count.
- It can run twice without harm.

## A secret they have to paste

- Open an editor for it with `nano -w`, so they see what they pasted. Do not
  read it from the clipboard: copying your command replaces the key they copied.
- Say how the right value starts, because a vault entry can hold several. For
  `age`, `AGE-SECRET-KEY-1` opens a backup and `age1` does not.
- Accept it folded over lines or joined into one. Vaults do both.
- When a secret goes into the vault, have them paste it back out before anything
  depends on it. A wrong entry is otherwise found on the day it is needed.

## Test it first

Run the command with throwaway keys and a stubbed `ssh`, or in a throwaway
container: the right input, the wrong one, and none at all. The good case has to
pass too. A test where everything fails proves nothing about the command.

## When they say it does not work

- Do not explain the theory again. Ask for the last line they see, or give a
  command that shows the shape of the problem without the secret.
- If the same approach failed twice, change the approach.
- Answer in the language they write in, in short sentences.
- A `404` or an alert can be your own test. Check what you sent before you call it
  a failure.
