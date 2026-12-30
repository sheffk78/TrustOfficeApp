// P2a stale-RESPONSE guard — CompensationPage and BenevolencePage loaders.
//
// Both pages stay mounted while the user switches trusts. Before the guard,
// a slow response for trust A arriving after the switch to trust B painted
// A's records under B's name with no error — in a legal product that is a
// record-integrity failure. The two cases below are the highest-stakes
// shapes of the bug:
//
//   1. CompensationPage "load more" APPENDS rows. A late page from trust A
//      spliced A's payment rows into B's history list.
//   2. BenevolencePage lists charitable grants. A late payload attributed
//      trust A's recipients and amounts to trust B.
//
// Scenario: start request for A -> switch to B -> B resolves -> A resolves
// LATE -> assert B's data is what remains rendered.
import { render, screen, act } from '@testing-library/react';
import '@testing-library/jest-dom';

// Drive selectedTrust through a mutable auth state; rerender simulates a switch.
let mockAuthState;
jest.mock('@/context/AuthContext', () => ({ useAuth: () => mockAuthState }));
jest.mock('@/context/UpgradeModalContext', () => ({ useUpgradeModal: () => ({ showUpgradeModal: jest.fn() }) }));
jest.mock('@/utils/api', () => ({ fetchWithAuth: jest.fn() }));
// BenevolencePage imports showError from '../utils/errors' (relative) which
// resolves to src/utils — mock it so no real toast path runs.
jest.mock('../../utils/errors', () => ({ showError: jest.fn() }));
jest.mock('sonner', () => ({ toast: { success: jest.fn(), error: jest.fn() } }));
// Shell chrome and dialogs — not under test.
jest.mock('@/components/Sidebar', () => ({ Sidebar: () => null }));
jest.mock('@/components/MobileBottomNav', () => ({ MobileBottomNav: () => null }));
jest.mock('@/components/AttachMinutesDialog', () => ({ AttachMinutesDialog: () => null }));
jest.mock('@/components/PageHeader', () => ({ __esModule: true, default: () => null }));
jest.mock('@/components/ui/button', () => ({
  Button: ({ children, ...p }) => <button {...p}>{children}</button>,
}));
jest.mock('@/components/ui/input', () => ({
  Input: (p) => <input {...p} />,
}));
jest.mock('@/components/ui/label', () => ({
  Label: ({ children, ...p }) => <label {...p}>{children}</label>,
}));
jest.mock('@/components/ui/textarea', () => ({
  Textarea: (p) => <textarea {...p} />,
}));
jest.mock('@/components/ui/select', () => ({
  Select: ({ children }) => <div>{children}</div>,
  SelectContent: ({ children }) => <div>{children}</div>,
  SelectItem: ({ children }) => <div>{children}</div>,
  SelectTrigger: ({ children }) => <div>{children}</div>,
  SelectValue: () => null,
}));
jest.mock('@/components/ui/dialog', () => ({
  Dialog: ({ children }) => <div>{children}</div>,
  DialogContent: ({ children }) => <div>{children}</div>,
  DialogHeader: ({ children }) => <div>{children}</div>,
  DialogTitle: ({ children }) => <div>{children}</div>,
  DialogDescription: ({ children }) => <div>{children}</div>,
  DialogFooter: ({ children }) => <div>{children}</div>,
  DialogTrigger: ({ children }) => <div>{children}</div>,
}));
jest.mock('@/components/ui/dropdown-menu', () => ({
  DropdownMenu: ({ children }) => <div>{children}</div>,
  DropdownMenuContent: ({ children }) => <div>{children}</div>,
  DropdownMenuItem: ({ children }) => <div>{children}</div>,
  DropdownMenuTrigger: ({ children }) => <div>{children}</div>,
  DropdownMenuSeparator: () => null,
}));
jest.mock('@/components/ui/alert-dialog', () => ({
  AlertDialog: ({ children }) => <div>{children}</div>,
  AlertDialogAction: ({ children }) => <div>{children}</div>,
  AlertDialogCancel: ({ children }) => <div>{children}</div>,
  AlertDialogContent: ({ children }) => <div>{children}</div>,
  AlertDialogDescription: () => null,
  AlertDialogFooter: () => null,
  AlertDialogHeader: ({ children }) => <div>{children}</div>,
  AlertDialogTitle: () => null,
}));
jest.mock('@/components/ui/tabs', () => ({
  Tabs: ({ children }) => <div>{children}</div>,
  TabsList: ({ children }) => <div>{children}</div>,
  TabsTrigger: ({ children }) => <div>{children}</div>,
}));
jest.mock('@/components/Spinner', () => ({ __esModule: true, default: () => null }));
jest.mock('react-router-dom', () => ({
  useNavigate: () => jest.fn(),
}));

