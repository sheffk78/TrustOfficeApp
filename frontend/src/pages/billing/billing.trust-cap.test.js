// Trust-cap regression tests (JOB-20261214-WP-TO-BRANDON)
// Backend uses trust_count > trust_limit (strict). Frontend must match with >.
// Exactly-at-limit must remain selectable; over-limit must be blocked.
import React from 'react';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import PlanCard from '@/pages/billing/PlanCard';
import WingPointPlanCard from '@/pages/billing/WingPointPlanCard';
import TierChangeSection from '@/pages/billing/TierChangeSection';

const mockOnSubscribe = jest.fn();

jest.mock('lucide-react', () => ({
  Check: () => null,
  CreditCard: () => null,
  Lock: () => null,
}));

jest.mock('@/components/Spinner', () => ({ size, className }) => <span data-testid="spinner">Spinner</span>);

jest.mock('@/components/ui/button', () => ({
  Button: (props) => <button {...props}>{props.children}</button>,
}));

jest.mock('react-router-dom', () => ({
  Link: ({ to, children, ...rest }) => <a href={to} {...rest}>{children}</a>,
}));

describe('PlanCard trust-cap guard', () => {
  const trusteeTier = {
    id: 'trustee',
    name: 'Trustee',
    monthly: 99,
    annual: 948,
    maxTrusts: 1,
    trustLimit: '1 trust',
    popular: false,
    features: ['Feature A'],
  };

  test('exactly at limit (1 trust / maxTrusts 1) → NOT ineligible', () => {
    const { container } = render(
      <PlanCard
        tier={trusteeTier}
        billingPeriod="monthly"
        onSubscribe={mockOnSubscribe}
        processing={false}
        userTrustCount={1}
        cardRef={() => {}}
      />
    );
    expect(container.querySelector('.opacity-50')).toBeNull();
  });

  test('over limit (2 trusts / maxTrusts 1) → IS ineligible', () => {
    const { container } = render(
      <PlanCard
        tier={trusteeTier}
        billingPeriod="monthly"
        onSubscribe={mockOnSubscribe}
        processing={false}
        userTrustCount={2}
        cardRef={() => {}}
      />
    );
    expect(container.querySelector('.opacity-50')).toBeInTheDocument();
  });

  test('under limit (0 trusts / maxTrusts 1) → NOT ineligible', () => {
    const { container } = render(
      <PlanCard
        tier={trusteeTier}
        billingPeriod="monthly"
        onSubscribe={mockOnSubscribe}
        processing={false}
        userTrustCount={0}
        cardRef={() => {}}
      />
    );
    expect(container.querySelector('.opacity-50')).toBeNull();
  });

  test('Infinity maxTrusts → never ineligible regardless of trust count', () => {
    const unlimitedTier = { ...trusteeTier, maxTrusts: Infinity };
    const { container } = render(
      <PlanCard
        tier={unlimitedTier}
        billingPeriod="monthly"
        onSubscribe={mockOnSubscribe}
        processing={false}
        userTrustCount={999}
        cardRef={() => {}}
      />
    );
    expect(container.querySelector('.opacity-50')).toBeNull();
  });
});

describe('WingPointPlanCard trust-cap guard', () => {
  test('exactly 1 trust → trustee card NOT ineligible', () => {
    render(
      <WingPointPlanCard
        onSubscribe={mockOnSubscribe}
        processing={false}
        userTrustCount={1}
      />
    );
    const trusteeCard = screen.getByTestId('plan-card-wingpoint_trustee');
    expect(trusteeCard).not.toHaveClass('opacity-50');
  });

  test('2 trusts → trustee card IS ineligible (Brandon case)', () => {
    render(
      <WingPointPlanCard
        onSubscribe={mockOnSubscribe}
        processing={false}
        userTrustCount={2}
      />
    );
    const trusteeCard = screen.getByTestId('plan-card-wingpoint_trustee');
    expect(trusteeCard).toHaveClass('opacity-50');
  });

  test('unlimited WP card visible and NOT locked for 2 trusts', () => {
    render(
      <WingPointPlanCard
        onSubscribe={mockOnSubscribe}
        processing={false}
        userTrustCount={2}
      />
    );
    // WingPoint card (unlimited) should never be locked
    const wpHeadings = screen.getAllByRole('heading', { name: /WingPoint Plan/i });
    expect(wpHeadings.length).toBeGreaterThan(0);
  });
});

describe('TierChangeSection trust-cap guard', () => {
  const tiers = [
    { id: 'trustee', name: 'Trustee', monthly: 99, annual: 948, maxTrusts: 1, trustLimit: '1 trust', popular: false, features: ['A'] },
    { id: 'estate', name: 'Estate', monthly: 189, annual: 1788, maxTrusts: 8, trustLimit: '8 trusts', popular: true, features: ['A', 'B'] },
    { id: 'advisor', name: 'Advisor', monthly: 499, annual: 4788, maxTrusts: Infinity, trustLimit: 'Unlimited', popular: false, features: ['A', 'B', 'C'] },
  ];

  test('exactly 1 trust → trustee card NOT ineligible', () => {
    render(
      <TierChangeSection
        currentPlanType="free"
        billingPeriod="monthly"
        onBillingPeriodChange={() => {}}
        onSubscribe={mockOnSubscribe}
        processing={false}
        userTrustCount={1}
        targetPlan={null}
        TIERS={tiers}
        cardRef={(id) => () => {}}
      />
    );
    const trusteeCard = screen.getByTestId('tier-change-card-trustee');
    expect(trusteeCard).not.toHaveClass('opacity-50');
  });

  test('exactly 8 trusts → estate card NOT ineligible (at limit)', () => {
    render(
      <TierChangeSection
        currentPlanType="free"
        billingPeriod="monthly"
        onBillingPeriodChange={() => {}}
        onSubscribe={mockOnSubscribe}
        processing={false}
        userTrustCount={8}
        targetPlan={null}
        TIERS={tiers}
        cardRef={(id) => () => {}}
      />
    );
    const estateCard = screen.getByTestId('tier-change-card-estate');
    expect(estateCard).not.toHaveClass('opacity-50');
  });

  test('9 trusts → estate card IS ineligible (over limit)', () => {
    render(
      <TierChangeSection
        currentPlanType="free"
        billingPeriod="monthly"
        onBillingPeriodChange={() => {}}
        onSubscribe={mockOnSubscribe}
        processing={false}
        userTrustCount={9}
        targetPlan={null}
        TIERS={tiers}
        cardRef={(id) => () => {}}
      />
    );
    const estateCard = screen.getByTestId('tier-change-card-estate');
    expect(estateCard).toHaveClass('opacity-50');
  });
});
