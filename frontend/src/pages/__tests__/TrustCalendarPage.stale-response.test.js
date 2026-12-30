// P2a stale-RESPONSE guard — TrustCalendarPage.loadEvents.
//
// Before P2a, loadEvents had no guard: a slow calendar response for trust A
// arriving after the user switched to trust B overwrote the calendar with A's
// deadlines while the shell named B — no error shown.
//
// Scenario: start request for A -> switch to B -> B resolves -> A resolves
// LATE -> assert B's events are what remains rendered.
import { render, screen, act } from '@testing-library/react';
import '@testing-library/jest-dom';

// Drive selectedTrust through a mutable auth state; rerender simulates a switch.
let mockAuthState;
jest.mock('@/context/AuthContext', () => ({ useAuth: () => mockAuthState }));
jest.mock('@/utils/api', () => ({ fetchWithAuth: jest.fn() }));
// TrustCalendarPage imports these as '../utils/api' from src/pages/, which
// resolves to src/utils/api — so from src/pages/__tests__/ it is ../../utils.
jest.mock('../../utils/api', () => ({ fetchWithAuth: jest.fn() }));
jest.mock('sonner', () => ({ toast: { success: jest.fn(), error: jest.fn() } }));
jest.mock('../../utils/errors', () => ({ showError: jest.fn() }));
// Shell chrome — not under test.
jest.mock('@/components/Sidebar', () => ({ Sidebar: () => null }));
jest.mock('@/components/MobileBottomNav', () => ({ MobileBottomNav: () => null }));
jest.mock('@/components/ui/button', () => ({ Button: ({ children, ...p }) => <button {...p}>{children}</button> }));
jest.mock('react-router-dom', () => ({
  useSearchParams: () => [new URLSearchParams(), jest.fn()],
  useNavigate: () => jest.fn(),
  useLocation: () => ({ pathname: '/trust-calendar', search: '' }),
  Link: ({ children, to, ...p }) => <a href={to} {...p}>{children}</a>,
}));

import TrustCalendarPage from '../TrustCalendarPage';
import { fetchWithAuth } from '../../utils/api';

const TRUST_A = { trust_id: 'trust_family', name: 'Williams Family Trust', start_date: '2024-01-01' };
const TRUST_B = { trust_id: 'trust_children', name: "Williams Children's Trust", start_date: '2024-01-01' };

const YEAR = new Date().getFullYear();

function deferred() {
  let resolve;
  const promise = new Promise(r => { resolve = r; });
  return { promise, resolve };
}
function ok(body) { return { ok: true, status: 200, json: async () => body }; }

beforeEach(() => { jest.clearAllMocks(); fetchWithAuth.mockReset(); });

describe('TrustCalendarPage — late response for trust A must not overwrite trust B', () => {
  test('calendar events: A resolves late, B remains', async () => {
    const aReq = deferred();
    const bReq = deferred();
    fetchWithAuth.mockImplementation((url) => {
      if (url.includes('/calendar/events') && url.includes('trust_family')) return aReq.promise;
      if (url.includes('/calendar/events') && url.includes('trust_children')) return bReq.promise;
      return Promise.resolve(ok({ events: [] }));
    });

    mockAuthState = { selectedTrust: TRUST_A };
    const { rerender } = render(<TrustCalendarPage />);
    await act(async () => {});
    expect(fetchWithAuth).toHaveBeenCalledWith('/calendar/events?trust_id=trust_family');

    // Switch to B.
    mockAuthState = { selectedTrust: TRUST_B };
    rerender(<TrustCalendarPage />);
    await act(async () => {});
    expect(fetchWithAuth).toHaveBeenCalledWith('/calendar/events?trust_id=trust_children');

    // B resolves first — its event is rendered.
    await act(async () => {
      bReq.resolve(ok({ events: [{ id: 'b1', title: 'Children Trust 1041', date: `${YEAR}-06-15`, status: 'upcoming', type: 'tax' }] }));
    });
    await act(async () => {});
    expect(screen.getByTestId('event-list')).toHaveTextContent('Children Trust 1041');

    // A resolves LATE.
    await act(async () => {
      aReq.resolve(ok({ events: [{ id: 'a1', title: 'Family Trust 1041', date: `${YEAR}-06-15`, status: 'upcoming', type: 'tax' }] }));
    });
    await act(async () => {});

    // B's events are what remain; A's are not shown.
    expect(screen.getByTestId('event-list')).toHaveTextContent('Children Trust 1041');
    expect(screen.queryByText('Family Trust 1041')).not.toBeInTheDocument();
  });

  test('a late ERROR for A does not toast or blank the calendar while B is active', async () => {
    const { showError } = require('../../utils/errors');
    const aReq = deferred();
    fetchWithAuth.mockImplementation((url) => {
      if (url.includes('trust_family')) return aReq.promise;
      return Promise.resolve(ok({ events: [{ id: 'b1', title: 'Children Trust 1041', date: `${YEAR}-06-15`, status: 'upcoming', type: 'tax' }] }));
    });

    mockAuthState = { selectedTrust: TRUST_A };
    const { rerender } = render(<TrustCalendarPage />);
    await act(async () => {});

    mockAuthState = { selectedTrust: TRUST_B };
    rerender(<TrustCalendarPage />);
    await act(async () => {});
    expect(screen.getByTestId('event-list')).toHaveTextContent('Children Trust 1041');

    await act(async () => { aReq.resolve({ ok: false, status: 500, json: async () => ({ detail: 'A failed late' }) }); });
    await act(async () => {});

    // B's events still shown (the catch branch used to setEvents([])).
    expect(screen.getByTestId('event-list')).toHaveTextContent('Children Trust 1041');
    expect(showError).not.toHaveBeenCalled();
  });
});
