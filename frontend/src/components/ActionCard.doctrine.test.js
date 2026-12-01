import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom';
import ActionCard from '@/components/ActionCard';

jest.mock('lucide-react', () => {
  const Stub = (props) => <span data-testid="icon" {...props} />;
  return new Proxy({}, { get: () => Stub });
});

jest.mock('react-router-dom', () => ({
  Link: ({ to, children, ...rest }) => <a href={to} {...rest}>{children}</a>,
  useNavigate: () => jest.fn(),
  useParams: () => ({}),
  useSearchParams: () => [new URLSearchParams(), jest.fn()],
  useLocation: () => ({ pathname: '/', search: '' }),
  Routes: ({ children }) => <>{children}</>,
  Route: () => null,
  default: {},
}));

const baseCard = {
  id: 'ac_1',
  type: 'distribution_preview',
  data: { beneficiary_name: 'Maya', amount: 1000 },
  title: 'Record Distribution',
  status: 'pending',
};

describe('ActionCard doctrine block', () => {
  it('is collapsed by default when doctrine_hint is present', () => {
    render(
      <ActionCard
        card={{
          ...baseCard,
          doctrine_hint: {
            topic_id: 'doc-1',
            title: 'Defensibility note',
            text: 'Record distributions at the time they occur. This supports audit defensibility.',
            cite: 'Trustee 101 §4',
          },
        }}
      />
    );
    expect(screen.getByTestId('doctrine-block')).toBeInTheDocument();
    expect(screen.getByText(/Why this matters/)).toBeInTheDocument();
    expect(screen.queryByTestId('doctrine-content')).not.toBeInTheDocument();
  });

  it('toggles open to show title, text, and doctrine link', () => {
    render(
      <ActionCard
        card={{
          ...baseCard,
          doctrine_hint: {
            topic_id: 'doc-1',
            title: 'Defensibility note',
            text: 'Record distributions at the time they occur.',
            cite: 'Trustee 101 §4',
          },
        }}
      />
    );
    fireEvent.click(screen.getByTestId('doctrine-toggle'));
    expect(screen.getByTestId('doctrine-content')).toBeInTheDocument();
    expect(screen.getByText('Defensibility note')).toBeInTheDocument();
    expect(screen.getByText(/Record distributions at the time they occur\./)).toBeInTheDocument();
    const link = screen.getByTestId('doctrine-link');
    expect(link.getAttribute('href')).toBe('/knowledge/doc-1');
  });

  it('does not render doctrine block when doctrine_hint is absent', () => {
    render(<ActionCard card={baseCard} />);
    expect(screen.queryByTestId('doctrine-block')).not.toBeInTheDocument();
    expect(screen.queryByText(/Why this matters/)).not.toBeInTheDocument();
  });
});
