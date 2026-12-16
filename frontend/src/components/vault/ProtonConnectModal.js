import { useEffect, useRef, useState } from 'react';
import { ExternalLink, Loader2, ShieldCheck, CheckCircle2, AlertCircle } from 'lucide-react';
import { fetchWithAuth } from '@/utils/api';
import { toast } from 'sonner';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';

const SAFE_PROTON_MESSAGES = new Set([
  'The Proton connection attempt expired. Please start again.',
  'The Proton session is not signed in. Please reconnect.',
  'The Proton bridge authorization failed. Please contact support.',
  'The Proton bridge is not configured. Please contact support.',
  'The Proton bridge could not be reached. Please try again later.',
  'The Proton bridge is unavailable. Please try again later.',
  'The Proton bridge returned an invalid response.',
]);
const PROTON_FAILURE_FALLBACK = 'Proton sign-in could not be completed. Close the Proton tab if it is still open, then try again.';

function safeProtonMessage(payload) {
  return SAFE_PROTON_MESSAGES.has(payload?.message) ? payload.message : PROTON_FAILURE_FALLBACK;
}

/**
 * Proton Drive connect dialog — session-fork flow. Authentication stays on
 * Proton's own site; this dialog only starts and polls the local handshake.
 */
export default function ProtonConnectModal({ open, onClose, onConnected }) {
  const [phase, setPhase] = useState('idle'); // idle | starting | ready | polling | complete | failed | expired | timeout
  const [signInUrl, setSignInUrl] = useState('');
  const [failureMessage, setFailureMessage] = useState('');
  const pollRef = useRef(null);
  const tabRef = useRef(null);
  const deadlineRef = useRef(null);
  const readyTimerRef = useRef(null);

  const stopPolling = () => {
    if (pollRef.current) { clearInterval(pollRef.current); pollRef.current = null; }
    if (deadlineRef.current) { clearTimeout(deadlineRef.current); deadlineRef.current = null; }
    if (readyTimerRef.current) { clearTimeout(readyTimerRef.current); readyTimerRef.current = null; }
  };

  useEffect(() => {
    if (!open) {
      stopPolling();
      setPhase('idle');
      setFailureMessage('');
      setSignInUrl('');
    }
    return stopPolling;
  }, [open]);

  const fail = (message) => {
    stopPolling();
    setFailureMessage(message || PROTON_FAILURE_FALLBACK);
    setPhase('failed');
  };

  const startConnect = async () => {
    stopPolling();
    setPhase('starting');
    setFailureMessage('');
    try {
      const resp = await fetchWithAuth('/backup/proton/connect/start', { method: 'POST' });
      const payload = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        fail(safeProtonMessage(payload));
        return;
      }
      if (typeof payload.sign_in_url !== 'string' || !payload.sign_in_url) {
        fail(PROTON_FAILURE_FALLBACK);
        return;
      }
      setSignInUrl(payload.sign_in_url);
      setPhase('ready');
      tabRef.current = window.open(payload.sign_in_url, '_blank', 'noopener');
      readyTimerRef.current = setTimeout(() => {
        setPhase((current) => current === 'ready' ? 'polling' : current);
        readyTimerRef.current = null;
      }, 1000);
      startPolling();
    } catch {
      fail('Could not reach the backup service. Please try again.');
    }
  };

  const startPolling = () => {
    stopPolling();
    // Each poll reads the body exactly once before branching on its fields.
    // Hard deadline: bridge TTL is 12 min; stop with buffer at ~11 min.
    deadlineRef.current = setTimeout(() => {
      stopPolling();
      setFailureMessage('The Proton sign-in session timed out. Please try again.');
      setPhase('timeout');
      toast.error('Sign-in session timed out. Please try again.');
    }, 11 * 60 * 1000);
    pollRef.current = setInterval(async () => {
      try {
        const resp = await fetchWithAuth('/backup/proton/connect/status', { method: 'POST' });
        // Read the body exactly once before branching on any of its fields.
        const payload = await resp.json().catch(() => ({}));
        if (resp.status === 404) {
          stopPolling();
          setFailureMessage('The Proton sign-in session expired. Please start again.');
          setPhase('expired');
          return;
        }
        if (!resp.ok) {
          fail(safeProtonMessage(payload));
          return;
        }
        if (payload.status === 'complete') {
          stopPolling();
          setPhase('complete');
          toast.success('Proton Drive connected!');
          if (tabRef.current && !tabRef.current.closed) tabRef.current.close();
          readyTimerRef.current = setTimeout(() => { onConnected?.(); onClose?.(); }, 900);
        } else if (payload.status === 'expired') {
          stopPolling();
          setFailureMessage('The Proton sign-in session expired. Please start again.');
          setPhase('expired');
        } else if (payload.status === 'failed') {
          fail(safeProtonMessage(payload));
        }
        // Pending/unknown nonterminal states leave polling active.
      } catch {
        // Network/parse failures are transient while the handshake is alive.
      }
    }, 3000);
  };

  const close = () => {
    stopPolling();
    onClose?.();
  };

  const terminalPhase = phase === 'failed' || phase === 'expired' || phase === 'timeout';
  const terminalMessage = phase === 'expired'
    ? 'The Proton sign-in session expired. Please start again.'
    : phase === 'timeout'
      ? 'The Proton sign-in session timed out. Please try again.'
      : failureMessage || PROTON_FAILURE_FALLBACK;

  return (
    <Dialog open={open} onOpenChange={(nextOpen) => { if (!nextOpen) close(); }}>
      <DialogContent
        className="border-navy/20 bg-white p-6"
        onEscapeKeyDown={(event) => { event.preventDefault(); close(); }}
        onPointerDownOutside={(event) => { event.preventDefault(); close(); }}
      >
        <DialogHeader className="pr-8">
          <div className="flex items-center gap-2">
            <ShieldCheck className="w-5 h-5 text-navy" aria-hidden="true" />
            <DialogTitle className="font-serif text-lg text-navy">Connect Proton Drive</DialogTitle>
          </div>
          <DialogDescription>
            Start a limited Proton Drive connection for TrustOffice backups.
          </DialogDescription>
        </DialogHeader>

        <div className="text-sm text-muted-foreground space-y-3 mb-5">
          <div className="flex items-start gap-2">
            <CheckCircle2 className="w-4 h-4 mt-0.5 text-success shrink-0" aria-hidden="true" />
            <span>You'll sign in on <strong>Proton's own page</strong> in a new tab. Your Proton password and 2FA code are never seen by TrustOffice.</span>
          </div>
          <div className="flex items-start gap-2">
            <CheckCircle2 className="w-4 h-4 mt-0.5 text-success shrink-0" aria-hidden="true" />
            <span>TrustOffice receives a limited session that can <strong>only create files</strong> in a dedicated backup folder on your Proton Drive.</span>
          </div>
          <div className="flex items-start gap-2">
            <AlertCircle className="w-4 h-4 mt-0.5 text-warning shrink-0" aria-hidden="true" />
            <span>Files stored on Proton Drive are protected by Proton's end-to-end encryption. Weekly backups run automatically.</span>
          </div>
        </div>

        {phase === 'idle' && (
          <button onClick={startConnect} className="btn-primary w-full py-2.5" data-testid="proton-start-connect">
            Continue to Proton
          </button>
        )}

        {phase === 'starting' && (
          <div className="flex items-center gap-2 text-sm text-muted-foreground" role="status" aria-live="polite" aria-atomic="true">
            <Loader2 className="w-4 h-4 animate-spin" aria-hidden="true" />
            Starting a secure Proton connection…
          </div>
        )}

        {(phase === 'ready' || phase === 'polling') && (
          <div className="space-y-3">
            {!tabRef.current && signInUrl && (
              <a href={signInUrl} target="_blank" rel="noopener noreferrer" className="text-navy underline flex items-center gap-1 text-sm">
                Open Proton sign-in <ExternalLink className="w-3.5 h-3.5" aria-hidden="true" />
              </a>
            )}
            <div className="flex items-center gap-2 text-sm text-muted-foreground" role="status" aria-live="polite" aria-atomic="true" data-testid="proton-progress">
              <Loader2 className="w-4 h-4 animate-spin" aria-hidden="true" />
              Waiting for you to finish signing in at Proton…
            </div>
          </div>
        )}

        {phase === 'complete' && (
          <div className="flex items-center gap-2 text-sm text-success" role="status" aria-live="polite" aria-atomic="true">
            <CheckCircle2 className="w-4 h-4" aria-hidden="true" /> Connected! Setting things up…
          </div>
        )}

        {terminalPhase && (
          <div className="space-y-3">
            <div className="border border-error/30 bg-error/5 p-3 text-sm text-error break-words" role="alert" aria-live="assertive" aria-atomic="true" data-testid="proton-terminal-error">
              {terminalMessage}
            </div>
            <button onClick={startConnect} className="btn-primary w-full py-2.5">
              Try again
            </button>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
