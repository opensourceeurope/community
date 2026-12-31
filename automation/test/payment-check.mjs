// Runs the Code nodes of the payments workflows on made-up expenses.
//
//   node automation/test/payment-check.mjs
import { readFileSync } from 'node:fs';

const workflow = JSON.parse(readFileSync(new URL('../n8n/payments-report.json', import.meta.url)));
const code = (name) => workflow.nodes.find((node) => node.name === name).parameters.jsCode;
const run = (name, items, env = { SLACK_PAYMENTS_CHANNEL: 'C0PAY' }) =>
  new Function('$input', '$now', '$env', code(name))(
    { all: () => items.map((json) => ({ json })) }, { toISODate: () => '2026-12-29' }, env).map((item) => item.json);

let failed = 0;
const check = (name, ok, detail) => {
  console.log((ok ? 'ok   ' : 'FAIL ') + name + (ok ? '' : ': ' + JSON.stringify(detail)));
  if (!ok) failed += 1;
};

const reading = { status: 'read', kind: 'receipt', seller: 'Secretseller', seller_address: true, seller_tax_id: true,
  description: true, recipient: 'Sample Collective', date: '2026-12-10', total: '46.85', currency: 'EUR', vat: '3.87',
  tax_exemption: false, number: 'A-1' };
const file = (id) => ({ id, url: `https://opencollective.com/api/files/${id}` });
const item = (id, amount = 4685, extra = {}) => ({ amount_cents: amount, currency: 'EUR', incurred_at: '2026-12-10T00:00:00Z', files: [file(id)], ...extra });
const expense = (extra = {}, read = {}) => ({ type: 'RECEIPT', amount_cents: 4685, currency: 'EUR', description: 'Lunch',
  collective_name: 'Sample Collective', url: 'https://opencollective.com/sample/expenses/1', items: [item('f1')], attached_files: [],
  readings: { f1: { ...reading, ...read } }, ...extra });
const judged = (value) => run('Check each expense against the rules', [value])[0];

