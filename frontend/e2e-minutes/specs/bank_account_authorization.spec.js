/**
 * Spec: bank_account_authorization — rendered-output assertions (gate 4 / gate 6).
 *
 * This is the resolution a bank opens an account from, so the assertions here are
 * about what a teller would read, not about internal consistency:
 *   - the account title must name the trust's OWN form of words (a revocable
 *     trust labeled Irrevocable is a materially false statement in the line the
 *     account is opened on);
 *   - the signatories must be the people the trustee chose;
 *   - nothing may render as a bracket slot, a blank, or a raw ISO date;
 *   - the signing rule must be the one recorded, never a default.
 */
const { test, expect } = require('../harness');
const fs = require('fs');
const path = require('path');

const REPO_ROOT = path.resolve(__dirname, '..', '..', '..');
const SPECS_DIR = process.env.MINUTES_E2E_SPECS_DIR
  || path.resolve(REPO_ROOT, '..', '..', 'specs');

const TEMPLATE = 'bank_account_authorization';
const SPEC_PATH = path.join(SPECS_DIR, `${TEMPLATE}.json`);
const FIXTURE_PATH = path.join(__dirname, '..', 'fixtures', `${TEMPLATE}.json`);

const spec = JSON.parse(fs.readFileSync(SPEC_PATH, 'utf8'));
const fixture = JSON.parse(fs.readFileSync(FIXTURE_PATH, 'utf8'));

const mandatoryFacts = spec.required_facts.filter((f) => f.mandatory);
const ISO_DATE_RE = /\b\d{4}-\d{2}-\d{2}\b/;

test.describe(`minutes template: ${TEMPLATE}`, () => {
  test('renders the bank resolution with a truthful title, real signatories and no slots', async ({ minutesHarness }) => {
    const rendered = await minutesHarness.renderFromFixture(
      TEMPLATE,
      fixture,
      (h, f) => h.fillBankAccountAuthorization(f),
    );
    const flat = rendered.replace(/\s+/g, ' ');

    console.log(`\n===== RENDERED DOCUMENT (${TEMPLATE}) =====\n`);
    console.log(rendered);
    console.log('\n===== END RENDERED DOCUMENT =====\n');
    const saved = minutesHarness.saveRendered(rendered, `${TEMPLATE}.txt`);
    console.log(`[minutes-e2e] rendered text saved to ${saved}`);

    // ── Structural: a real record, not an error placeholder ───────────────
    expect(rendered.length).toBeGreaterThan(400);
    expect(rendered).not.toMatch(/GENERATION ERROR|Traceback|Internal Server Error/i);
    expect(flat).toContain('Resolution 1: Authorization to Open Bank Account');

    // ── The account title — the line the bank opens the account on ────────
    // The seeded trust is REVOCABLE. A conditional picking the wrong branch
    // renders "Private Irrevocable Trust", which is materially false here.
    expect(rendered, 'revocable trust must be labeled revocable').toContain(
      fixture.expected_trust_descriptor,
    );
    expect(rendered, 'a revocable trust must never be labeled irrevocable').not.toContain(
      fixture.forbidden_trust_descriptor,
    );
    expect(flat).toContain(fixture.expected_text.account_title);

    // ── The operative sentence names the real institution and type ────────
    expect(flat).toContain(`at ${fixture.expected_text.bank_name}`);
    expect(flat).toContain(fixture.expected_text.account_type_phrase);

    // ── Every mandatory spec fact leaves a trace ──────────────────────────
    const E = fixture.expected_text;
    const factTraces = {
      bank_name: E.bank_name,
      account_type: E.account_type_phrase,
      authorized_signers: `${fixture.authorized_signers[0]}, Trustee`,
    };
    for (const fact of mandatoryFacts) {
      const trace = factTraces[fact.field];
      expect(trace, `spec fact "${fact.field}" has no fixture trace mapped`).toBeTruthy();
      expect(flat, `mandatory spec fact "${fact.field}" (${fact.label}) not reflected`).toContain(trace);
    }
    for (const name of fixture.authorized_signers) {
      expect(flat).toContain(`${name}, Trustee`);
    }

    // ── The recorded signing rule, not a default ──────────────────────────
    expect(flat).toContain(E.signature_authority);

    // ── Recorded optional facts render as recorded ────────────────────────
    expect(flat).toContain(E.initial_deposit);
    expect(flat).toContain(E.purpose);

    // This form has no Effective Date field, so the ONLY correct output is a
    // stated absence — never an invented date, and never a bracket slot.
    expect(flat, 'effective date absence must be stated').toContain(E.effective_date_absence);

    // ── It says what it is not ───────────────────────────────────────────
    expect(flat).toContain(E.record_limits);
    expect(flat.toLowerCase()).toContain(E.record_limit_finding);

    // ── No bracket slots, blanks, null-ish tokens, or ISO dates ───────────
    for (const banned of fixture.banned_text) {
      expect(flat, `banned phrase present: ${banned}`).not.toContain(banned);
    }
    // The only brackets permitted are honest stated-absence markers.
    const brackets = flat.match(/\[[^\]]*\]/g) || [];
    const allowed = /^\[Not recorded \(/;
    for (const b of brackets) {
      expect(allowed.test(b), `unexpected bracket in output: ${b}`).toBe(true);
    }
    expect(flat).not.toMatch(/\b(None|undefined|null|NaN)\b/);
    expect(flat).not.toMatch(/\$[,\s]*$/);

    const isoLines = rendered.split('\n').filter((l) => ISO_DATE_RE.test(l));
    expect(isoLines, 'raw ISO date leaked into rendered prose').toEqual([]);

    // ── No claim about an instrument this template never read ─────────────
    expect(flat).not.toMatch(/Indenture authorizes/i);
    expect(flat).not.toMatch(/legally sufficient|legal advice/i);
  });
});
