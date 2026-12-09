import { Link } from 'react-router-dom';
import { ArrowRight, Target, FileText } from 'lucide-react';

/**
 * "What's Next" summary card — shown below the Getting Started checklist
 * while onboarding is incomplete. Collapses the normal dashboard widgets
 * (scorecard, notifications, insights) into a single compact preview.
 *
 * Props:
 *   healthScore: { total_score } | null
 *   insights: governance insight[]
 *   stats: { total_decisions, pending_reviews } | null
 *   nextAction: next action object from computeNextAction
 *   onboardingProgress: { completed, total }
 */
export function DashboardWhatsNextSummary({
  healthScore,
  insights,
  stats,
  nextAction,
  onboardingProgress,
}) {
  const score = healthScore?.total_score ?? null;
  const insightCount = insights?.length ?? 0;
  const pending = stats?.pending_reviews ?? 0;
  const completed = onboardingProgress?.completed ?? 0;
  const total = onboardingProgress?.total ?? 1;
  const pct = Math.round((completed / total) * 100);

  return (
    <div className="mb-8 card-trust corner-mark" data-testid="whats-next-summary">
      <div className="flex items-start gap-4 p-4 md:p-6">
        <div className="w-10 h-10 bg-navy/5 flex items-center justify-center flex-shrink-0">
          <Target className="w-5 h-5 text-navy" />
        </div>
        <div className="flex-1 min-w-0">
          <h3 className="font-serif text-lg text-navy mb-1">What&apos;s next</h3>
          <p className="text-sm text-muted-foreground mb-4">
            Your full dashboard — health score, action items, and activity — appears once
            Getting Started is complete.
          </p>

          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
            <div className="text-center p-3 bg-navy/[0.02] border border-navy/10">
              <p className="font-mono text-xl text-navy">{pct}%</p>
              <p className="text-[10px] text-muted-foreground uppercase tracking-wider">Setup</p>
            </div>
            <div className="text-center p-3 bg-navy/[0.02] border border-navy/10">
              <p className="font-mono text-xl text-navy">{score !== null ? score : '—'}</p>
              <p className="text-[10px] text-muted-foreground uppercase tracking-wider">Health</p>
            </div>
            <div className="text-center p-3 bg-navy/[0.02] border border-navy/10">
              <p className="font-mono text-xl text-navy">{insightCount}</p>
              <p className="text-[10px] text-muted-foreground uppercase tracking-wider">Insights</p>
            </div>
            <div className="text-center p-3 bg-navy/[0.02] border border-navy/10">
              <p className="font-mono text-xl text-navy">{pending}</p>
              <p className="text-[10px] text-muted-foreground uppercase tracking-wider">Pending</p>
            </div>
          </div>

          {nextAction && (
            <div className="mt-4 flex items-center gap-3">
              <FileText className="w-4 h-4 text-muted-foreground flex-shrink-0" />
              <p className="text-sm text-navy">
                Next up: <span className="font-medium">{nextAction.title}</span>
              </p>
              <Link
                to={nextAction.action}
                className="text-xs text-navy hover:text-navy/70 font-mono uppercase tracking-widest flex items-center gap-1 ml-auto"
              >
                Go <ArrowRight className="w-3 h-3" />
              </Link>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
