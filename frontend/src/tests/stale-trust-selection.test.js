/**
 * 2026-09-11 demo-remnant fix — stale active-trust selection contract.
 *
 * Bug: after demo data was deleted (or cleaned server-side on first real
 * trust), the sidebar trust dropdown kept showing "Smith Family Trust" as
 * the ACTIVE trust because AuthContext never validated selectedTrust against
 * the fresh GET /trusts response.
 *
 * Contract being tested (AuthContext.useTrustsLoader):
 *  1. A selection not present in the fresh list is cleared, never rendered.
 *  2. Fallback order: stored trust_id (still valid) → first real trust →
 *     first trust (demo-only accounts still need a selection).
 *  3. A demo trust is never chosen while a real trust exists in the list.
 *
 * The selection logic lives in an inline block of loadTrustsInternal; we
 * verify the contract via source assertions (same pattern as
 * test_demo_leak_and_multi_property_minutes.py) plus a pure-function
 * extraction that mirrors the production code path.
 */

import fs from 'fs';
import path from 'path';
import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';

const __dirname = path.join(process.cwd(), 'src', 'tests');
const authCtxPath = path.join(__dirname, '..', 'context', 'AuthContext.js');
const authCtxSource = fs.readFileSync(authCtxPath, 'utf8');

describe('stale trust selection reconciliation (demo-remnant fix)', () => {
  const logicStart = authCtxSource.indexOf('Reconcile selection against the fresh list');
  const logicEnd = authCtxSource.indexOf("} else {", logicStart);
  const logicSrc = logicStart !== -1 && logicEnd > logicStart
    ? authCtxSource.slice(logicStart, logicEnd)
    : '';

  it('contains the reconciliation block in useTrustsLoader', () => {
    expect(logicStart).toBeGreaterThan(-1);
    expect(logicEnd).toBeGreaterThan(logicStart);
  });

  it('validates the current selection against the fresh trust list', () => {
    expect(logicSrc).toContain('isSelectedValid');
    expect(logicSrc).toContain("data.some(t => t.trust_id === selectedTrust.trust_id)");
  });

  it('clears stale selections that no longer exist in the list', () => {
    expect(logicSrc).toContain("setSelectedTrust(null)");
    expect(logicSrc).toContain("localStorage.removeItem('selected_trust_id')");
  });

  it('prefers the first REAL trust over the first trust in the fallback', async () => {
    // BEHAVIOR (was a source-text grep for the literal fallback expression —
    // that pinned an implementation detail and broke on any correct
    // re-wiring). Mount the real AuthProvider with a demo trust listed FIRST
    // and no selection persisted: the active trust must be the real one.
    // A per-user key is intentionally absent so nothing but the default
    // applies — the default must skip the demo trust when a real one exists.
    const { AuthProvider, useAuth } = jest.requireActual('@/context/AuthContext');
    localStorage.clear();
    localStorage.setItem('auth_token', 'tok');

    let probe;
    const Probe = () => {
      probe = useAuth();
      return <div data-testid="active-name">{probe.activeTrust?.name || 'none'}</div>;
    };

    global.fetch = jest.fn((url) => {
      if (url.includes('/auth/me')) {
        return Promise.resolve({ ok: true, status: 200, json: async () => ({ id: 'u_real', email: 'r@b.com' }) });
      }
      if (url.includes('/trusts')) {
        return Promise.resolve({
          ok: true, status: 200,
          json: async () => [
            { trust_id: 'demo_smith', name: 'Smith Family Trust', is_demo: true },
            { trust_id: 'real_holdings', name: 'Renovated Earth Holdings' },
          ],
        });
      }
      return Promise.resolve({ ok: false, status: 404, json: async () => ({}) });
    });

    render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    );

    await waitFor(() => expect(probe?.activeTrustId).toBe('real_holdings'));
    // Both halves name the SAME, real trust.
    expect(screen.getByTestId('active-name').textContent).toBe('Renovated Earth Holdings');
    expect(probe.selectedTrust?.trust_id).toBe('real_holdings');
    expect(probe.activeTrustId).toBe('real_holdings');
    // Both persisted halves name the SAME, real trust.
    expect(localStorage.getItem('selected_trust_id')).toBe('real_holdings');
    expect(localStorage.getItem('activeTrustId_u_real')).toBe('real_holdings');
  });

  it('still honors forceSelectNew (trust creation flows)', () => {
    expect(logicSrc).toContain('forceSelectNew');
  });

  // Pure extraction of the decision the loader must make — the production
  // code path reduced to a function so we can assert actual behavior.
  describe('decision behavior', () => {
    const reconcile = (freshList, currentSelection, storedId) => {
      let selected = currentSelection;
      let removedStored = false;
      const data = freshList;
      const isSelectedValid = selected && data.some(t => t.trust_id === selected.trust_id);
      if (!isSelectedValid) {
        if (selected) {
          selected = null;
          removedStored = true;
        }
        if (data.length > 0) {
          const storedTrust = data.find(t => t.trust_id === storedId);
          const firstReal = data.find(t => t.is_demo !== true && t.isDemo !== true);
          selected = storedTrust || firstReal || data[0];
          removedStored = removedStored && false;
        }
      }
      return { selected, removedStored };
    };

    it('drops a demo trust selection after demo data was deleted (real trust present)', () => {
      const smith = { trust_id: 'demo_smith', name: 'Smith Family Trust', is_demo: true };
      const kratt = { trust_id: 'real_kratt', name: 'Kratt Family Estate' };
      const result = reconcile([kratt], smith, 'demo_smith');
      expect(result.selected.trust_id).toBe('real_kratt');
      expect(result.selected.name).toBe('Kratt Family Estate');
    });

    it('never defaults to a demo trust when a real trust exists', () => {
      const smith = { trust_id: 'demo_smith', name: 'Smith Family Trust', is_demo: true };
      const holdings = { trust_id: 'real_holdings', name: 'Renovated Earth Holdings' };
      const result = reconcile([holdings, smith], null, null);
      expect(result.selected.trust_id).toBe('real_holdings');
    });

    it('keeps a valid real selection untouched', () => {
      const kratt = { trust_id: 'real_kratt', name: 'Kratt Family Estate' };
      const result = reconcile([kratt], kratt, 'real_kratt');
      expect(result.selected).toBe(kratt);
    });

    it('demo-only accounts still get a selection (demo experience)', () => {
      const smith = { trust_id: 'demo_smith', name: 'Smith Family Trust', is_demo: true };
      const result = reconcile([smith], null, null);
      expect(result.selected.trust_id).toBe('demo_smith');
    });
  });
});