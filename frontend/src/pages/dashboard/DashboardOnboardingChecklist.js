"use client";
import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Zap, CheckCircle2, Circle, X, ChevronRight, GraduationCap, ArrowRight, ChevronDown } from 'lucide-react';
import { useLegalFacts } from '@/hooks/useLegalFacts';
import { ConfirmChip } from '@/components/ConfirmChip';

/**
 * Collapsed onboarding checklist accordion.
 * Shows progress bar, expandable step list with per-step toggle,
 * and a "Start Here" Trustee 101 link.
 */
export function DashboardOnboardingChecklist({
  onboarding,
  onboardingProgress,
  onboardingExpanded,
  setOnboardingExpanded,
  toggleOnboardingStep,
  dismissOnboarding,
  restoreChecklist,
  selectedTrust,
}) {
  const navigate = useNavigate();
  const { completed, total, allSteps } = onboardingProgress;
  const isIncomplete = completed < total;
  // Per-item accordion open state (inline expansion)
  const [openStep, setOpenStep] = useState(null);

  // Legal-facts chip integration (P2 backfill)
  const trustId = selectedTrust?.trust_id;
  const { getFact, confirmFact, rejectFact } = useLegalFacts(trustId);

  const CHIP_FIELD_MAP = {
    formation_date: 'formation_date',
    ein: 'ein',
    trustee_roles: 'successor_trustee_added',
  };

  const renderChipForStep = (stepId) => {
    const fieldKey = CHIP_FIELD_MAP[stepId];
    if (!fieldKey) return null;
    const fact = getFact(fieldKey);
    if (!fact || fact.status !== 'suggested') return null;
    return (
      <div className="mt-2">
        <ConfirmChip
          fact={fact}
          onConfirm={() => confirmFact(fieldKey)}
          onReject={() => rejectFact(fieldKey)}
        />
      </div>
    );
  };

  const handleStepClick = (step) => {
    if (step.done) {
      // Completed steps navigate directly; no accordion needed
      navigate(step.action);
      return;
    }
    // Toggle inline accordion for incomplete steps
    setOpenStep(openStep === step.id ? null : step.id);
  };

  // Re-show Getting Started if checklist was dismissed but not fully complete
  if (onboarding?.checklist_dismissed && isIncomplete) {
    return (
      <div className="mb-6">
        <button
          onClick={restoreChecklist}
          className="text-sm text-navy/60 hover:text-navy font-mono flex items-center gap-1.5"
        >
          <Zap className="w-3.5 h-3.5" />
          Show Getting Started ({completed}/{total} complete)
        </button>
      </div>
    );
  }

  // Don't render if dismissed or complete
  if (!onboarding || onboarding.checklist_dismissed || !isIncomplete) return null;

  return (
    <div className="mb-8 card-trust" data-testid="onboarding-checklist">
      {/* Mobile (Jeff 2026-10-01): tighter rows — less vertical padding, no
          oversized icon block, Trustee 101 in one compact row. Desktop
          unchanged (md: prefixes preserve the old layout ≥768px). */}
      <button
        onClick={() => setOnboardingExpanded(!onboardingExpanded)}
        className="w-full flex items-center justify-between text-left p-3 md:p-0"
        data-testid="onboarding-accordion-toggle"
        aria-expanded={onboardingExpanded}
        aria-label={`${onboardingExpanded ? 'Collapse' : 'Expand'} Getting Started checklist`}
      >
        <div className="flex items-center gap-3">
          <div className="w-8 h-8 md:w-10 md:h-10 bg-gold/20 flex items-center justify-center text-gold">
            <Zap className="w-4 h-4 md:w-5 md:h-5" />
          </div>
          <div>
            <h3 className="font-serif text-base md:text-lg text-navy">Getting Started</h3>
            <p className="text-xs md:text-sm text-muted-foreground">
              {completed} of {total} setup steps complete
            </p>
          </div>
        </div>
        <div className="flex items-center gap-3 md:gap-4">
          {/* Progress bar */}
          <div className="hidden sm:block w-40 h-2 bg-navy/10">
            <div
              className="h-full bg-gold transition-all"
              style={{ width: `${(completed / total) * 100}%` }}
            />
          </div>
          {/* Mobile: inline progress text (bar is hidden <640px) */}
          <span className="sm:hidden font-mono text-[10px] text-muted-foreground">{Math.round((completed / total) * 100)}%</span>
          <ChevronRight className={`w-5 h-5 text-muted-foreground transition-transform ${onboardingExpanded ? 'rotate-90' : ''}`} />
          <button
            onClick={(e) => { e.stopPropagation(); dismissOnboarding(); }}
            className="text-muted-foreground hover:text-navy p-1"
            data-testid="dismiss-onboarding"
            aria-label="Dismiss Getting Started checklist"
          >
            <X className="w-5 h-5" />
          </button>
        </div>
      </button>

      {onboardingExpanded && (
        <div className="mt-3 md:mt-6 px-3 pb-3 md:px-0 md:pb-0 md:pt-6 border-t border-navy/10">
          {/* Start Here - Trustee 101 (compact one-row on mobile) */}
          <div className="mb-3 md:mb-4">
            <h4 className="font-mono text-xs uppercase tracking-widest text-gold mb-2">Start Here</h4>
            <button
              onClick={() => navigate('/course')}
              className="w-full p-2.5 md:p-4 border-2 border-gold/30 bg-gold/5 hover:border-gold hover:bg-gold/10 transition-all text-left flex items-center gap-3 md:gap-4 group"
              data-testid="onboarding-step-trustee-101"
            >
              <div className="w-8 h-8 md:w-10 md:h-10 bg-gold/20 flex items-center justify-center group-hover:bg-gold/30 transition-colors flex-shrink-0">
                <GraduationCap className="w-4 h-4 md:w-5 md:h-5 text-gold" />
              </div>
              <div className="flex-1 min-w-0">
                <p className="font-mono text-xs font-medium text-navy">Watch Trustee 101 First</p>
                <p className="hidden md:block text-xs text-muted-foreground mt-0.5">9 short video lessons (6-12 min each) that explain what a trust is, your duties, and how to avoid common traps. Start here before anything else.</p>
                <p className="md:hidden text-[10px] text-muted-foreground mt-0.5">9 lessons · 6-12 min each</p>
              </div>
              <ArrowRight className="w-4 h-4 text-gold flex-shrink-0 opacity-0 group-hover:opacity-100 transition-opacity" />
            </button>
          </div>

          {/* Unified step list with inline accordion actions */}
          <div>
            <h4 className="font-mono text-xs uppercase tracking-widest text-navy/60 mb-2">Setup Steps</h4>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-2 md:gap-3">
              {allSteps.map((step) => {
                const isOpen = openStep === step.id;
                return (
                  <div
                    key={step.id}
                    className={`border text-left transition-colors overflow-hidden ${
                      step.done
                        ? 'border-success/30 bg-success/5'
                        : 'border-navy/20 hover:border-navy/40'
                    }`}
                    data-testid={`onboarding-step-${step.id}`}
                  >
                    {/* Header row: icon + label + chevron + toggle */}
                    <div className="flex items-center gap-2 p-2.5 md:p-4">
                      <button
                        onClick={() => handleStepClick(step)}
                        className="flex-1 min-w-0 flex items-center gap-2 text-left group/row"
                        data-testid={`onboarding-step-label-${step.id}`}
                      >
                        {step.done ? (
                          <CheckCircle2 className="w-4 h-4 text-success flex-shrink-0" />
                        ) : (
                          <Circle className="w-4 h-4 text-muted-foreground flex-shrink-0" />
                        )}
                        <span className="hidden md:inline font-mono text-[10px] text-muted-foreground">#{step.priority}</span>
                        <span className={`font-mono text-xs font-medium truncate ${step.done ? 'text-success line-through' : 'text-navy group-hover/row:underline'}`}>
                          {step.label}
                        </span>
                        {!step.done && (
                          <ChevronDown
                            className={`w-4 h-4 text-muted-foreground flex-shrink-0 transition-transform ${isOpen ? 'rotate-180' : ''}`}
                          />
                        )}
                      </button>
                      <button
                        onClick={(e) => {
                          e.stopPropagation();
                          toggleOnboardingStep(step.field, step.done);
                        }}
                        className={`flex-shrink-0 px-2.5 py-1.5 md:px-2 md:py-0.5 text-[10px] font-mono uppercase tracking-wider transition-colors min-h-[28px] ${
                          step.done
                            ? 'text-muted-foreground hover:text-navy border border-navy/20 hover:border-navy/40'
                            : 'text-success/70 hover:text-success border border-success/30 hover:border-success/50'
                        }`}
                        data-testid={`onboarding-toggle-${step.id}`}
                        title={step.done ? 'Uncheck this step' : 'Mark as done'}
                      >
                        {step.done ? 'Uncheck' : 'Done'}
                      </button>
                    </div>

                    {/* Inline accordion surface — action hints, no side-column hunt */}
                    {!step.done && isOpen && (
                      <div className="px-2.5 pb-3 md:px-4 md:pb-4 border-t border-navy/10 bg-navy/[0.02]">
                        <p className="text-xs text-muted-foreground mt-2 mb-2">
                          {step.id === 'trust_doc' && 'Upload your declaration of trust, certification, or binder-kit PDF to the vault.'}
                          {step.id === 'beneficiaries' && 'Add beneficiaries and issue unit certificates to track ownership shares.'}
                          {step.id === 'trustee_roles' && 'Name your successor trustee and optional trust protector.'}
                          {step.id === 'assets' && 'Record real property, financial accounts, and other trust assets on Schedule A. The annual review reads this list, so fill it in before you run the year-end review.'}
                          {step.id === 'minutes' && 'Document your initial trustee meeting to establish trust governance.'}
                          {step.id === 'ein_doc' && 'Upload your CP575 or IRS EIN confirmation letter to the vault.'}
                          {step.id === 'formation_date' && 'Enter the trust formation / notarization date in Settings.'}
                          {step.id === 'backup_connect' && 'Connect Proton Drive or Google Drive for encrypted off-site backup.'}
                          {step.id === 'ein' && 'Enter the Employer Identification Number (EIN) for this trust.'}
                          {step.id === 'calendar' && 'Review upcoming tax deadlines and governance tasks.'}
                        </p>
                        {/* Confirm chip for backfilled fields */}
                        {renderChipForStep(step.id)}
                        <button
                          onClick={() => navigate(step.action)}
                          className="w-full p-2 text-xs font-mono uppercase tracking-wider bg-navy text-white hover:bg-navy/90 transition-colors flex items-center justify-center gap-1.5"
                        >
                          Go to {step.label.replace('Add ', '').replace(' your ', ' ').replace(' to vault', '')}
                          <ArrowRight className="w-3 h-3" />
                        </button>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}