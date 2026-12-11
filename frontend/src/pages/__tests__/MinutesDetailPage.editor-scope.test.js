import React from 'react';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';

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

import MinutesDetailPage from '../MinutesDetailPage';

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

describe('MinutesDetailPage editor (Phase 2 scope check)', () => {
  beforeEach(() => {
    mockFetchWithAuth.mockReset();
    mockNavigate.mockReset();
  });

  it('has an existing editing surface — SKIP building a new editor per CONTRACT §6', async () => {
    mockFetchWithAuth.mockImplementation((url) => {
      if (url === '/minutes/m1') {
        return Promise.resolve({ ok: true, json: async () => makeDraftMinutes() });
      }
      return Promise.resolve({ ok: true, json: async () => ({}) });
    });

    render(React.createElement(MinutesDetailPage));
    await waitFor(() => expect(screen.getByTestId('edit-minutes-btn')).toBeInTheDocument());

    // Enter edit mode
    fireEvent.click(screen.getByTestId('edit-minutes-btn'));
    await waitFor(() => expect(screen.getByTestId('minutes-content-textarea')).toBeInTheDocument());

    // Verify it is a real textarea that accepts input
    const textarea = screen.getByTestId('minutes-content-textarea');
    expect(textarea.tagName.toLowerCase()).toBe('textarea');
  });
});