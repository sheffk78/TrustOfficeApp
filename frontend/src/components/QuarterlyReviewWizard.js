import React, { useState, useEffect, useCallback } from 'react';
import { Check, ChevronRight, ChevronLeft, Loader2, AlertTriangle, FileText, DollarSign, Users, Building2 } from 'lucide-react';
import { cn } from '@/lib/utils';
import { fetchWithAuth } from '@/utils/api';
import useTrustScopedRequest from '@/hooks/useTrustScopedRequest';
import ActionCard from '@/components/ActionCard';

/**
 * QuarterlyReviewWizard — step-through panels for the quarterly review flow.
 *
 * Features
 * --------
 * • Progress indicator (step dots + labels)
 * • Step-through panels fetched from the wizard endpoint
 * • Inline proposed action cards (reuses ActionCard)
 * • Next / Back / Save navigation
 *
 * Props
 * -----
 * trustId      : string
 * wizardEndpoint: string — default '/quarterly-review/wizard'
 * onComplete   : (result) => void
 * onCancel     : () => void
 */
export default function QuarterlyReviewWizard({
  trustId,
  wizardEndpoint = '/quarterly-review/wizard',
  onComplete,
  onCancel,
}) {
  const [wizardData, setWizardData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [currentStep, setCurrentStep] = useState(0);
  const [saving, setSaving] = useState(false);

  // The `active` cleanup flag below only covers the effect-triggered load; the
  // retry button invokes loadWizard imperatively, outside that effect, and the
  // wizard stays mounted across a trust switch. The hook orders every request
  // for this trust so a wizard fetched for trust A can never be shown (or
  // saved) under trust B. Kinds are independent: 'wizard' for the load,
  // 'save' for the save.
  const beginRequest = useTrustScopedRequest(trustId);

  const loadWizard = useCallback(() => {
    if (!trustId) return () => {};
    let active = true;
    const isCurrent = beginRequest('wizard');
    setLoading(true);
    setError(null);

    fetchWithAuth(`${wizardEndpoint}?trust_id=${encodeURIComponent(trustId)}`)
      .then(async (r) => {
        if (!active || !isCurrent()) return;
        if (!r.ok) {
          const body = await r.json().catch(() => ({}));
          if (!isCurrent()) return;
          throw new Error(body.detail || `Wizard failed (${r.status})`);
        }
        return r.json();
      })
      .then((data) => {
        if (!active || !isCurrent()) return;
        setWizardData(data);
        setError(null);
      })
      .catch((err) => {
        if (!active || !isCurrent()) return;
        setWizardData(null);
        setError(err.message || 'Unable to load wizard.');
      })
      .finally(() => {
        if (active && isCurrent()) setLoading(false);
      });

    return () => { active = false; };
  }, [trustId, wizardEndpoint, beginRequest]);

  useEffect(() => {
    if (!trustId) return;
    return loadWizard();
  }, [loadWizard]);

  const steps = wizardData?.steps ?? [];
  const proposedActions = wizardData?.proposed_actions ?? [];
  const totalSteps = steps.length || 1;
  const isFirst = currentStep === 0;
  const isLast = currentStep >= totalSteps - 1;

  const handleNext = useCallback(() => {
    if (currentStep < totalSteps - 1) {
      setCurrentStep((s) => s + 1);
    }
  }, [currentStep, totalSteps]);

  const handleBack = useCallback(() => {
    if (currentStep > 0) {
      setCurrentStep((s) => s - 1);
    }
  }, [currentStep]);

  const handleSave = useCallback(async () => {
    if (!trustId || !wizardData) return;
    const isCurrent = beginRequest('save');
    setSaving(true);
    setError(null);
    try {
      const res = await fetchWithAuth(`${wizardEndpoint}/save`, {
        method: 'POST',
        body: JSON.stringify({ trust_id: trustId, wizard_id: wizardData.wizard_id }),
      });
      if (!isCurrent()) return;
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        if (!isCurrent()) return;
        throw new Error(body.detail || `Save failed (${res.status})`);
      }
      const result = await res.json();
      if (!isCurrent()) return;
      onComplete?.(result);
    } catch (err) {
      if (!isCurrent()) return;
      setError(err.message || 'Failed to save review.');
    } finally {
      if (isCurrent()) setSaving(false);
    }
  }, [trustId, wizardData, wizardEndpoint, onComplete, beginRequest]);

  // Fallback step schema when API returns nothing
  const currentStepData = steps[currentStep] ?? {
    title: 'Quarterly Review',
    description: 'Loading step data…',
    fields: [],
  };

  return (
    <div className="card-trust relative border border-navy/10" data-testid="quarterly-review-wizard">
      {/* Header */}
      <div className="mb-4">
        <span className="label-trust block mb-1">Quarterly Review Wizard</span>
        <h3 className="font-serif text-lg text-navy">
          {wizardData?.trust_name || 'Trust Review'}
        </h3>
        {wizardData?.quarter && (
          <p className="font-mono text-xs text-muted-foreground mt-1">
            {wizardData.quarter} {wizardData.year}
          </p>
        )}
      </div>

      {/* Progress indicator */}
      <div className="mb-6" data-testid="wizard-progress">
        <div className="flex items-center gap-1">
          {Array.from({ length: totalSteps }).map((_, i) => (
            <React.Fragment key={i}>
              <div
                className={cn(
                  'flex items-center justify-center w-6 h-6 text-[10px] font-mono transition-colors',
                  i < currentStep
                    ? 'bg-gold text-navy'
                    : i === currentStep
                    ? 'bg-navy text-white ring-2 ring-gold'
                    : 'bg-navy/5 text-muted-foreground'
                )}
                data-testid={`step-dot-${i}`}
              >
                {i < currentStep ? <Check className="w-3 h-3" /> : i + 1}
              </div>
              {i < totalSteps - 1 && (
                <div
                  className={cn(
                    'flex-1 h-px transition-colors',
                    i < currentStep ? 'bg-gold' : 'bg-navy/10'
                  )}
                  data-testid={`step-line-${i}`}
                />
              )}
            </React.Fragment>
          ))}
        </div>
        <div className="flex justify-between mt-1">
          {steps.map((s, i) => (
            <span
              key={i}
              className={cn(
                'font-mono text-[10px] uppercase tracking-wider transition-colors',
                i === currentStep ? 'text-navy' : 'text-muted-foreground'
              )}
            >
              {s.label || s.title || `Step ${i + 1}`}
            </span>
          ))}
        </div>
      </div>

      {/* Loading */}
      {loading && (
        <div className="flex items-center justify-center py-8" data-testid="wizard-loading">
          <Loader2 className="w-4 h-4 animate-spin text-muted-foreground" />
          <span className="font-mono text-xs text-muted-foreground ml-2">Loading wizard…</span>
        </div>
      )}

      {/* Error */}
      {!loading && error && (
        <div className="mb-4 bg-error/5 border border-error/20 p-3 flex items-start gap-2" data-testid="wizard-error">
          <AlertTriangle className="w-4 h-4 text-error flex-shrink-0 mt-0.5" />
          <div className="flex-1">
            <p className="font-mono text-xs text-error">{error}</p>
            <button
              onClick={loadWizard}
              className="inline-flex items-center gap-1 mt-2 text-xs text-navy hover:text-navy/70 font-medium"
              data-testid="wizard-retry"
            >
              Try again
            </button>
          </div>
        </div>
      )}

      {/* Step panel */}
      {!loading && !error && (
        <>
          <div className="border border-navy/10 bg-navy/[0.02] p-4 mb-4" data-testid="step-panel">
            <h4 className="font-serif text-sm text-foreground mb-2">
              {currentStepData.title}
            </h4>
            {currentStepData.description && (
              <p className="font-mono text-xs text-muted-foreground leading-relaxed mb-3">
                {currentStepData.description}
              </p>
            )}

            {/* Field list */}
            {currentStepData.fields && currentStepData.fields.length > 0 && (
              <div className="space-y-2">
                {currentStepData.fields.map((field, idx) => (
                  <div
                    key={idx}
                    className="flex items-baseline justify-between gap-2 py-1.5 border-b border-border/30 last:border-0"
                    data-testid={`step-field-${idx}`}
                  >
                    <span className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground flex-shrink-0">
                      {field.label}
                    </span>
                    <span className="font-mono text-xs text-foreground text-right">
                      {field.value}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Proposed action cards inline */}
          {isLast && proposedActions.length > 0 && (
            <div className="mb-4" data-testid="proposed-actions">
              <span className="label-trust block mb-2">Proposed Actions</span>
              <div className="space-y-3">
                {proposedActions.map((action, idx) => (
                  <ActionCard
                    key={idx}
                    card={action}
                    data-testid={`proposed-action-${idx}`}
                  />
                ))}
              </div>
            </div>
          )}
        </>
      )}

      {/* Navigation */}
      {!loading && (
        <div className="flex flex-wrap items-center gap-2 pt-3 border-t border-navy/10 btn-group-mobile">
          <button
            onClick={onCancel}
            disabled={saving}
            className="inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-mono uppercase tracking-wider bg-navy/5 text-navy border border-navy/20 hover:bg-navy/10 transition-colors min-h-[40px] flex-1 min-w-[100px]"
            data-testid="wizard-cancel-btn"
          >
            Cancel
          </button>

          {!isFirst && (
            <button
              onClick={handleBack}
              disabled={saving}
              className="inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-mono uppercase tracking-wider bg-navy/5 text-navy border border-navy/20 hover:bg-navy/10 transition-colors min-h-[40px] flex-1 min-w-[100px]"
              data-testid="wizard-back-btn"
            >
              <ChevronLeft className="w-3.5 h-3.5" />
              Back
            </button>
          )}

          {!isLast && (
            <button
              onClick={handleNext}
              disabled={saving}
              className="inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-mono uppercase tracking-wider bg-navy text-white border border-navy hover:bg-navy/90 transition-colors min-h-[40px] flex-1 min-w-[100px]"
              data-testid="wizard-next-btn"
            >
              Next
              <ChevronRight className="w-3.5 h-3.5" />
            </button>
          )}

          {isLast && (
            <button
              onClick={handleSave}
              disabled={saving}
              className="inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-mono uppercase tracking-wider bg-gold text-navy border border-gold hover:bg-gold/90 transition-colors min-h-[40px] flex-1 min-w-[100px]"
              data-testid="wizard-save-btn"
            >
              {saving ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Check className="w-3.5 h-3.5" />
              )}
              {saving ? 'Saving…' : 'Save Review'}
            </button>
          )}
        </div>
      )}
    </div>
  );
}
