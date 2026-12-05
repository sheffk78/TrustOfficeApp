import React, { useState, useCallback } from 'react';
import { Link } from 'react-router-dom';
import {
  CalendarDays,
  Mail,
  CheckCircle2,
  AlertCircle,
  Lightbulb,
  ArrowRight,
  Send,
  X,
  Loader2,
} from 'lucide-react';
import { cn } from '@/lib/utils';
import ActionCard from './ActionCard';

/**
 * WeeklyDigestView — renders sections for changed this week, due next week,
 * and suggested actions (rendered as inline ActionCards). Includes an
 * 'Email me this' button with a confirm step before calling the send stub.
 *
 * Props:
 *   digest: {
 *     changedThisWeek: Array<{ title: string, description?: string, link?: string, type?: string }>,
 *     dueNextWeek: Array<{ title: string, dueDate?: string, category?: string, priority?: string, link?: string }>,
 *     suggestedActions: Array<actionCardShape>, // passed directly to ActionCard
 *     generatedAt?: string,
 *   }
 *   className?: string
 *   onEmailSend?: () => Promise<void> // optional callback for email stub
 *   onActionApprove?: (card) => void
 *   onActionEdit?: (card) => void
 *   onActionDiscard?: (card) => void
 *   onActionRetry?: (card) => void
 */
