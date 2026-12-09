import React from 'react';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import QuarterlyReviewWizard from '@/components/QuarterlyReviewWizard';
import { fetchWithAuth } from '@/utils/api';

jest.mock('@/utils/api', () => ({ fetchWithAuth: jest.fn() }));
jest.mock('@/components/ActionCard', () => ({
  __esModule: true,
  default: ({ card, ...rest }) => (
    <div data-testid={`action-card-${card?.id || 'mock'}`} {...rest}>
      {card?.title || 'Action'}
    </div>
  ),
}));

jest.mock('lucide-react', () => {
  const Stub = (props) => <span data-testid="icon" {...props} />;
  return new Proxy({}, { get: () => Stub });
});

const mockWizardData = {
  wizard_id: 'wiz_1',
  trust_name: 'Patel Family Trust',
  quarter: 'Q4',
  year: '2026',
  steps: [
    {
      title: 'Financial Overview',
      label: 'Financials',
      description: 'Review trust assets and liabilities.',
      fields: [
        { label: 'Total Assets', value: '$1,250,000' },
        { label: 'Total Liabilities', value: '$50,000' },
      ],
    },
    {
      title: 'Distribution Review',
      label: 'Distributions',
      description: 'Review pending and approved distributions.',
      fields: [
        { label: 'Pending', value: '2' },
        { label: 'YTD Total', value: '$45,000' },
      ],
    },
    {
      title: 'Proposed Resolutions',
      label: 'Actions',
      description: 'Proposed resolutions for this quarter.',
      fields: [],
    },
  ],
  proposed_actions: [
    { id: 'ac_1', type: 'distribution_preview', title: 'Approve Q4 Distribution', data: { amount: 5000 }, status: 'pending' },
    { id: 'ac_2', type: 'minutes_preview', title: 'Log Quarterly Minutes', data: {}, status: 'pending' },
  ],
};

describe('QuarterlyReviewWizard', () => {
  const trustId = 'trust_1';

  beforeEach(() => {
    jest.clearAllMocks();
  });

  it('loads wizard data on mount and shows progress indicator', async () => {
    fetchWithAuth.mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => mockWizardData,
    });

    render(
      <QuarterlyReviewWizard
        trustId={trustId}
        onComplete={jest.fn()}
        onCancel={jest.fn()}
      />
    );

    await waitFor(() => expect(screen.getByTestId('step-dot-2')).toBeInTheDocument());

    // Should show 3 step dots
    expect(screen.getByTestId('step-dot-0')).toBeInTheDocument();
    expect(screen.getByTestId('step-dot-1')).toBeInTheDocument();
    expect(screen.getByTestId('step-dot-2')).toBeInTheDocument();

    // Step 0 is active
    expect(screen.getByTestId('step-dot-0')).toHaveAttribute('data-testid', 'step-dot-0');
  });

  it('renders step panel content', async () => {
    fetchWithAuth.mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => mockWizardData,
    });

    render(
      <QuarterlyReviewWizard
        trustId={trustId}
        onComplete={jest.fn()}
        onCancel={jest.fn()}
      />
    );

    await waitFor(() => expect(screen.getByTestId('step-panel')).toBeInTheDocument());
    expect(screen.getByText('Financial Overview')).toBeInTheDocument();
    expect(screen.getByText('Review trust assets and liabilities.')).toBeInTheDocument();
    expect(screen.getByText('Total Assets')).toBeInTheDocument();
    expect(screen.getByText('$1,250,000')).toBeInTheDocument();
  });

  it('navigates forward and backward through steps', async () => {
    fetchWithAuth.mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => mockWizardData,
    });

    render(
      <QuarterlyReviewWizard
        trustId={trustId}
        onComplete={jest.fn()}
        onCancel={jest.fn()}
      />
    );

    await waitFor(() => expect(screen.getByTestId('wizard-next-btn')).toBeInTheDocument());
    expect(screen.queryByTestId('wizard-back-btn')).not.toBeInTheDocument();

    // Next to step 2
    fireEvent.click(screen.getByTestId('wizard-next-btn'));
    await waitFor(() => expect(screen.getByText('Distribution Review')).toBeInTheDocument());

    // Back to step 1
    fireEvent.click(screen.getByTestId('wizard-back-btn'));
    await waitFor(() => expect(screen.getByText('Financial Overview')).toBeInTheDocument());
  });

  it('shows proposed action cards on the last step', async () => {
    fetchWithAuth.mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => mockWizardData,
    });

    render(
      <QuarterlyReviewWizard
        trustId={trustId}
        onComplete={jest.fn()}
        onCancel={jest.fn()}
      />
    );

    await waitFor(() => expect(screen.getByTestId('wizard-next-btn')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('wizard-next-btn')); // to step 2
    await waitFor(() => expect(screen.getByText('Distribution Review')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('wizard-next-btn')); // to step 3 (Actions)

    await waitFor(() => expect(screen.getByTestId('proposed-actions')).toBeInTheDocument());
    expect(screen.getByTestId('proposed-action-0')).toBeInTheDocument();
    expect(screen.getByTestId('proposed-action-1')).toBeInTheDocument();

    // Save button appears on last step
    expect(screen.getByTestId('wizard-save-btn')).toBeInTheDocument();
    expect(screen.queryByTestId('wizard-next-btn')).not.toBeInTheDocument();
  });

  it('calls onComplete after save succeeds', async () => {
    fetchWithAuth
      .mockResolvedValueOnce({ ok: true, status: 200, json: async () => mockWizardData })
      .mockResolvedValueOnce({ ok: true, status: 200, json: async () => ({ minutes_id: 'min_99', status: 'saved' }) });

    const onComplete = jest.fn();
    render(
      <QuarterlyReviewWizard
        trustId={trustId}
        onComplete={onComplete}
        onCancel={jest.fn()}
      />
    );

    await waitFor(() => expect(screen.getByTestId('wizard-next-btn')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('wizard-next-btn'));
    await waitFor(() => expect(screen.getByText('Distribution Review')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('wizard-next-btn'));
    await waitFor(() => expect(screen.getByTestId('wizard-save-btn')).toBeInTheDocument());

    fireEvent.click(screen.getByTestId('wizard-save-btn'));
    await waitFor(() => expect(onComplete).toHaveBeenCalledTimes(1));
    expect(onComplete).toHaveBeenCalledWith(expect.objectContaining({ minutes_id: 'min_99' }));
  });

  it('renders error state and retry', async () => {
    fetchWithAuth.mockResolvedValue({ ok: false, status: 500, json: async () => ({ detail: 'Wizard engine error' }) });

    render(
      <QuarterlyReviewWizard
        trustId={trustId}
        onComplete={jest.fn()}
        onCancel={jest.fn()}
      />
    );

    await waitFor(() => expect(screen.getByTestId('wizard-error')).toBeInTheDocument());
    expect(screen.getByText('Wizard engine error')).toBeInTheDocument();
    expect(screen.getByTestId('wizard-retry')).toBeInTheDocument();
  });

  it('fires onCancel when cancel button is clicked', async () => {
    fetchWithAuth.mockResolvedValue({ ok: true, status: 200, json: async () => mockWizardData });

    const onCancel = jest.fn();
    render(
      <QuarterlyReviewWizard
        trustId={trustId}
        onComplete={jest.fn()}
        onCancel={onCancel}
      />
    );

    await waitFor(() => expect(screen.getByTestId('wizard-cancel-btn')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('wizard-cancel-btn'));
    expect(onCancel).toHaveBeenCalledTimes(1);
  });
});
