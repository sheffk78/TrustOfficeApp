import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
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

describe('ActionCard diff-before-approve block', () => {
  it('renders the dry-run diff using mono rows', () => {
    render(
      <ActionCard
        card={{
          ...baseCard,
          data: {
            ...baseCard.data,
            dry_run_result: {
              would_succeed: true,
              expected_record_id: 'dist_123',
              diff: [
                { field: 'amount', before: 0, after: 1000 },
                { field: 'beneficiary_name', before: '', after: 'Maya' },
              ],
              side_effects: ['Updates annual distribution total'],
              irreversible: false,
            },
          },
        }}
      />
    );

    expect(screen.getByText(/what will change/i)).toBeInTheDocument();
    expect(screen.getByText(/Updates annual distribution total/i)).toBeInTheDocument();
    expect(screen.getByText(/dist_123/i)).toBeInTheDocument();
  });

  it('hides the diff block entirely when dry_run_result is absent', () => {
    render(<ActionCard card={baseCard} />
    );
    expect(screen.queryByText(/what will change/i)).not.toBeInTheDocument();
  });

  it('hides the diff block when diff and side_effects are empty', () => {
    render(
      <ActionCard
        card={{
          ...baseCard,
          data: {
            ...baseCard.data,
            dry_run_result: {
              would_succeed: true,
              validation_errors: [],
              side_effects: [],
              diff: [],
            },
          },
        }}
      />
    );
    expect(screen.queryByText(/what will change/i)).not.toBeInTheDocument();
  });
});

describe('ActionCard validation errors', () => {
  it('renders validation_errors visibly', () => {
    render(
      <ActionCard
        card={{
          ...baseCard,
          data: {
            ...baseCard.data,
            dry_run_result: {
              would_succeed: false,
              validation_errors: ['Beneficiary must have an allocation', { message: 'Amount must be positive' }],
            },
          },
        }}
      />
    );

    expect(screen.getByText(/Beneficiary must have an allocation/i)).toBeInTheDocument();
    expect(screen.getByText(/Amount must be positive/i)).toBeInTheDocument();
  });
});

describe('ActionCard irreversible disclosure', () => {
  it('shows the warning banner when dry_run_result.irreversible is true', () => {
    render(
      <ActionCard
        card={{
          ...baseCard,
          data: {
            ...baseCard.data,
            dry_run_result: { would_succeed: true, irreversible: true },
          },
        }}
      />
    );
    expect(screen.getByText(/this action cannot be undone/i)).toBeInTheDocument();
  });

  it.each([
    'beneficiary_removal_preview',
    'distribution_cancel_preview',
    'class_beneficiary_removal_preview',
  ])('shows irreversible banner for action type %s even without dry_run_result', (type) => {
    render(
      <ActionCard
        card={{
          ...baseCard,
          type,
          data: {},
        }}
      />
    );
    expect(screen.getByText(/this action cannot be undone/i)).toBeInTheDocument();
  });

  it('requires intent check before confirming irreversible actions', () => {
    const onApprove = jest.fn();
    render(
      <ActionCard
        card={{
          ...baseCard,
          type: 'beneficiary_removal_preview',
          data: {},
        }}
        onApprove={onApprove}
      />
    );
    const confirmBtn = screen.getByTestId('action-confirm');
    expect(confirmBtn.textContent).toMatch(/confirm and remove/i);
    expect(confirmBtn).toBeDisabled();
    const checkbox = screen.getByTestId('irreversible-intent-checkbox');
    fireEvent.click(checkbox);
    expect(confirmBtn).toBeEnabled();
    fireEvent.click(confirmBtn);
    expect(onApprove).toHaveBeenCalled();
  });
});

describe('ActionCard receipt block', () => {
  it('renders a clickable Link to the record on success with record name', () => {
    render(
      <ActionCard
        card={{
          ...baseCard,
          status: 'approved',
          execution_result: {
            success: true,
            record_id: 'dist_123',
            record_name: 'Distribution to Maya',
          },
        }}
      />
    );

    // The receipt text is split across wrapper spans; assert the saved text.
    expect(screen.getByText(/saved/i)).toBeInTheDocument();
    const link = screen.getByRole('link', { name: /open distribution to maya/i });
    expect(link.getAttribute('href')).toBe('/distributions');
  });

  it('renders Edit and Retry buttons on failure', () => {
    const onEdit = jest.fn();
    const onRetry = jest.fn();
    render(
      <ActionCard
        card={{
          ...baseCard,
          status: 'approved',
          execution_result: {
            success: false,
            error: 'Server error',
          },
        }}
        onEdit={onEdit}
        onRetry={onRetry}
      />
    );

    const editBtn = screen.getByRole('button', { name: /edit/i });
    const retryBtn = screen.getByRole('button', { name: /try again/i });
    expect(editBtn).toBeInTheDocument();
    expect(retryBtn).toBeInTheDocument();

    fireEvent.click(editBtn);
    expect(onEdit).toHaveBeenCalled();
    fireEvent.click(retryBtn);
    expect(onRetry).toHaveBeenCalled();
  });
});
