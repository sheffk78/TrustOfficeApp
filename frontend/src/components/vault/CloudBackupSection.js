import { useState, useEffect, useCallback } from 'react';
import { Cloud, HardDrive, RefreshCw, CheckCircle2, AlertCircle, Loader2, CloudUpload } from 'lucide-react';
import { fetchWithAuth } from '@/utils/api';
import { toast } from 'sonner';
import ProtonConnectModal from './ProtonConnectModal';
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog';

const PROVIDER_LABELS = {
  google_drive: 'Google Drive',
  dropbox: 'Dropbox',
  onedrive: 'OneDrive',
  proton_drive: 'Proton Drive',
};

const OAUTH_ERROR_MESSAGES = {
  access_denied: 'Cloud provider connection was canceled or denied. Your existing backup connections are unchanged. Try again when you are ready.',
  token_exchange_failed: 'The cloud provider could not complete the connection. Your existing backup connections are unchanged. Please try again.',
  missing_params: 'The cloud provider returned an incomplete connection response. Your existing backup connections are unchanged. Please try again.',
  invalid_provider: 'That cloud provider is not available for backup. Your existing backup connections are unchanged.',
  no_access_token: 'The cloud provider did not grant backup access. Your existing backup connections are unchanged. Please reconnect.',
  no_refresh_token: 'The cloud provider did not grant ongoing backup access. Your existing backup connections are unchanged. Please reconnect.',
  server_config: 'Cloud backup is not configured correctly right now. Your existing backup connections are unchanged. Please try again later or contact support.',
};
const GENERIC_OAUTH_ERROR = 'The cloud provider connection was not completed. Your existing backup connections are unchanged. Please try again.';
const GENERIC_BACKUP_ERROR = 'The latest backup could not be completed. Try Back Up Now again; if it still fails, reconnect this provider.';

export function backupOAuthMessage(code) {
  if (code && /^state_\d{3}$/.test(code)) {
    return 'The connection attempt expired or could not be verified. Your existing backup connections are unchanged. Please start again.';
  }
  return OAUTH_ERROR_MESSAGES[code] || GENERIC_OAUTH_ERROR;
}

// Backup history predates a structured, public error schema. Only expose exact
// known safe sentences; never echo stored provider codes, paths, or responses.
function safeBackupError(value) {
  if (typeof value !== 'string') return null;
  const normalized = value.split(/\s+/).join(' ').trim();
  if (!normalized) return null;
  if (/^The provider could not complete the operation\. Please reconnect or try again\.$/.test(normalized)) {
    return normalized;
  }
  if (/authorization failed|No refresh token is stored|did not return an access token|returned an invalid (?:token|refresh token)/i.test(normalized)) {
    return 'The cloud provider authorization needs attention. Reconnect this provider, then try the backup again.';
  }
  if (/rate-limited/i.test(normalized)) return 'The cloud provider is temporarily limiting requests. Please try the backup again later.';
  if (/insufficient storage/i.test(normalized)) return 'The cloud provider does not have enough available storage. Free up space or choose another provider.';
  if (/path conflict/i.test(normalized)) return 'A file or folder conflict prevented the backup. Try Back Up Now again; if it still fails, contact support.';
  if (/Manifest upload failed/i.test(normalized)) return 'Document files were uploaded, but the backup record could not be saved. Run the backup again to finish it.';
  if (/could not be reached|unreachable|unavailable|could not complete the operation/i.test(normalized)) {
    return 'The cloud provider could not complete the operation. Please try again; if it still fails, reconnect this provider.';
  }
  return null;
}