import CompensationPage from '../CompensationPage';
import BenevolencePage from '../BenevolencePage';
import { fetchWithAuth } from '@/utils/api';

const TRUST_A = { trust_id: 'trust_family', trust_name: 'Williams Family Trust', benevolence_enabled: true };
const TRUST_B = { trust_id: 'trust_children', trust_name: "Williams Children's Trust", benevolence_enabled: true };

function deferred() {
  let resolve;
  const promise = new Promise(r => { resolve = r; });
  return { promise, resolve };
}
function ok(body) { return { ok: true, status: 200, json: async () => body }; }

// CompensationPage and BenevolencePage both fire 3-4 requests per load; return
// a per-trust deferred only for the URL under test and settle the rest
// immediately with an empty-ish body so the parallel Promise.all resolves.
const emptyFor = (url) => {
  if (url.includes('/compensation-plans?')) return ok({ items: [] });
  if (url.includes('/compensation-payments?')) return ok({ items: [], total: 0 });
  if (url.includes('/compensation-ytd')) return ok({ ytd_total: 0, annual_approved: 0, remaining: 0 });
  if (url.includes('/guided-minutes/context')) return ok({ trustees: [] });
  if (url.includes('/benevolence-log')) return ok({ distributions: [] });
  if (url.includes('/benevolence/summary')) return ok({});
  if (url.includes('/benevolence?')) return ok([]);
  return ok({});
};

beforeEach(() => { jest.clearAllMocks(); fetchWithAuth.mockReset(); });

