/**
 * Spec: distribution_to_beneficiaries — rendered-output assertions.
 *
 * Asserts on what the browser actually rendered (the preview textarea, the same
 * text the PDF endpoint prints), covering the three defect classes that shipped
 * from manual review:
 *   1. wrong branch of a conditional  -> trust type label must match the fixture
 *      (a revocable trust labeled "Private Irrevocable Trust")
 *   2. unset field renders blank      -> no required field may render as an empty
 *      value, None, [] or undefined
 *   3. format inconsistency            -> no raw ISO yyyy-MM-dd dates in prose
 *
 * Required-fact assertions are derived from the council spec JSON
 * (Kit/life/brands/TrustOffice/specs/distribution_to_beneficiaries.json), not
 * hand-copied, so a spec change moves the test.
 */
const { test, expect } = require('../harness');
const fs = require('fs');
const path = require('path');

const REPO_ROOT = path.resolve(__dirname, '..', '..', '..');            // .../TrustOfficeApp
// Council specs live in the brand folder: .../TrustOffice/specs/<template>.json
const SPECS_DIR = process.env.MINUTES_E2E_SPECS_DIR
  || path.resolve(REPO_ROOT, '..', '..', 'specs');
const SPEC_PATH = path.join(SPECS_DIR, 'distribution_to_beneficiaries.json');
const FIXTURE_PATH = path.join(__dirname, '..', 'fixtures', 'distribution_to_beneficiaries.json');

const spec = JSON.parse(fs.readFileSync(SPEC_PATH, 'utf8'));
const fixture = JSON.parse(fs.readFileSync(FIXTURE_PATH, 'utf8'));

/** Facts the council marked mandatory — these MUST be reflected in the record. */
const mandatoryFacts = spec.required_facts.filter((f) => f.mandatory);

// ISO yyyy-MM-dd anywhere in prose (exempt: the form-only "Date of Action" is
// already humanised by the backend; nothing in the rendered record should be ISO).
const ISO_DATE_RE = /\b\d{4}-\d{2}-\d{2}\b/;

