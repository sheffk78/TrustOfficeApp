import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { wingPointMemberPricingRoute } from './wingpointMemberPricing';
import ExpiredSubscriptionStep from '@/components/onboarding/ExpiredSubscriptionStep';

const mockNavigate = jest.fn();
let mockUser = null;

jest.mock('react-router-dom', () => ({
  ...jest.requireActual('react-router-dom'),
  useNavigate: () => mockNavigate,
}));

jest.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ user: mockUser }),
}));

jest.mock('@/components/onboarding/onboardingConstants', () => ({
  CheckCircle2: () => <span />,
  CreditCard: () => <span />,
  Clock: () => <span />,
}));

describe('WingPoint member purchase recovery', () => {
  beforeEach(() => {
    mockNavigate.mockClear();
    mockUser = { wp_ref: 'wp-synthetic-123' };
  });

  it('builds the annual one-trust offer from saved account provenance', () => {
    const route = wingPointMemberPricingRoute(mockUser);
    const params = new URLSearchParams(route.split('?')[1]);
    expect(Object.fromEntries(params)).toEqual({
      wp: '1',
      action: 'subscribe',
      plan: 'wingpoint_trustee',
      billing: 'annual',
      wp_ref: 'wp-synthetic-123',
    });
  });

  it('does not label a connected unpaid account as an expired free trial', () => {
    render(<MemoryRouter><ExpiredSubscriptionStep /></MemoryRouter>);
    expect(screen.getByRole('heading', { name: 'Choose your WingPoint plan' })).toBeInTheDocument();
    expect(screen.queryByText('Your Free Access Has Ended')).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId('subscribe-now-cta'));
    expect(mockNavigate).toHaveBeenCalledWith(wingPointMemberPricingRoute(mockUser));
  });

  it('leaves ordinary TrustOffice pricing and wording unchanged', () => {
    mockUser = { email: 'ordinary@example.com' };
    render(<MemoryRouter><ExpiredSubscriptionStep /></MemoryRouter>);
    expect(screen.getByRole('heading', { name: 'Your Free Access Has Ended' })).toBeInTheDocument();
    expect(wingPointMemberPricingRoute(mockUser)).toBe('/pricing');
    fireEvent.click(screen.getByTestId('subscribe-now-cta'));
    expect(mockNavigate).toHaveBeenCalledWith('/pricing');
  });
});
