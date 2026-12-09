import React from 'react';
import { AlertTriangle, Trash2, X, ArrowRight, Loader2 } from 'lucide-react';
import { cn } from '@/lib/utils';

/**
 * DeletePatchConfirmationCard — explicit before/after confirmation for
 * destructive record mutations (delete or patch).  Renders the target record,
 * every field that will change, and requires an explicit intent checkbox
 * before the destructive confirm button is enabled.
 *
 * Props
 * -----
 * record    : { type, id, name, description? }
 * changes   : [{ field, before, after }]
 * destructive: boolean — true for delete, false for patch (affects border + button copy)
 * onConfirm : () => void
 * onCancel  : () => void
 * loading   : boolean
 * error     : string | null
 */
export default function DeletePatchConfirmationCard({
  record,
  changes = [],
  destructive = false,
  onConfirm,
  onCancel,
  loading = false,
  error = null,
}) {
  const [intentChecked, setIntentChecked] = React.useState(false);

  const hasChanges = changes.length > 0;
  const cardBorder = destructive
    ? 'border-red-500/30'
    : 'border-navy/10';
  const bannerBg = destructive
    ? 'bg-red-500/5 border-red-500/20 text-red-600'
    : 'bg-gold/5 border-gold/20 text-gold';

  return (
    <div
      className={cn('card-trust relative', cardBorder)}
      data-testid="delete-patch-confirmation-card"
    >
      {/* Destructive-action banner */}
      <div className={cn('flex items-start gap-2 p-3 mb-4 border', bannerBg)} data-testid="confirmation-banner">
        <AlertTriangle className="w-4 h-4 flex-shrink-0 mt-0.5" />
        <div>
          <p className="font-mono text-xs leading-relaxed">
            {destructive
              ? 'This action is destructive and cannot be undone. Review every change before confirming.'
              : 'Review the proposed changes below before applying.'}
          </p>
        </div>
      </div>

      {/* Record identity */}
      <div className="mb-4" data-testid="record-identity">
        <span className="label-trust block mb-1">Record</span>
        <div className="flex items-baseline gap-2">
          <span className="font-mono text-xs uppercase tracking-wider text-muted-foreground">
            {record.type || 'Record'}
          </span>
          <span className="font-mono text-xs text-foreground">{record.id}</span>
        </div>
        {record.name && (
          <p className="font-serif text-sm text-foreground mt-1">{record.name}</p>
        )}
        {record.description && (
          <p className="font-mono text-xs text-muted-foreground mt-1 leading-relaxed">
            {record.description}
          </p>
        )}
      </div>

      {/* Before / after changes */}
      {hasChanges && (
        <div className="mb-4 border border-navy/10 bg-navy/[0.02] p-3" data-testid="changes-block">
          <span className="label-trust block mb-2">What will change</span>
          <div className="space-y-1">
            {changes.map((item, i) => (
              <div
                key={i}
                className="grid grid-cols-[minmax(100px,35%)_auto_1fr] items-baseline gap-2"
                data-testid={`change-row-${i}`}
              >
                <span className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground overflow-hidden text-ellipsis whitespace-nowrap">
                  {item.field}
                </span>
                <div className="flex items-center gap-2 min-w-0 col-span-2">
                  <span className="font-mono text-xs text-muted-foreground line-through truncate">
                    {item.before === undefined || item.before === null || item.before === ''
                      ? '—'
                      : String(item.before)}
                  </span>
                  <ArrowRight className="w-3 h-3 text-muted-foreground flex-shrink-0" />
                  <span
                    className={cn(
                      'font-mono text-xs truncate',
                      destructive ? 'text-red-600' : 'text-foreground'
                    )}
                  >
                    {item.after === undefined || item.after === null || item.after === ''
                      ? '—'
                      : String(item.after)}
                  </span>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* No-changes warning (e.g. pure delete) */}
      {!hasChanges && destructive && (
        <div className="mb-4 border border-red-500/10 bg-red-500/[0.03] p-3" data-testid="no-changes-warning">
          <p className="font-mono text-xs text-muted-foreground">
            No fields will be updated — the entire record will be removed.
          </p>
        </div>
      )}

      {/* Error */}
      {error && (
        <div className="mb-4 bg-error/5 border border-error/20 p-3 flex items-start gap-2" data-testid="confirmation-error">
          <AlertTriangle className="w-4 h-4 text-error flex-shrink-0 mt-0.5" />
          <p className="font-mono text-xs text-error">{error}</p>
        </div>
      )}

      {/* Intent checkbox (destructive only) */}
      {destructive && (
        <label className="flex items-start gap-2 mb-4 cursor-pointer" data-testid="intent-checkbox-label">
          <input
            type="checkbox"
            className="mt-0.5"
            checked={intentChecked}
            onChange={(e) => setIntentChecked(e.target.checked)}
            data-testid="intent-checkbox"
          />
          <span className="font-mono text-xs text-foreground">
            I understand this is irreversible and confirm I intend to {hasChanges ? 'apply these changes' : 'delete this record'}.
          </span>
        </label>
      )}

      {/* Actions */}
      <div className="flex flex-wrap items-center gap-2 pt-3 border-t border-navy/10 btn-group-mobile">
        <button
          onClick={onCancel}
          disabled={loading}
          className="inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-mono uppercase tracking-wider bg-navy/5 text-navy border border-navy/20 hover:bg-navy/10 transition-colors min-h-[40px] flex-1 min-w-[100px]"
          data-testid="cancel-btn"
        >
          <X className="w-3.5 h-3.5" />
          Cancel
        </button>

        <button
          onClick={onConfirm}
          disabled={loading || (destructive && !intentChecked)}
          className={cn(
            'inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-mono uppercase tracking-wider border transition-colors min-h-[40px] flex-1 min-w-[100px]',
            destructive
              ? 'bg-red-600 text-white border-red-600 hover:bg-red-700 disabled:opacity-50'
              : 'bg-navy text-white border-navy hover:bg-navy/90 disabled:opacity-50'
          )}
          data-testid="confirm-btn"
        >
          {loading ? (
            <Loader2 className="w-3.5 h-3.5 animate-spin" />
          ) : destructive ? (
            <Trash2 className="w-3.5 h-3.5" />
          ) : null}
          {loading ? 'Processing…' : destructive ? 'Confirm & Delete' : 'Confirm & Apply'}
        </button>
      </div>
    </div>
  );
}
