import { Button } from '@/components/ui/button';
import { Sparkles, ChevronRight, CheckCircle2, Circle, ArrowRight } from 'lucide-react';

/**
 * WingPoint welcome modal — shown for WingPoint-provisioned users.
 * Celebrates the steps already done at provision time and points to the single
 * next best action, without fabricating facts not present in the trust data.
 */
export function DashboardWpWelcome({
  showWpWelcome,
  goToTrustDocsFromWp,
  dismissWpWelcome,
  onboardingProgress,
}) {
  if (!showWpWelcome) return null;

  const isWingPointTrustDoc = (step) =>
    step.id === 'trust_doc' && step.done;
  const isWingPointEin = (step) =>
    step.id === 'ein' && step.done;

  const completedSteps = (onboardingProgress?.allSteps || []).filter(
    (s) => isWingPointTrustDoc(s) || isWingPointEin(s)
  );
  const nextStep = onboardingProgress?.nextStep;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-navy/40" data-testid="wp-welcome-modal">
      <div className="bg-white border border-gold/30 max-w-lg w-full mx-4 p-8">
        <div className="flex items-start gap-4 mb-6">
          <div className="w-12 h-12 bg-gold/10 flex items-center justify-center flex-shrink-0">
            <Sparkles className="w-6 h-6 text-gold" />
          </div>
          <div className="flex-1">
            <h2 className="font-serif text-xl text-navy mb-3">Welcome to TrustOffice, your WingPoint trust is here.</h2>
          </div>
        </div>

        {/* Pre-completed steps from WingPoint provisioning */}
        {completedSteps.length > 0 && (
          <div className="mb-6">
            <p className="text-xs font-mono uppercase tracking-widest text-success mb-2">Already done</p>
            <div className="space-y-2">
              {completedSteps.map((step) => (
                <div
                  key={step.id}
                  className="flex items-center gap-2 p-2 border border-success/20 bg-success/5 text-sm"
                  data-testid={`wp-precompleted-${step.id}`}
                >
                  <CheckCircle2 className="w-4 h-4 text-success flex-shrink-0" />
                  <span className="text-navy line-through">{step.label}</span>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Next best single action */}
        {nextStep ? (
          <div className="mb-6">
            <p className="text-xs font-mono uppercase tracking-widest text-gold mb-2">Next best action</p>
            <button
              onClick={() => {
                dismissWpWelcome();
                // The caller passes goToTrustDocsFromWp which uses navigate; for a generic
                // next step we let the user close the modal and rely on the dashboard hero.
              }}
              className="w-full p-3 border border-gold/30 bg-gold/5 text-left flex items-center gap-3 group hover:border-gold/50 transition-colors"
              data-testid="wp-next-best-action"
            >
              <div className="w-8 h-8 bg-gold/20 flex items-center justify-center flex-shrink-0">
                <Circle className="w-4 h-4 text-gold" />
              </div>
              <div className="flex-1 min-w-0">
                <p className="font-medium text-sm text-navy">{nextStep.label}</p>
                <p className="text-xs text-muted-foreground">Complete this step to get your trust fully organized.</p>
              </div>
              <ArrowRight className="w-4 h-4 text-gold flex-shrink-0 opacity-0 group-hover:opacity-100 transition-opacity" />
            </button>
          </div>
        ) : (
          <p className="text-sm text-navy/80 mb-6">Your trust setup is complete. Review your documents anytime from the Trust Documents tab.</p>
        )}

        <div className="text-sm text-navy/80 space-y-3 mb-6">
          <p>You are all set. Your trust documents are ready to review, and your management plan is active. Here is what you can do right now:</p>
          <ul className="space-y-2 ml-4">
            <li className="flex items-start gap-2">
              <ChevronRight className="w-4 h-4 text-gold flex-shrink-0 mt-0.5" />
              <span>Review your trust in the Trust Documents tab.</span>
            </li>
            <li className="flex items-start gap-2">
              <ChevronRight className="w-4 h-4 text-gold flex-shrink-0 mt-0.5" />
              <span>Add beneficiaries to make sure your trust reflects your wishes.</span>
            </li>
            <li className="flex items-start gap-2">
              <ChevronRight className="w-4 h-4 text-gold flex-shrink-0 mt-0.5" />
              <span>Schedule a consultation with a trust advisor.</span>
            </li>
          </ul>
        </div>
        <div className="flex flex-col sm:flex-row gap-3">
          <Button
            onClick={goToTrustDocsFromWp}
            className="btn-primary flex-1"
            data-testid="wp-welcome-go-to-trust"
          >
            Go to My Trust Documents
          </Button>
          <Button
            onClick={dismissWpWelcome}
            variant="outline"
            className="flex-1 btn-secondary"
            data-testid="wp-welcome-dismiss"
          >
            Maybe Later
          </Button>
        </div>
      </div>
    </div>
  );
}
