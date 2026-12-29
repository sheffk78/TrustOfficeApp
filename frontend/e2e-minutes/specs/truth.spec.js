'use strict';
/**
 * truth.spec.js — ONE generic spec that proves ANY minutes template.
 *
 * Selected by env (never by file name, so adding templates needs no new spec):
 *   MATRIX_TEMPLATE=distribution_to_beneficiaries  → single
 *   MATRIX_TEMPLATES=a,b,c                          → list
 *   (unset)                                         → the default smoke set
 *
 * For each template: load fixture (handwritten override > generated), fill the
 * real form by visible labels, generate, save rendered/<id>.txt, run the
 * template-agnostic truth assertions (truth_assert.js), and emit a per-template
 * JSON result for the matrix runner at reports/<run>/results/<id>.json.
 */
const fs = require('fs');
const path = require('path');
const { test, expect, MinutesHarness, API_URL } = require('../harness');
const { fillGeneric } = require('../generic_fill');
const { findViolations } = require('../truth_assert');

const HERE = __dirname;
const ROOT = path.resolve(HERE, '..');
const FIXTURES = path.join(ROOT, 'fixtures');
const GENERATED = path.join(FIXTURES, 'generated');
const RENDERED = path.join(ROOT, 'rendered');
const RUN_DIR = process.env.MINUTES_E2E_RUN_DIR || '';
const DEFAULT_SMOKE = ['distribution_to_beneficiaries'];

function templatesToRun() {
  if (process.env.MATRIX_TEMPLATE) return [process.env.MATRIX_TEMPLATE];
  if (process.env.MATRIX_TEMPLATES) return process.env.MATRIX_TEMPLATES.split(',').map((s) => s.trim()).filter(Boolean);
  return DEFAULT_SMOKE;
}

function loadFixture(tid) {
  const override = path.join(FIXTURES, `${tid}.json`);
  const generated = path.join(GENERATED, `${tid}.json`);
  // Matrix default = the GENERATED fixture (proves the generator). The
  // handwritten override is for the dedicated spec; opt in via env.
  const preferOverride = process.env.MINUTES_E2E_PREFER_OVERRIDES === '1';
  const p = preferOverride && fs.existsSync(override) ? override : (fs.existsSync(generated) ? generated : override);
  if (!fs.existsSync(p)) return null;
  const fx = JSON.parse(fs.readFileSync(p, 'utf8'));
  // Regex strings from JSON → RegExp for the filler
  for (const g of fx.rows || []) if (typeof g.add_button === 'string') g.add_button = new RegExp(g.add_button, 'i');
  return { ...fx, _fixture_path: p, source: fx.source || 'handwritten' };
}

function writeResult(tid, result) {
  if (!RUN_DIR) return;
  const dir = path.join(RUN_DIR, 'results');
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(path.join(dir, `${tid}.json`), JSON.stringify(result, null, 2));
}

// Loopback re-check at spec load: defense in depth on top of playwright.config.js.
{
  const host = new URL(API_URL).hostname;
  if (!['localhost', '127.0.0.1', '::1', '[::1]'].includes(host)) {
    throw new Error(`[minutes-e2e] REFUSING TO RUN: API_URL=${API_URL} is not loopback.`);
  }
}

for (const tid of templatesToRun()) {
  test(`truth matrix: ${tid}`, async ({ page, minutesHarness }) => {
    test.setTimeout(180_000);
    const fixture = loadFixture(tid);
    expect(fixture, `no fixture for ${tid}`).toBeTruthy();
    const result = {
      template: tid, fixture_source: fixture.source || 'handwritten', started_at: new Date().toISOString(),
      status: 'COULD-NOT-RUN', violations: [], unresolved: [], error: null,
    };
    let rendered = '';
    try {
      await minutesHarness.login();
      await minutesHarness.openTemplate(tid);
      const { filled, unresolved } = await fillGeneric(page, fixture);
      result.unresolved = unresolved;
      result.filled_count = filled.length;
      result.select_values = filled.filter((f) => f.kind === 'select').map((f) => f.value);
      // Select option LABELS are mapped to prose by the backend (e.g.
      // "Income" -> "charged to trust income"), so the label itself is not a
      // traceable fact. Only `fixture.expect` entries are asserted verbatim.
      rendered = await minutesHarness.generate();
      fs.mkdirSync(RENDERED, { recursive: true });
      const renderedPath = path.join(RENDERED, `${tid}.txt`);
      fs.writeFileSync(renderedPath, rendered, 'utf8');
      result.rendered_path = renderedPath;
      result.rendered_chars = rendered.length;

      const violations = findViolations(rendered, fixture, {});
      result.violations = violations;
      result.execution_blanks = violations.filter((v) => v.id === 'EXECUTION-BLANK').length;
      result.defects = violations.filter((v) => v.severity === 'defect');
      result.status = result.defects.length ? 'FAIL' : 'PASS';
      if (result.defects.length) {
        const first = result.defects[0];
        throw new Error(`${first.id}: ${first.assertion}\n  line: ${JSON.stringify(first.line)}\n  ${first.detail || ''}`);
      }
    } catch (e) {
      if (result.status !== 'FAIL') {
        result.status = 'COULD-NOT-RUN';
        result.error = String(e.message || e).split('\n').slice(0, 6).join('\n');
      }
      if (rendered) {
        // keep a rendered sample for diagnosis even on could-not-run
        try {
          fs.mkdirSync(RENDERED, { recursive: true });
          fs.writeFileSync(path.join(RENDERED, `${tid}.txt`), rendered, 'utf8');
        } catch { /* ignore */ }
      }
      throw e;
    } finally {
      result.finished_at = new Date().toISOString();
      writeResult(tid, result);
    }
  });
}
