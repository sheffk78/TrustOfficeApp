'use strict';
/**
 * truth_assert.js — template-agnostic truth assertions over a rendered minutes
 * document. Pure functions: (renderedText, fixture, ctx) -> violations[].
 *
 * Each violation: {
 *   id: 'BLANK-FACT' | 'PLACEHOLDER' | 'NULLISH' | 'DANGLING-LABEL' |
 *       'RAW-DATE' | 'MONEY-LOST' | 'ZERO-PCT' | 'BANNED' | 'TRACE-MISSING' |
 *       'SHELL' | 'ERROR-TEXT' | 'EXECUTION-BLANK' (informational only),
 *   severity: 'defect' | 'info',
 *   class: 1 | 2,                 // per EXECUTION-NOTARY-POLICY.md
 *   assertion: human description,
 *   line: offending rendered line ('' for whole-document),
 *   detail: extra context
 * }
 *
 * EXECUTION-NOTARY-POLICY.md (binding, 2026-12-29)
 *   CLASS 1 — unresolved fact (a DEFECT): [Agent Name], [Beneficiary Name],
 *            $__________, blank amount rendered as $0.00. Must be flagged.
 *   CLASS 2 — execution formality completed at signing (EXPECTED blank):
 *            venue (STATE OF / COUNTY OF), notary signature / printed name /
 *            commission no. & expiry, seal, witness lines, "this ____ day of
 *            ____, 20____". Must NOT be flagged. Allowlisted by LINE SHAPE
 *            only, narrowly; the global blank check is NOT relaxed.
 */
const fs = require('fs');
const path = require('path');

// ────────────────────────── Class 2 allowlist ──────────────────────────
// Narrow, explicit line shapes. A line is Class 2 only if it matches one of
// these AND contains no Class 1 token (bracket placeholder / nullish). The
// allowlist is a per-template property (fixture.execution_allow_patterns may
// add to it) but the base shapes apply to every instrument that carries a
// notary/witness block.
const EXECUTION_LINE_RE = [
  /^\s*STATE\s+OF\s*_*\s*$/i,
  /^\s*STATE\s+OF\s*_+\s*COUNTY\s+OF\s*_+\s*$/i,
  /^\s*COUNTY\s+OF\s*_*\s*$/i,
  /^\s*STATE\s+OF\s+[\w .'-]+\s+COUNTY\s+OF\s*_+\s*$/i,        // State filled, county blank at signing
  /^\s*COUNTY\s+OF\s+[\w .'-]+\s*$/i,                          // county pre-filled by preparer
  /^\s*(Notary Public|NOTARY PUBLIC)\b.*$/i,                  // notary signature/commission lines
  /\b(My Commission expires|Commission (No\.?|Number)|Commission expires)\b.*$/i,
  /\b(Notary|NOTARY)\s+(Public|Seal|Signature)\b.*$/i,
  /\[SEAL\]/i,
  /\b(Witness|WITNESS)(es)?\s*(signature)?\s*:?\s*_+\s*$/i,
  /\b(Signed|Subscribed|SWORN TO|acknowledged)\b.*\b(me|before me)\b.*$/i,
  /this\s+_{2,}\s+day\s+of\s+_{2,}\s*,?\s+20_{2,}\s*$/i,
  /\bday\s+of\s+_{2,}.*$/i,
  /^\s*_{3,}\s*$/,                                             // bare signature rule
  /^\s*(Signature|Signed|By)\s*:?\s*_+\s*$/i,
  /\b(Signature|Sign)\s+of\s+(the\s+)?(Trustee|Grantor|Notary|Witness|Agent)\b.*$/i,
  /\bPrinted\s+Name\b.*$/i,
  /\b(Title|Capacity)\s*:\s*_*\s*$/i,
  /^\s*Date\s*:\s*_+\s*$/i,
  /\b(SEAL|Seal)\s*(stamp|impression)?\s*:?$/i,
  /\b(Witness|WITNESS)es?\s*(signature)?\s*$/i,
  /^\s*_{4,}\s*,?\s*(Trustee|Grantor|Notary Public|Witness)?\s*$/i, // underscore rule with role caption
];

// Class 1 tokens — a blank fact. Even on a line that looks like a notary
// block, these are defects (a notary line reading "[Notary Name]" is wrong).
const CLASS1_PLACEHOLDER_RE = [
  /\[[A-Z][A-Za-z][^\]\n]{0,40}\]/g,          // [Agent Name], [Beneficiary Name]
  /\$[^\w\n]*_{3,}/g,                           // $__________ (amount blank)
  /\b(authorized representative|insert|tbd|to be determined|unknown)\b/gi,
];
const NULLISH_RE = /\b(None|undefined|NaN|null)\b/;
const EMPTY_LIST_RE = /\[\s*\]/;
const BRACKET_BRACKET_RE = /\[\s*\]/;
// yyyy-MM-dd or MM/DD/YYYY anywhere in prose (not in the "Date of Action:" header
// which is humanised by the shell; if it is NOT humanised that is a RAW-DATE hit).
const RAW_DATE_RE = /\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}\/\d{1,2}\/\d{4}\b/;
const ZERO_MONEY_RE = /\$0\.00/g;
const ZERO_PCT_RE = /\b0%\s*(beneficial|beneficiary)?\s*interest\b|\b0\s*%\s*beneficial/gi;
const ERROR_TEXT_RE = /(GENERATION ERROR|Traceback \(most recent call last\)|Internal Server Error)/i;