function backupResult(conn) {
  const status = conn.last_backup_status;
  const docs = Number.isFinite(conn.last_backup_doc_count) ? conn.last_backup_doc_count : 0;
  const failed = Number.isFinite(conn.last_backup_failed_count) ? conn.last_backup_failed_count : 0;
  const safeError = safeBackupError(conn.last_backup_error);
  if (status === 'in_progress') return { icon: Loader2, label: 'Latest backup: In progress', text: 'Backup in progress. Connection remains active.', color: 'text-info', spin: true };
  if (status === 'success') return { icon: CheckCircle2, label: 'Latest backup: Succeeded', text: `${docs} document${docs === 1 ? '' : 's'} backed up in the latest run.`, color: 'text-success', spin: false };
  if (status === 'partial') {
    return {
      icon: AlertCircle,
      label: 'Latest backup: Partial',
      text: `${docs} document${docs === 1 ? '' : 's'} backed up; ${failed} document${failed === 1 ? '' : 's'} failed. ${safeError || 'Run the backup again to finish the remaining work.'}`,
      color: 'text-warning',
      spin: false,
    };
  }
  if (status === 'failed') return { icon: AlertCircle, label: 'Latest backup: Failed', text: safeError || GENERIC_BACKUP_ERROR, color: 'text-error', spin: false };
  if (status === 'connected') return { icon: Cloud, label: 'Latest backup: None yet', text: 'Connection established. The first backup has not run yet.', color: 'text-info', spin: false };
  return { icon: Cloud, label: 'Latest backup: None recorded', text: 'No completed backup has been recorded for this connection.', color: 'text-muted-foreground', spin: false };
}

const PROVIDER_ICONS = {
  google_drive: DriveIcon,
  dropbox: DropboxIcon,
  onedrive: OneDriveIcon,
  proton_drive: ProtonIcon,
};

// Official brand marks — Google Drive four-color triangle (Google brand asset, viewBox 0 0 87.3 78),
// Dropbox official glyph, OneDrive official cloud (Simple Icons, CC0, viewBox 0 0 24 24),
// Proton Drive stylised mark (#6D4AFF).
function DriveIcon({ className }) {
  return (
    <svg className={className} viewBox="0 0 87.3 78" xmlns="http://www.w3.org/2000/svg">
      <path d="m6.6 66.85 3.85 6.65c.8 1.4 1.95 2.5 3.3 3.3l13.75-23.8h-27.5c0 1.55.4 3.1 1.2 4.5z" fill="#0066da"/>
      <path d="m43.65 25-13.75-23.8c-1.35.8-2.5 1.9-3.3 3.3l-25.4 44a9.06 9.06 0 0 0 -1.2 4.5h27.5z" fill="#00ac47"/>
      <path d="m73.55 76.8c1.35-.8 2.5-1.9 3.3-3.3l1.6-2.75 7.65-13.25c.8-1.4 1.2-2.95 1.2-4.5h-27.502l5.852 11.5z" fill="#ea4335"/>
      <path d="m43.65 25 13.75-23.8c-1.35-.8-2.9-1.2-4.5-1.2h-18.5c-1.6 0-3.15.45-4.5 1.2z" fill="#00832d"/>
      <path d="m59.8 53h-32.3l-13.75 23.8c1.35.8 2.9 1.2 4.5 1.2h50.8c1.6 0 3.15-.45 4.5-1.2z" fill="#2684fc"/>
      <path d="m73.4 26.5-12.7-22c-.8-1.4-1.95-2.5-3.3-3.3l-13.75 23.8 16.15 28h27.45c0-1.55-.4-3.1-1.2-4.5z" fill="#ffba00"/>
    </svg>
  );
}

function DropboxIcon({ className }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="#0061FF" xmlns="http://www.w3.org/2000/svg">
      <path d="M6 1.807L0 5.629l6 3.822 6.001-3.822L6 1.807zM18 1.807l-6 3.822 6 3.822 6-3.822-6-3.822zM0 13.274l6 3.822 6.001-3.822L6 9.452l-6 3.822zM18 9.452l-6 3.822 6 3.822 6-3.822-6-3.822zM6 18.371l6.001 3.822 6-3.822-6-3.822L6 18.371z"/>
    </svg>
  );
}

