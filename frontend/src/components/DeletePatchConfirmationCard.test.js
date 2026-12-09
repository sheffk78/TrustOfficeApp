import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import DeletePatchConfirmationCard from '@/components/DeletePatchConfirmationCard';

jest.mock('lucide-react', () => {
  const Stub = (props) => <span data-testid="icon" {...props} />;
  return new Proxy({}, { get: () => Stub });
});

const baseRecord = {
  type: 'Distribution',
  id: 'dist_123',
  name: 'Q4 Distribution to Maya Patel',
  description: 'Scheduled distribution from main trust account.',
};

const baseChanges = [
  { field: 'Amount', before: 5000, after: 7500 },
  { field: 'Status', before: 'pending', after: 'approved' },
  { field: 'Trustee Notes', before: '', after: 'Approved after review' },
];

describe('DeletePatchConfirmationCard', () => {
  it('renders record identity block', () => {
    render(
      <DeletePatchConfirmationCard
        record={baseRecord}
        changes={baseChanges}
        onConfirm={jest.fn()}
        onCancel={jest.fn()}
      />
    );

    expect(screen.getByTestId('record-identity')).toBeInTheDocument();
    expect(screen.getByText(baseRecord.name)).toBeInTheDocument();
    expect(screen.getByText(baseRecord.id)).toBeInTheDocument();
    expect(screen.getByText(baseRecord.description)).toBeInTheDocument();
  });

  it('renders before/after change rows', () => {
    render(
      <DeletePatchConfirmationCard
        record={baseRecord}
        changes={baseChanges}
        onConfirm={jest.fn()}
        onCancel={jest.fn()}
      />
    );

    expect(screen.getByTestId('changes-block')).toBeInTheDocument();
    expect(screen.getByText('Amount')).toBeInTheDocument();
    expect(screen.getByText('Status')).toBeInTheDocument();
    expect(screen.getByText('Trustee Notes')).toBeInTheDocument();

    // before values
    expect(screen.getByText('5000')).toBeInTheDocument();
    expect(screen.getByText('pending')).toBeInTheDocument();
    // empty before becomes em-dash
    expect(screen.getAllByText('—').length).toBeGreaterThanOrEqual(1);
  });

  it('shows destructive banner when destructive=true', () => {
    render(
      <DeletePatchConfirmationCard
        record={baseRecord}
        changes={baseChanges}
        destructive={true}
        onConfirm={jest.fn()}
        onCancel={jest.fn()}
      />
    );

    const banner = screen.getByTestId('confirmation-banner');
    expect(banner).toBeInTheDocument();
    expect(screen.getByText(/destructive and cannot be undone/i)).toBeInTheDocument();
  });

  it('shows patch banner when destructive=false', () => {
    render(
      <DeletePatchConfirmationCard
        record={baseRecord}
        changes={baseChanges}
        destructive={false}
        onConfirm={jest.fn()}
        onCancel={jest.fn()}
      />
    );

    expect(screen.getByText(/review the proposed changes/i)).toBeInTheDocument();
  });

  it('requires intent checkbox before destructive confirm is enabled', () => {
    render(
      <DeletePatchConfirmationCard
        record={baseRecord}
        changes={baseChanges}
        destructive={true}
        onConfirm={jest.fn()}
        onCancel={jest.fn()}
      />
    );

    const confirmBtn = screen.getByTestId('confirm-btn');
    expect(confirmBtn).toBeDisabled();

    fireEvent.click(screen.getByTestId('intent-checkbox'));
    expect(confirmBtn).not.toBeDisabled();
  });

  it('does NOT require intent checkbox for non-destructive patch', () => {
    render(
      <DeletePatchConfirmationCard
        record={baseRecord}
        changes={baseChanges}
        destructive={false}
        onConfirm={jest.fn()}
        onCancel={jest.fn()}
      />
    );

    const confirmBtn = screen.getByTestId('confirm-btn');
    expect(confirmBtn).not.toBeDisabled();
    expect(screen.queryByTestId('intent-checkbox')).not.toBeInTheDocument();
  });

  it('fires onConfirm when confirm button is clicked', () => {
    const onConfirm = jest.fn();
    render(
      <DeletePatchConfirmationCard
        record={baseRecord}
        changes={baseChanges}
        destructive={false}
        onConfirm={onConfirm}
        onCancel={jest.fn()}
      />
    );

    fireEvent.click(screen.getByTestId('confirm-btn'));
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it('fires onCancel when cancel button is clicked', () => {
    const onCancel = jest.fn();
    render(
      <DeletePatchConfirmationCard
        record={baseRecord}
        changes={baseChanges}
        destructive={false}
        onConfirm={jest.fn()}
        onCancel={onCancel}
      />
    );

    fireEvent.click(screen.getByTestId('cancel-btn'));
    expect(onCancel).toHaveBeenCalledTimes(1);
  });

  it('renders no-changes warning for destructive delete without changes', () => {
    render(
      <DeletePatchConfirmationCard
        record={baseRecord}
        changes={[]}
        destructive={true}
        onConfirm={jest.fn()}
        onCancel={jest.fn()}
      />
    );

    expect(screen.getByTestId('no-changes-warning')).toBeInTheDocument();
    expect(screen.queryByTestId('changes-block')).not.toBeInTheDocument();
  });

  it('disables confirm button while loading', () => {
    render(
      <DeletePatchConfirmationCard
        record={baseRecord}
        changes={baseChanges}
        destructive={false}
        loading={true}
        onConfirm={jest.fn()}
        onCancel={jest.fn()}
      />
    );

    expect(screen.getByTestId('confirm-btn')).toBeDisabled();
    expect(screen.getByText('Processing…')).toBeInTheDocument();
  });

  it('renders error block when error is provided', () => {
    render(
      <DeletePatchConfirmationCard
        record={baseRecord}
        changes={baseChanges}
        destructive={false}
        error="Server rejected the request"
        onConfirm={jest.fn()}
        onCancel={jest.fn()}
      />
    );

    expect(screen.getByTestId('confirmation-error')).toBeInTheDocument();
    expect(screen.getByText('Server rejected the request')).toBeInTheDocument();
  });
});
