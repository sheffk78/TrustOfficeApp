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
import { toast } from 'sonner';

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
    other_attendees_text: 'Original Advisor',
    template_data: {
      generated_document: 'Original full document with bank and Schedule A data.',
      decisions_text: 'Original full document with bank and Schedule A data.',
      trustees_present: ['Alice', 'Bob'],
      participants_text: 'Alice, Bob',
      other_attendees_text: 'Original Advisor',
      bank_name: 'First Bank',
      account_last4: '1234',
      initial_deposit: '$2,560.00',
      pdf_agreement: 'Accepted for the PDF record',
      add_to_schedule_a: true,
      preserve_this_section: 'Untouched structured content',
    },
    sections: [],
    ...overrides,
  };
}

describe('MinutesDetailPage editor (Phase 2 scope check)', () => {
  beforeEach(() => {
    mockFetchWithAuth.mockReset();
    mockNavigate.mockReset();
    toast.success.mockClear();
    toast.error.mockClear();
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

  it('saves full template content through the template route', async () => {
    mockFetchWithAuth.mockResolvedValue({ ok: true, json: async () => makeDraftMinutes() });
    render(React.createElement(MinutesDetailPage));
    await waitFor(() => expect(screen.getByTestId('edit-minutes-btn')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('edit-minutes-btn'));
    fireEvent.change(await screen.findByTestId('minutes-content-textarea'), {
      target: { value: 'Full edited document beyond two hundred characters. '.repeat(12) },
    });
    fireEvent.change(screen.getByPlaceholderText('John Smith, Jane Doe'), { target: { value: 'Alice' } });
    fireEvent.change(screen.getByPlaceholderText('Bob Wilson (Attorney), Mary Smith (CPA)'), { target: { value: 'Updated Advisor' } });
    fireEvent.click(screen.getByTestId('save-minutes-btn'));

    await waitFor(() => expect(mockFetchWithAuth).toHaveBeenCalledWith('/minutes-templates/m1', expect.any(Object)));
    const [, options] = mockFetchWithAuth.mock.calls.find(([url]) => url === '/minutes-templates/m1');
    const payload = JSON.parse(options.body);
    expect(payload.generated_document.length).toBeGreaterThan(500);
    expect(payload.template_data.generated_document).toBe(payload.generated_document);
    expect(payload.template_data.decisions_text).toBe(payload.generated_document);
    expect(payload.template_data.participants_text).toBe('Alice');
    expect(payload.template_data.other_attendees_text).toBe('Updated Advisor');
    expect(payload.template_data.trustees_present).toEqual(['Alice']);
    expect(payload.template_data).toMatchObject({
      bank_name: 'First Bank',
      account_last4: '1234',
      initial_deposit: '$2,560.00',
      pdf_agreement: 'Accepted for the PDF record',
      add_to_schedule_a: true,
      preserve_this_section: 'Untouched structured content',
    });
  });

  it.each([
    ['readable validation detail', { detail: 'Enter the bank name and exactly the last four account digits before finalizing.' }],
    ['structured Schedule A failure', { detail: { code: 'schedule_a_reconciliation' } }],
  ])('keeps the guarded finalize modal open and exposes %s', async (_label, errorPayload) => {
    mockFetchWithAuth.mockImplementation((url, options) => {
      if (url === '/minutes-templates/m1') return Promise.resolve({ ok: false, status: 503, json: async () => errorPayload });
      return Promise.resolve({ ok: true, json: async () => makeDraftMinutes() });
    });
    render(React.createElement(MinutesDetailPage));
    fireEvent.click(await screen.findByTestId('finalize-minutes-btn'));
    expect(await screen.findByRole('alertdialog', { name: 'Finalize These Minutes?' })).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('confirm-finalize-btn'));
    await waitFor(() => expect(toast.error).toHaveBeenCalled());
    expect(mockFetchWithAuth).toHaveBeenCalledWith('/minutes-templates/m1', { method: 'PUT', body: JSON.stringify({ status: 'final' }) });
    expect(toast.success).not.toHaveBeenCalled();
    expect(screen.getByRole('alertdialog')).toBeInTheDocument();
    const message = toast.error.mock.calls[0][0];
    expect(message).toMatch(/bank|assets|Schedule A/i);
    expect(message).not.toBe('schedule_a_reconciliation');
  });

  it('surfaces safe save detail and does not expose an internal failure code', async () => {
    mockFetchWithAuth.mockImplementation((url, options) => {
      if (url === '/minutes-templates/m1') return Promise.resolve({ ok: false, status: 503, json: async () => ({ detail: 'storage_backend_unavailable' }) });
      return Promise.resolve({ ok: true, json: async () => makeDraftMinutes() });
    });
    render(React.createElement(MinutesDetailPage));
    fireEvent.click(await screen.findByTestId('edit-minutes-btn'));
    fireEvent.click(screen.getByTestId('save-minutes-btn'));
    await waitFor(() => expect(toast.error).toHaveBeenCalled());
    expect(toast.error.mock.calls[0][0]).toMatch(/Failed to save changes/);
    expect(toast.error.mock.calls[0][0]).not.toContain('storage_backend_unavailable');
  });
});