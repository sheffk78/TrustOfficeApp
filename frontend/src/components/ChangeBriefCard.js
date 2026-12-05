import React, { useState, useCallback } from 'react';
import { Link } from 'react-router-dom';
import { FileText, Copy, Check, ArrowRight, Lightbulb } from 'lucide-react';
import { cn } from '@/lib/utils';

/**
 * ChangeBriefCard — renders a readable brief layout showing what changed,
 * what it means, and suggested next steps. Supports shareable/copyable text.
 *
 * Props:
 *   brief: {
 *     whatChanged: string,
 *     whatItMeans: string,
 *     suggestedNextSteps: Array<{ label: string, link?: string }>,
 *     timestamp?: string,
 *     trustName?: string,
 *   }
 *   className?: string
 */
export default function ChangeBriefCard({ brief, className }) {
  const [copied, setCopied] = useState(false);

  const {
    whatChanged = '',
    whatItMeans = '',
    suggestedNextSteps = [],
    timestamp,
    trustName,
  } = brief || {};

  const shareableText = useCallback(() => {
    const parts = [
      trustName ? `Trust: ${trustName}` : null,
      timestamp ? `Date: ${timestamp}` : null,
      `What changed: ${whatChanged}`,
      `What it means: ${whatItMeans}`,
      suggestedNextSteps.length
        ? `Suggested next steps:\n${suggestedNextSteps.map((s) => `• ${s.label}${s.link ? ` — ${s.link}` : ''}`).join('\n')}`
        : null,
    ].filter(Boolean);
    return parts.join('\n\n');
  }, [whatChanged, whatItMeans, suggestedNextSteps, timestamp, trustName]);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(shareableText());
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch (e) {
      // Fallback for older browsers
      const textarea = document.createElement('textarea');
      textarea.value = shareableText();
      textarea.style.position = 'fixed';
      textarea.style.opacity = '0';
      document.body.appendChild(textarea);
      textarea.select();
      try {
        document.execCommand('copy');
        setCopied(true);
        setTimeout(() => setCopied(false), 2000);
      } catch (err) {
        console.error('Copy failed:', err);
      }
      document.body.removeChild(textarea);
    }
  };

  return (
    <div
      className={cn(
        'rounded-xl border bg-card text-card-foreground shadow my-3 p-4',
        className
      )}
      data-testid="change-brief-card"
    >
      {/* Header */}
      <div className="flex items-center justify-between mb-3">
        <div className="flex items-center gap-2">
          <FileText className="w-4 h-4 text-navy" />
          <span className="label-trust text-navy">Change Brief</span>
        </div>
        <button
          onClick={handleCopy}
          className="flex items-center gap-1 text-[10px] font-mono uppercase tracking-wider text-muted-foreground/60 hover:text-navy transition-colors"
          title="Copy to clipboard"
          data-testid="change-brief-copy-btn"
        >
          {copied ? (
            <>
              <Check className="w-3 h-3" />
              <span>Copied</span>
            </>
          ) : (
            <>
              <Copy className="w-3 h-3" />
              <span>Copy</span>
            </>
          )}
        </button>
      </div>

      {/* What Changed */}
      <div className="mb-4">
        <h4 className="text-xs font-semibold uppercase tracking-wider text-muted-foreground mb-1">
          What changed
        </h4>
        <p className="text-sm leading-relaxed" data-testid="change-brief-what">
          {whatChanged}
        </p>
      </div>

      {/* What It Means */}
      <div className="mb-4">
        <h4 className="text-xs font-semibold uppercase tracking-wider text-muted-foreground mb-1">
          What it means
        </h4>
        <p className="text-sm leading-relaxed" data-testid="change-brief-meaning">
          {whatItMeans}
        </p>
      </div>

      {/* Suggested Next Steps */}
      {suggestedNextSteps.length > 0 && (
        <div>
          <h4 className="text-xs font-semibold uppercase tracking-wider text-muted-foreground mb-2 flex items-center gap-1.5">
            <Lightbulb className="w-3 h-3" />
            Suggested next steps
          </h4>
          <ul className="space-y-1.5" data-testid="change-brief-steps">
            {suggestedNextSteps.map((step, i) => (
              <li key={i} className="flex items-center gap-2 text-sm">
                <ArrowRight className="w-3 h-3 text-muted-foreground shrink-0" />
                {step.link ? (
                  <Link
                    to={step.link}
                    className="text-navy hover:text-navy/70 underline underline-offset-2 transition-colors"
                    data-testid={`change-brief-step-link-${i}`}
                  >
                    {step.label}
                  </Link>
                ) : (
                  <span>{step.label}</span>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
