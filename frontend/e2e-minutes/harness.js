/**
 * Minutes-template browser harness — reusable fixture + helpers.
 *
 * Flow implemented (mirrors what a human does by hand today):
 *   1. Log in through the real /login form (local-only test account).
 *   2. Navigate to /minutes/template/<template_type>.
 *   3. Fill the form from a JSON fixture (fixture keys = template field names).
 *   4. Click "Generate Preview" — which POSTs to the action layer
 *      (POST /api/actions/generate-minutes, falling back to POST /api/minutes-templates).
 *   5. Read the rendered document out of the preview textarea.
 *
 * Credentials are NEVER stored in this directory. The local test password is
 * read at runtime from the backend seed script that defines the account
 * (backend/scripts/gate4_seed_local.py) and injected via a Playwright worker
 * fixture. Nothing here prints it.
 */
const path = require('path');

// Playwright is installed OUTSIDE frontend/node_modules (in e2e-minutes/.deps/)
// so installing it can never re-resolve — and break — the frontend's own tree.
// Installing @playwright/test into frontend/ directly upgraded @radix-ui packages
// and broke `npm test` (40 suites). Resolve the isolated copy explicitly.
const PW_ROOT = path.join(__dirname, '.deps');
const { test: base, expect } = require(require.resolve('@playwright/test', { paths: [PW_ROOT] }));
const fs = require('fs');

const API_URL = process.env.MINUTES_E2E_API_URL || 'http://127.0.0.1:8010';
const BASE_URL = process.env.MINUTES_E2E_BASE_URL || 'http://localhost:3000';

// Repo layout relative to this file: frontend/e2e-minutes/ -> repo root
const REPO_ROOT = path.resolve(__dirname, '..', '..');
const SEED_SCRIPT = path.join(REPO_ROOT, 'backend', 'scripts', 'gate4_seed_local.py');

// Local-only test account (email is not a secret; password is read at runtime).
const TEST_EMAIL = 'jeff@socialize.video';

/** Pull the PASSWORD constant out of the seed script without logging it. */
function readSeedPassword() {
  const src = fs.readFileSync(SEED_SCRIPT, 'utf8');
  const m = src.match(/^PASSWORD\s*=\s*["']([^"']+)["']/m);
  if (!m) {
    throw new Error(
      `[minutes-e2e] could not locate PASSWORD in ${SEED_SCRIPT}. ` +
      'Seed the local account (see README.md) and retry.',
    );
  }
  return m[1];
}

/** Loopback guard for the API (config guards baseURL; this covers API_URL). */
function assertLoopback(url) {
  const host = new URL(url).hostname;
  if (!['localhost', '127.0.0.1', '::1', '[::1]'].includes(host)) {
    throw new Error(`[minutes-e2e] REFUSING non-loopback API url: ${url}`);
  }
}
assertLoopback(API_URL);

/**
 * Extended test: exposes `minutesHarness` with login / fill / generate helpers.
 */
const test = base.extend({
  minutesHarness: async ({ page }, use) => {
    const password = readSeedPassword();
    const harness = new MinutesHarness(page, password);
    await use(harness);
  },
});

class MinutesHarness {
  constructor(page, password) {
    this.page = page;
    this.password = password;
    this.email = TEST_EMAIL;
  }

  /** Log in through the real UI form. Asserts we land authenticated. */
  async login() {
    const page = this.page;
    await page.goto('/login');
    await expect(page.getByTestId('email-input')).toBeVisible();
    await page.getByTestId('email-input').fill(this.email);
    await page.getByTestId('password-input').fill(this.password);
    await page.getByTestId('login-submit-btn').click();
    // AuthContext stores the token then routes to /dashboard (or /onboarding).
    await expect(page).toHaveURL(/\/(dashboard|onboarding|minutes)/, { timeout: 30_000 });
    await expect
      .poll(async () => page.evaluate(() => localStorage.getItem('auth_token')), { timeout: 15_000 })
      .toBeTruthy();
  }

  /** Open the form page for a template type. */
  async openTemplate(templateType) {
    await this.page.goto(`/minutes/template/${templateType}`);
    await expect(this.page.getByRole('button', { name: /generate preview/i })).toBeVisible({
      timeout: 60_000,
    });
  }

  /**
   * Fill an <input> that sits next to a visible label. The form's <Label> has no
   * htmlFor, so we find the label by text and take the input within its wrapper.
   * `opts.currency` accepts a $-masked value (the input re-renders as "$50,000")
   * and compares on the digits only.
   */
  async fillByLabel(labelText, value, opts = {}) {
    const input = this.inputByLabel(labelText);
    await input.fill(String(value));
    if (opts.currency) {
      await expect(input, `${labelText} did not accept the amount`).toHaveValue(
        /\$?[\d,]+/,
      );
      const digits = (await input.inputValue()).replace(/[^\d]/g, '');
      expect(digits, `${labelText} amount mismatch`).toBe(String(value).replace(/[^\d]/g, ''));
      return;
    }
    // Controlled inputs: confirm React accepted the value.
    await expect(input).toHaveValue(String(value));
  }

