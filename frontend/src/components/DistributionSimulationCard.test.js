import React from 'react';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import DistributionSimulationCard from '@/components/DistributionSimulationCard';
import { fetchWithAuth } from '@/utils/api';

jest.mock('@/utils/api', () => ({ fetchWithAuth: jest.fn() }));

jest.mock('lucide-react', () => {
  const Stub = (props) => <span data-testid="icon" {...props} />;
  return new Proxy({}, { get: () => Stub });
});

describe('DistributionSimulationCard', () => {
  const trustId = 'trust_1';
  const distribution = {
    amount: 5000,
    beneficiary_name: 'Maya Patel',
    distribution_type: 'trust_distribution',
    category: 'Education',
  };

  beforeEach(() => {
    jest.clearAllMocks();
  });

  it('calls /distributions/simulate on mount and renders loading', () => {
    fetchWithAuth.mockImplementation(() => new Promise(() => {}));
    render(
      <DistributionSimulationCard
        trustId={trustId}
        distribution={distribution}
        onRecorded={jest.fn()}
        onCancel={jest.fn()}
      />
    );

    expect(fetchWithAuth).toHaveBeenCalledTimes(1);
    expect(fetchWithAuth).toHaveBeenCalledWith('/distributions/simulate', expect.objectContaining({ method: 'POST' }));
    expect(screen.getByTestId('sim-loading')).toBeInTheDocument();
  });

  it('renders before/after grid after simulation succeeds', async () => {
    fetchWithAuth.mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({
        before: {
          schedule_a_value: 150000,
          beneficiary_units: 3,
          solvency_status: 'solvent',
        },
        after: {
          schedule_a_value: 145000,
          beneficiary_units: 3,
          solvency_status: 'solvent',
        },
      }),
    });

    render(
      <DistributionSimulationCard
        trustId={trustId}
        distribution={distribution}
        onRecorded={jest.fn()}
        onCancel={jest.fn()}
      />
    );

    await waitFor(() => expect(screen.getByTestId('before-after-grid')).toBeInTheDocument());

    expect(screen.getByTestId('before-schedule-a-value')).toHaveTextContent('$150,000');
    expect(screen.getByTestId('after-schedule-a-value')).toHaveTextContent('$145,000');
    expect(screen.getByTestId('before-beneficiary-units')).toHaveTextContent('3');
    expect(screen.getByTestId('after-beneficiary-units')).toHaveTextContent('3');
    expect(screen.getByTestId('before-solvency-status')).toHaveTextContent('solvent');
    expect(screen.getByTestId('after-solvency-status')).toHaveTextContent('solvent');
  });

  it('shows preview banner prominently', async () => {
    fetchWithAuth.mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({
        before: { schedule_a_value: 100000, beneficiary_units: 2, solvency_status: 'solvent' },
        after: { schedule_a_value: 95000, beneficiary_units: 2, solvency_status: 'solvent' },
      }),
    });

    render(
      <DistributionSimulationCard
        trustId={trustId}
        distribution={distribution}
        onRecorded={jest.fn()}
        onCancel={jest.fn()}
      />
    );

    await waitFor(() => expect(screen.getByTestId('preview-banner')).toBeInTheDocument());
    expect(screen.getByText(/preview only — nothing recorded yet/i)).toBeInTheDocument();
  });

  it('renders error state on failed simulation', async () => {
    fetchWithAuth.mockResolvedValue({ ok: false, status: 500, json: async () => ({ detail: 'Simulation engine down' }) });

    render(
      <DistributionSimulationCard
        trustId={trustId}
        distribution={distribution}
        onRecorded={jest.fn()}
        onCancel={jest.fn()}
      />
    );

    await waitFor(() => expect(screen.getByTestId('sim-error')).toBeInTheDocument());
    expect(screen.getByText('Simulation engine down')).toBeInTheDocument();
  });

  it('records distribution when Record button is clicked', async () => {
    fetchWithAuth
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: async () => ({
          before: { schedule_a_value: 100000, beneficiary_units: 2, solvency_status: 'solvent' },
          after: { schedule_a_value: 95000, beneficiary_units: 2, solvency_status: 'solvent' },
        }),
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: async () => ({ distribution_id: 'dist_99', status: 'recorded' }),
      });

    const onRecorded = jest.fn();
    render(
      <DistributionSimulationCard
        trustId={trustId}
        distribution={distribution}
        onRecorded={onRecorded}
        onCancel={jest.fn()}
      />
    );

    await waitFor(() => expect(screen.getByTestId('sim-record-btn')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('sim-record-btn'));

    await waitFor(() => expect(onRecorded).toHaveBeenCalledTimes(1));
    expect(onRecorded).toHaveBeenCalledWith(expect.objectContaining({ distribution_id: 'dist_99' }));
  });

  it('fires onCancel when Back button is clicked', async () => {
    fetchWithAuth.mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({
        before: { schedule_a_value: 100000, beneficiary_units: 2, solvency_status: 'solvent' },
        after: { schedule_a_value: 95000, beneficiary_units: 2, solvency_status: 'solvent' },
      }),
    });

    const onCancel = jest.fn();
    render(
      <DistributionSimulationCard
        trustId={trustId}
        distribution={distribution}
        onRecorded={jest.fn()}
        onCancel={onCancel}
      />
    );

    await waitFor(() => expect(screen.getByTestId('sim-cancel-btn')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('sim-cancel-btn'));
    expect(onCancel).toHaveBeenCalledTimes(1);
  });
});
