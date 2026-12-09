/**
 * MinutesDetailPage.smoke.test.js
 * Smoke-level test: import wiring, delete button visibility, and dialog presence.
 * Uses the same mocking pattern as AnnualMinutesPage.test.js / QuarterlyMinutesPage.test.js.
 */
import React from 'react';

// ---------------------------------------------------------------------------
// Mocks — must come before imports of mocked modules
// ---------------------------------------------------------------------------

const mockFetchWithAuth = jest.fn();
jest.mock('@/utils/api', () => ({
  fetchWithAuth: (...args) => mockFetchWithAuth(...args),
}));

const mockNavigate = jest.fn();
jest.mock('react-router-dom', () => {
  const React = require('react');
  return ({
    useParams: () => ({ minutesId: 'm1' }),
    useNavigate: () => mockNavigate,
    Link: ({ to, children, ...rest }) => React.createElement('a', { href: to, ...rest }, children),
  });
});

jest.mock('sonner', () => ({
  toast: { success: jest.fn(), error: jest.fn(), info: jest.fn() },
}));

jest.mock('@/utils/errors', () => ({
  showError: jest.fn(),
}));

jest.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ selectedTrust: { trust_id: 't1', name: 'Test Trust' } }),
}));

jest.mock('@/components/Sidebar', () => ({
  Sidebar: () => null,
}));

jest.mock('@/components/MobileBottomNav', () => ({
  MobileBottomNav: () => null,
}));

jest.mock('lucide-react', () => {
  const React = require('react');
  const Stub = (props) => React.createElement('span', { 'data-testid': props['data-testid'] || 'icon-stub' }, props.children || null);
  return new Proxy({}, { get: () => Stub });
});

jest.mock('@/components/PDFPreviewModal', () => ({
  __esModule: true,
  default: () => null,
}));

jest.mock('@/components/LegalTextRenderer', () => ({
  __esModule: true,
  default: ({ text }) => text,
}));

import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import MinutesDetailPage from '../MinutesDetailPage';

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------
function makeDraftMinutes(overrides = {}) {
  return {
    minutes_id: 'm1',
    minutes_type: 'acceptance_of_property',
    template_type: 'acceptance_of_property',
    status: 'draft',
    meeting_date: '2026-02-15',
    created_at: '2026-02-15T10:00:00Z',
    decisions_text: 'Test decisions text',
    participants_text: 'Alice, Bob',
    other_attendees_text: '',
    sections: [],
    ...overrides,
  };
}

function makeFinalizedMinutes(overrides = {}) {
  return {
    ...makeDraftMinutes(),
    status: 'finalized',
    ...overrides,
  };
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------
describe('MinutesDetailPage', () => {
  beforeEach(() => {
    mockFetchWithAuth.mockReset();
    mockNavigate.mockReset();
  });

  it('shows delete button for draft minutes', async () => {
    mockFetchWithAuth.mockImplementation((url) => {
      if (url === '/minutes/m1') {
        return Promise.resolve({ ok: true, json: async () => makeDraftMinutes() });
      }
      return Promise.resolve({ ok: true, json: async () => ({}) });
    });

    render(React.createElement(MinutesDetailPage));
    await waitFor(() => expect(screen.getByTestId('delete-minutes-btn')).toBeInTheDocument());
    expect(screen.getByTestId('delete-minutes-btn').textContent).toContain('Delete Draft');
  });

  it('hides delete button for finalized minutes', async () => {
    mockFetchWithAuth.mockImplementation((url) => {
      if (url === '/minutes/m1') {
        return Promise.resolve({ ok: true, json: async () => makeFinalizedMinutes() });
      }
      return Promise.resolve({ ok: true, json: async () => ({}) });
    });

    render(React.createElement(MinutesDetailPage));
    await waitFor(() => expect(screen.queryByTestId('delete-minutes-btn')).not.toBeInTheDocument());
  });

  it('shows delete confirmation dialog when delete is clicked', async () => {
    mockFetchWithAuth.mockImplementation((url) => {
      if (url === '/minutes/m1') {
        return Promise.resolve({ ok: true, json: async () => makeDraftMinutes() });
      }
      if (url === '/minutes/m1' && arguments[1]?.method === 'DELETE') {
        return Promise.resolve({ ok: true, json: async () => ({}) });
      }
      return Promise.resolve({ ok: true, json: async () => ({}) });
    });

    render(React.createElement(MinutesDetailPage));
    await waitFor(() => expect(screen.getByTestId('delete-minutes-btn')).toBeInTheDocument());

    fireEvent.click(screen.getByTestId('delete-minutes-btn'));
    await waitFor(() => expect(screen.getByTestId('confirm-delete-btn')).toBeInTheDocument());
  });

  it('deletes and navigates on confirm', async () => {
    mockFetchWithAuth.mockImplementation((url, opts) => {
      if (url === '/minutes/m1' && opts?.method === 'DELETE') {
        return Promise.resolve({ ok: true, json: async () => ({}) });
      }
      if (url === '/minutes/m1') {
        return Promise.resolve({ ok: true, json: async () => makeDraftMinutes() });
      }
      return Promise.resolve({ ok: true, json: async () => ({}) });
    });

    render(React.createElement(MinutesDetailPage));
    await waitFor(() => expect(screen.getByTestId('delete-minutes-btn')).toBeInTheDocument());

    fireEvent.click(screen.getByTestId('delete-minutes-btn'));
    await waitFor(() => expect(screen.getByTestId('confirm-delete-btn')).toBeInTheDocument());

    fireEvent.click(screen.getByTestId('confirm-delete-btn'));
    await waitFor(() => expect(mockNavigate).toHaveBeenCalledWith('/minutes'));
  });

  it('surfaces 403 detail in toast on delete failure', async () => {
    const { toast } = require('sonner');
    mockFetchWithAuth.mockImplementation((url, opts) => {
      if (url === '/minutes/m1' && opts?.method === 'DELETE') {
        return Promise.resolve({ ok: false, status: 403, json: async () => ({ detail: 'Finalized minutes cannot be deleted. This protects the legal record chain.' }) });
      }
      if (url === '/minutes/m1') {
        return Promise.resolve({ ok: true, json: async () => makeDraftMinutes() });
      }
      return Promise.resolve({ ok: true, json: async () => ({}) });
    });

    render(React.createElement(MinutesDetailPage));
    await waitFor(() => expect(screen.getByTestId('delete-minutes-btn')).toBeInTheDocument());

    fireEvent.click(screen.getByTestId('delete-minutes-btn'));
    await waitFor(() => expect(screen.getByTestId('confirm-delete-btn')).toBeInTheDocument());

    fireEvent.click(screen.getByTestId('confirm-delete-btn'));
    await waitFor(() => {
      expect(toast.error).toHaveBeenCalledWith('Finalized minutes cannot be deleted. This protects the legal record chain.');
    });
  });
});
