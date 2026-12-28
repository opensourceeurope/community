// automation/test/model-input-redaction.mjs
// Runs the two Code nodes that build a model request, Build review request in apply 2 and
// Render summary request in apply 5, straight from the exports, on rows whose free text
// carries email addresses. Every address must be gone from the request, and the address
// columns on the row must never appear in it. A clone URL and a package version, which look
// like addresses and are not, must survive.
// It also checks that the summary request tells the model today's date and when the form was
// submitted.
//   node automation/test/model-input-redaction.mjs
//
// It runs the node source under plain node, so it proves what the code does with these
// inputs and nothing about the n8n sandbox. Both nodes use only ECMAScript built-ins.
import { readFile } from 'node:fs/promises'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const exports = join(here, '..', 'n8n')

const nodeCode = async (file, name) => {
  const doc = JSON.parse(await readFile(join(exports, file), 'utf8'))
  const node = doc.nodes.find((n) => n.name === name)
  if (!node) throw new Error(`${file}: no node named ${name}`)
  return node.parameters.jsCode
}

const run = (code, rows) => {
  const $input = { all: () => rows.map((json) => ({ json })) }
  const $env = { AI_MODEL: 'test-model' }
  return new Function('$input', '$env', code)($input, $env)
}

// The address columns hold values no free text contains, so finding one in a request can
// only mean the column itself was read.
const COLUMNS = {
  contact_email: 'column-contact@columns.example',
  applicant_email: 'column-applicant@columns.example',
  alternative_admin_name: 'Columnar Secondadmin',
  alternative_admin_email: 'column-admin@columns.example',
}

const PLANTED = [
  'maintainer@project.example',
  'first.last+tag@sub.domain.example.org',
  'Maintainer@Project.Example',
  'security (at) project [dot] example',
  'press [at] project [dot] co [dot] uk',
  'impressum(at)verein-beispiel.de',
  'kontakt [at] verein.example.org',
  'board{at}project{dot}example',
  'ops<at>project<dot>example',
  'someone @ project.example',
  'italic.user@project.example',
  'mailto-encoded%40project.example',
  'entity&#64;project.example',
  'fullwidth\uFF20project.example',
  'jürgen@bücher.example',
  'git@impostor.example',
]

const KEPT = [
  'git@codeberg.org:someone/project.git',
  'left-pad@1.3.0',
  'https://social.example/@someone',
]

const freeText = PLANTED.map((address, i) => (i % 2 ? `write to ${address}.` : `Reach _${address}_ today,`)).join(' ')
  + ` Clone ${KEPT[0]}, install ${KEPT[1]}, follow ${KEPT[2]}.`
const answers = {
  applicant_type: 'Open source project',
  repository_url: 'https://codeberg.org/someone/project',
  licence: 'MIT',
  open_development: freeText,
  activities: freeText,
  notes: freeText,
  expected_expenses: freeText,
  commercial_ties: freeText,
  commercial_payments: freeText,
}

const summaryRow = {
  ...COLUMNS,
  slug: 'example-project',
  collective_name: 'Example project',
  description: freeText,
  repo_url: 'https://codeberg.org/someone/project',
  readme: `# Example\n\n${freeText}\n`,
  applicant_kind: 'project',
  answers: JSON.stringify({ responses: answers }),
}

const reviewRow = {
  ...COLUMNS,
  slug: 'example-project',
  org: 'OSE',
  collective_name: 'Example project',
  description: freeText,
  website_url: 'https://project.example',
  target_kind: 'repo',
  repo_url: 'https://codeberg.org/someone/project',
  licence_spdx: 'MIT',
  readme: `# Example\n\n${freeText}\n`,
  long_description: freeText,
  application_message: freeText,
}

const failures = []
const check = (label, items) => {
  if (!Array.isArray(items) || items.length !== 1) {
    failures.push(`${label}: expected one item, got ${JSON.stringify(items)}`)
    return
  }
  const request = JSON.stringify(items[0].json.request)
  for (const address of [...PLANTED, ...Object.values(COLUMNS)]) {
    if (request.includes(address)) failures.push(`${label}: request still contains ${address}`)
  }
  if (/[\p{L}\p{N}._%+-]+(@|\uFF20)[\p{L}\p{N}-]+\.\p{L}{2,}/u.test(request.replaceAll(KEPT[0], ''))) {
    failures.push(`${label}: request still contains something shaped like an address`)
  }
  for (const kept of KEPT) {
    if (!request.includes(kept)) failures.push(`${label}: ${kept} was removed and should not be`)
  }
  if (!request.includes('[email address removed]')) {
    failures.push(`${label}: no redaction marker, so the planted text never reached the request`)
  }
}

check('apply 2 Build review request',
  run(await nodeCode('review.json', 'Build review request'), [reviewRow]))
check('apply 5 Render summary request',
  run(await nodeCode('summary.json', 'Render summary request'), [summaryRow]))

// The model does not know what day it is, so without these lines it reads a start date in
// the current year as a typo.
const summaryCode = await nodeCode('summary.json', 'Render summary request')
// Choose the repository URL passes on a fixed key list, so the row goes through it first, or
// a date it drops would still look fine here.
const chooseCode = await nodeCode('summary.json', 'Choose the repository URL')
const summaryInput = (row) => run(summaryCode, run(chooseCode, [row]).map((item) => item.json))[0]
  .json.request.messages[1].content
const day = () => new Date().toISOString().slice(0, 10)
for (const [label, submitted, line] of [
  ['a submitted form', '2026-12-25T21:40:00.000Z', 'Form submitted on: 2026-12-25'],
  ['no submission date', null, null],
  ['an unreadable submission date', 'not a date', null],
]) {
  const before = day()
  const lines = summaryInput({ ...summaryRow, form_submitted_at: submitted }).split('\n')
  const after = day()
  const fence = lines.indexOf('<<<APPLICANT_TEXT_START>>>')
  const today = lines.findIndex((l) => l === `Today's date: ${before}` || l === `Today's date: ${after}`)
  if (today < 0 || today > fence) failures.push(`apply 5, ${label}: today's date is not given before the answers`)
  const found = lines.filter((l) => l.startsWith('Form submitted on:'))
  if (found.join('|') !== (line || '')) failures.push(`apply 5, ${label}: submission line is ${JSON.stringify(found)}`)
}

if (failures.length) {
  for (const failure of failures) console.error(failure)
  process.exit(1)
}
console.log('model-input-redaction: both model requests carry no email address, and the summary request carries the dates')