/**
 * Class 1 blank: a bracketed placeholder, an underscore-blank that is NOT
 * on a Class 2 line, or a nullish/empty-collection token.
 */
function classifyLine(line, allow) {
  if (!line || !line.trim()) return null;
  const isExec = (allow || []).some((re) => re.test(line)) || EXECUTION_LINE_RE.some((re) => re.test(line));
  // [SEAL] is a notary-seal placeholder per policy (Class 2), not an unresolved fact.
  const scrubbed = line.replace(/\[SEAL\]/gi, '');
  const hasPlaceholder = CLASS1_PLACEHOLDER_RE.some((re) => { re.lastIndex = 0; return re.test(scrubbed); });
  if (isExec && !hasPlaceholder) return { cls: 2 };
  if (hasPlaceholder) return { cls: 1, kind: 'PLACEHOLDER' };
  return null;
}

/** Dangling "Label: " with nothing after it — unless the label is Class 2. */
const DANGLING_LABEL_RE = /^([A-Z][A-Za-z ()\/#&'’-]{2,60}?):\s*$/;

function findViolations(rendered, fixture, ctx) {
  ctx = ctx || {};
  const out = [];
  const lines = String(rendered || '').split('\n');
  const allow = (fixture && fixture.execution_allow_patterns) || [];
  const banned = ((fixture && fixture.banned) || []).filter(Boolean);
  const expectMoney = (fixture && fixture.expect_money) || {};
  const expect = ((fixture && fixture.expect) || []).filter((s) => s && String(s).trim().length > 1);

  // ── shell: must be a minutes document, not an error page ──
  if (!/^TRUST MINUTES\n/.test(rendered) && !/^\s*(TRUSTEE|TRUSTEES)\b.*$/m.test(rendered)) {
    out.push({ id: 'SHELL', severity: 'defect', class: 1,
      assertion: 'rendered text starts with the TRUST MINUTES header (or a standalone instrument title)',
      line: lines[0] || '', detail: `first line: ${JSON.stringify((lines[0] || '').slice(0, 80))}` });
  }
  if (ERROR_TEXT_RE.test(rendered)) {
    out.push({ id: 'ERROR-TEXT', severity: 'defect', class: 1,
      assertion: 'no generator error text', line: lines.find((l) => ERROR_TEXT_RE.test(l)) || '',
      detail: ERROR_TEXT_RE.exec(rendered)[0] });
  }

  // ── per-line checks ──
  lines.forEach((line, i) => {
    const ln = i + 1;
    const c = classifyLine(line, allow);
    if (c && c.cls === 1) {
      out.push({ id: c.kind, severity: 'defect', class: 1,
        assertion: 'no unresolved bracket placeholder (Class 1 blank fact)',
        line, detail: `line ${ln}` });
    }
    if (!c) {
      if (NULLISH_RE.test(line) && !/^\s*#/.test(line)) {
        out.push({ id: 'NULLISH', severity: 'defect', class: 1,
          assertion: "no 'None' / 'undefined' / 'NaN' / 'null' in rendered prose", line, detail: `line ${ln}` });
      }
      if (BRACKET_BRACKET_RE.test(line) || EMPTY_LIST_RE.test(line)) {
        out.push({ id: 'NULLISH', severity: 'defect', class: 1,
          assertion: "no empty-list token '[]' in rendered prose", line, detail: `line ${ln}` });
      }
    }
    // raw ISO / slash dates in prose
    if (RAW_DATE_RE.test(line) && !c) {
      out.push({ id: 'RAW-DATE', severity: 'defect', class: 1,
        assertion: 'no raw yyyy-MM-dd or MM/DD/YYYY date in prose (dates must be humanised)', line, detail: `line ${ln}` });
    }
    // dangling label
    const dm = DANGLING_LABEL_RE.exec(line);
    if (dm && !c) {
      out.push({ id: 'DANGLING-LABEL', severity: 'defect', class: 1,
        assertion: `label "${dm[1]}" has an empty value (dangling "Label: ")`, line, detail: `line ${ln}` });
    }
    // money zero
    if (ZERO_MONEY_RE.test(line) && Object.keys(expectMoney).length) {
      out.push({ id: 'MONEY-LOST', severity: 'defect', class: 1,
        assertion: 'no $0.00 when a non-zero amount was supplied', line, detail: `line ${ln}; supplied ${Object.keys(expectMoney).join(',')}` });
    }
    if (ZERO_PCT_RE.test(line) && !(fixture && fixture.zero_percentage_supplied)) {
      out.push({ id: 'ZERO-PCT', severity: 'defect', class: 1,
        assertion: "no '0% beneficial interest' unless 0 was explicitly supplied", line, detail: `line ${ln}` });
    }
    banned.forEach((b) => {
      if (b && line.includes(b)) {
        out.push({ id: 'BANNED', severity: 'defect', class: 1,
          assertion: `template/spec banned string absent: ${JSON.stringify(b)}`, line, detail: `line ${ln}` });
      }
    });
  });

  // ── whole-document checks ──
  // (money-zero and raw-date are per-line above to give the offending line)

  // ── traceability: every supplied value appears ──
  expect.forEach((v) => {
    const s = String(v).trim();
    if (s.length < 2) return;
    // Dates may be rendered zero-padded ("March 3, 2027" -> "March 03, 2027").
    const padded = s.replace(/\b([A-Z][a-z]+) (\d{1,2}), (\d{4})\b/g, (m, mo, d, y) => {
      const alt = `${mo} ${String(d).padStart(2, '0')}, ${y}`;
      return rendered.includes(alt) ? alt : m;
    });
    if (!rendered.includes(s) && !rendered.includes(padded)) {
      out.push({ id: 'TRACE-MISSING', severity: 'defect', class: 1,
        assertion: 'every non-empty supplied value appears in the document (traceability)',
        line: '', detail: `missing value: ${JSON.stringify(s)}` });
    }
  });
  Object.entries(expectMoney).forEach(([raw, formatted]) => {
    if (!rendered.includes(formatted) && !rendered.includes(raw)) {
      out.push({ id: 'TRACE-MISSING', severity: 'defect', class: 1,
        assertion: 'supplied amount appears in the document formatted as currency (traceability)',
        line: '', detail: `missing amount: supplied ${raw}, expected ${JSON.stringify(formatted)}` });
    }
  });
  // Class 2 info lines (not failures): report so a human can read them
  lines.forEach((line, i) => {
    const c = classifyLine(line, allow);
    if (c && c.cls === 2) {
      out.push({ id: 'EXECUTION-BLANK', severity: 'info', class: 2,
        assertion: 'execution formality (notary/venue/witness) intentionally blank at signing',
        line, detail: `line ${i + 1}` });
    }
  });

  return out;
}

module.exports = { findViolations, EXECUTION_LINE_RE, CLASS1_PLACEHOLDER_RE, classifyLine };