  inputByLabel(labelText) {
    const label = this.page.getByText(labelText, { exact: true }).first();
    return label.locator('xpath=following::input[1]');
  }

  /** Fill a <textarea> next to a visible label. */
  async fillTextareaByLabel(labelText, value) {
    const label = this.page.getByText(labelText, { exact: true }).first();
    const area = label.locator('xpath=following::textarea[1]');
    await area.fill(String(value));
    await expect(area).toHaveValue(String(value));
  }

  /** Choose a Radix <Select> by the trigger that follows a visible label. */
  async selectByLabel(labelText, optionText) {
    const label = this.page.getByText(labelText, { exact: true }).first();
    const trigger = label.locator('xpath=following::button[contains(@role,"combobox")][1]');
    await trigger.click();
    const option = this.page.getByRole('option', { name: optionText, exact: true });
    await option.waitFor();
    await option.click();
    await expect(trigger).toContainText(optionText);
  }

  /** Check/uncheck the Radix checkbox whose <label> contains the given text. */
  async setCheckboxByLabel(labelText, checked) {
    const label = this.page.locator('label', { hasText: labelText }).first();
    const box = label.locator('[role="checkbox"]').first();
    const want = checked ? 'checked' : 'unchecked';
    await expect(box).toBeVisible();
    if ((await box.getAttribute('data-state')) !== want) {
      await box.click();
    }
    await expect(box).toHaveAttribute('data-state', want);
  }

  /** Set a date input (type=date) next to a visible label. ISO yyyy-MM-dd. */
  async fillDateByLabel(labelText, isoDate) {
    await this.fillByLabel(labelText, isoDate);
  }

  /**
   * Fill the distribution_to_beneficiaries form from a fixture object whose keys
   * are the template field names (see fixtures/distribution_to_beneficiaries.json).
   */
  async fillDistributionToBeneficiaries(fixture) {
    const f = fixture;
    await this.fillByLabel('Minute Number', f.minute_number ?? '');
    await this.fillDateByLabel('Meeting Date', f.meeting_date);
    await this.selectByLabel('Meeting Type', 'Unanimous Written Consent');
    await this.fillDateByLabel('Trust Formation Date', f.trust_formation_date);

    // Trustees acting — form starts with one empty row; add rows as needed.
    for (let i = 0; i < f.trustees_present.length; i += 1) {
      if (i > 0) {
        await this.page.getByRole('button', { name: /^add trustee$/i }).click();
      }
      const input = this.page.getByLabel(`Trustee ${i + 1} name`);
      await input.fill(f.trustees_present[i]);
      await expect(input).toHaveValue(f.trustees_present[i]);
    }

    await this.fillByLabel('Total Distribution Amount ($)', f.distribution_total, { currency: true });
    await this.fillDateByLabel('Payment Due By', f.distribution_date);

    for (let i = 0; i < f.distribution_items.length; i += 1) {
      if (i > 0) {
        await this.page.getByRole('button', { name: /^add beneficiary$/i }).first().click();
        await expect(this.page.getByPlaceholder('Beneficiary name')).toHaveCount(i + 1);
      }
      const item = f.distribution_items[i];
      const nameInput = this.page.getByPlaceholder('Beneficiary name').nth(i);
      await nameInput.fill(item.beneficiary_name);
      await expect(nameInput).toHaveValue(item.beneficiary_name);
      const amountInput = this.page.getByPlaceholder('$0').nth(i);
      await amountInput.fill(String(item.amount));
      await expect(amountInput).toHaveValue(/\$?[\d,]+/);
      expect((await amountInput.inputValue()).replace(/[^\d]/g, '')).toBe(String(item.amount));
      const pctInput = this.page.getByPlaceholder('%').nth(i);
      await pctInput.fill(String(item.percentage));
      await expect(pctInput).toHaveValue(String(item.percentage));
    }

    await this.fillTextareaByLabel('Why this distribution, in this amount', f.distribution_purpose);
    await this.fillByLabel('Source of Funds', f.funding_source);
    await this.fillDateByLabel('Available Balance Confirmed On', f.available_balance_at);
    await this.setCheckboxByLabel(
      'I confirm the trust can make this distribution and still meet its remaining obligations.',
      f.post_distribution_solvent === true,
    );

    await this.selectByLabel('Is the beneficiary receiving the funds directly?', f.recipient_is_payee_label);
    if (f.payee_name) {
      // Two inputs share the "Who Receives the Funds" heading context; the
      // conditional one is the one inside the "Who Receives the Funds" card.
      await this.fillByLabel('Who Receives the Funds', f.payee_name);
      await this.fillByLabel('Basis of That Authority', f.payee_authority);
    }

    await this.selectByLabel('Charged To (fiduciary accounting)', f.distribution_characterization_label);
    await this.selectByLabel('Tax Treatment Status', f.tax_status_label);
    await this.selectByLabel('Any trustee with a personal interest in this distribution?', f.conflict_determination_label);
  }

