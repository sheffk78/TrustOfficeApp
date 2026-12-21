import { useState } from 'react';
import { Check, CreditCard, Lock } from 'lucide-react';
import Spinner from '@/components/Spinner';
import { Button } from '@/components/ui/button';
import { WINGPOINT_TRUSTEE_TIER, WINGPOINT_TIER } from './pricingConfig';

// WingPoint-exclusive purchase section — only shown to WingPoint customers
// (user.is_wingpoint). Renders BOTH options Jeff requires:
//   (a) WingPoint Trustee — 1 trust, $79/mo · annual $780/yr ($65/mo equivalent)
//   (b) WingPoint — $99/mo · annual $948/yr ($79/mo equivalent)
//
// Both monthly and annual are real purchasable plans with Stripe price IDs.
// The WingPoint card uses the real monthly and annual prices, just like the Trustee card.
//
// Props:
//   onSubscribe     – (planId, period) => void
//   processing      – boolean
//   isTargetPlan    – boolean | string (gold ring for ?plan= deep-link; when a
//                     string, matches the tier id)
//   registerCardRef – (tierId) => ref callback (optional; registers both the
//                     trustee and wingpoint cards for auto-scroll)
//   userTrustCount  – number | undefined  (optional) count of trusts the
//                     user currently holds. If it exceeds tier.maxTrusts
//                     the card is grayed out and the button is disabled.

// ── Trustee option card ─────────────────────────────────────
// period/setPeriod are OWNED BY THE PARENT (billing period is a single
// shared choice across both cards — Jeff 2026-12-01: "if they're showing
// monthly, both should show monthly"). A card-level toggle click flips
// BOTH cards because they render from the same state.
function TrusteeOptionCard({ onSubscribe, processing, isTargetPlan, cardRef, userTrustCount, period, setPeriod, isCurrent, currentBillingPeriod }) {
  const monthlyEquivalent = period === 'annual' ? (WINGPOINT_TRUSTEE_TIER.annual / 12).toFixed(2).replace(/\.00$/, '') : WINGPOINT_TRUSTEE_TIER.monthly;
  const isCurrentPeriod = isCurrent && period === currentBillingPeriod;

  // 2026-12-14 trust-count gate fix (JOB-20261214): backend rejects checkout
  // when trust_count > plan limit (strict). Frontend must match with > so
  // "exactly at limit" remains selectable. (Brandon incident: 2 trusts,
  // unlimited WP plan still works.)
const isIneligible = userTrustCount != null && WINGPOINT_TRUSTEE_TIER.maxTrusts !== Infinity && userTrustCount > WINGPOINT_TRUSTEE_TIER.maxTrusts;

  return (
    <div
      ref={cardRef}
      className={`card-trust corner-mark relative border-border bg-card ${isIneligible ? 'opacity-50 pointer-events-none' : ''} ${isTargetPlan && !isIneligible ? 'ring-2 ring-gold ring-offset-2 ring-offset-subtle-bg' : ''}`}
      data-testid="plan-card-wingpoint_trustee"
    >
      {isCurrentPeriod ? (
        <div className="absolute top-0 right-0 bg-navy text-white px-3 py-1 font-mono text-xs uppercase">
          Current Plan
        </div>
      ) : isIneligible ? (
        <div className="absolute top-0 right-0 bg-muted text-muted-foreground px-3 py-1 font-mono text-xs uppercase flex items-center gap-1">
          <Lock className="w-3 h-3" />
          Not Enough Trusts
        </div>
      ) : (
        <div className="absolute top-0 right-0 bg-navy text-white px-3 py-1 font-mono text-xs uppercase">
          1 Trust
        </div>
      )}
      <h3 className="font-serif text-xl text-navy mb-2">Trustee Plan</h3>
      <p className="text-xs font-mono text-muted-foreground mb-3">{WINGPOINT_TRUSTEE_TIER.trustLimit}</p>
      {isIneligible && (
        <p className="text-xs text-warning mb-3 font-medium">
          Your account has <span className="font-mono">{userTrustCount}</span> trust
          {userTrustCount !== 1 ? 's' : ''}. This plan supports up to{' '}
          {WINGPOINT_TRUSTEE_TIER.maxTrusts === Infinity ? 'unlimited' : WINGPOINT_TRUSTEE_TIER.maxTrusts}.
        </p>
      )}

      {/* Monthly/Annual toggle */}
      <div className="flex justify-center mb-4">
        <div className="inline-flex items-center border border-border p-1">
          <Button
            type="button"
            variant="ghost"
            onClick={() => setPeriod('monthly')}
            className={`text-xs font-medium ${period === 'monthly' ? 'btn-primary' : 'btn-secondary'}`}
          >
            Monthly
          </Button>
          <Button
            type="button"
            variant="ghost"
            onClick={() => setPeriod('annual')}
            className={`text-xs font-medium ${period === 'annual' ? 'btn-primary' : 'btn-secondary'}`}
          >
            Annual <span className="ml-1 text-success">Save 20%</span>
          </Button>
        </div>
      </div>

      <div className="flex items-baseline gap-1 mb-1">
        <span className="font-mono text-4xl text-navy">${monthlyEquivalent}</span>
        <span className="text-muted-foreground">/month</span>
      </div>
      {period === 'annual' ? (
        <>
          <p className="text-xs font-mono text-muted-foreground mb-2">
            ${WINGPOINT_TRUSTEE_TIER.annual.toLocaleString()} billed annually · save ${WINGPOINT_TRUSTEE_TIER.monthly * 12 - WINGPOINT_TRUSTEE_TIER.annual}/yr
          </p>
          <p className="text-xs text-success mb-3 font-medium">
            Save 20% with annual
          </p>
        </>
      ) : (
        <p className="text-xs font-mono text-muted-foreground mb-3">
          ${WINGPOINT_TRUSTEE_TIER.monthly * 12}/year · switch to annual to save ${WINGPOINT_TRUSTEE_TIER.monthly * 12 - WINGPOINT_TRUSTEE_TIER.annual}
        </p>
      )}

      <ul className="space-y-3 mb-6">
        {WINGPOINT_TRUSTEE_TIER.features.map((feature, i) => (
          <li key={i} className="flex items-center gap-2 text-sm">
            <Check className="w-4 h-4 text-success flex-shrink-0" />
            <span>{feature}</span>
          </li>
        ))}
      </ul>
      <Button
        onClick={() => onSubscribe('wingpoint_trustee', period)}
        className="w-full btn-secondary"
        disabled={processing || isIneligible || isCurrentPeriod}
        data-testid="subscribe-wingpoint_trustee-btn"
      >
        {isCurrentPeriod ? (
          'Current Plan'
        ) : processing ? (
          <>
            <Spinner size={16} className="mr-2" />
            Processing...
          </>
        ) : isIneligible ? (
          <>
            <Lock className="w-4 h-4 mr-2" />
            Not Enough Trusts
          </>
        ) : (
          <>
            <CreditCard className="w-4 h-4 mr-2" />
            Subscribe to Trustee {period === 'annual' ? 'Annual' : 'Monthly'}
          </>
        )}
      </Button>
    </div>
  );
}

