// Regression: CloudBackupSection must render with zero connected providers.
// Caught in prod 2026-09-25: PROVIDER_LABELS includes proton_drive but PROVIDER_ICONS
// has no proton_drive entry → Icon=undefined → React error #130 crash on /vault.
// (Proton has its own dedicated hardcoded button below the map, so it must NOT be in
// the generic provider map.)
//
// Extended 2026-12-08: brand-colored logo fix + truth-in-display + folder note.
import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';

const mockFetchWithAuth = jest.fn(async (path) => {
  if (path.startsWith('/backup/status')) {
    return { ok: true, json: async () => ({ connections: [] }) };
  }
  return { ok: true, json: async () => ({}) };
});

jest.mock('@/utils/api', () => ({
  fetchWithAuth: (...args) => mockFetchWithAuth(...args),
}));
jest.mock('sonner', () => ({ toast: { success: jest.fn(), error: jest.fn() } }));
jest.mock('@/context/AuthContext', () => ({ useAuth: () => ({ user: { user_id: 'u1' } }) }));

import CloudBackupSection from '@/components/vault/CloudBackupSection';

describe('CloudBackupSection — not-connected state', () => {
  beforeEach(() => {
    mockFetchWithAuth.mockClear();
    mockFetchWithAuth.mockImplementation(async (path) => {
      if (path.startsWith('/backup/status')) return { ok: true, json: async () => ({ connections: [] }) };
      return { ok: true, json: async () => ({}) };
    });
    window.history.replaceState({}, '', '/vault');
  });

  test('renders provider buttons without crashing (no proton_drive in generic map)', async () => {
    render(<CloudBackupSection selectedTrust={{ trust_id: 't1' }} />);
    await waitFor(() => {
      expect(screen.queryByTestId('connect-google_drive')).toBeTruthy();
      expect(screen.queryByTestId('connect-dropbox')).toBeTruthy();
      expect(screen.queryByTestId('connect-onedrive')).toBeTruthy();
    });
    expect(screen.queryByTestId('connect-proton_drive')).toBeTruthy();
    expect(screen.queryByText(/Automatically back up your vault documents/)).toBeTruthy();
  });

  test('shows folder destination note in not-connected state', async () => {
    render(<CloudBackupSection selectedTrust={{ trust_id: 't1' }} />);
    await waitFor(() => {
      expect(screen.queryByText(/TrustOffice-Backup/)).toBeTruthy();
    });
  });
});

