#!/usr/bin/env node
/**
 * ui-consistency-scan.js
 *
 * Static gate for TrustOffice frontend dark-mode consistency.
 * Scans frontend/src/**\/*.{js,jsx,css}, flags hard-coded navy/paper text+bg
 * that bypass the theme's dark-mode remapping. New violations (not in the
 * baseline JSON) cause a non-zero exit. Baseline is created/updated with
 * --write-baseline.
 *
 * Node stdlib only (Railway nixpacks build image has no python3 — this is the
 * 2026-12-01 node port of ui-consistency-scan.py; baseline keys stay identical).
 */

'use strict';

const fs = require('fs');
const path = require('path');

const ROOT = path.resolve(__dirname, '..'); // .../frontend
const SRC = path.join(ROOT, 'src');
const BASELINE_PATH = path.join(ROOT, 'scripts', 'ui-consistency-baseline.json');

// Regexes for banned patterns (sources must match the python port's patterns — baseline keys depend on them)
const BANNED_JSX = [
  /text-\[#010079\]/,                        // raw navy text utility
  /text-\[#000023\]|text-\[#000046\]/,       // navy-900/800
  /bg-\[#F5F5F7\]|bg-\[#F9FAFB\]/,           // raw paper/subtle bg
];

const BANNED_CSS = [
  /(?<![-\w])color:\s*var\(--navy\)/,        // direct navy token as text color
  /(?<![-\w])color:\s*#010079/,              // direct navy hex as text color
];

const SKIP_DIRS = new Set(['node_modules', 'build', 'dist', 'coverage', 'test-utils']);
const SKIP_FILES = new Set(['ui-consistency-scan.py', 'ui-consistency-scan.js']);

function walk(dir, out) {
  let entries;
  try {
    entries = fs.readdirSync(dir, { withFileTypes: true });
  } catch (e) {
    return out;
  }
  for (const ent of entries) {
    const full = path.join(dir, ent.name);
    if (ent.isDirectory()) {
      if (SKIP_DIRS.has(ent.name)) continue;
      walk(full, out);
    } else if (ent.isFile() && !SKIP_FILES.has(ent.name)) {
      out.push(full);
    }
  }
  return out;
}

function shouldSkip(absPath) {
  const rel = path.relative(ROOT, absPath).split(path.sep).join('/');
  for (const part of rel.split('/')) {
    if (SKIP_DIRS.has(part)) return true;
  }
  return SKIP_FILES.has(path.basename(absPath));
}

function stripComments(line, ext) {
  if (ext === 'js' || ext === 'jsx') {
    line = line.replace(/\/\/.*/g, '');
    line = line.replace(/\/\*[\s\S]*?\*\//g, '');
  } else if (ext === 'css') {
    line = line.replace(/\/\*[\s\S]*?\*\//g, '');
  }
  return line;
}

function extractClassAttr(line) {
  for (const attr of ['className', 'class']) {
    const m = line.match(new RegExp(attr + '=(?:"|\'|\\{)([^"\'\\}]+)'));
    if (m) return m[1].replace(/`/g, '').trim();
  }
  return '';
}

function isAllowlisted(line, ext) {
  if (ext === 'js' || ext === 'jsx') {
    const cls = extractClassAttr(line);
    if (/\bdark:/.test(cls)) return true;
    if (cls.includes('bg-gold') && cls.includes('text-navy')) return true;
    if ((cls.includes('bg-navy') || cls.includes('bg-white')) && (cls.includes('text-white') || cls.includes('text-gold'))) return true;
    if (cls.includes('text-primary') && (cls.includes('bg-primary') || cls.includes('text-primary-foreground'))) return true;
  }
  return false;
}

function normalize(content) {
  return content.trim().replace(/\s+/g, ' ');
}

function cssHasDarkCounterpart(cssText, selector) {
  const pattern = '.dark ' + selector;
  const idx = cssText.indexOf(pattern);
  if (idx === -1) return false;
  const tail = cssText.slice(idx, idx + pattern.length + 50);
  return tail.includes('{');
}

function scanFile(absPath, cssLinesCache) {
  const ext = path.extname(absPath).slice(1);
  if (!['js', 'jsx', 'css'].includes(ext)) return [];

  let text;
  try {
    text = fs.readFileSync(absPath, 'utf8');
  } catch (e) {
    return [];
  }

  const rel = path.relative(ROOT, absPath).split(path.sep).join('/');
  const violations = [];

  const cssNoComments = ext === 'css' ? text.replace(/\/\*[\s\S]*?\*\//g, '') : null;
  if (ext === 'css') cssLinesCache.set(rel, cssNoComments.split('\n'));

  const lines = text.split('\n');
  for (let idx0 = 0; idx0 < lines.length; idx0++) {
    const lineNo = idx0 + 1;
    const raw = lines[idx0];
    const line = stripComments(raw, ext);

    if (isAllowlisted(line, ext)) continue;

    if (ext === 'js' || ext === 'jsx') {
      for (const rx of BANNED_JSX) {
        // fresh global regex per line: exec-advance without state bleed (python finditer port)
        const rxg = new RegExp(rx.source, 'g');
        let m;
        while ((m = rxg.exec(line)) !== null) {
          violations.push({
            relative_path: rel,
            line: lineNo,
            rule: rx.source,
            match: m[0],
            line_content: normalize(raw),
          });
          if (rxg.lastIndex === m.index) rxg.lastIndex++; // zero-width safety
        }
      }
    }

    if (ext === 'css') {
      for (const rx of BANNED_CSS) {
        const rxg = new RegExp(rx.source, 'g');
        let m;
        while ((m = rxg.exec(line)) !== null) {
          // Determine whether this line is inside a .dark-scoped block or has a
          // .dark counterpart elsewhere in the same file (python-port semantics).
          const before = cssLinesCache.get(rel).slice(0, idx0 + 1).join('\n');
          let ruleStart = before.lastIndexOf('\n}');
          ruleStart = ruleStart === -1 ? 0 : ruleStart + 2;
          const block = cssNoComments.slice(ruleStart);
          const blockHead = block.split('{')[0];
          const selectors = blockHead.split(',').map((s) => s.trim()).filter((s) => s);

          const darkBlock = selectors.some((s) => s.startsWith('.dark ') || s === '.dark');
          let hasCounterpart = false;
          if (!darkBlock && selectors.length > 0) {
            hasCounterpart = selectors.every((s) => cssHasDarkCounterpart(cssNoComments, s));
          }
          if (darkBlock || hasCounterpart) {
            if (rxg.lastIndex === m.index) rxg.lastIndex++;
            continue;
          }

          violations.push({
            relative_path: rel,
            line: lineNo,
            rule: rx.source,
            match: m[0],
            line_content: normalize(raw),
            selectors: selectors,
          });
          if (rxg.lastIndex === m.index) rxg.lastIndex++;
        }
      }
    }
  }
  return violations;
}

function keyFor(v) {
  return [v.relative_path, v.rule, normalize(v.line_content)].join('|');
}

function main() {
  const writeBaseline = process.argv.includes('--write-baseline');

  if (!fs.existsSync(SRC)) {
    console.error('ERROR: source directory not found: ' + SRC);
    process.exit(2);
  }

  const files = walk(SRC, []).filter((f) => !shouldSkip(f) && /\.(js|jsx|css)$/.test(f));
  let allViolations = [];
  const cssLinesCache = new Map();
  for (const f of files) {
    allViolations = allViolations.concat(scanFile(f, cssLinesCache));
  }

  let baselineKeys = new Set();
  if (fs.existsSync(BASELINE_PATH)) {
    try {
      const baseline = JSON.parse(fs.readFileSync(BASELINE_PATH, 'utf8'));
      baselineKeys = new Set((baseline.violations || []).map(keyFor));
    } catch (e) {
      console.error('WARNING: could not read baseline: ' + e.message);
    }
  }

  if (writeBaseline) {
    const payload = {
      generated: '',
      note: 'Baseline for ui-consistency-scan.py/.js. New violations not in this list fail the gate.',
      violations: allViolations,
    };
    fs.writeFileSync(BASELINE_PATH, JSON.stringify(payload, null, 2) + '\n', 'utf8');
    console.log('Baseline written: ' + allViolations.length + ' violation(s) to ' + BASELINE_PATH);
    process.exit(0);
  }

  const newViolations = allViolations.filter((v) => !baselineKeys.has(keyFor(v)));

  if (newViolations.length > 0) {
    console.log('UI consistency gate FAILED: ' + newViolations.length + ' new violation(s) (baseline: ' + baselineKeys.size + ')');
    for (const v of newViolations) {
      console.log('  ' + v.relative_path + ':' + v.line + '  ' + v.match + '  (' + v.rule + ')');
      console.log('    ' + v.line_content);
    }
    process.exit(1);
  } else {
    console.log('UI consistency gate PASSED: ' + allViolations.length + ' violation(s) matched baseline');
    process.exit(0);
  }
}

main();