function OneDriveIcon({ className }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="#0078D4" xmlns="http://www.w3.org/2000/svg">
      <path d="M19.453 9.95q.961.058 1.787.468.826.41 1.442 1.066.615.657.966 1.512.352.856.352 1.816 0 1.008-.387 1.893-.386.885-1.049 1.547-.662.662-1.546 1.049-.885.387-1.893.387H6q-1.242 0-2.332-.475-1.09-.475-1.904-1.29-.815-.814-1.29-1.903Q0 14.93 0 13.688q0-.985.31-1.887.311-.903.862-1.658.55-.756 1.324-1.325.774-.568 1.711-.861.434-.129.85-.187.416-.06.861-.082h.012q.515-.786 1.207-1.413.691-.627 1.5-1.066.808-.44 1.705-.668.896-.229 1.845-.229 1.278 0 2.456.417 1.177.416 2.144 1.16.967.744 1.658 1.78.692 1.038 1.008 2.28zm-7.265-4.137q-1.325 0-2.52.544-1.195.545-2.04 1.565.446.117.85.299.405.181.792.416l4.78 2.86 2.731-1.15q.27-.117.545-.204.276-.088.58-.147-.293-.937-.855-1.705-.563-.768-1.319-1.318-.755-.551-1.658-.856-.902-.304-1.886-.304zM2.414 16.395l9.914-4.184-3.832-2.297q-.586-.351-1.23-.539-.645-.188-1.325-.188-.914 0-1.722.364-.809.363-1.412.978-.604.616-.955 1.436-.352.82-.352 1.723 0 .703.234 1.423.235.721.68 1.284zm16.711 1.793q.563 0 1.078-.176.516-.176.961-.516l-7.23-4.324-10.301 4.336q.527.328 1.13.504.604.175 1.237.175zm3.012-1.852q.363-.727.363-1.523 0-.774-.293-1.407t-.791-1.072q-.498-.44-1.166-.68-.668-.24-1.406-.24-.422 0-.838.1t-.815.252q-.398.152-.785.334-.386.181-.761.345Z"/>
    </svg>
  );
}

function ProtonIcon({ className }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="#6D4AFF" xmlns="http://www.w3.org/2000/svg">
      <path d="M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm4.64 6.8c-.15 1.58-.8 5.42-1.13 7.19-.14.75-.42 1-.68 1.03-.58.05-1.02-.38-1.58-.75-.88-.58-1.38-.94-2.23-1.5-.99-.65-.35-1.01.22-1.59.15-.15 2.71-2.48 2.76-2.69a.2.2 0 0 0-.05-.18c-.06-.05-.14-.03-.21-.02-.09.02-1.49.95-4.22 2.79-.4.27-.76.41-1.08.4-.36-.01-1.04-.2-1.55-.37-.63-.2-1.12-.31-1.08-.66.02-.18.27-.36.74-.55 2.92-1.27 4.86-2.11 5.83-2.51 2.78-1.16 3.35-1.36 3.73-1.36.08 0 .27.02.39.12.1.08.13.19.14.27-.01.06.01.24 0 .38z"/>
    </svg>
  );
}

