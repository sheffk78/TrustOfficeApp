// P2a stale-RESPONSE guard — GovernancePage.loadGovernanceData and
// HiddenInsightsPanel.loadDismissed.
//
// Before P2a, neither loader had a guard: a slow response for trust A arriving
// after the user switched to trust B overwrote the score/history/hidden list
// with A's data while the shell named B — no error shown.
//
// Scenario: start request for A -> switch to B -> B resolves -> A resolves
// LATE -> assert B's data is what remains rendered.
import { render, screen, act } from '@testing-library/react';
import '@testing-library/jest-dom';

let mockAuthState;
jest.mock('@/context/AuthContext', () => ({ useAuth: () => mockAuthState }));
jest.mock('@/utils/api', () => ({ fetchWithAuth: jest.fn() }));
jest.mock('sonner', () => ({ toast: { success: jest.fn(), error: jest.fn(), info: jest.fn() } }));
jest.mock('@/utils/errors', () => ({ showError: jest.fn() }));
jest.mock('@/components/PageHeader', () => ({ __esModule: true, default: () => <div data-testid="page-header" /> }));
jest.mock('@/components/EducationalPanel', () => () => <div data-testid="edu" />);
jest.mock('@/components/ui/button', () => {
  const React = require('react');
  return { Button: ({ children, ...rest }) => <button {...rest}>{children}</button> };
});
jest.mock('lucide-react', () => {
  const Stub = (props) => <span data-testid="icon" {...props} />;
  return new Proxy({}, { get: () => Stub });
});
jest.mock('react-router-dom', () => ({
  Link: ({ to, children, ...rest }) => <a href={to} {...rest}>{children}</a>,
  Navigate: ({ to }) => <span data-testid="navigate">{to}</span>,
  useNavigate: () => jest.fn(),
  useParams: () => ({}),
  useSearchParams: () => [new URLSearchParams(), jest.fn()],
  useLocation: () => ({ pathname: '/', search: '' }),
  Routes: ({ children }) => <>{children}</>,
  Route: () => null,
  default: {},
}));

import GovernancePage from '../GovernancePage';
import { fetchWithAuth } from '@/utils/api';

const TRUST_A = { trust_id: 'trust_family', name: 'Williams Family Trust' };
const TRUST_B = { trust_id: 'trust_children', name: "Williams Children's Trust" };

function deferred() {
  let resolve, reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}
function ok(body) { return { ok: true, status: 200, json: async () => body }; }

// Drains pending work. Pass `done` to wait for a specific condition.
//
// This was previously a fixed 5-iteration loop, which is a race against the
// component rather than a fix for one: it passed alone and failed under
// full-suite load, because fetch -> json() -> setState can need more ticks
// when jest workers are saturated. With `done`, we wait for the real condition
// and throw on timeout, so saturation can never quietly produce a flake.
// Without `done`, we just drain a generous fixed budget and move on.
async function flushSettled(done, maxTicks = 100) {
  for (let i = 0; i < maxTicks; i += 1) {
    // eslint-disable-next-line no-await-in-loop
    await act(async () => {
      await Promise.resolve();
      await new Promise((r) => setTimeout(r, 0));
    });
    if (done && done()) return;
  }
  if (done) throw new Error('flushSettled timed out: condition never became true');
}

// A governance payload with one criterion whose name is unique per trust so
// the test can tell which trust's data is on screen.
const governanceFor = (label) => ({
  total_score: 90,
  applicable_max: 15,
  risk_penalty: 0,
  risk_findings: [],
  criteria: [{ name: label, description: `${label} desc`, points: 15, max_points: 15, achieved: true, no_data: false, not_applicable: false }],
  health_color: 'green',
});

beforeEach(() => { jest.clearAllMocks(); fetchWithAuth.mockReset(); });

