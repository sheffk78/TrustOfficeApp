import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import TierChangeSection from './TierChangeSection';
import WingPointMemberBenefits from './WingPointMemberBenefits';

jest.mock('@/components/Spinner', () => () => <span />);

const shared = {
  currentBillingPeriod: 'monthly',
  currentTierIndex: 0,
  actionLoading: null,
  targetPlan: null,
  targetBillingPeriod: null,
  onBillingPeriodChange: jest.fn(),
  onSelectPlan: jest.fn(),
  onChangePlan: jest.fn(),
  onConfirm: jest.fn(),
  onCancel: jest.fn(),
  userTrustCount: 1,
  cardRef: () => () => {},
};

describe('WingPoint durable member billing experience', () => {
  test('unpaid connected members see their membership and benefits without paid-account wording', () => {
    render(<WingPointMemberBenefits />);
    expect(screen.getByText('WingPoint member')).toBeInTheDocument();
    expect(screen.getByText('Your WingPoint membership is connected')).toBeInTheDocument();
    expect(screen.getByText(/\$79\/month or \$780\/year/)).toBeInTheDocument();
    expect(screen.getByText(/\$99\/month or \$948\/year/)).toBeInTheDocument();
    expect(screen.getByText(/education-focused Trust Assistant guidance/)).toBeInTheDocument();
    expect(screen.getByText(/no paid subscription is implied/i)).toBeInTheDocument();
    expect(screen.queryByText(/free access ended/i)).not.toBeInTheDocument();
  });

  test('active members are directed to the existing change-plan control', () => {
    render(<WingPointMemberBenefits isActivePaidSubscription />);
    expect(screen.getByText(/Use Change Your Plan below whenever you need more trusts/)).toBeInTheDocument();
    expect(screen.queryByText(/no paid subscription is implied/i)).not.toBeInTheDocument();
  });

  test('one-trust member can upgrade to WingPoint unlimited from Change Your Plan', async () => {
    const onChangePlan = jest.fn();
    render(
      <TierChangeSection
        {...shared}
        normalizedPlanType="wingpoint_trustee"
        isWingPointMember
        onChangePlan={onChangePlan}
      />
    );
    expect(screen.getByTestId('plan-card-wingpoint_trustee')).toBeInTheDocument();
    expect(screen.getByTestId('subscribe-wingpoint_trustee-btn')).toBeDisabled();
    expect(screen.getAllByText('Current Plan').length).toBeGreaterThan(0);
    const upgrade = screen.getByTestId('subscribe-wingpoint-btn');
    expect(upgrade).toHaveTextContent('Upgrade to WingPoint Monthly');
    await userEvent.click(upgrade);
    expect(onChangePlan).toHaveBeenCalledWith('wingpoint', 'monthly');
  });

  test('WingPoint unlimited member retains one-trust option and current-plan protection', () => {
    render(
      <TierChangeSection
        {...shared}
        normalizedPlanType="wingpoint"
        isWingPointMember
      />
    );
    expect(screen.getByTestId('subscribe-wingpoint-btn')).toBeDisabled();
    expect(screen.getByTestId('subscribe-wingpoint_trustee-btn')).toHaveTextContent('Subscribe to Trustee Monthly');
  });

  test('ordinary paid customers never receive WingPoint-only change-plan cards', () => {
    render(<TierChangeSection {...shared} normalizedPlanType="trustee" />);
    expect(screen.queryByTestId('wingpoint-change-plan-options')).not.toBeInTheDocument();
    expect(screen.queryByTestId('plan-card-wingpoint_trustee')).not.toBeInTheDocument();
    expect(screen.queryByTestId('plan-card-wingpoint')).not.toBeInTheDocument();
  });
});
