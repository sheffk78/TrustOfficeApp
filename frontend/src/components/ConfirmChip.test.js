import React from 'react';
import { render, screen } from '@testing-library/react';
import { ConfirmChip } from '@/components/ConfirmChip';

jest.mock('@/components/ui/button', () => ({
  Button: ({ children, ...props }) => <button {...props}>{children}</button>,
}));

jest.mock('lucide-react', () => new Proxy({}, {
  get: () => (props) => <span {...props} />,
}));

describe('ConfirmChip legal-fact status', () => {
  it('shows an unconfirmed suggestion as a yellow Pending chip, not a failure', () => {
    render(
      <ConfirmChip
        fact={{
          field_key: 'formation_date',
          suggested_value: '2024-01-15',
          source_type: 'TDI_EXTRACTION',
          status: 'suggested',
        }}
        onConfirm={jest.fn()}
        onReject={jest.fn()}
      />
    );

    const pending = screen.getByTestId('confirm-chip-formation_date-pending');
    expect(pending).toHaveTextContent('Pending');
    expect(pending).toHaveClass('bg-warning/10', 'text-warning', 'border-warning/30');
    expect(pending).not.toHaveClass('text-error');
    expect(screen.queryByText('Confirmed')).not.toBeInTheDocument();
  });
});