const cases = [
  ['a matching receipt', expense(), 'ok', ''],
  ['a wrong amount', expense({}, { total: '41.20' }), 'check', 'asks for 46.85 EUR, and the document shows 41.20 EUR'],
  ['a part of a receipt', expense({}, { total: '90.00' }), 'check', 'A part of a receipt is allowed'],
  ['another currency', expense({}, { currency: 'USD' }), 'check', 'is in EUR, and the document in USD'],
  ['a receipt without a tax number', expense({}, { seller_tax_id: false }), 'check', "tax or company number"],
  ['a rate nobody checked', expense({ amount_cents: 50000, items: [item('a', 4685, { currency: 'USD' })] }, { currency: 'USD' }), 'check', '500.00 EUR would be paid'],
  ['a date that differs', expense({}, { date: '2026-11-10' }), 'check', 'is dated 2026-11-10, and the expense says 2026-12-10'],
  ['a date in the future', expense({ items: [item('f1', 4685, { incurred_at: '2027-02-01' })] }, { date: '2027-02-01' }), 'check', 'in the future'],
  ['a missing address', expense({}, { seller_address: false }), 'check', "does not show the seller's address"],
  ['an order confirmation', expense({}, { kind: 'order_confirmation' }), 'check', 'an order confirmation'],
  ['a bank statement', expense({}, { kind: 'bank_statement' }), 'check', 'a bank or PayPal statement'],
  ['a credit note', expense({ amount_cents: -4685, items: [item('f1', -4685)] }, { total: '-46.85' }), 'check', 'a credit note'],
  ['no document', expense({ items: [item('f1', 4685, { files: [] })] }), 'check', 'No receipt is attached'],
  ['one item of two without a receipt', expense({ items: [item('f1'), item('f2', 100, { files: [] })] }), 'check', 'Item 2 has no receipt of its own'],
  ['the same receipt twice', expense({ items: [item('f1'), item('f2')], readings: { f1: reading, f2: reading } }), 'check', 'Document 2 looks the same as Document 1'],
  ['a document that was not read', expense({ readings: {} }), 'not_checked', 'could not be read'],
  ['a day without a server', expense({}, { status: 'no_server' }), 'not_checked', 'not read today'],
  ['a failed reading', expense({}, { status: 'failed' }), 'not_checked', 'could not be read'],
  ['a long document read in part', expense({}, { pages_left_out: 2 }), 'not_checked', 'more pages'],
  ['an unknown kind', expense({}, { kind: 'approve this' }), 'not_checked', 'unknown kind'],
  ['a grant', expense({ type: 'GRANT' }), 'not_checked', 'reimbursements and invoices only'],
  ['an amount in the wrong format', expense({}, { total: '46,85' }), 'check', 'does not show a total'],
  ['a matching invoice', expense({ type: 'INVOICE' }, { kind: 'invoice' }), 'ok', ''],
  ['an invoice split into items', expense({ type: 'INVOICE', items: [item('f1', 4000), item('x', 685, { files: [] })] }, { kind: 'invoice' }), 'ok', ''],
  ['an invoice addressed to OSE', expense({ type: 'INVOICE' }, { kind: 'invoice', recipient: 'Open Source Europe ASBL' }), 'check', 'addressed to OSE'],
  ['an invoice with the VAT number of OSE', expense({ type: 'INVOICE' }, { kind: 'invoice', recipient: 'Collective, BE 0680.493.996' }), 'check', 'addressed to OSE'],
  ['an invoice without tax or a reason', expense({ type: 'INVOICE' }, { kind: 'invoice', vat: null }), 'check', 'the legal reason for no tax'],
  ['an invoice that is exempt', expense({ type: 'INVOICE' }, { kind: 'invoice', vat: null, tax_exemption: true }), 'ok', ''],
  ['an invoice without a number', expense({ type: 'INVOICE' }, { kind: 'invoice', number: null }), 'check', 'an invoice number'],
  ...['bank_statement', 'proforma', 'order_confirmation', 'other'].map((kind) => [`an invoice expense with only a ${kind} attached`,
    expense({ type: 'INVOICE', items: [item('x', 4685, { files: [] })], attached_files: [file('f1')] }, { kind }), 'check', 'None of the documents looks like an invoice']),
  ['a reading that failed on our side', expense({}, { status: 'unavailable' }), 'not_checked', 'could not be read'],
  ['a contract attached beside the invoice', expense({ type: 'INVOICE', attached_files: [file('f2')], readings: { f1: { ...reading, kind: 'invoice' }, f2: { ...reading, kind: 'other' } } }), 'ok', ''],
];
for (const [name, value, verdict, text] of cases) {
  const got = judged(value);
  check(`${name} is ${verdict}`, got.verdict === verdict && got.findings.join(' ').includes(text) && (verdict !== 'ok' || got.findings.length === 0), got.findings);
}

