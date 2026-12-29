'use strict';
/**
 * generic_fill.js — drive ANY minutes template form from a generated fixture's
 * `ui` list + `common` block, using only visible labels as anchors.
 *
 * Fixture contract (see fixturegen.py):
 *   common: { minute_number, meeting_date, meeting_type, trust_formation_date, trustees_present[] }
 *   ui:     [ { label, kind: 'input'|'textarea'|'date'|'select'|'checkbox', value } ]
 *           select value may be {"pick":"first"} → resolved from the live DOM.
 *
 * Returns { filled: [{label, kind, value}], unresolved: [{label, reason}] } so the
 * spec can report COULD-NOT-RUN precisely when a control could not be driven.
 *
 * Local-only: this module never makes requests itself; it only drives the page
 * the (loopback-guarded) config opened.
 */
const { expect } = require(require.resolve('@playwright/test', { paths: [require('path').join(__dirname, '.deps')] }));

const COMMON_LABELS = new Set([
  'Minute Number', 'Meeting Date', 'Meeting Type', 'Trust Formation Date', 'Meeting Time',
  'Meeting Location', 'Trustees Present', 'Principal Place of Administration',
]);

/** Radix Select trigger following a visible label. */
function triggerByLabel(page, labelText) {
  const label = page.getByText(labelText, { exact: true }).first();
  return label.locator('xpath=following::*[contains(@role,"combobox")][1]');
}

async function resolveSelectOption(page, labelText, want) {
  const trigger = triggerByLabel(page, labelText);
  await trigger.scrollIntoViewIfNeeded();
  await trigger.click();
  const options = page.getByRole('option');
  await options.first().waitFor({ timeout: 5_000 });
  const texts = (await options.allInnerTexts()).map((t) => t.trim()).filter(Boolean);
  let chosen;
  const safePreference = (labelText, texts) => {
    const lab = labelText.toLowerCase();
    const prefer = [];
    if (/conflict|personal interest/.test(lab)) prefer.push(/none declared/i);
    if (/receiving the funds directly|paid directly/.test(lab)) prefer.push(/yes|directly/i);
    if (/charged to|characterization/.test(lab)) prefer.push(/income/i);
    if (/tax treatment/.test(lab)) prefer.push(/provisional/i);
    if (/decided/.test(lab)) prefer.push(/unanimous/i);
    if (/gender/.test(lab)) prefer.push(/man/i);
    if (/happened|departure/.test(lab)) prefer.push(/resigned/i);
    if (/successor trustee$/.test(lab)) prefer.push(/appointed and accepted/i);
    if (/how long|expected to last/.test(lab)) prefer.push(/permanent/i);
    if (/property and records/.test(lab)) prefer.push(/handed over/i);
    if (/accounting for/.test(lab)) prefer.push(/provided and accepted/i);
    if (/hems category/.test(lab)) prefer.push(/education/i);
    for (const p of prefer) {
      const hit = texts.find((t) => p.test(t));
      if (hit) return hit;
    }
    return undefined;
  };
  if (want && typeof want === 'string') {
    chosen = texts.find((t) => t.toLowerCase() === want.toLowerCase())
      || texts.find((t) => t.toLowerCase().includes(want.toLowerCase()));
  } else if (want && typeof want === 'object' && want.pick === 'first') {
    chosen = safePreference(labelText, texts)
      || texts.find((t) => !/^(no |none\b(?! declared)|not determined|—|-)/i.test(t)) || texts[0];
  }
  if (!chosen) {
    await page.keyboard.press('Escape');
    return { chosen: null, options: texts };
  }
  await page.getByRole('option', { name: chosen, exact: true }).click();
  await expect(trigger).toContainText(chosen);
  return { chosen, options: texts };
}

/**
 * Fill the whole form. Throws nothing for missing optional controls; returns
 * them in `unresolved` so the caller decides (COULD-NOT-RUN vs continue).
 */