test.describe('minutes template: distribution_to_beneficiaries', () => {
  test('renders every required fact, the correct trust-type label, and no blanks or ISO dates', async ({ minutesHarness }) => {
    const rendered = await minutesHarness.renderFromFixture(
      fixture.template_type,
      fixture,
      (h, f) => h.fillDistributionToBeneficiaries(f),
    );
    // Whitespace-collapsed copy: the preview wraps prose, so substring/regex
    // content assertions must run against the collapsed text (a fact that is
    // present but line-wrapped is not a defect).
    const flat = rendered.replace(/\s+/g, ' ');

    // Print the full rendered text so a human can eyeball it in the run log.
    console.log('\n===== RENDERED DOCUMENT (distribution_to_beneficiaries) =====\n');
    console.log(rendered);
    console.log('\n===== END RENDERED DOCUMENT =====\n');
    const saved = minutesHarness.saveRendered(rendered, 'distribution_to_beneficiaries.txt');
    console.log(`[minutes-e2e] rendered text saved to ${saved}`);

    // ── Structural: it's a real record, not an error placeholder ──────────
    expect(rendered.length).toBeGreaterThan(400);
    expect(rendered).not.toMatch(/GENERATION ERROR|Traceback|Internal Server Error/i);
    expect(rendered).toMatch(/^TRUST MINUTES\n/);
    expect(flat).toContain('Resolution: Distribution of Trust Proceeds');

    // ── 1. Trust type label — the exact class of bug that shipped ─────────
    // The seeded trust is REVOCABLE. A conditional that picks the wrong branch
    // renders "Private Irrevocable Trust" — materially wrong on a signed record.
    expect(rendered, 'revocable trust must be labeled revocable').toContain(
      fixture.expected_trust_descriptor,
    );
    expect(
      rendered,
      'a revocable trust must never be labeled irrevocable',
    ).not.toContain(fixture.forbidden_trust_descriptor);
    expect(flat).toContain(`Trust Name: ${fixture.expected_text.trust_name}`);

    // ── Minute number: the user-entered value must survive to the record ──
    // (The manual pass found an empty "Minute Number:" — a blank required field
    // that still looked like an executable document.)
    expect(flat).toContain(fixture.expected_text.minute_number_line);
    expect(rendered).not.toMatch(/Minute Number:\s*\n/);

    // ── 2. Required facts from the council spec render, none blank ─────────
    // Each mandatory fact must leave a trace in the record, drawn from the fixture.
    const E = fixture.expected_text;
    const factTraces = {
      decision_method: 'signed a unanimous written consent, which is the action of the Trustees taken without a meeting',
      meeting_date: E.decision_date_human,
      // Names render as one bullet per trustee ("• Name, Trustee"); verified individually below.
      trustees_present: `${fixture.trustees_present[0]}, Trustee`,
      distribution_total: E.total,
      distribution_items: E.beneficiaries[0],
      distribution_date: E.payment_due_human,
      funding_source: E.funding_source,
      available_balance_at: E.balance_confirmed_human,
      post_distribution_solvent: E.solvency,
      recipient_is_payee: E.direct_payee,
      distribution_characterization: E.accounting,
      tax_status: E.tax_separation,
      conflict_determination: E.conflict,
      distribution_purpose: E.findings_fragment,
    };
    for (const fact of mandatoryFacts) {
      const trace = factTraces[fact.field];
      expect(trace, `spec fact "${fact.field}" has no fixture trace mapped`).toBeTruthy();
      expect(
        flat,
        `mandatory spec fact "${fact.field}" (${fact.label}) is not reflected in the record`,
      ).toContain(trace);
    }
    // Both trustees must be named individually in TRUSTEES ACTING.
    for (const name of fixture.trustees_present) {
      expect(flat).toContain(`${name}, Trustee`);
    }
    // Allocation schedule: every beneficiary + amount, and the reconciliation.
    for (let i = 0; i < E.beneficiaries.length; i += 1) {
      expect(flat).toContain(E.beneficiaries[i]);
      expect(flat).toContain(E.amounts[i]);
    }
    expect(flat).toContain(E.reconciles);

    // ── 3. No blank / None / [] / undefined leaks in the record ──────────
    // Scan line by line so a failure reports the offending line, not a blob.
    const lines = rendered.split('\n');
    const offenders = [];
    // A "Label:" with nothing after it is only a BLANK FIELD if the next
    // non-empty line is not indented content / a bullet introducing that value
    // (prose like "…named below:" legitimately introduces the allocation list).
    const nextNonEmpty = (from) => {
      for (let j = from + 1; j < lines.length; j += 1) if (lines[j].trim()) return lines[j];
      return '';
    };
    lines.forEach((line, idx) => {
      // Skip the box-drawing separators and intentionally empty lines.
      if (!line.trim() || line.startsWith('═')) return;
      if (/[A-Za-z][A-Za-z ]+:\s*$/.test(line) && !/^STATUS$/.test(line.trim())) {
        const next = nextNonEmpty(idx);
        const introducesValue = /^\s{2,}/.test(next) || /^[•\-]/.test(next.trim());
        if (!introducesValue) {
          offenders.push(`L${idx + 1}: blank value after label -> ${JSON.stringify(line)}`);
        }
      }
      // Null-ish tokens. Exempt prose words that merely CONTAIN the token
      // (e.g. "THEREFORE"); only a standalone token is a blank-field leak.
      const stripped = line.replace(/[A-Za-z]+/g, (w) => (/^(none|undefined|null|nan)$/i.test(w) ? w : ''));
      if (/\b(None|undefined|null|NaN)\b/.test(stripped) || /\[\]|\{\}/.test(line)) {
        offenders.push(`L${idx + 1}: null-ish token -> ${JSON.stringify(line)}`);
      }
      if (/\$\s*(?:\.00|_)/.test(line)) {
        offenders.push(`L${idx + 1}: empty currency amount -> ${JSON.stringify(line)}`);
      }
    });
    expect(offenders, 'blank/null required fields rendered').toEqual([]);

    // ── 4. No raw ISO dates in prose (format inconsistency) ────────────────
    const isoLines = lines
      .map((line, idx) => ({ line, idx }))
      .filter(({ line }) => ISO_DATE_RE.test(line));
    expect(
      isoLines.map((l) => `L${l.idx + 1}: ${l.line}`),
      'raw ISO yyyy-MM-dd date leaked into rendered prose',
    ).toEqual([]);
    // And the humanised forms are what actually rendered.
    expect(flat).toContain(E.decision_date_human);
    expect(flat).toContain(E.payment_due_human);
    expect(flat).toContain(E.balance_confirmed_human);

    // ── Banned output per spec.banned_in_output ───────────────────────────
    for (const banned of fixture.banned_text) {
      expect(flat, `banned phrase present: ${banned}`).not.toContain(banned);
    }
    // Spec bans "any assertion of receipt or payment completion".
    expect(flat).not.toMatch(/payment (has|was) (been )?(made|received|completed)\./i);
    expect(flat).toContain(E.status_not_paid);
    // Spec bans "any claim the record is legal advice or legally sufficient".
    expect(flat).not.toMatch(/legal(ly)? (advice|sufficient)/i);
  });
});