export default function CloudBackupSection({ selectedTrust }) {
  const [connections, setConnections] = useState([]);
  const [stats, setStats] = useState({ total_documents: 0, backed_up_documents: 0 });
  const [loading, setLoading] = useState(true);
  const [backupRunning, setBackupRunning] = useState(false);
  const [showConnectModal, setShowConnectModal] = useState(false);
  const [showProtonModal, setShowProtonModal] = useState(false);
  const [oauthResult, setOauthResult] = useState(null);
  const [disconnectProvider, setDisconnectProvider] = useState(null);

  const loadStatus = useCallback(async () => {
    try {
      const resp = await fetchWithAuth('/backup/status');
      if (resp.ok) {
        const data = await resp.json();
        setConnections(data.connections || []);
        setStats(data.stats || { total_documents: 0, backed_up_documents: 0 });
      }
    } catch (e) {
      console.error('Failed to load backup status:', e);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadStatus();
    // Check for OAuth callback success / error
    const params = new URLSearchParams(window.location.search);
    if (params.get('backup_connected') === 'true') {
      const message = 'Cloud backup connected. Your first backup will run on the next backup cycle.';
      setOauthResult({ type: 'success', message });
      toast.success(message);
    }
    const backupError = params.get('backup_error');
    if (backupError) {
      const message = backupOAuthMessage(backupError);
      setOauthResult({ type: 'error', message });
      toast.error(message);
    }
    if (params.has('backup_connected') || params.has('backup_error')) {
      // Remove only consumed backup params; preserve unrelated deep links.
      params.delete('backup_connected');
      params.delete('backup_error');
      const search = params.toString();
      window.history.replaceState({}, '', `${window.location.pathname}${search ? `?${search}` : ''}${window.location.hash}`);
    }
  }, [loadStatus]);

  const connectProvider = async (provider) => {
    try {
      const resp = await fetchWithAuth(`/backup/oauth/connect?provider=${provider}`);
      if (resp.ok) {
        const { auth_url } = await resp.json();
        window.location.href = auth_url;
      } else {
        await resp.json().catch(() => ({}));
        toast.error('Could not start the cloud provider connection. Please try again.');
      }
    } catch (e) {
      toast.error('Connection failed. Please try again.');
    }
  };

  const triggerBackup = async () => {
    setBackupRunning(true);
    try {
      const resp = await fetchWithAuth('/backup/trigger', { method: 'POST' });
      if (resp.ok) {
        const data = await resp.json();
        const results = Object.values(data.result || {});
        const complete = results.filter((r) => r.status === 'success').length;
        const partial = results.filter((r) => r.status === 'partial').length;
        const failed = results.filter((r) => r.status === 'failed' || r.error).length;
        if (complete === results.length && results.length > 0) {
          toast.success(data.message || `Backup complete: ${complete} provider(s) succeeded`);
        } else {
          const summary = `Backup needs attention: ${complete} complete, ${partial} partial, ${failed} failed.`;
          toast.error(summary);
        }
        loadStatus();
      } else {
        await resp.json().catch(() => ({}));
        toast.error('Backup failed. Please try again.');
      }
    } catch (e) {
      toast.error('Backup failed. Please try again.');
    } finally {
      setBackupRunning(false);
    }
  };

  const startProtonConnect = () => setShowProtonModal(true);

  const disconnect = async (provider) => {
    const label = PROVIDER_LABELS[provider] || 'Proton Drive';
    try {
      const resp = await fetchWithAuth(`/backup/disconnect?provider=${provider}`, { method: 'DELETE' });
      if (resp.ok) {
        toast.success(`${label} disconnected. Your cloud files are unchanged.`);
        setDisconnectProvider(null);
        loadStatus();
      } else {
        toast.error('Failed to disconnect');
      }
    } catch (e) {
      toast.error('Failed to disconnect');
    }
  };

  const formatDate = (isoStr) => {
    if (!isoStr) return 'Never';
    try {
      return new Date(isoStr).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric', hour: 'numeric', minute: '2-digit' });
    } catch {
      return 'Unknown';
    }
  };

  const formatStatus = (conn) => {
    const incomplete = conn.is_active !== true || ['pending', 'failed', 'expired'].includes(conn.status);
    return {
      ...backupResult(conn),
      connectionLabel: incomplete ? 'Connection incomplete' : 'Connected',
    };
  };

  if (loading) {
    return (
      <div className="card-trust corner-mark p-6 mb-6 animate-pulse">
        <div className="h-6 bg-navy/10 w-1/3 mb-4"></div>
        <div className="h-10 bg-navy/10 w-1/2"></div>
      </div>
    );
  }

  return (
    <div className="card-trust p-6 mb-6">
      {/* Header */}
      <div className="flex items-center gap-2 mb-4">
        <CloudUpload className="w-5 h-5 text-navy" />
        <h3 className="text-lg font-semibold text-navy">Cloud Backup</h3>
      </div>

      {oauthResult && (
        <div
          className={`mb-4 border p-3 text-sm break-words ${oauthResult.type === 'error' ? 'border-error/30 bg-error/5 text-error' : 'border-success/30 bg-success/5 text-success'}`}
          role={oauthResult.type === 'error' ? 'alert' : 'status'}
          aria-live={oauthResult.type === 'error' ? 'assertive' : 'polite'}
          aria-atomic="true"
          data-testid="backup-oauth-result"
        >
          {oauthResult.message}
        </div>
      )}

      {/* Connected providers */}
      {connections.length > 0 ? (
        <div className="space-y-4">
          {/* Global stats — shown once, not per-provider */}
          <div className="flex items-center gap-4 text-xs text-muted-foreground">
            <span data-testid="global-backup-stats">
              {stats.backed_up_documents} of {stats.total_documents} documents backed up across all providers
            </span>
          </div>
          {stats.total_documents > 0 && (
            <div className="w-full h-1.5 bg-navy/10 rounded-full overflow-hidden">
              <div
                className="h-full bg-success transition-all"
                style={{ width: `${(stats.backed_up_documents / stats.total_documents) * 100}%` }}
              />
            </div>
          )}

          {connections.map((conn) => {
            const StatusIcon = formatStatus(conn).icon;
            const ProviderIcon = PROVIDER_ICONS[conn.provider] || Cloud;
            const providerLabel = PROVIDER_LABELS[conn.provider] || 'Proton Drive';
            const status = formatStatus(conn);
            return (
              <div key={conn.provider} className="min-w-0 border border-navy/20 p-4" data-testid={`connection-${conn.provider}`}>
                <div className="flex flex-wrap items-start justify-between gap-2 mb-3">
                  <div className="flex min-w-0 flex-wrap items-center gap-2">
                    <ProviderIcon className="w-5 h-5 shrink-0" />
                    <span className="font-medium text-navy break-words">{providerLabel}</span>
                    <span className={`text-xs px-2 py-0.5 rounded-full ${status.connectionLabel === 'Connected' ? 'bg-success/10 text-success' : 'bg-warning/10 text-warning'}`} data-testid={`badge-connected-${conn.provider}`}>{status.connectionLabel}</span>
                  </div>
                  <button
                    onClick={() => setDisconnectProvider(conn.provider)}
                    className="min-h-11 px-2 text-xs text-muted-foreground hover:text-error transition-colors"
                    data-testid={`disconnect-${conn.provider}`}
                    aria-label={`Disconnect ${providerLabel}`}
                  >
                    Disconnect
                  </button>
                </div>

                <div
                  className="min-w-0 text-sm mb-3"
                  role={conn.last_backup_status === 'failed' ? 'alert' : 'status'}
                  aria-live={conn.last_backup_status === 'failed' ? 'assertive' : 'polite'}
                  aria-atomic="true"
                  data-testid={`latest-backup-${conn.provider}`}
                >
                  <div className="flex items-start gap-2 min-w-0">
                    <StatusIcon className={`w-4 h-4 mt-0.5 shrink-0 ${status.color} ${status.spin ? 'animate-spin' : ''}`} aria-hidden="true" />
                    <div className="min-w-0 break-words [overflow-wrap:anywhere]">
                      <p className={`font-medium ${status.color}`}>{status.label}</p>
                      <p className="text-muted-foreground mt-1">{status.text}</p>
                    </div>
                  </div>
                  <p className="mt-2 font-mono text-xs text-muted-foreground break-words">
                    Latest backup time: <time dateTime={conn.last_backup_at || undefined}>{formatDate(conn.last_backup_at)}</time>
                  </p>
                </div>

                {/* Per-provider truth-in-display */}
                <div className="text-xs text-muted-foreground mb-3 break-words" data-testid={`provider-stats-${conn.provider}`}>
                  Latest run: {conn.last_backup_doc_count || 0} backed up, {conn.last_backup_failed_count || 0} failed
                </div>

                {/* Actions */}
                <div className="flex gap-2 items-center flex-wrap">
                  <button
                    onClick={triggerBackup}
                    disabled={backupRunning}
                    className="btn-primary text-sm px-4 py-2 flex items-center gap-2 disabled:opacity-50"
                    data-testid="backup-now-btn"
                  >
                    <RefreshCw className={`w-3.5 h-3.5 ${backupRunning ? 'animate-spin' : ''}`} />
                    {backupRunning ? 'Backing up...' : 'Back Up Now'}
                  </button>
                  <div className="text-xs text-muted-foreground flex items-center gap-1">
                    <span>Automatic backup every Sunday at 2:00 AM UTC. You can also back up manually anytime.</span>
                  </div>
                </div>

                {/* Folder destination note */}
                <div className="mt-3 text-xs text-muted-foreground flex items-start gap-1.5">
                  <HardDrive className="w-3.5 h-3.5 mt-0.5 flex-shrink-0" />
                  <span>
                    Files back up automatically to a <strong>TrustOffice-Backup</strong> folder in your {providerLabel} (organized by document type).
                  </span>
                </div>
              </div>
            );
          })}

          {/* Add another provider */}
          <button
            onClick={() => setShowConnectModal(true)}
            className="text-sm text-navy hover:underline flex items-center gap-1"
          >
            <HardDrive className="w-4 h-4" />
            Connect another provider
          </button>
        </div>
      ) : (
        /* Not connected — show connect options */
        <div>
          <p className="text-sm text-muted-foreground mb-4">
            Automatically back up your vault documents to your own cloud storage account.
            Files are organized by category and backed up weekly.
          </p>
          <div className="flex flex-wrap gap-3">
            {Object.entries(PROVIDER_LABELS).map(([key, label]) => {
              const Icon = PROVIDER_ICONS[key] || Cloud;
              return (
                <button
                  key={key}
                  onClick={() => key === 'proton_drive' ? startProtonConnect() : connectProvider(key)}
                  className="border border-navy/20 px-4 py-3 hover:border-navy hover:bg-navy/5 transition-all flex items-center gap-2 group"
                  data-testid={`connect-${key}`}
                >
                  <Icon className="w-5 h-5" />
                  <span className="text-sm font-medium text-navy/70 group-hover:text-navy">
                    Connect {label}
                  </span>
                </button>
              );
            })}
          </div>

          {/* Folder destination note for not-connected state */}
          <div className="mt-4 text-xs text-muted-foreground flex items-start gap-1.5">
            <HardDrive className="w-3.5 h-3.5 mt-0.5 flex-shrink-0" />
            <span>
              Once connected, files back up automatically to a <strong>TrustOffice-Backup</strong> folder in your cloud storage (organized by document type).
            </span>
          </div>
        </div>
      )}

      {/* Info note */}
      <div className="mt-4 flex items-start gap-2 text-xs text-muted-foreground">
        <AlertCircle className="w-3.5 h-3.5 mt-0.5 flex-shrink-0" />
        <span>
          Your cloud credentials are never stored — we use secure OAuth tokens.
          Only files created by TrustOffice are accessible to us. Your data stays yours.
        </span>
      </div>

      <ProtonConnectModal
        open={showProtonModal}
        onClose={() => setShowProtonModal(false)}
        onConnected={loadStatus}
      />

      <AlertDialog open={!!disconnectProvider} onOpenChange={(nextOpen) => { if (!nextOpen) setDisconnectProvider(null); }}>
        <AlertDialogContent className="border-navy/20 bg-background">
          <AlertDialogHeader>
            <AlertDialogTitle className="font-serif text-navy">Disconnect {PROVIDER_LABELS[disconnectProvider] || 'cloud backup'}?</AlertDialogTitle>
            <AlertDialogDescription>
              Automatic and manual backups from TrustOffice will stop. Files already stored in your cloud account are unchanged.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Keep connection</AlertDialogCancel>
            <AlertDialogAction className="bg-error text-white hover:bg-error/90" onClick={() => disconnect(disconnectProvider)}>
              Disconnect backup
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}