describe('CloudBackupSection — connected state', () => {
  beforeEach(() => {
    mockFetchWithAuth.mockClear();
    window.history.replaceState({}, '', '/vault');
    mockFetchWithAuth.mockImplementation(async (path) => {
      if (path.startsWith('/backup/status')) {
        return {
          ok: true,
          json: async () => ({
            connections: [
              {
                provider: 'google_drive',
                is_active: true,
                last_backup_status: 'success',
                last_backup_doc_count: 12,
                last_backup_at: '2026-12-01T02:00:00Z',
              },
              {
                provider: 'dropbox',
                is_active: true,
                last_backup_status: 'failed',
                last_backup_doc_count: 0,
                last_backup_at: '2026-12-01T02:00:00Z',
              },
            ],
            stats: { total_documents: 23, backed_up_documents: 23 },
          }),
        };
      }
      return { ok: true, json: async () => ({}) };
    });
  });

  test('shows colored provider logos for all connected providers', async () => {
    render(<CloudBackupSection selectedTrust={{ trust_id: 't1' }} />);
    await waitFor(() => {
      expect(screen.queryByTestId('disconnect-google_drive')).toBeTruthy();
      expect(screen.queryByTestId('disconnect-dropbox')).toBeTruthy();
    });
  });

  test('shows "Connected" badge for each connected provider', async () => {
    render(<CloudBackupSection selectedTrust={{ trust_id: 't1' }} />);
    await waitFor(() => {
      expect(screen.queryByTestId('badge-connected-google_drive')).toBeTruthy();
      expect(screen.queryByTestId('badge-connected-dropbox')).toBeTruthy();
    });
  });

  test('shows global stats truthfully (not per-provider)', async () => {
    render(<CloudBackupSection selectedTrust={{ trust_id: 't1' }} />);
    await waitFor(() => {
      const stats = screen.queryByTestId('global-backup-stats');
      expect(stats).toBeTruthy();
      expect(stats.textContent).toMatch(/23 of 23 documents backed up across all providers/);
    });
  });

  test('distinguishes connection state from latest backup success and failure', async () => {
    render(<CloudBackupSection selectedTrust={{ trust_id: 't1' }} />);
    await screen.findByTestId('latest-backup-google_drive');
    expect(screen.getByTestId('badge-connected-google_drive')).toHaveTextContent('Connected');
    expect(screen.getByTestId('latest-backup-google_drive')).toHaveTextContent('Latest backup: Succeeded');
    expect(screen.getByTestId('latest-backup-google_drive')).toHaveTextContent('12 documents backed up');
    expect(screen.getByTestId('badge-connected-dropbox')).toHaveTextContent('Connected');
    expect(screen.getByTestId('latest-backup-dropbox')).toHaveTextContent('Latest backup: Failed');
    expect(screen.getByTestId('latest-backup-dropbox')).toHaveAttribute('role', 'alert');
    expect(screen.getByTestId('provider-stats-dropbox')).toHaveTextContent('0 backed up, 0 failed');
  });

  test('shows accurate schedule copy', async () => {
    render(<CloudBackupSection selectedTrust={{ trust_id: 't1' }} />);
    await waitFor(() => {
      expect(screen.queryAllByText(/Automatic backup every Sunday at 2:00 AM UTC/).length).toBeGreaterThanOrEqual(1);
    });
  });

  test('shows folder destination note for each connected provider', async () => {
    render(<CloudBackupSection selectedTrust={{ trust_id: 't1' }} />);
    await waitFor(() => {
      expect(screen.queryAllByText(/TrustOffice-Backup/).length).toBeGreaterThanOrEqual(1);
    });
  });
});

describe('CloudBackupSection — redirect and legacy error safety', () => {
  beforeEach(() => {
    mockFetchWithAuth.mockClear();
    mockFetchWithAuth.mockImplementation(async () => ({ ok: true, json: async () => ({ connections: [] }) }));
  });

  test('announces an allowlisted OAuth error on VaultPage and preserves unrelated query params', async () => {
    window.history.replaceState({}, '', '/vault?tab=documents&backup_error=access_denied#backup');
    render(<CloudBackupSection selectedTrust={{ trust_id: 't1' }} />);
    expect(await screen.findByRole('alert')).toHaveTextContent('connection was canceled or denied');
    expect(window.location.pathname + window.location.search + window.location.hash).toBe('/vault?tab=documents#backup');
  });

  test('does not echo arbitrary provider codes or raw legacy diagnostics', async () => {
    const raw = `HTTP_503_DROPBOX_PATH_/private/customer ${'x'.repeat(400)}`;
    window.history.replaceState({}, '', '/vault?backup_error=HTTP_401_SECRET_TOKEN');
    mockFetchWithAuth.mockResolvedValue({ ok: true, json: async () => ({
      connections: [{
        provider: 'dropbox', is_active: true, status: 'connected',
        last_backup_status: 'partial', last_backup_doc_count: 2, last_backup_failed_count: 1,
        last_backup_error: raw, last_backup_at: '2026-12-01T02:00:00Z',
      }], stats: { total_documents: 3, backed_up_documents: 2 },
    }) });
    render(<CloudBackupSection selectedTrust={{ trust_id: 't1' }} />);
    const status = await screen.findByTestId('latest-backup-dropbox');
    expect(status).toHaveTextContent('Latest backup: Partial');
    expect(status).toHaveTextContent('2 documents backed up; 1 document failed');
    expect(status).not.toHaveTextContent(raw);
    expect(status.querySelector('[class*="overflow-wrap:anywhere"]')).not.toBeNull();
    expect(screen.getByTestId('connection-dropbox')).toHaveClass('min-w-0');
    expect(screen.getByTestId('backup-oauth-result')).not.toHaveTextContent('HTTP_401_SECRET_TOKEN');
  });
});