async function fillGeneric(page, fixture) {
  const filled = [];
  const unresolved = [];
  const common = fixture.common || {};

  // Wait for trust-entity hydration to settle: the form auto-fills trustees,
  // formation date and minute number from the trust record after mount and
  // would overwrite anything typed before it lands.
  await page.waitForFunction(() => !document.body.innerText.includes('Loading trust data'), null, { timeout: 20_000 }).catch(() => {});
  await page.waitForTimeout(800);

  // ── template-specific controls FIRST ──
  for (const entry of fixture.ui || []) {
    const label = entry.label;
    if (COMMON_LABELS.has(label)) continue;
    const kind = entry.kind || 'input';
    const value = entry.value;
    try {
      if (kind === 'select') {
        const { chosen, options } = await resolveSelectOption(page, label, value);
        if (!chosen) { unresolved.push({ label, reason: `no selectable option (options: ${options.slice(0, 4).join(' | ')})` }); continue; }
        filled.push({ label, kind, value: chosen, options });
        continue;
      }
      if (kind === 'checkbox') {
        const lab = page.locator('label', { hasText: label }).first();
        const box = lab.locator('[role="checkbox"]').first();
        if (!(await box.count())) { unresolved.push({ label, reason: 'checkbox not found' }); continue; }
        const want = value ? 'checked' : 'unchecked';
        if ((await box.getAttribute('data-state')) !== want) await box.click();
        filled.push({ label, kind, value: !!value });
        continue;
      }
      const text = page.getByText(label, { exact: true }).first();
      if (!(await text.count())) { unresolved.push({ label, reason: 'label not found' }); continue; }
      const control = kind === 'textarea'
        ? text.locator('xpath=following::textarea[1]')
        : text.locator('xpath=following::input[1]');
      if (!(await control.count())) { unresolved.push({ label, reason: `${kind} control not found after label` }); continue; }
      await control.scrollIntoViewIfNeeded();
      await control.fill(String(value));
      const got = await control.inputValue();
      // Currency inputs may re-mask ("47123" -> "$47,123"); compare digits.
      const ok = got === String(value) || got.replace(/[^0-9]/g, '') === String(value).replace(/[^0-9]/g, '');
      if (!ok) { unresolved.push({ label, reason: `value not accepted (sent ${JSON.stringify(value)}, field shows ${JSON.stringify(got)})` }); continue; }
      filled.push({ label, kind, value: String(value) });
    } catch (e) {
      unresolved.push({ label, reason: `exception: ${String(e.message || e).split('\n')[0].slice(0, 160)}` });
    }
  }

  // ── explicit checkboxes (e.g. solvency confirmation) ──
  for (const cb of fixture.checkboxes || []) {
    const lab = page.locator('label', { hasText: new RegExp(cb.label, 'i') }).first();
    const box = lab.locator('[role="checkbox"]').first();
    if (!(await box.count())) { unresolved.push({ label: cb.label, reason: 'checkbox not found' }); continue; }
    const want = cb.checked ? 'checked' : 'unchecked';
    if ((await box.getAttribute('data-state')) !== want) await box.click();
    if ((await box.getAttribute('data-state')) !== want) { unresolved.push({ label: cb.label, reason: `checkbox state ${await box.getAttribute('data-state')} != ${want}` }); continue; }
    filled.push({ label: cb.label, kind: 'checkbox', value: !!cb.checked });
  }

  // ── item rows (repeatable "Add …" blocks addressed by placeholder) ──
  for (const group of fixture.rows || []) {
    for (let i = 0; i < group.items.length; i += 1) {
      if (i > 0) {
        const add = page.getByRole('button', { name: new RegExp(group.add_button, 'i') });
        if (!(await add.count())) { unresolved.push({ label: `rows:${group.add_button}`, reason: 'add-row button not found' }); break; }
        await add.first().click();
      }
      for (const col of group.fields) {
        const ctl = page.getByPlaceholder(col.placeholder, { exact: true }).nth(i);
        if (!(await ctl.count())) { unresolved.push({ label: `rows:${col.placeholder}`, reason: 'row input not found' }); continue; }
        await ctl.fill(String(group.items[i][col.key]));
        const got = await ctl.inputValue();
        if (got !== String(group.items[i][col.key]) && got.replace(/[^0-9]/g, '') !== String(group.items[i][col.key]).replace(/[^0-9]/g, '')) {
          unresolved.push({ label: `rows:${col.placeholder}`, reason: `row value not accepted (${JSON.stringify(got)})` });
          continue;
        }
        filled.push({ label: `${col.placeholder}[${i + 1}]`, kind: 'row', value: String(group.items[i][col.key]) });
      }
    }
  }

  // ── common header LAST (after hydration has settled) ──
  const header = [
    ['Minute Number', common.minute_number, 'input'],
    ['Meeting Date', common.meeting_date, 'date'],
    ['Trust Formation Date', common.trust_formation_date, 'date'],
  ];
  for (const [lab, val, kind] of header) {
    if (!val) continue;
    const l = page.getByText(lab, { exact: true }).first();
    if (!(await l.count())) { unresolved.push({ label: lab, reason: 'header label not found' }); continue; }
    const ctl = l.locator('xpath=following::input[1]');
    await ctl.fill(String(val));
    const got = await ctl.inputValue();
    if (got !== String(val)) { unresolved.push({ label: lab, reason: `header value not accepted (${JSON.stringify(got)})` }); continue; }
    filled.push({ label: lab, kind, value: String(val) });
  }
  if (common.meeting_type) {
    const label = { unanimous_written_consent: 'Unanimous Written Consent', meeting: 'At a meeting of the trustees' }[common.meeting_type];
    const mt = page.getByText('Meeting Type', { exact: true }).first();
    if (label && (await mt.count())) {
      const { chosen } = await resolveSelectOption(page, 'Meeting Type', label);
      if (chosen) filled.push({ label: 'Meeting Type', kind: 'select', value: chosen });
      else unresolved.push({ label: 'Meeting Type', reason: 'could not select meeting type' });
    }
  }
  if (Array.isArray(common.trustees_present)) {
    for (let i = 0; i < common.trustees_present.length; i += 1) {
      if (i > 0) {
        const add = page.getByRole('button', { name: /^add trustee$/i });
        if (await add.count()) await add.first().click(); else unresolved.push({ label: `Trustee ${i + 1} name`, reason: 'Add Trustee button not found' });
      }
      const input = page.getByLabel(`Trustee ${i + 1} name`).first();
      if (!(await input.count())) { unresolved.push({ label: `Trustee ${i + 1} name`, reason: 'trustee input not found' }); continue; }
      await input.fill(common.trustees_present[i]);
      const got = await input.inputValue();
      if (got !== common.trustees_present[i]) { unresolved.push({ label: `Trustee ${i + 1} name`, reason: `value not retained (${JSON.stringify(got)})` }); continue; }
      filled.push({ label: `Trustee ${i + 1} name`, kind: 'input', value: common.trustees_present[i] });
    }
  }
  return { filled, unresolved };
}

module.exports = { fillGeneric, resolveSelectOption, triggerByLabel };
