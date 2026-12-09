/**
 * ConfirmChip — reusable confirm-chip UX layer for legal-fact suggestions.
 *
 * Shows a suggested value with provenance, Confirm / Reject actions,
 * and a confirmed state with source badge. Manual-fallback fields display
 * the council wording "Source: manual - we couldn't auto-fill".
 *
 * Props:
 *   - fact: { field_key, suggested_value, confirmed_value, source_type, confidence, status }
 *   - onConfirm: () => Promise<void>
 *   - onReject:  () => Promise<void>
 *   - compact?: boolean — smaller variant for inline use (e.g. minutes wizard)
 */
import { useState, useEffect } from 'react';
import { CheckCircle2, XCircle, AlertCircle, Clock, User, Bot, FileText, MessageSquare } from 'lucide-react';
import { Button } from '@/components/ui/button';

const SOURCE_LABELS = {
  WINGPOINT_PACKET: 'From Wingpoint intake',
  TDI_EXTRACTION:     'From uploaded trust document',
  MANUAL:             'Manual',
  TRUSTEE_MEETING:    'From trustee meeting',
};

const SOURCE_ICONS = {
  WINGPOINT_PACKET: Bot,
  TDI_EXTRACTION:   FileText,
  MANUAL:           User,
  TRUSTEE_MEETING:  MessageSquare,
};

function formatSource(fact) {
  const sourceType = fact.source_type;
  const label = SOURCE_LABELS[sourceType] || 'Unknown source';
  // Provenance line per council: include date when available
  if (fact.source_date) {
    return `${label} — ${new Date(fact.source_date).toLocaleDateString()}`;
  }
  return label;
}

function ManualFallback() {
  return (
    <div className="flex items-center gap-2 text-xs text-muted-foreground mt-1">
      <AlertCircle className="w-3.5 h-3.5" />
      <span>Source: manual — we couldn’t auto-fill</span>
    </div>
  );
}

export function ConfirmChip({ fact, onConfirm, onReject, compact = false }) {
  const [status, setStatus] = useState(fact?.status || 'suggested');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => {
    setStatus(fact?.status || 'suggested');
    setError(null);
  }, [fact?.status]);

  if (!fact) return null;

  const isSuggested = status === 'suggested';
  const isConfirmed = status === 'confirmed';
  const isRejected  = status === 'rejected';
  const sourceType = fact.source_type;
  const isManual = sourceType === 'MANUAL';

  const SourceIcon = SOURCE_ICONS[sourceType] || AlertCircle;

  const handleConfirm = async () => {
    if (loading) return;
    setLoading(true);
    setError(null);
    try {
      await onConfirm();
      setStatus('confirmed');
    } catch (e) {
      setError(e.message || 'Failed to confirm');
    } finally {
      setLoading(false);
    }
  };

  const handleReject = async () => {
    if (loading) return;
    setLoading(true);
    setError(null);
    try {
      await onReject();
      setStatus('rejected');
    } catch (e) {
      setError(e.message || 'Failed to reject');
    } finally {
      setLoading(false);
    }
  };

  const wrapperClass = compact
    ? 'border border-navy/15 bg-navy/[0.02] rounded px-3 py-2'
    : 'border border-navy/20 bg-navy/[0.02] rounded p-3 md:p-4';

  return (
    <div className={wrapperClass} data-testid={`confirm-chip-${fact.field_key}`}>
      {/* Suggested / confirmed / rejected value */}
      <div className="flex items-start gap-2">
        {isConfirmed && (
          <CheckCircle2 className="w-4 h-4 text-success mt-0.5 flex-shrink-0" />
        )}
        {isSuggested && (
          <Clock className="w-4 h-4 text-warning mt-0.5 flex-shrink-0" />
        )}
        {isRejected && (
          <XCircle className="w-4 h-4 text-muted-foreground mt-0.5 flex-shrink-0" />
        )}
        <div className="flex-1 min-w-0">
          <div className={`text-sm ${isRejected ? 'text-muted-foreground line-through' : 'text-navy font-medium'}`}>
            {fact.suggested_value || '—'}
          </div>

          {/* Provenance */}
          {!isRejected && !isManual && (
            <div className="flex items-center gap-1.5 mt-1">
              <SourceIcon className="w-3 h-3 text-muted-foreground" />
              <span className="text-[11px] text-muted-foreground font-mono leading-tight">
                {formatSource(fact)}
              </span>
            </div>
          )}

          {isManual && !isRejected && (
            <div className="mt-1">
              <ManualFallback />
            </div>
          )}

          {/* An unconfirmed suggestion is pending review, not a failed legal fact. */}
          {isSuggested && (
            <div
              className="inline-flex items-center gap-1 mt-1.5 px-2 py-0.5 text-[10px] font-mono uppercase tracking-wider bg-warning/10 text-warning border border-warning/30"
              data-testid={`confirm-chip-${fact.field_key}-pending`}
            >
              <Clock className="w-3 h-3" />
              Pending
            </div>
          )}

          {/* Confirmed badge */}
          {isConfirmed && (
            <div className="inline-flex items-center gap-1 mt-1.5 px-2 py-0.5 text-[10px] font-mono uppercase tracking-wider bg-success/10 text-success border border-success/20">
              <CheckCircle2 className="w-3 h-3" />
              Confirmed
            </div>
          )}

          {/* Error */}
          {error && (
            <p className="text-xs text-error mt-1.5">{error}</p>
          )}
        </div>
      </div>

      {/* Action buttons */}
      {isSuggested && (
        <div className={`flex items-center gap-2 ${compact ? 'mt-2' : 'mt-3'}`}>
          <Button
            size="sm"
            className="h-7 px-2.5 text-[11px] font-mono uppercase tracking-wider bg-success text-white hover:bg-success/90"
            onClick={handleConfirm}
            disabled={loading}
            data-testid={`confirm-chip-${fact.field_key}-confirm`}
          >
            {loading ? '…' : 'Confirm'}
          </Button>
          <Button
            size="sm"
            variant="outline"
            className="h-7 px-2.5 text-[11px] font-mono uppercase tracking-wider border-navy/20 text-navy hover:bg-navy/5"
            onClick={handleReject}
            disabled={loading}
            data-testid={`confirm-chip-${fact.field_key}-reject`}
          >
            Reject
          </Button>
        </div>
      )}
    </div>
  );
}