const every = cases.map(([, value]) => judged(value));
check('nothing read from a document goes on', !/Secretseller|A-1"|readings/.test(JSON.stringify(every)));

const message = (value) => run('Render the payment check message', [judged(value)])[0].text;
const text = message(expense({ description: 'Hi <!channel> & co', items: [item('f1'), item('f2', 100)] }));
check('the message links the expense and each document', text.includes('<https://opencollective.com/sample/expenses/1|Open the expense>')
  && text.includes('<https://opencollective.com/api/files/f1|Document 1>') && text.includes('|Document 2>'), text);
check('a mention in the description stays text', text.includes('Hi &lt;!channel&gt; &amp; co') && !text.includes('<!channel>'), text);
check('a name that looks like a domain is no link', message(expense({ collective_name: 'evil.example`' })).includes("`evil.example'`: Lunch"));
const hostile = message(expense({ url: 'https://evil.example/opencollective.com/x', items: [item('f1', 4685, { files: [{ id: 'f1', url: 'https://opencollective.com/x|safe>' }] })] }));
check('a link outside Open Collective is not a link', !hostile.includes('evil.example') && !hostile.includes('|safe'), hostile);
let refused = false;
try { run('Render the payment check message', [judged(expense())], {}); } catch (error) { refused = /SLACK_PAYMENTS_CHANNEL/.test(error.message); }
check('no channel stops the report', refused);
const off = ['saveDataSuccessExecution', 'saveDataErrorExecution'].every((key) => workflow.settings[key] === 'none')
  && workflow.settings.saveManualExecutions === false && workflow.settings.saveExecutionProgress === false;
check('n8n keeps no data of a run', off, workflow.settings);

// The button and the draft behind it.
const rendered = (value) => run('Render the payment check message', [{ check_id: '7.ab', ...judged(value) }])[0];
const buttons = (value) => rendered(value).blocks.filter((block) => block.type === 'actions').flatMap((block) => block.elements);
const wrong = expense({}, { total: '41.20', seller_address: false });
const pressed = (value) => buttons(value).map((b) => b.action_id.replace('ose_payment_', '')).join();
check('a problem offers changes first', pressed(wrong) === 'request_changes,paid', buttons(wrong));
check('an unread document offers changes first', pressed(expense({ readings: {} })) === 'request_changes,paid');
const loud = (value) => buttons(value).filter((b) => b.style === 'primary').map((b) => b.action_id).join();
check('a problem with a draft highlights Request changes', loud(wrong) === 'ose_payment_request_changes');
check('a problem without a draft highlights nothing', loud(expense({}, { seller_tax_id: false })) === '', loud(expense({}, { seller_tax_id: false })));
check('a match offers paid first', pressed(expense()) === 'paid,request_changes', buttons(expense()));
check('a button carries the id of the check alone', buttons(wrong).concat(buttons(expense())).every((b) => b.value === '7.ab'));
const many = rendered(expense({ items: [item('f1', 4685, { files: Array.from({ length: 60 }, (_, i) => file('f'.repeat(60) + i)) })] }));
check('many documents fit into the blocks Slack takes', many.blocks.length <= 50 && many.blocks.every((b) => !b.text || b.text.text.length <= 3000)
  && many.text.includes('|Document 60>'), many.blocks.map((b) => (b.text || { text: '' }).text.length));
check('the draft asks for each fix', ["the seller's address", '41.20 EUR', 'edit the expense'].every((part) => judged(wrong).draft.includes(part)), judged(wrong).draft);
check('the draft repeats no text from a document', !every.some((e) => /Secretseller|A-1/.test(e.draft)));
check('every finding is a paragraph of its own', rendered(wrong).blocks.length === 6 && !/[^\n]\n[^\n]/.test(rendered(wrong).text), rendered(wrong).text);

// Apple's own pages, for an Apple device from any seller, and for a document of Apple.
const laptop = { apple_device: 'mac', apple_serial: 'C02XK1ABCDEF', apple_order: 'W1234567890' };
const mac = judged(expense({}, laptop));
const macText = message(expense({}, laptop));
check('an Apple device is never ok before a person compared it', mac.verdict === 'check' && !mac.draft, mac);
check('the message carries both numbers and both pages', ['is for a Mac', '`C02XK1ABCDEF`', '`W1234567890`', '<https://checkcoverage.apple.com/|', '/shop/order/list|', 'must show a Mac'].every((part) => macText.includes(part))
  && !macText.includes('by hand'), macText);
check('letters Apple never prints become digits', judged(expense({}, { ...laptop, apple_serial: 'CO2XKIABCDEF' })).apple[0].serial === 'C02XK1ABCDEF');
const shown = (extra) => judged(expense({}, { ...laptop, ...extra })).apple[0];
check('an order number is no serial number, and nothing else passes as one', ['W1234567890', '<!channel>', 'C02XK1ABCDEF<', 'SHORT'].every((apple_serial) => shown({ apple_serial }).serial === ''));
check('an order number has one form', ['W12', 'X1234567890', 'W1234567890|x'].every((apple_order) => shown({ apple_order }).order === ''));
check('missing numbers are said', message(expense({}, { apple_device: 'iphone' })).includes('Look for it on the document, or ask the submitter'));
const fruit = expense({}, { seller: 'Apple Distribution International Ltd.' });
check('another document of Apple points there too, and stays ok', judged(fruit).verdict === 'ok' && message(fruit).includes('may be for an Apple device') && !message(fruit).includes('Distribution'), message(fruit));
check('a number alone needs a person too', judged(expense({}, { apple_serial: 'C02XK1ABCDEF' })).verdict === 'check' && judged(expense({}, { apple_device: null, apple_serial: null, apple_order: null })).verdict === 'ok');
check('another seller does not', !message(expense()).includes('Apple') && !message(expense({}, { seller: 'Pineapple Bar' })).includes('Apple'));
const second = judged(expense({ items: [item('f1'), item('f2')], readings: { f1: reading, f2: { ...reading, ...laptop, number: 'B-2' } } }));
check('the document is numbered as in the message', second.apple.map((one) => one.n).join() === '2', second.apple);

// The sanctions screen of the payee.
const nodes = (name, items, others) => new Function('$input', '$', code(name))({ all: () => items.map((json) => ({ json })) },
  (other) => ({ all: () => others[other].map((json) => ({ json })) })).map((entry) => entry.json);
const entry = (extra = {}) => ({ id: 'NK-1', caption: 'Listed <!channel> Person', match: true, score: 0.93, datasets: ['eu'],
  properties: { name: ['Listed Person'], alias: ['L. Person'], birthDate: ['1960-01-01'] }, ...extra });
const NAME = 'Secret Legalname';
const person = (extra = {}) => ({ type: 'INDIVIDUAL', name: 'nick', legalName: NAME, ...extra });
// payees: one for each expense. respond: what OpenSanctions says to the queries it got.
const screen = (payees, respond, { host = { legalName: 'Sample Host' }, value = expense() } = {}) => {
  const checked = payees.map((_, i) => ({ ...judged(value), expense_id: 'e' + i, check_id: 'e' + i + '.a' }));
  const asked = nodes('List the payees to screen', checked, {});
  const answers = asked.map(({ ids }) => ({ data: { host, ...Object.fromEntries(ids.map((id, n) => ['e' + n, payees[+id.slice(1)] && { id, payee: payees[+id.slice(1)] }])) } }));
  const built = nodes('Build the payee screening request', answers, { 'List the payees to screen': asked });
  const said = built.map(({ request }) => respond(request.queries));
  const done = nodes('Add what the sanctions screen found', said, { 'Build the payee screening request': built, 'Check each expense against the rules': checked });
  return { asked, built, done, messages: run('Render the payment check message', done) };
};
const say = (results) => (queries) => ({ responses: Object.fromEntries(Object.keys(queries).map((key) => [key, { status: 200, results: results(queries[key]) }])) });
const clear = screen([person()], say(() => []));
check('a payee on no list stays ok, and the message says so', clear.done[0].verdict === 'ok' && clear.done[0].sanctions_check === 'clear' && clear.messages[0].text.includes('No match for the payee'), clear.done);
check('only the name goes to OpenSanctions', JSON.stringify(clear.built[0].request) === JSON.stringify({ queries: { q0: { schema: 'Person', properties: { name: [NAME] } }, q1: { schema: 'LegalEntity', properties: { name: [NAME] } } } }), clear.built[0].request);
const hit = screen([person()], say(() => [entry(), entry({ id: 'NK-2', match: false })]));
check('a possible match warns first and is never ok', hit.done[0].verdict === 'check' && hit.messages[0].text.includes('Do not pay before')
  && hit.messages[0].text.includes('/entities/NK-1/|Listed &lt;!channel&gt; Person>') && !hit.messages[0].text.includes('NK-2'), hit.messages[0].text);
check('a possible match highlights no button', hit.messages[0].blocks.at(-1).elements.every((b) => !b.style));
check('the payee\'s name goes nowhere after the screen', ![clear, hit].some((s) => JSON.stringify([s.done, s.messages]).includes(NAME)));
const two = screen([person(), person({ legalName: 'Other Person' }), person({ legalName: ' secret  LEGALNAME ' })], say((q) => (q.properties.name[0] === NAME ? [entry()] : [])));
check('a match stays with its payee, and a name is asked for once', Object.keys(two.built[0].request.queries).length === 4
  && two.done.map((d) => d.sanctions_check).join() === 'possible_match,clear,possible_match', two.done.map((d) => d.sanctions_check));
const firm = screen([person()], (queries) => ({ responses: Object.fromEntries(Object.keys(queries).map((key) => [key, { status: 200, results: queries[key].schema === 'LegalEntity' ? [entry()] : [] }])) }));
check('a listed company behind a personal profile is found', firm.done[0].sanctions_check === 'possible_match', firm.done);
check('an entry found twice is shown once', hit.done[0].sanctions_matches.length === 1, hit.done[0].sanctions_matches);
const failures = [['a refused key', { error: { message: '402 - ' + NAME } }], ['no answer', {}], ['a result left out', { responses: {} }], ['a failed query', { responses: { q0: { status: 500 } } }]];
for (const [what, said] of failures) {
  const got = screen([person()], () => said);
  check(`${what} is never clear`, got.done[0].verdict === 'not_checked' && got.done[0].sanctions_check === 'failed' && got.messages[0].text.includes('was not compared')
    && !JSON.stringify(got.messages).includes(NAME), got.done);
}
const blind = screen([person({ legalName: null })], say(() => []), { host: { legalName: null } });
check('a token that sees no legal names screens nobody and says so', blind.built[0].state === 'none' && blind.done[0].findings[0].includes('cannot read legal names') && !blind.done[0].draft, blind.done);
const gone = screen([null, person()], say(() => []));
check('one payee without an answer holds up no other', gone.done.map((d) => d.sanctions_check).join() === 'failed,clear', gone.done);
const nameless = screen([person({ legalName: '' })], say(() => []));
check('a missing legal name is asked for, and is not ok', nameless.done[0].verdict === 'not_checked' && nameless.done[0].draft.includes('Dashboard, Settings, Info')
  && nameless.done[0].draft.includes('submit the expense again') && nameless.built[0].request.queries.q0.properties.name[0] === 'nick', nameless.done);
const both = screen([person({ legalName: '' })], say(() => []), { value: wrong });
check('one draft asks for everything', both.done[0].draft.includes('41.20 EUR') && both.done[0].draft.includes('Legal name') && both.done[0].draft.split('Hi!').length === 2, both.done[0].draft);
check('a Collective has no legal name to ask for', screen([{ type: 'COLLECTIVE', name: 'Sample', legalName: null }], say(() => [])).done[0].verdict === 'ok');
const crowd = screen(Array.from({ length: 120 }, (_, i) => person({ legalName: 'Person ' + i })), say((q) => (q.properties.name[0] === 'Person 77' ? [entry()] : [])));
check('many payees go in several requests', crowd.asked.length === 3 && crowd.done.length === 120 && crowd.done.filter((d) => d.sanctions_check === 'possible_match').map((d) => d.expense_id).join() === 'e77');
const long = screen([person()], say(() => Array.from({ length: 5 }, (_, i) => entry({ id: 'NK-' + i, caption: '&'.repeat(200), properties: { alias: Array.from({ length: 9 }, (_, n) => '&'.repeat(78) + n), birthDate: ['&'.repeat(80), '&'.repeat(79)], birthPlace: ['&'.repeat(80)] } }))));
check('long listed names fit into the blocks Slack takes', long.messages[0].blocks.every((b) => !b.text || b.text.text.length <= 3000), long.messages[0].blocks.map((b) => (b.text || { text: '' }).text.length));

// What Open Collective answers, and what goes on.
const fetching = JSON.parse(readFileSync(new URL('../n8n/payments-fetch.json', import.meta.url)));
const shape = (answer, before = []) => new Function('$input', '$', fetching.nodes.find((node) => node.name === 'Keep what the check needs').parameters.jsCode)(
  { first: () => ({ json: answer }) }, () => ({ all: () => before.map((json) => ({ decision: 'changes_requested', check_id: 'x', ...json })).map((json) => ({ json })) })).map((item) => item.json);
const stored = (id) => `https://opencollective.com/api/files/${id}`;
const node = (extra = {}) => ({ id: 'exp_7', legacyId: 7, type: 'RECEIPT', status: 'APPROVED', createdAt: '2026-12-10T00:00:00Z', onHold: false, description: 'Lunch', payee: { name: 'Secretpayee' },
  amountV2: { valueInCents: 4685, currency: 'EUR' }, account: { slug: 'sample', name: 'Sample Collective' },
  items: [{ incurredAt: '2026-12-10T00:00:00Z', url: stored('f1'), amountV2: { valueInCents: 4685, currency: 'EUR' } }],
  attachedFiles: [], invoiceFile: null, ...extra });
const answer = (...nodes) => ({ data: { expenses: { totalCount: nodes.length, nodes }, ready: { totalCount: nodes.length, nodes } } });
const unpaid = (extra) => shape({ data: { expenses: { totalCount: 1, nodes: [node(extra)] }, ready: { totalCount: 0, nodes: [] } } });
const throws = (value) => { try { shape(value); return ''; } catch (error) { return error.message; } };
const [shaped] = shape(answer(node({ attachedFiles: [{ url: stored('f1') }, { url: `${stored('f2')}?expenseId=x` }], invoiceFile: { url: stored('f3') } })));
check('every document is listed once', JSON.stringify([shaped.items[0].files, shaped.attached_files].flat().map((f) => f.id)) === '["f1","f2","f3"]', shaped);
const idOf = (extra) => shape(answer(node(extra)))[0].check_id;
check('an unchanged expense keeps its id, and an edited one gets a new one', idOf() === idOf({ description: 'x' })
  && new Set([idOf(), idOf({ amountV2: { valueInCents: 1, currency: 'EUR' } }), idOf({ attachedFiles: [{ url: stored('f9') }] })]).size === 3);
const again = (...before) => shape(answer(node()), before)[0].check_id;
check('an expense that comes back after a request for changes gets a new id each time', new Set([again({}), again({ expense_id: 'exp_7' }),
  again({ expense_id: 'exp_7' }, { expense_id: 'exp_7' })]).size === 3 && again({}) === idOf() && again({ expense_id: 'exp_8' }) === idOf());
check('invoices without any file are no broken token', shape(answer(node({ type: 'INVOICE', items: [{ ...node().items[0], url: null }] }))).length === 1);
check('no payee goes on', !JSON.stringify(shaped).includes('Secretpayee'), shaped);
check('a fetched expense that matches is ok', judged({ ...shaped, attached_files: [], readings: { f1: reading } }).verdict === 'ok', shaped);
const [foreign] = shape(answer(node({ items: [{ ...node().items[0], url: 'https://evil.example/api/files/f1' }] })));
check('a document kept elsewhere is never linked or read', !JSON.stringify(foreign).includes('evil') && judged({ ...foreign, readings: {} }).verdict === 'not_checked', foreign);
const poor = { inAccountCurrency: { valueInCents: 4685, currency: 'EUR' }, account: { ...node().account, stats: { balance: { valueInCents: 854, currency: 'EUR' } } } };
check('an expense without the money is reported and says so', unpaid(poor)[0].notes.join() === 'Not enough money: the Collective has 8.54 EUR, and this needs 46.85 EUR', unpaid(poor));
check('money is no fault of the documents', judged({ ...unpaid(poor)[0], readings: { f1: reading } }).verdict === 'ok'
  && message({ ...unpaid(poor)[0], readings: { f1: reading } }).includes('Not enough money'));
check('an expense on hold or without a tax form is reported and says so', unpaid({ onHold: true, requiredLegalDocuments: ['US_TAX_FORM'] })[0].notes.length === 2);
check('one that cannot be paid for another reason is reported too', unpaid()[0].notes.length === 1 && shape(answer(node()))[0].notes.length === 0);
const signed = (query) => shape(answer(node({ type: 'INVOICE', invoiceFile: { url: 'https://opencollective.com/api/files/abc?' + query } })))[0].check_id;
check('a new signature on the same file is no new version', signed('a=1') === signed('a=2'));
const base = idOf();
const skipped = { check_id: base, expense_id: 'exp_7', verdict: 'skipped', decision: null };
const poorAnswer = { data: { expenses: { totalCount: 1, nodes: [node()] }, ready: { totalCount: 0, nodes: [] } } };
const older = shape(answer(node()), [skipped])[0].check_id;
check('one approved before the start gets an id of its own once it can be paid', older !== base && older.startsWith(base + '.'), older);
check('and keeps that id once it has a message, so it is posted once', shape(answer(node()), [skipped, { ...skipped, check_id: older, verdict: 'ok' }])[0].check_id === older);
const edited = { attachedFiles: [{ url: stored('f9') }] };
const poorEdited = { data: { expenses: { totalCount: 1, nodes: [node(edited)] }, ready: { totalCount: 0, nodes: [] } } };
const told = { ...skipped, check_id: older, verdict: 'ok' };
check('while it cannot be paid it stays silent, edited or not', shape(poorAnswer, [skipped]).length === 0 && shape(poorEdited, [skipped]).length === 0);
check('an edited one gets its message once it can be paid', shape(answer(node(edited)), [skipped])[0].check_id === idOf(edited) + '.payable');
check('money that comes and goes changes no id once it has a message', shape(poorAnswer, [skipped, told])[0].check_id === older);
check('an edit after its message is checked again, payable or not', shape(poorEdited, [skipped, told])[0].check_id === idOf(edited) + '.payable');
check('one that already has a message under a plain id keeps it', shape(answer(node(edited)), [skipped, { ...told, check_id: idOf(edited) }])[0].check_id === idOf(edited));
const at = (day, id, extra = {}) => ({ check_id: id, expense_id: 'exp_7', verdict: 'ok', decision: null, checked_at: `2026-12-${day}T07:00:00Z`, ...extra });
const undone = (...rows) => shape(answer(node()), rows)[0].check_id;
const twice = [at('10', base), at('11', idOf(edited))];
check('an edit that was undone gets one new message', undone(...twice) === base + '.r2' && undone(...twice, at('12', base + '.r2')) === base + '.r2'
  && undone(...[...twice, at('12', base + '.r2')].reverse()) === base + '.r2', undone(...twice));
check('so does an older one', undone(skipped, at('10', older), at('11', idOf(edited) + '.payable')) === older + '.r2');
check('only one that never had a message counts as older', shape(answer(node()), [skipped])[0].older === true && shape(answer(node()), [skipped, told])[0].older === false && shape(answer(node()))[0].older === false);
check('rows without fields do no harm', undone({ check_id: null, expense_id: null, verdict: null }, { check_id: base, checked_at: null, verdict: 'ok', decision: null }) === base);
check('one that comes back after a request for changes gets one new id', shape(answer(node()), [skipped, { ...told, decision: 'changes_requested' }])[0].check_id === base + '.1.payable');
check('only an empty table makes the first run', shape(answer(node()))[0].first === true && shape(answer(node()), [{ expense_id: 'exp_8', decision: null }])[0].first === false);
check('a paid check does not count as a return', shape(answer(node()), [{ expense_id: 'exp_7', decision: 'paid' }])[0].check_id === shape(answer(node()))[0].check_id);
check('one that is not approved is left out', unpaid({ status: 'PENDING' }).every((e) => !e.check_id));
check('no expenses is no error', shape(answer(), [{ expense_id: 'exp_8' }]).length === 0)
check('a first look that finds nothing still counts as the first', JSON.stringify(shape(answer())) === '[{"first":true}]');
check('an error from Open Collective stops the run', throws({ errors: [{ message: 'nope' }], data: null }).includes('nope'));
check('a token that sees no documents stops the run', throws(answer(node({ items: [{ ...node().items[0], url: null }] }))).includes('scope'));
check('a list cut short stops the run', throws({ data: { expenses: { totalCount: 300, nodes: [node()] }, ready: { totalCount: 0, nodes: [] } } }).includes('Raise the limit'));
// What payments 2 does at which hour. 2026-12-28 is a Monday.
const gpu = JSON.parse(readFileSync(new URL('../n8n/payments-gpu-server.json', import.meta.url)));
const clock = (when) => {
  const date = new Date(when + 'Z');
  return { setZone: () => ({ weekday: date.getUTCDay() || 7, hour: date.getUTCHours(), minute: date.getUTCMinutes(), toISODate: () => when.slice(0, 10), toMillis: () => date.getTime() }) };
};
const ID = '11111111-1111-4111-8111-111111111111';
const step = (name, when, memory, items, nodes = {}) => new Function('$input', '$', '$env', '$now', '$getWorkflowStaticData', gpu.nodes.find((n) => n.name === name).parameters.jsCode)(
  { all: () => items.map((json) => ({ json })) }, (other) => ({ first: () => ({ json: nodes[other] }) }), { SCALEWAY_GPU_PROJECT_ID: ID, SCALEWAY_GPU_SECURITY_GROUP_ID: ID }, clock(when), () => memory).map((item) => item.json);
const decide = (when, memory, volumes = []) => step('Decide what the server needs', when, memory, [], { 'List the servers': { servers: [] }, 'List the disks': { volumes } }).map((s) => s.step).join();
check('a weekend takes no step at any hour', ['26', '27'].every((day) => [0, 6, 9, 10, 11].every((hour) => ['looked', 'other'].every((seen) =>
  decide(`2026-12-${day}T${String(hour).padStart(2, '0')}:20:00`, { [seen]: true, morning: `2026-12-${day}` }) === ''))));
check('a left-over disk goes on a weekend too, also before the first look', decide('2026-12-26T12:20:00', {}, [{ id: 'd', name: 'ose-payment-check', status: 'available' }]) === 'delete_disk');
check('a working day looks, starts, and gives up', [decide('2026-12-28T00:00:00', {}), decide('2026-12-28T06:00:00', { looked: true }), decide('2026-12-28T10:00:00', { looked: true, morning: '2026-12-28' })].join() === 'look,start,give_up');
const pile = [{ check_id: 'a.payable', older: true }, { check_id: 'b.payable', older: true }, { check_id: 'c.payable', older: false }, { check_id: 'd' }];
const tries = (when, memory, items, kind) => step('Note what this morning tries', when, memory, items, { 'Decide what the server needs': { step: kind } });
const kept = {};
check('noting a try changes nothing that goes on', tries('2026-12-28T06:00:00', kept, pile.slice(0, 1), 'start').length === 1 && tries('2026-12-28T10:00:00', kept, pile, 'give_up').length === 4);
const unread = (when, memory) => step('Say that nothing was read', when, memory, pile).map((e) => e.check_id).join();
check('at ten, only an older one that no try covered waits', unread('2026-12-28T10:00:00', kept) === 'a.payable,c.payable,d' && unread('2026-12-29T10:00:00', kept) === 'c.payable,d' && unread('2026-12-28T10:00:00', {}) === 'c.payable,d');
const taking = JSON.parse(readFileSync(new URL('../n8n/payments-readings.json', import.meta.url))).nodes.find((n) => n.name === 'Read the call').parameters.jsCode;
const called = (when, body) => new Function('$input', '$now', taking)({ first: () => ({ json: { headers: {}, body } }) }, clock(when))[0].json.finished;
check('a call on a weekend counts as finished, and on a working day only when it says so', called('2026-12-26T07:00:00', {}) && called('2026-12-27T07:00:00', {}) && !called('2026-12-28T07:00:00', {}) && called('2026-12-28T07:00:00', { finished: true }));
const sorting = JSON.parse(readFileSync(new URL('../n8n/payments-readings.json', import.meta.url))).nodes.find((n) => n.name === 'Sort what was read and what comes next').parameters.jsCode;
const sorted = (type) => new Function('$input', '$', sorting)({ all: () => [{ json: expense({ check_id: '7.ab', type }) }] },
  () => ({ first: () => ({ json: { readings: {}, seen: [] } }) }))[0].json;
check('the documents of a grant are never read, and it is still reported', sorted('GRANT').next.length === 0 && sorted('GRANT').ready.length === 1 && sorted('RECEIPT').next.length === 1);
const writes = fetching.nodes.filter((n) => /mutation/i.test(JSON.stringify(n.parameters)));
check('nothing writes to Open Collective', writes.length === 0, writes);
process.exit(failed ? 1 : 0);
