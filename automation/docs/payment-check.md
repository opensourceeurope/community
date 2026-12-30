# How OSE uses AI to check invoices and receipts

Before OSE pays an expense, a person checks its invoices and receipts. An AI model reads the
documents first, so that the person sees at once what differs or is missing. This page says
what the AI does, what happens to a document, and which risk remains.

## In short

- A person reviews every expense and decides on every payment. The AI never does.
- The AI is an open model on a temporary server that OSE controls, in Scaleway's Paris
  region. No AI company receives a document.
- The server is deleted after the documents were read.
- No document is used to train a model.

## What the AI does

The model reads a document and fills in a fixed list of fields:

- The kind of document, its number, and its date
- The seller's name, and the customer's name with a tax number when one is printed beside it
- The total, the currency, and the tax
- For an Apple device: which kind it is, its serial number, and the order number
- Whether it shows an address, a tax number, a description, and a reason for charging no tax

Fixed rules, not the AI, then compare these fields with the expense and with
[OSE's rules for expenses](https://www.opensourceeurope.org/docs/how-it-works/expenses/).
The result goes to OSE's reviewers in Slack, with links to the expense and its documents.

The rules also compare the payee's name with the sanctions lists, through the service
OpenSanctions. The AI has no part in that.

The AI can misread a document, so its result is only a hint. The reviewer opens the document
and decides. When something is missing, the reviewer can edit and send a drafted request for
changes. The fixed rules write that draft, and nothing is sent until a person sends it. The
expense then waits on Open Collective until the submitter updates it.

## What happens to a document

1. The document stays on Open Collective, where the submitter uploaded it.
2. On working days, when an approved expense waits for its check, OSE's automation creates a new
   server at Scaleway.
3. The server fetches the document over an encrypted connection and holds it in memory.
4. The model reads it on that server and returns the fields. It reads the documents of
   reimbursements and invoices only, not those of grants.
5. The server is deleted, and its disk after it.

The document itself never goes to Slack or through OSE's automation tool, n8n. The fields
listed above pass through n8n, which removes them within minutes. Slack and
[OSE's own table](data-tables.md#ose_payment_checks) keep the expense's title, the Collective,
the amount, and what was found, such as a missing date or a different total. They do not
repeat a name, an address, or a tax number from the document. There is one exception: a
message about an Apple purchase says so, and shows the device's serial number and the order
number, so that the reviewer can look them up on Apple's website. The table does not keep
those numbers.

## What happens to the payee's name

OSE may not pay a person or company on a sanctions list. For each expense, n8n reads the
payee's legal name from Open Collective and sends it to OpenSanctions over an encrypted
connection. It sends the display name when no legal name is set. It sends nothing else: no
address, country, bank account, amount, or document.

A match is only a similar name, so a person compares the two before a payment. The payee's
name is not kept in n8n, in OSE's table, or in Slack. A message about a possible match shows
the listed entry, which OpenSanctions publishes. The table keeps only the result.

## How the document is protected on the server

- Nobody can log in, and no port is open.
- The model and the program that opens a document have no network, so they cannot send
  anything out.
- Memory is never swapped to the disk, and the model's logs stay in memory. The working files are on
  an encrypted volume whose key exists only in memory.
- The model server keeps no copy of a document for later requests.
- The server checks its main protections first, and asks for no document when one is missing.

## The risk that remains

Scaleway owns the machine. While the server runs, the documents are in that machine's memory,
unencrypted, because the model has to read them. If Scaleway acted in bad faith, it could read
them there. Encrypting the disk does not prevent that.

OSE accepts this risk and keeps it small. A server exists only while there is something to
check. The automation deletes it when the documents are read, and otherwise after about an
hour, as long as n8n itself is running. Scaleway is a French company bound by EU data
protection law.

## How it is tested

Tests use only made-up documents. A change to how the server runs or protects a document
is first tried by hand on a real GPU server. A change to the fields the model fills in may go
live without that. After the documents are read, the disk and the log are searched for
pieces of them, and none may be found. [Testing the payment check](../README.md#testing-the-payment-check)
describes the other tests.

The model is Qwen3-VL-8B, under the Apache 2.0 license, in a fixed version. The files the
server runs are in [`gpu-reader/`](../gpu-reader/).
