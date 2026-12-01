import React from 'react';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom';
import AttentionPanel from '@/components/AttentionPanel';
import { useAuth } from '@/context/AuthContext';
import { fetchWithAuth } from '@/utils/api';

jest.mock('@/context/AuthContext', () => ({ useAuth: jest.fn() }));
jest.mock('@/utils/api', () => ({ fetchWithAuth: jest.fn() }));

jest.mock('lucide-react', () => {
  const Stub = (props) => <span data-testid="icon" {...props} />;
  return new Proxy({}, { get: () => Stub });
});

describe('AttentionPanel', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    useAuth.mockReturnValue({ selectedTrust: { trust_id: 'trust_1' }, activeTrustId: 'trust_1' });
  });

  it('renders 2 findings with correct titles and navigates on action click', async () => {
    const navigate = jest.fn();
    jest.spyOn(require('react-router-dom'), 'useNavigate').mockReturnValue(navigate);
    fetchWithAuth.mockResolvedValue({
      ok: true,
      json: async () => ({
        findings: [
          {
            check_id: 'chk_1',
            title: 'Missing successor trustee',
            detail: 'No successor trustee is on file.',
            why_it_matters: 'A successor ensures continuity.',
            evidence: [{ label: 'Trustee count', value: '1' }],
            deep_link: '/settings',
            severity: 'attention',
          },
          {
            check_id: 'chk_2',
            title: 'Quarterly minutes due',
            detail: 'Q4 minutes have not been recorded.',
            why_it_matters: 'Regular minutes support defensibility.',
            evidence: [{ label: 'Last entry', value: '2026-08-15' }],
            deep_link: '/minutes',
            severity: 'info',
          },
        ],
      }),
    });

    render(<AttentionPanel />);
    await waitFor(() => expect(screen.getByText('Missing successor trustee')).toBeInTheDocument());
    expect(screen.getByText('Quarterly minutes due')).toBeInTheDocument();
    expect(screen.getByTestId('attention-finding-chk_1')).toBeInTheDocument();
    expect(screen.getByTestId('attention-finding-chk_2')).toBeInTheDocument();

    fireEvent.click(screen.getByTestId('attention-action-chk_1'));
    await waitFor(() => expect(navigate).toHaveBeenCalledWith('/settings'));
  });

  it('POSTs dismiss and removes the row from the list', async () => {
    fetchWithAuth
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          findings: [
            {
              check_id: 'chk_1',
              title: 'Missing successor trustee',
              detail: 'No successor trustee is on file.',
              why_it_matters: 'A successor ensures continuity.',
              evidence: [{ label: 'Trustee count', value: '1' }],
              deep_link: '/settings',
              severity: 'attention',
            },
          ],
        }),
      })
      .mockResolvedValueOnce({ ok: true, json: async () => ({}) });

    render(<AttentionPanel />);
    await waitFor(() => expect(screen.getByText('Missing successor trustee')).toBeInTheDocument());

    fireEvent.click(screen.getByTestId('attention-dismiss-chk_1'));
    await waitFor(() => expect(screen.queryByText('Missing successor trustee')).not.toBeInTheDocument());
    expect(fetchWithAuth).toHaveBeenLastCalledWith(
      '/attention/dismiss',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ check_id: 'chk_1', trust_id: 'trust_1' }),
      })
    );
  });

  it('renders empty state line when findings is empty', async () => {
    fetchWithAuth.mockResolvedValue({ ok: true, json: async () => ({ findings: [] }) });
    render(<AttentionPanel />);
    await waitFor(() =>
      expect(screen.getByText(/Nothing pending\. Your trust records are up to date in TrustOffice\./)).toBeInTheDocument()
    );
  });

  it('renders quiet fallback on error and dashboard still renders', async () => {
    fetchWithAuth.mockResolvedValue({ ok: false, status: 500, json: async () => ({}) });
    render(<AttentionPanel />);
    await waitFor(() => expect(screen.getByTestId('attention-error')).toBeInTheDocument());
    expect(screen.getByTestId('attention-panel')).toBeInTheDocument();
  });

  it('fetches with trust_id matching selectedTrust pattern', async () => {
    fetchWithAuth.mockResolvedValue({ ok: true, json: async () => ({ findings: [] }) });
    render(<AttentionPanel />);
    await waitFor(() =>
      expect(fetchWithAuth).toHaveBeenCalledWith('/attention?trust_id=trust_1')
    );
  });
});
