import { useState, useEffect, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAuth } from '@/context/AuthContext';
import { fetchWithAuth } from '@/utils/api';
import useTrustScopedRequest from '@/hooks/useTrustScopedRequest';
import PageAgentErrorBoundary from '@/components/PageAgentErrorBoundary';
import {
  Loader2,
  AlertCircle,
  ChevronDown,
  ChevronRight,
  ArrowRight,
  Bell,
  X,
} from 'lucide-react';

const SEVERITY_STYLES = {
  attention: { dot: 'bg-error', text: 'text-error' },
  info: { dot: 'bg-slate-500', text: 'text-slate-500' },
};

const DEFAULT_SEVERITY = 'info';

function AttentionPanelInner() {
  const { selectedTrust, activeTrustId } = useAuth();
  const navigate = useNavigate();
  const [findings, setFindings] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);
  const [expanded, setExpanded] = useState({});
  const [dismissing, setDismissing] = useState({});

  const trustId = selectedTrust?.trust_id || activeTrustId;
  // A late response for the previous trust must never paint the findings list
  // for the current one: the user would read A's warnings under B's name.
  const beginRequest = useTrustScopedRequest(trustId);

  const load = useCallback(async () => {
    if (!trustId) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(false);
    const isCurrent = beginRequest('attention');
    try {
      const response = await fetchWithAuth(`/attention?trust_id=${trustId}`);
      if (!isCurrent()) return; // trust switched or a newer load superseded this
      if (!response.ok) {
        setError(true);
        setFindings([]);
        return;
      }
      const data = await response.json();
      if (!isCurrent()) return; // trust switched while the body was streaming
      setFindings(Array.isArray(data?.findings) ? data.findings : []);
    } catch (e) {
      // A failure from the previous trust must not surface as an error banner
      // on the current one.
      if (!isCurrent()) return;
      console.error('[AttentionPanel] failed to load attention:', e);
      setError(true);
      setFindings([]);
    } finally {
      if (isCurrent()) setLoading(false);
    }
  }, [trustId, beginRequest]);

  useEffect(() => {
    load();
  }, [load]);

  const toggleEvidence = (checkId) => {
    setExpanded((prev) => ({ ...prev, [checkId]: !prev[checkId] }));
  };

  const handleDismiss = async (finding) => {
    if (!trustId) return;
    setDismissing((prev) => ({ ...prev, [finding.check_id]: true }));
    try {
      const response = await fetchWithAuth('/attention/dismiss', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ check_id: finding.check_id, trust_id: trustId }),
      });
      if (response.ok) {
        setFindings((prev) => prev.filter((f) => f.check_id !== finding.check_id));
      } else {
        console.error('[AttentionPanel] dismiss failed:', response.status);
      }
    } catch (e) {
      console.error('[AttentionPanel] dismiss error:', e);
    } finally {
      setDismissing((prev) => ({ ...prev, [finding.check_id]: false }));
    }
  };

  if (loading) {
    return (
      <div className="card-trust mb-8" data-testid="attention-panel">
        <div className="flex items-center gap-2 mb-4">
          <Bell className="w-5 h-5 text-gold" />
          <h2 className="font-serif text-lg text-navy">Needs Attention</h2>
        </div>
        <div className="flex items-center gap-2 py-6" data-testid="attention-loading">
          <Loader2 className="w-4 h-4 animate-spin text-muted-foreground" />
          <span className="text-sm text-muted-foreground">Loading…</span>
        </div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="card-trust mb-8 border-l-4 border-l-error" data-testid="attention-panel">
        <div className="flex items-center gap-2 mb-2">
          <Bell className="w-5 h-5 text-gold" />
          <h2 className="font-serif text-lg text-navy">Needs Attention</h2>
        </div>
        <div className="flex items-start gap-2 text-sm text-muted-foreground" data-testid="attention-error">
          <AlertCircle className="w-4 h-4 mt-0.5 flex-shrink-0" />
          <span>Unable to load attention items right now.</span>
        </div>
      </div>
    );
  }

  if (findings.length === 0) {
    return (
      <div className="card-trust mb-8" data-testid="attention-panel">
        <div className="flex items-center gap-2 mb-2">
          <Bell className="w-5 h-5 text-gold" />
          <h2 className="font-serif text-lg text-navy">Needs Attention</h2>
        </div>
        <p className="text-sm text-muted-foreground" data-testid="attention-empty">
          Nothing pending. Your trust records are up to date in TrustOffice.
        </p>
      </div>
    );
  }

  return (
    <div className="card-trust mb-8" data-testid="attention-panel">
      <div className="flex items-center justify-between mb-4">
        <div className="flex items-center gap-2">
          <Bell className="w-5 h-5 text-gold" />
          <h2 className="font-serif text-lg text-navy">Needs Attention</h2>
        </div>
        <span className="text-xs font-mono text-muted-foreground">{findings.length} pending</span>
      </div>

      <div className="space-y-3">
        {findings.map((finding) => {
          const severity = SEVERITY_STYLES[finding.severity] || SEVERITY_STYLES[DEFAULT_SEVERITY];
          const isExpanded = !!expanded[finding.check_id];
          const isDismissing = !!dismissing[finding.check_id];
          return (
            <div
              key={finding.check_id}
              className={`border border-[#2a2a4a]/20 bg-navy/[0.02] p-3 transition-all ${isDismissing ? 'opacity-40' : 'opacity-100'}`}
              data-testid={`attention-finding-${finding.check_id}`}
            >
              <div className="flex items-start gap-3">
                <span className={`mt-1.5 w-2 h-2 rounded-full ${severity.dot} flex-shrink-0`} data-testid={`severity-dot-${finding.check_id}`} />
                <div className="flex-1 min-w-0">
                  <p className="font-serif font-medium text-sm text-foreground">{finding.title}</p>
                  <p className="text-xs text-muted-foreground mt-0.5 line-clamp-1">{finding.detail}</p>
                </div>
                <button
                  onClick={() => toggleEvidence(finding.check_id)}
                  className="text-muted-foreground hover:text-navy p-1 flex-shrink-0"
                  aria-label={isExpanded ? 'Hide details' : 'Show details'}
                  data-testid={`attention-expand-${finding.check_id}`}
                >
                  {isExpanded ? <ChevronDown className="w-4 h-4" /> : <ChevronRight className="w-4 h-4" />}
                </button>
              </div>

              <div className={`border-t border-navy/10 overflow-hidden transition-all ${isExpanded ? 'max-h-[500px] mt-3 pt-3 opacity-100' : 'max-h-0 opacity-0'}`} data-testid={`attention-evidence-${finding.check_id}`}>
                {finding.why_it_matters && (
                  <p className="text-xs text-muted-foreground mb-2">{finding.why_it_matters}</p>
                )}
                {Array.isArray(finding.evidence) && finding.evidence.length > 0 && (
                  <div className="space-y-1 mb-3">
                    {finding.evidence.map((item, idx) => (
                      <div key={idx} className="flex items-baseline gap-2 text-xs">
                        <span className="font-mono uppercase tracking-wider text-muted-foreground min-w-[80px]">{item.label}</span>
                        <span className="text-foreground">{item.value}</span>
                      </div>
                    ))}
                  </div>
                )}
                <div className="flex flex-wrap items-center gap-2">
                  {finding.deep_link && (
                    <button
                      onClick={() => navigate(finding.deep_link)}
                      className="inline-flex items-center gap-1 px-3 py-1.5 text-xs font-mono uppercase tracking-wider bg-gold text-navy border border-gold hover:bg-gold/90 transition-colors"
                      data-testid={`attention-action-${finding.check_id}`}
                    >
                      Take care of it now <ArrowRight className="w-3 h-3" />
                    </button>
                  )}
                  <button
                    onClick={() => handleDismiss(finding)}
                    disabled={isDismissing}
                    className="inline-flex items-center gap-1 px-3 py-1.5 text-xs font-mono uppercase tracking-wider bg-navy/5 text-navy border border-navy/20 hover:bg-navy/10 transition-colors disabled:opacity-50"
                    data-testid={`attention-dismiss-${finding.check_id}`}
                  >
                    <X className="w-3 h-3" /> Remind me later
                  </button>
                </div>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export default function AttentionPanel() {
  return (
    <PageAgentErrorBoundary>
      <AttentionPanelInner />
    </PageAgentErrorBoundary>
  );
}