export default function WeeklyDigestView({
  digest,
  className,
  onEmailSend,
  onActionApprove,
  onActionEdit,
  onActionDiscard,
  onActionRetry,
}) {
  const [showConfirm, setShowConfirm] = useState(false);
  const [emailSending, setEmailSending] = useState(false);
  const [emailSent, setEmailSent] = useState(false);

  const {
    changedThisWeek = [],
    dueNextWeek = [],
    suggestedActions = [],
    generatedAt,
  } = digest || {};

  const handleEmailClick = () => setShowConfirm(true);
  const handleCancelConfirm = () => setShowConfirm(false);

  const handleConfirmSend = useCallback(async () => {
    setEmailSending(true);
    try {
      if (onEmailSend) {
        await onEmailSend();
      }
      setEmailSent(true);
      setTimeout(() => {
        setEmailSent(false);
        setShowConfirm(false);
      }, 2000);
    } catch (e) {
      console.error('Email send failed:', e);
    } finally {
      setEmailSending(false);
    }
  }, [onEmailSend]);

  const hasContent = changedThisWeek.length > 0 || dueNextWeek.length > 0 || suggestedActions.length > 0;

  return (
    <div
      className={cn('rounded-xl border bg-card text-card-foreground shadow p-4', className)}
      data-testid="weekly-digest-view"
    >
      {/* Header */}
      <div className="flex items-center justify-between mb-4">
        <div className="flex items-center gap-2">
          <CalendarDays className="w-4 h-4 text-navy" />
          <span className="label-trust text-navy">Weekly Digest</span>
          {generatedAt && (
            <span className="text-[10px] text-muted-foreground font-mono">
              {generatedAt}
            </span>
          )}
        </div>
        {!showConfirm && !emailSent && (
          <button
            onClick={handleEmailClick}
            className="flex items-center gap-1.5 text-xs font-mono uppercase tracking-wider text-navy hover:text-navy/70 transition-colors"
            data-testid="weekly-digest-email-btn"
          >
            <Mail className="w-3.5 h-3.5" />
            Email me this
          </button>
        )}
      </div>

      {/* Confirm step */}
      {showConfirm && !emailSent && (
        <div className="mb-4 p-3 border border-navy/20 bg-navy/5 rounded-lg" data-testid="weekly-digest-confirm">
          <div className="flex items-center gap-2 mb-2">
            <Send className="w-4 h-4 text-navy" />
            <span className="text-sm font-medium">Send digest to your email?</span>
          </div>
          <p className="text-xs text-muted-foreground mb-3">
            This will email a summary of this week&apos;s changes, upcoming deadlines, and suggested actions.
          </p>
          <div className="flex items-center gap-2">
            <button
              onClick={handleConfirmSend}
              disabled={emailSending}
              className="inline-flex items-center gap-1.5 h-8 px-3 text-xs font-medium bg-navy text-white rounded-md hover:bg-navy/90 disabled:opacity-50 transition-colors"
              data-testid="weekly-digest-confirm-send"
            >
              {emailSending ? (
                <>
                  <Loader2 className="w-3 h-3 animate-spin" />
                  Sending…
                </>
              ) : (
                <>
                  <CheckCircle2 className="w-3.5 h-3.5" />
                  Send
                </>
              )}
            </button>
            <button
              onClick={handleCancelConfirm}
              disabled={emailSending}
              className="inline-flex items-center gap-1.5 h-8 px-3 text-xs font-medium border border-input bg-background hover:bg-accent rounded-md transition-colors"
              data-testid="weekly-digest-confirm-cancel"
            >
              <X className="w-3.5 h-3.5" />
              Cancel
            </button>
          </div>
        </div>
      )}

      {emailSent && (
        <div className="mb-4 p-3 border border-success/20 bg-success/5 rounded-lg flex items-center gap-2" data-testid="weekly-digest-sent">
          <CheckCircle2 className="w-4 h-4 text-success" />
          <span className="text-sm text-success">Digest sent to your email.</span>
        </div>
      )}

      {!hasContent ? (
        <div className="text-center py-8 text-muted-foreground">
          <CalendarDays className="w-8 h-8 mx-auto mb-2 opacity-40" />
          <p className="text-sm">Nothing to report this week</p>
        </div>
      ) : (
        <div className="space-y-5">
          {/* Changed This Week */}
          {changedThisWeek.length > 0 && (
            <section data-testid="digest-changed-this-week">
              <h4 className="text-xs font-semibold uppercase tracking-wider text-muted-foreground mb-2 flex items-center gap-1.5">
                <CheckCircle2 className="w-3.5 h-3.5 text-success" />
                Changed This Week
              </h4>
              <div className="space-y-1.5">
                {changedThisWeek.map((item, i) => (
                  <div
                    key={i}
                    className="flex items-center justify-between p-2.5 border border-border rounded-lg hover:border-navy/20 transition-colors"
                  >
                    <div className="min-w-0">
                      <p className="text-sm font-medium truncate">{item.title}</p>
                      {item.description && (
                        <p className="text-xs text-muted-foreground mt-0.5">{item.description}</p>
                      )}
                    </div>
                    {item.link && (
                      <Link
                        to={item.link}
                        className="shrink-0 ml-2 text-xs text-navy hover:text-navy/70 font-mono uppercase tracking-wider flex items-center gap-1"
                      >
                        View <ArrowRight className="w-3 h-3" />
                      </Link>
                    )}
                  </div>
                ))}
              </div>
            </section>
          )}

          {/* Due Next Week */}
          {dueNextWeek.length > 0 && (
            <section data-testid="digest-due-next-week">
              <h4 className="text-xs font-semibold uppercase tracking-wider text-muted-foreground mb-2 flex items-center gap-1.5">
                <AlertCircle className="w-3.5 h-3.5 text-warning" />
                Due Next Week
              </h4>
              <div className="space-y-1.5">
                {dueNextWeek.map((item, i) => (
                  <div
                    key={i}
                    className="flex items-center justify-between p-2.5 border border-border rounded-lg hover:border-warning/30 transition-colors"
                  >
                    <div className="min-w-0">
                      <p className="text-sm font-medium truncate">{item.title}</p>
                      <div className="flex items-center gap-2 mt-0.5">
                        {item.category && (
                          <span className="text-[10px] font-mono uppercase tracking-wider text-muted-foreground/70 bg-muted px-1.5 py-0.5 rounded">
                            {item.category}
                          </span>
                        )}
                        {item.dueDate && (
                          <span className="text-xs text-muted-foreground">Due {item.dueDate}</span>
                        )}
                      </div>
                    </div>
                    {item.link && (
                      <Link
                        to={item.link}
                        className="shrink-0 ml-2 text-xs text-navy hover:text-navy/70 font-mono uppercase tracking-wider flex items-center gap-1"
                      >
                        Open <ArrowRight className="w-3 h-3" />
                      </Link>
                    )}
                  </div>
                ))}
              </div>
            </section>
          )}

          {/* Suggested Actions */}
          {suggestedActions.length > 0 && (
            <section data-testid="digest-suggested-actions">
              <h4 className="text-xs font-semibold uppercase tracking-wider text-muted-foreground mb-2 flex items-center gap-1.5">
                <Lightbulb className="w-3.5 h-3.5 text-navy" />
                Suggested Actions
              </h4>
              <div className="space-y-3">
                {suggestedActions.map((card, i) => (
                  <ActionCard
                    key={card.id || `suggested-${i}`}
                    card={card}
                    onApprove={onActionApprove}
                    onEdit={onActionEdit}
                    onDiscard={onActionDiscard}
                    onRetry={onActionRetry}
                    disabled={card.status === 'approved' || card.status === 'discarded'}
                  />
                ))}
              </div>
            </section>
          )}
        </div>
      )}
    </div>
  );
}
