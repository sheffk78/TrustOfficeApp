import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { BeneficiaryListTab } from '@/pages/beneficiaries/BeneficiaryListTab';

jest.mock('lucide-react', () => {
  const Stub = (props) => <span data-testid="icon" {...props} />;
  return new Proxy({}, { get: () => Stub });
});

jest.mock('@/components/ui/button', () => {
  return {
    Button: function ButtonStub({ children, onClick, disabled, 'data-testid': testId, ...rest }) {
      return (
        <button onClick={onClick} disabled={disabled} data-testid={testId} {...rest}>
          {children}
        </button>
      );
    },
  };
});

describe('BeneficiaryListTab Add Beneficiary control', () => {
  it('renders the Add Beneficiary button and invokes the modal opener', () => {
    const handleOpenPersonModal = jest.fn();
    const summary = {
      settings: { total_authorized_units: 100, unit_label: 'Unit' },
      remaining_units: 100,
    };

    render(
      <BeneficiaryListTab
        overviewData={{ beneficiaries: [] }}
        loading={false}
        handleOpenPersonModal={handleOpenPersonModal}
        openEditModal={jest.fn()}
        summary={summary}
        setShowSettingsModal={jest.fn()}
        allocationMode="percentage"
      />
    );

    const addBtn = screen.getByTestId('add-beneficiary-btn');
    expect(addBtn).toHaveTextContent(/Add Beneficiary/i);
    expect(addBtn).not.toBeDisabled();

    fireEvent.click(addBtn);
    expect(handleOpenPersonModal).toHaveBeenCalledTimes(1);
  });

  it('disables Add Beneficiary when all units are allocated', () => {
    const handleOpenPersonModal = jest.fn();
    const summary = {
      settings: { total_authorized_units: 100, unit_label: 'Unit' },
      remaining_units: 0,
    };

    render(
      <BeneficiaryListTab
        overviewData={{ beneficiaries: [] }}
        loading={false}
        handleOpenPersonModal={handleOpenPersonModal}
        openEditModal={jest.fn()}
        summary={summary}
        setShowSettingsModal={jest.fn()}
        allocationMode="percentage"
      />
    );

    expect(screen.getByTestId('add-beneficiary-btn')).toBeDisabled();
    expect(screen.getByTestId('empty-add-beneficiary-btn')).toBeDisabled();
  });
});