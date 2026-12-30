import { useCallback, useEffect, useRef, useState } from 'react';
import { fetchWithAuth } from '@/utils/api';
import useTrustScopedRequest from '@/hooks/useTrustScopedRequest';
import { CheckCircle2, Loader2, AlertTriangle, FileSearch, RotateCw } from 'lucide-react';

const SAFE_ANALYSIS_ERRORS = new Set([
  'We could not read text from this file. It may be a scanned image, password-protected, damaged, or an unsupported document format. Try a text-based PDF or Word document, or enter the trust details manually.',
  'The document text could not be read. Try a text-based PDF or Word document, or enter the details manually.',
]);
const ANALYSIS_FAILURE = 'Document analysis could not be completed. Try again or enter the trust details manually.';
const RETRY_FAILURE = 'Analysis could not be restarted. Please try again.';

function safeAnalysisError(value) {
  if (typeof value !== 'string') return ANALYSIS_FAILURE;
  const normalized = value.split(/\s+/).join(' ').trim();
  return SAFE_ANALYSIS_ERRORS.has(normalized) ? normalized : ANALYSIS_FAILURE;
}

/**
 * Per-document analysis status. Legacy stored errors are never rendered
 * verbatim because older records may contain provider or parser diagnostics.
 */
export default function AnalysisStatusBadge({ trustId, docId, category }) {
  const [status, setStatus] = useState(null);
  const [errorMessage, setErrorMessage] = useState(null);
  const [retrying, setRetrying] = useState(false);
  const pollRef = useRef(null);
  const mountedRef = useRef(true);
  const retryingRef = useRef(false);
  const loadStatusRef = useRef(null);
  // mountedRef covers unmount only. This badge stays mounted while the user
  // switches trusts, so a poll or retry issued for trust A can otherwise land
  // and label a document in trust B as "Analyzed"/"failed" — a status shown
  // against the wrong trust's file.
  const beginRequest = useTrustScopedRequest(trustId);

  const schedulePoll = useCallback(() => {
    if (pollRef.current) clearTimeout(pollRef.current);
    pollRef.current = setTimeout(() => loadStatusRef.current?.(), 5000);
  }, []);

  const loadStatus = useCallback(async () => {
    const isCurrent = beginRequest('status');
    try {
      const res = await fetchWithAuth(`/trusts/${trustId}/document-analysis/status?doc_id=${docId}`);
      const data = await res.json().catch(() => ({}));
      if (!mountedRef.current || !isCurrent()) return;
      if (!res.ok) {
        setStatus('failed');
        setErrorMessage(RETRY_FAILURE);
        return;
      }
      setStatus(data.status);
      setErrorMessage(data.status === 'failed' ? safeAnalysisError(data.error_message) : null);
      if (data.status === 'pending' || data.status === 'analyzing') schedulePoll();
    } catch {
      if (mountedRef.current && isCurrent()) {
        setStatus('failed');
        setErrorMessage('Analysis status could not be checked. Please retry.');
      }
    }
  }, [trustId, docId, schedulePoll, beginRequest]);

  useEffect(() => {
    mountedRef.current = true;
    retryingRef.current = false;
    setStatus(null);
    setErrorMessage(null);
    loadStatusRef.current = loadStatus;
    if (category === 'trust_instrument' || category === 'amendment') loadStatus();
    return () => {
      mountedRef.current = false;
      if (pollRef.current) { clearTimeout(pollRef.current); pollRef.current = null; }
    };
  }, [trustId, docId, category, loadStatus]);

  const handleRetry = async () => {
    if (retryingRef.current) return;
    retryingRef.current = true;
    setRetrying(true);
    const isCurrent = beginRequest('retry');
    try {
      const res = await fetchWithAuth(`/trusts/${trustId}/document-analysis/reanalyze`, { method: 'POST' });
      await res.json().catch(() => ({}));
      if (!mountedRef.current || !isCurrent()) return;
      if (!res.ok) {
        setErrorMessage(RETRY_FAILURE);
        return;
      }
      setStatus('pending');
      setErrorMessage(null);
      schedulePoll();
    } catch {
      if (mountedRef.current && isCurrent()) setErrorMessage(RETRY_FAILURE);
    } finally {
      retryingRef.current = false;
      if (mountedRef.current && isCurrent()) setRetrying(false);
    }
  };

  if (category !== 'trust_instrument' && category !== 'amendment') return null;

  if (status === 'complete') {
    return <span className="inline-flex items-center gap-1 text-xs bg-success/10 text-success px-2 py-0.5 font-medium" role="status"><CheckCircle2 className="w-3 h-3" aria-hidden="true" />Analyzed</span>;
  }

  if (status === 'pending' || status === 'analyzing') {
    return <span className="inline-flex items-center gap-1 text-xs bg-gold/10 text-gold px-2 py-0.5 font-medium" role="status" aria-live="polite" aria-atomic="true"><Loader2 className="w-3 h-3 animate-spin" aria-hidden="true" />Analyzing...</span>;
  }

  if (status === 'failed') {
    return (
      <div className="min-w-0 max-w-full space-y-1" role="alert" aria-live="assertive" aria-atomic="true">
        <div className="flex flex-wrap items-center gap-1">
          <span className="inline-flex items-center gap-1 text-xs bg-error/10 text-error px-2 py-0.5 font-medium">
            <AlertTriangle className="w-3 h-3" aria-hidden="true" />Analysis failed
          </span>
          <button
            onClick={handleRetry}
            disabled={retrying}
            className="inline-flex min-h-11 items-center gap-1 text-xs text-navy hover:text-navy/70 px-1.5 py-0.5 font-medium disabled:opacity-50"
            aria-label="Retry document analysis"
            aria-busy={retrying}
          >
            <RotateCw className={`w-3 h-3 ${retrying ? 'animate-spin' : ''}`} aria-hidden="true" />
            {retrying ? 'Retrying…' : 'Retry'}
          </button>
        </div>
        {errorMessage && <p className="text-xs text-muted-foreground leading-tight px-2 break-words [overflow-wrap:anywhere]">{errorMessage}</p>}
      </div>
    );
  }

  if (status === 'none') {
    return <span className="inline-flex items-center gap-1 text-xs bg-navy/5 text-navy/40 px-2 py-0.5 font-medium" role="status"><FileSearch className="w-3 h-3" aria-hidden="true" />Not analyzed</span>;
  }
  return null;
}