describe('GovernancePage — late response for trust A must not overwrite trust B', () => {
  test('governance score: A resolves late, B remains', async () => {
    const aReq = deferred();
    const bReq = deferred();
    fetchWithAuth.mockImplementation((url) => {
      const u = String(url);
      if (u.startsWith('/insights/dismissed')) return Promise.resolve(ok({ dismissed_insights: [] }));
      if (u.includes('/history')) return Promise.resolve(ok({ history: [] }));
      if (u.startsWith('/governance/') && u.includes('trust_family')) return aReq.promise;
      if (u.startsWith('/governance/') && u.includes('trust_children')) return bReq.promise;
      return Promise.resolve(ok({}));
    });

    mockAuthState = { selectedTrust: TRUST_A };
    const { rerender } = render(<GovernancePage />);
    await flushSettled();
    expect(fetchWithAuth).toHaveBeenCalledWith('/governance/trust_family');

    // Switch to B.
    mockAuthState = { selectedTrust: TRUST_B };
    rerender(<GovernancePage />);
    await flushSettled();
    expect(fetchWithAuth).toHaveBeenCalledWith('/governance/trust_children');

    // B resolves first — its criterion is rendered.
    await act(async () => { bReq.resolve(ok(governanceFor('Children Trust Rule'))); });
    await flushSettled(() => screen.queryByText('Children Trust Rule') !== null);
    expect(screen.getByText('Children Trust Rule')).toBeInTheDocument();

    // A resolves LATE.
    await act(async () => { aReq.resolve(ok(governanceFor('Family Trust Rule'))); });
    await flushSettled();

    // B's data is what remains; A's is not shown.
    expect(screen.getByText('Children Trust Rule')).toBeInTheDocument();
    expect(screen.queryByText('Family Trust Rule')).not.toBeInTheDocument();
  });

  test('hidden insights: A resolves late, B remains', async () => {
    const aReq = deferred();
    const bReq = deferred();
    fetchWithAuth.mockImplementation((url) => {
      const u = String(url);
      if (u.startsWith('/insights/dismissed') && u.includes('trust_family')) return aReq.promise;
      if (u.startsWith('/insights/dismissed') && u.includes('trust_children')) return bReq.promise;
      if (u.includes('/history')) return Promise.resolve(ok({ history: [] }));
      if (u.startsWith('/governance/')) return Promise.resolve(ok(governanceFor('Rule')));
      return Promise.resolve(ok({}));
    });

    mockAuthState = { selectedTrust: TRUST_A };
    const { rerender } = render(<GovernancePage />);
    await flushSettled();
    expect(fetchWithAuth).toHaveBeenCalledWith('/insights/dismissed?trust_id=trust_family');

    mockAuthState = { selectedTrust: TRUST_B };
    rerender(<GovernancePage />);
    await flushSettled();
    expect(fetchWithAuth).toHaveBeenCalledWith('/insights/dismissed?trust_id=trust_children');

    // B resolves first — its dismissed insight is rendered in the
    // Hidden Recommendations panel (always visible, no toggle).
    await act(async () => { bReq.resolve(ok({ dismissed_insights: [{ criterion_name: 'risk:children_only', dismissed_at: null }] })); });
    await flushSettled();
    expect(screen.getByTestId('hidden-insight-0')).toHaveTextContent('Children Only');

    // Let the panel's B render fully commit before A lands, so A's resolve
    // lands in its OWN tick (otherwise React batches it with B's paint and
    // the test would pass with or without the guard).
    await flushSettled();

    await act(async () => { aReq.resolve(ok({ dismissed_insights: [{ criterion_name: 'risk:family_only', dismissed_at: null }] })); });
    await flushSettled();

    expect(screen.getByTestId('hidden-insight-0')).toHaveTextContent('Children Only');
    expect(screen.queryByText('Family Only')).not.toBeInTheDocument();
  });

  test('a late ERROR for A does not surface under B while B is active', async () => {
    // The page-level loader's catch only logs; the guard's job there is to
    // keep a failure for a trust the user has LEFT out of the console (and
    // out of any future toast wired into that branch). A late finally must
    // also not flip the loading flag on B's in-flight request.
    const consoleError = jest.spyOn(console, 'error').mockImplementation(() => {});
    const aReq = deferred();
    const bReq = deferred();
    fetchWithAuth.mockImplementation((url) => {
      const u = String(url);
      if (u.startsWith('/insights/dismissed')) return Promise.resolve(ok({ dismissed_insights: [] }));
      if (u.includes('/history')) return Promise.resolve(ok({ history: [] }));
      if (u.startsWith('/governance/') && u.includes('trust_family')) return aReq.promise;
      if (u.startsWith('/governance/') && u.includes('trust_children')) return bReq.promise;
      return Promise.resolve(ok({}));
    });

    mockAuthState = { selectedTrust: TRUST_A };
    const { rerender } = render(<GovernancePage />);
    await flushSettled();

    // Switch to B; B is still IN FLIGHT when A fails late.
    mockAuthState = { selectedTrust: TRUST_B };
    rerender(<GovernancePage />);
    await flushSettled();

    await act(async () => { aReq.reject(new Error('A failed late')); });
    await flushSettled();

    // Stale failure is dropped, not logged as B's failure.
    expect(consoleError).not.toHaveBeenCalledWith('Failed to load governance data:', expect.anything());

    // B then resolves normally and is rendered.
    await act(async () => { bReq.resolve(ok(governanceFor('Children Trust Rule'))); });
    await flushSettled(() => screen.queryByText('Children Trust Rule') !== null);
    expect(screen.getByText('Children Trust Rule')).toBeInTheDocument();
    consoleError.mockRestore();
  });
});