  /**
   * bank_account_authorization. Labels are read off the template's OWN form card
   * (FormSections1.js "Bank Account Details"), not the initial_trustee_meeting
   * card that also renders on this page. That distinction matters: the other
   * card labels its field "Bank Name", this one says "Bank/Institution Name",
   * and getByText(...).first() resolves to whichever appears first in the DOM —
   * which is how the first version of this fill timed out on a field that was
   * on screen the whole time.
   *
   * Account Type and Signature Requirement are Radix selects; Authorized Signers
   * is a repeating list of placeholder-only inputs, so neither can go through
   * inputByLabel. This form has no Effective Date field — that belongs to the
   * trust-amendment card — so the document's stated absence is the real output.
   */
  async fillBankAccountAuthorization(fixture) {
    const f = fixture;
    await this.fillByLabel('Minute Number', f.minute_number ?? '');
    await this.fillDateByLabel('Meeting Date', f.meeting_date);
    await this.selectByLabel('Meeting Type', 'Unanimous Written Consent');

    // Trustees acting — repeating rows, same pattern as distribution.
    for (let i = 0; i < f.trustees_present.length; i += 1) {
      if (i > 0) {
        await this.page.getByRole('button', { name: /^add trustee$/i }).click();
      }
      const input = this.page.getByLabel(`Trustee ${i + 1} name`);
      await input.fill(f.trustees_present[i]);
      await expect(input).toHaveValue(f.trustees_present[i]);
    }

    // Bank Account Details card.
    await this.fillByLabel('Bank/Institution Name', f.bank_name);
    await this.fillByLabel('Account Number (last 4)', f.account_number);
    await this.selectByLabel('Account Type', f.account_type_label);
    await this.fillByLabel('Purpose', f.purpose);
    await this.selectByLabel('Signature Requirement', f.signature_requirement_label);
    await this.fillByLabel('Initial Deposit ($)', f.initial_deposit, { currency: true });

    // Authorized Signers is PRE-FILLED from the trust's trustees
    // (useTrustEntityData.js:48 sets authorized_signers from the trust entity),
    // so the rows already exist — clicking "Add Signer" first is what produced a
    // third row and failed the count. Fill what is there; only add when the
    // fixture names MORE signers than the form seeded. The placeholder
    // "Trustee name" is also used by the Trustees-acting rows, so every lookup
    // is scoped to this card.
    const bankCard = this.page
      .locator('div.card-trust')
      .filter({ hasText: 'Bank Account Details' })
      .first();
    const signerRow = bankCard.getByPlaceholder('Trustee name');
    const seeded = await signerRow.count();
    for (let i = seeded; i < f.authorized_signers.length; i += 1) {
      await bankCard.getByRole('button', { name: /^add signer$/i }).click();
      await expect(signerRow).toHaveCount(i + 1);
    }
    for (let i = 0; i < f.authorized_signers.length; i += 1) {
      const input = signerRow.nth(i);
      await input.fill(f.authorized_signers[i]);
      await expect(input).toHaveValue(f.authorized_signers[i]);
    }
  }

  /** Click Generate Preview and wait for the preview textarea to be populated. */
  async generate() {
    const btn = this.page.getByRole('button', { name: /generate preview/i });
    await btn.scrollIntoViewIfNeeded();
    await btn.click();
    const area = this.page.getByTestId('generated-document');
    await expect(area).toBeVisible({ timeout: 90_000 });
    await expect
      .poll(async () => (await area.inputValue()).trim().length, { timeout: 90_000 })
      .toBeGreaterThan(200);
    return (await area.inputValue()).trim();
  }

  /** Full journey: login, open, fill, generate. Returns rendered text. */
  async renderFromFixture(templateType, fixture, fillFn) {
    await this.login();
    await this.openTemplate(templateType);
    await fillFn(this, fixture);
    return this.generate();
  }

  /** Persist rendered text for human eyeballing (never contains credentials). */
  saveRendered(text, fileName) {
    const outDir = path.join(__dirname, 'rendered');
    fs.mkdirSync(outDir, { recursive: true });
    const out = path.join(outDir, fileName);
    fs.writeFileSync(out, text, 'utf8');
    return out;
  }
}

module.exports = { test, expect, MinutesHarness, API_URL, BASE_URL, TEST_EMAIL, REPO_ROOT };
