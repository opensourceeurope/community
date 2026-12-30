All things community for [Open Source Europe (OSE)](https://opensourceeurope.org/).

## About

Open Source Europe is a European nonprofit that gives open source projects a shared fiscal and legal structure. No project needs to set up its own legal entity. Through that shared structure, maintainers can receive donations, manage expenses, and operate transparently. Each project stays fully autonomous.

This repository holds community discussions, governance, processes, and shared resources for projects within OSE.

## How an application works

An application passes through two forms. Open Collective hosts the first one,
Open Source Europe hosts the second, and the steps in between are automated.

The following diagram shows the whole process and what each system does in it:

```mermaid
flowchart TD
    A(["Applicant"]) -->|"step 1"| OC["Open Collective<br>apply to OSE as fiscal host"]
    OC --> AI["Automated review<br>advisory verdict on the project"]
    AI -->|"step 2, link sent by email"| FORM["OSE application form<br>detailed project questions"]
    FORM --> SUM["Automated summary<br>of the answers"]
    SUM --> DEC["A person approves or rejects<br>with the buttons in the Slack thread"]
    DEC -->|"decision, answers<br>and a private note"| OCD["Open Collective<br>records the decision"]
    OCD --> MAIL(["Applicant receives<br>the decision by email"])
    SUM --> MOVE(["Or the Collective moves<br>to another fiscal host,<br>and no email is sent"])

    FORM -->|"no answer<br>after seven days"| REM["Reminder email"]
    REM -->|"back to the form"| FORM
    REM -->|"7 more days<br>of silence"| ESC["A person is asked<br>to pick it up"]
    ESC --> DEC

    OC -.-> SL
    AI -.-> SL
    FORM -.-> SL
    REM -.-> SL
    ESC -.-> SL
    SUM -.-> SL
    DEC -.-> SL
    MOVE -.-> SL

    SL[["One Slack channel<br>one thread per application"]]
```

An application starts and ends on Open Collective. Open Collective calls OSE a
fiscal host, and a Collective applies to a host from that host's page. Once the
form is in, a person approves or rejects with the Approve and Reject buttons in
the application's Slack thread. They can edit the email the applicant will get
and add a note for OSE's admins, and they confirm both before anything is sent.
Their confirmation does the following on Open Collective:

- Records the decision on that same application
- Stores the applicant's form answers with the decision, where only OSE's admins
  and the Collective's own admins can read them
- Adds the note, which only OSE's admins see

Open Collective holds the decision, and no automated step makes it, according
to the [AI policy](https://github.com/opensourceeurope/.github/blob/main/AI-POLICY.md).
The applicant then receives an email with the outcome. A Collective that moves
to another fiscal host instead ends the application without one, because OSE
decided nothing.

A third button, Ask the applicant, emails the applicant a question without
deciding anything. The person edits the subject and the text and confirms
before it is sent, and the thread shows what was asked. When OSE may not be
able to pay people in a country the application names, Ask starts from an email
that explains why, and so does the approval email.

The OSE application form is step 2. An application on Open Collective carries
the Collective's description, its links, and a short message. The form collects
the following details that OSE needs in addition:

- What the project does, and where its work happens in the open
- Which license the project uses, which must be approved by the Open Source
  Initiative (OSI), or for data and content be on the Open Definition's list
- Whether the project is already a legal entity
- How much money the project expects to raise and to spend

The link to the form arrives by email after step 1. An applicant who has not
applied on Open Collective cannot get past the first page of the form.

The automation connects the two forms. It picks up each new application and
emails the invitation to the form. After seven days of silence it sends one
reminder. After seven more days it asks in the Slack thread for a person to pick
the application up. When that person rejects an application whose form never came
back, the email tells the applicant it was closed for lack of a response.

A model hosted in the European Union reads each application twice, and each read
returns a verdict rather than a description. The first read covers the public
project material and gives a verdict with its reasoning. The possible verdicts
are: the project fits, it belongs with another host, it is not open source, or
the evidence is unclear. The first verdict sets which invitation email the
applicant receives, and the review itself goes into the Slack thread. The second
read runs after a submission. It reads the answers and the project's README, then posts
one paragraph, a verdict of its own, and a separate list of what it found
unclear or could not check.

Both reads are advisory. Neither one recommends an approval or a rejection, and
a person makes the decision. The workflows run on
[n8n](https://n8n.io), self-hosted on a European virtual server.

After a submission, reviewers also see whether OSE can pay the admins and the
people the project plans to pay, country by country. The same model reads
which countries the payees are in from the applicant's free-text answer, and
returns country codes, not a verdict. The rest comes from
[`automation/data/payout-countries.yaml`](automation/data/payout-countries.yaml),
built from what OSE knows works and public sources: Wise's help pages, the EU
list of high-risk third countries, and the FATF lists. Where OSE may not be able
to pay, such as India and Bangladesh, where Wise refuses OSE, the message says so
first, with what does not work and what may. A weekly
check compares the list with those sources and proposes corrections in a pull
request, which a person merges. Like the reads above, it is advisory and tells
the applicant nothing. "Payout countries" in the
[automation README](automation/README.md#payout-countries) explains it in full.

Before an approval, every admin of the Collective is screened against the
international sanctions lists, through [OpenSanctions](https://www.opensanctions.org).
Only each admin's legal name is sent, read from the admin's own Open Collective
account. The Approve button stays blocked until every admin is screened. A
possible match blocks it until a person in OSE compares the match with the
admin, marks it as not the same person, and gives a reason. The reason stays in
the thread. Slack has no override, and a missing legal name also blocks
Approve. A match never rejects, decides, or emails anyone. A person looks at
it, and if they judge it to be the same person, a lawyer reviews it. "Sanctions screening" in the
[automation README](automation/README.md#sanctions-screening) explains it in
full.

Every update about every application appears in one Slack channel. The first
message about an application starts a thread. Every later step replies in that
thread with one of the following:

- The review
- The invitation
- The reminder
- The escalation
- The answers
- The summary
- Whether OSE can pay the admins and payees in their countries
- The sanctions screening of the admins, and who marked a possible match as not
  the same person, and why
- The Approve, Reject and Ask the applicant buttons
- Every question emailed with Ask
- Who decided
- The outcome

Reactions on the first message show the current stage. To follow one application, read its thread. To see all of them, read the
channel.

[`automation/`](automation/) holds the workflows that run this, the email
templates they send, and the operator runbook.

## How payments are checked

OSE uses AI to pre-check the invoices and receipts of expenses. A person still reviews every
expense and decides on every payment. The AI only points out what differs or is missing, and
it cannot approve, reject, or pay anything.

- **Which model:** Qwen3-VL-8B, an open model under the Apache 2.0 license. OSE runs it
  itself, so no AI company receives a document, and no document is used to train a model.
- **Where it runs:** on a temporary server with a graphics card, in the Paris region of
  Scaleway, a French cloud provider. OSE's automation creates it when expenses wait for a
  check. Nobody can log in to it, and the model has no network access.
- **What it reads:** the invoice or receipt, which can hold personal data such as a name or an
  address. The model returns a fixed list of fields, such as the seller, the date, and the
  total, and fixed rules compare them with the expense.
- **How the data is cleaned up:** documents are held in memory, and the working files are on
  an encrypted volume whose key is never stored. After the check, the server is deleted, and
  its disk after it. The fields read from a document pass through [n8n](https://n8n.io),
  which removes them within minutes.
- **What is kept:** the expense's title, its Collective, the amount, and what was found, such
  as a missing date, in Slack and in OSE's own table. The document stays on Open Collective,
  where the submitter uploaded it.
- **Which risk remains:** Scaleway owns the machine. If it acted in bad faith, it could read a
  document in the machine's memory while the server runs.

[How OSE uses AI to check invoices and receipts](automation/docs/payment-check.md) explains
each point in full.

## License

This repository carries two licenses:

- Everything except `automation/` is licensed under [CC-BY-4.0](LICENSE).
  This content includes governance, process, and other documents.
- Everything under [`automation/`](automation/) is software and is licensed
  under the [MIT License](automation/LICENSE).

This repository accepts contributions under the license that covers the path
they touch.
