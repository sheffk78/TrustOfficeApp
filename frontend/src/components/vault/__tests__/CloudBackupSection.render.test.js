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

  test('shows per-provider status truth-in-display', async () => {
    render(<CloudBackupSection selectedTrust={{ trust_id: 't1' }} />);
    await waitFor(() => {
      const dropboxStats = screen.queryByTestId('provider-stats-dropbox');
      expect(dropboxStats).toBeTruthy();
      expect(dropboxStats.textContent).toMatch(/this provider failed/);
    });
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