// ── WingPoint plan option card ───────────────────
function WingPointOptionCard({ onSubscribe, processing, isTargetPlan, cardRef, period, setPeriod, isCurrent, currentBillingPeriod, hasCurrentPlan }) {
  const monthlyEquivalent = period === 'annual' ? (WINGPOINT_TIER.annual / 12).toFixed(2).replace(/\.00$/, '') : WINGPOINT_TIER.monthly;
  const isCurrentPeriod = isCurrent && period === currentBillingPeriod;

  return (
    <div
      ref={cardRef}
      className={`card-trust corner-mark relative border-gold/40 bg-gold/5 ${isTargetPlan ? 'ring-2 ring-gold ring-offset-2 ring-offset-subtle-bg' : ''}`}
      data-testid={`plan-card-${WINGPOINT_TIER.id}`}
    >
      <div className="absolute top-0 right-0 bg-gold text-navy px-3 py-1 font-mono text-xs uppercase">
        {isCurrentPeriod ? 'Current Plan' : 'WingPoint Exclusive'}
      </div>
      <h3 className="font-serif text-xl text-navy mb-2">WingPoint Plan</h3>
      <p className="text-xs font-mono text-muted-foreground mb-3">{WINGPOINT_TIER.trustLimit}</p>

      {/* Monthly/Annual toggle */}
      <div className="flex justify-center mb-4">
        <div className="inline-flex items-center border border-border p-1">
          <Button
            type="button"
            variant="ghost"
            onClick={() => setPeriod('monthly')}
            className={`text-xs font-medium ${period === 'monthly' ? 'btn-gold' : 'btn-secondary'}`}
          >
            Monthly
          </Button>
          <Button
            type="button"
            variant="ghost"
            onClick={() => setPeriod('annual')}
            className={`text-xs font-medium ${period === 'annual' ? 'btn-gold' : 'btn-secondary'}`}
          >
            Annual <span className="ml-1 text-success">Save 20%</span>
          </Button>
        </div>
      </div>

      <div className="flex items-baseline gap-1 mb-1">
        <span className="font-mono text-4xl text-navy">${monthlyEquivalent}</span>
        <span className="text-muted-foreground">/month</span>
      </div>
      {period === 'annual' ? (
        <>
          <p className="text-xs font-mono text-muted-foreground mb-2">
            ${WINGPOINT_TIER.annual.toLocaleString()} billed annually · save ${WINGPOINT_TIER.monthly * 12 - WINGPOINT_TIER.annual}/yr
          </p>
          <p className="text-xs text-success mb-3 font-medium">
            Save 20% with annual
          </p>
        </>
      ) : (
        <p className="text-xs font-mono text-muted-foreground mb-3">
          ${WINGPOINT_TIER.monthly * 12}/year · switch to annual to save ${WINGPOINT_TIER.monthly * 12 - WINGPOINT_TIER.annual}
        </p>
      )}

      <ul className="space-y-3 mb-6">
        {WINGPOINT_TIER.features.map((feature, i) => (
          <li key={i} className="flex items-center gap-2 text-sm">
            <Check className="w-4 h-4 text-success flex-shrink-0" />
            <span>{feature}</span>
          </li>
        ))}
      </ul>
      <Button
        onClick={() => onSubscribe('wingpoint', period)}
        className="w-full btn-primary"
        disabled={processing || isCurrentPeriod}
        data-testid="subscribe-wingpoint-btn"
      >
        {isCurrentPeriod ? (
          'Current Plan'
        ) : processing ? (
          <>
            <Spinner size={16} className="mr-2" />
            Processing...
          </>
        ) : (
          <>
            <CreditCard className="w-4 h-4 mr-2" />
            {hasCurrentPlan ? 'Upgrade to' : 'Subscribe to'} WingPoint {period === 'annual' ? 'Annual' : 'Monthly'}
          </>
        )}
      </Button>
    </div>
  );
}