describe('CompensationPage — late response for trust A must not overwrite trust B', () => {
  test('"load more" for A resolves late: A rows are not appended into B list', async () => {
    const aMore = deferred();
    fetchWithAuth.mockImplementation((url) => {
      if (!url.includes('/compensation-payments')) return Promise.resolve(emptyFor(url));
      if (url.includes('skip=')) {
        // "Load more" issued while A was active — held back so it lands late.
        if (url.includes('trust_family')) return aMore.promise;
        return Promise.resolve(emptyFor(url));
      }
      // First page, per trust: one row, total 3 (so Load More is offered).
      if (url.includes('trust_family')) {
        return Promise.resolve(ok({ items: [{ payment_id: 'a0', amount: 10, date: '2026-01-01' }], total: 3 }));
      }
      if (url.includes('trust_children')) {
        return Promise.resolve(ok({ items: [{ payment_id: 'b1', amount: 100, date: '2026-01-05' }], total: 3 }));
      }
      return Promise.resolve(emptyFor(url));
    });

    mockAuthState = { selectedTrust: TRUST_A, isReadOnly: false };
    const { rerender } = render(<CompensationPage />);
    await act(async () => {});
    expect(screen.getByTestId('payment-a0')).toBeInTheDocument();

    // User clicks Load More while A is active: A's page-2 request is in flight.
    await act(async () => {
      screen.getByTestId('load-more-payments').click();
    });
    expect(fetchWithAuth).toHaveBeenCalledWith('/compensation-payments?trust_id=trust_family&skip=1&limit=50');

    // Switch to B mid-flight.
    mockAuthState = { selectedTrust: TRUST_B, isReadOnly: false };
    rerender(<CompensationPage />);
    await act(async () => {});
    expect(screen.getByTestId('payment-b1')).toBeInTheDocument();
    expect(screen.queryByTestId('payment-a0')).toBeNull();

    // A's page-2 resolves LATE with A's rows.
    await act(async () => {
      aMore.resolve(ok({ items: [{ payment_id: 'a1', amount: 999, date: '2026-02-05' }], total: 3 }));
    });
    await act(async () => {});

    // A's row was never appended into B's list; B's row remains.
    expect(screen.queryByTestId('payment-a1')).toBeNull();
    expect(screen.getByTestId('payment-b1')).toBeInTheDocument();
  });

  test('first-page payments for A resolve late: B rows remain', async () => {
    const aPay = deferred();
    const bPay = deferred();
    fetchWithAuth.mockImplementation((url) => {
      if (url.includes('/compensation-payments?') && !url.includes('skip=')) {
        if (url.includes('trust_family')) return aPay.promise;
        if (url.includes('trust_children')) return bPay.promise;
      }
      return Promise.resolve(emptyFor(url));
    });

    mockAuthState = { selectedTrust: TRUST_A, isReadOnly: false };
    const { rerender } = render(<CompensationPage />);
    await act(async () => {});

    // Switch to B while A's request is still in flight.
    mockAuthState = { selectedTrust: TRUST_B, isReadOnly: false };
    rerender(<CompensationPage />);
    await act(async () => {});

    // B resolves.
    await act(async () => { bPay.resolve(ok({ items: [{ payment_id: 'b1', amount: 100, date: '2026-01-05' }], total: 1 })); });
    await act(async () => {});
    expect(screen.getByTestId('payment-b1')).toBeInTheDocument();

    // A resolves LATE.
    await act(async () => { aPay.resolve(ok({ items: [{ payment_id: 'a1', amount: 999, date: '2026-02-05' }], total: 1 })); });
    await act(async () => {});

    expect(screen.queryByTestId('payment-a1')).toBeNull();
    expect(screen.getByTestId('payment-b1')).toBeInTheDocument();
  });

  test('a stale request does not leave the page stuck in loading', async () => {
    const aPay = deferred();
    fetchWithAuth.mockImplementation((url) => {
      if (url.includes('/compensation-payments?') && !url.includes('skip=')) {
        if (url.includes('trust_family')) return aPay.promise;
        // B: one row, total 2 — so the Load More button is a reliable
        // "page fully rendered, not the skeleton" marker.
        if (url.includes('trust_children')) {
          return Promise.resolve(ok({ items: [{ payment_id: 'b1', amount: 100, date: '2026-01-05' }], total: 2 }));
        }
      }
      return Promise.resolve(emptyFor(url));
    });

    mockAuthState = { selectedTrust: TRUST_A, isReadOnly: false };
    const { rerender } = render(<CompensationPage />);
    await act(async () => {});

    // Switch to B; B's requests all settle immediately.
    mockAuthState = { selectedTrust: TRUST_B, isReadOnly: false };
    rerender(<CompensationPage />);
    await act(async () => {});

    // B is fully rendered (not the skeleton) — loading was cleared by B's own
    // finally, and A's late finally must not re-touch it. The page-level
    // testid is unique; "Payment History" alone matches two elements.
    expect(screen.getByTestId('load-more-payments')).toBeInTheDocument();

    await act(async () => { aPay.resolve(ok({ items: [] })); });
    await act(async () => {});
    expect(screen.getByTestId('load-more-payments')).toBeInTheDocument();
  });
});

describe('BenevolencePage — late response for trust A must not overwrite trust B', () => {
  test('grants for A resolve late: B recipients remain', async () => {
    const aGrants = deferred();
    const bGrants = deferred();
    fetchWithAuth.mockImplementation((url) => {
      if (url.includes('/benevolence?trust_id=')) {
        if (url.includes('trust_family')) return aGrants.promise;
        if (url.includes('trust_children')) return bGrants.promise;
      }
      return Promise.resolve(emptyFor(url));
    });

    mockAuthState = { selectedTrust: TRUST_A, isReadOnly: false };
    const { rerender } = render(<BenevolencePage />);
    await act(async () => {});

    // Switch to B while A's grants request is in flight.
    mockAuthState = { selectedTrust: TRUST_B, isReadOnly: false };
    rerender(<BenevolencePage />);
    await act(async () => {});

    // B resolves: one grant to "Child B".
    await act(async () => {
      bGrants.resolve(ok([{ record_id: 'b1', beneficiary_name: 'Child B', amount: 50, date: '2026-01-05', purpose: 'medical', status: 'approved' }]));
    });
    await act(async () => {});
    expect(screen.getByText('Child B')).toBeInTheDocument();

    // A resolves LATE: a grant to "Adult A".
    await act(async () => {
      aGrants.resolve(ok([{ record_id: 'a1', beneficiary_name: 'Adult A', amount: 500, date: '2026-02-05', purpose: 'housing', status: 'approved' }]));
    });
    await act(async () => {});

    // A's recipient is never shown; B's remains.
    expect(screen.queryByText('Adult A')).toBeNull();
    expect(screen.getByText('Child B')).toBeInTheDocument();
  });
});
