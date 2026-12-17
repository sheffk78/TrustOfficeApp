import { BookOpen, Check, CreditCard } from 'lucide-react';

// Persistent account-level recognition for verified WingPoint members.
// Membership is independent of payment state: never imply an unpaid account
// has an active subscription. Pricing and assistant benefits are factual.
export default function WingPointMemberBenefits({ isActivePaidSubscription = false }) {
  return (
    <section
      aria-labelledby="wingpoint-member-benefits-title"
      className="mb-6 border border-gold/30 bg-card p-5"
      data-testid="wingpoint-member-benefits"
    >
      <div className="flex items-start gap-3">
        <div className="flex h-9 w-9 shrink-0 items-center justify-center bg-navy text-white">
          <BookOpen className="h-4 w-4" aria-hidden="true" />
        </div>
        <div className="min-w-0">
          <p className="label-trust mb-1 text-gold">WingPoint member</p>
          <h2 id="wingpoint-member-benefits-title" className="font-serif text-xl text-navy">
            Your WingPoint membership is connected
          </h2>
          <p className="mt-1 text-sm text-muted-foreground">
            Your account is recognized for WingPoint member benefits, including exclusive plan pricing
            and education-focused Trust Assistant guidance.
          </p>
          <div className="mt-4 grid gap-3 sm:grid-cols-2">
            <div className="flex items-start gap-2 text-sm text-navy">
              <CreditCard className="mt-0.5 h-4 w-4 shrink-0 text-navy" aria-hidden="true" />
              <span>One trust: <span className="font-mono">$79/month or $780/year</span></span>
            </div>
            <div className="flex items-start gap-2 text-sm text-navy">
              <CreditCard className="mt-0.5 h-4 w-4 shrink-0 text-navy" aria-hidden="true" />
              <span>Unlimited trusts: <span className="font-mono">$99/month or $948/year</span></span>
            </div>
          </div>
          <p className="mt-4 flex items-start gap-2 text-xs text-muted-foreground">
            <Check className="mt-0.5 h-3.5 w-3.5 shrink-0 text-success" aria-hidden="true" />
            {isActivePaidSubscription
              ? 'Your membership and plan are connected. Use Change Your Plan below whenever you need more trusts.'
              : 'Membership recognized. Choose a plan below to activate TrustOffice; no paid subscription is implied by this membership.'}
          </p>
        </div>
      </div>
    </section>
  );
}