// ── Combined WingPoint purchase section ────────────────────────
// Replaces the previous single WingPointPlanCard. Renders the two options
// Jeff requires side by side so a WingPoint customer sees both a $948/yr
// (annual) Trustee plan and a $99/mo-equivalent WingPoint plan, each with a
// monthly/annual billing toggle.
export default function WingPointPlanCard({
  onSubscribe,
  processing,
  isTargetPlan,
  registerCardRef,
  userTrustCount,
  currentPlanType,
  currentBillingPeriod,
}) {
  // ONE billing period for the whole purchase section (Jeff 2026-12-01):
  // both cards render the same period, so the comparison is apples-to-apples.
  const [period, setPeriod] = useState(currentBillingPeriod || 'annual');
  return (
    <div className="mb-8" data-testid="wingpoint-purchase-section">
      <div className="flex items-center gap-2 mb-1">
        <h3 className="font-serif text-xl text-navy">Choose Your WingPoint Plan</h3>
      </div>
      <p className="text-sm text-muted-foreground mb-4">
        WingPoint customers get two exclusive options — both include annual billing savings.
      </p>
      <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
        <TrusteeOptionCard
          onSubscribe={onSubscribe}
          processing={processing}
          isTargetPlan={isTargetPlan === true || isTargetPlan === 'wingpoint_trustee'}
          cardRef={registerCardRef ? registerCardRef('wingpoint_trustee') : undefined}
          userTrustCount={userTrustCount}
          period={period}
          setPeriod={setPeriod}
          isCurrent={currentPlanType === 'wingpoint_trustee'}
          currentBillingPeriod={currentBillingPeriod}
        />
        <WingPointOptionCard
          onSubscribe={onSubscribe}
          processing={processing}
          isTargetPlan={isTargetPlan === true || isTargetPlan === 'wingpoint'}
          cardRef={registerCardRef ? registerCardRef('wingpoint') : undefined}
          period={period}
          setPeriod={setPeriod}
          isCurrent={currentPlanType === 'wingpoint'}
          currentBillingPeriod={currentBillingPeriod}
          hasCurrentPlan={Boolean(currentPlanType)}
        />
      </div>
    </div>
  );
}