import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import WeeklyDigestView from '@/components/WeeklyDigestView';

jest.mock('lucide-react', () => {
  const Stub = (props) => <span data-testid="icon" {...props} />;
  return new Proxy({}, { get: () => Stub });
});

jest.mock('@/components/ActionCard', () => {
  return function ActionCardStub({ card, onApprove }) {
    return (
      <div data-testid="action-card-stub">
        <span>{card.title}</span>
        {onApprove && <button data-testid={`approve-${card.id}`} onClick={() => onApprove(card)}>Approve</button>}
      </div>
    );
  };
});

const mockDigest = {
  changedThisWeek: [
    { title: 'Added bank account', description: 'Chase Checking #1234', link: '/banking' },
    { title: 'Updated beneficiary', description: 'Added Jane Doe', link: '/beneficiaries' },
  ],
  dueNextWeek: [
    { title: 'File Form 1041', dueDate: '2026-12-10', category: 'tax', link: '/calendar' },
  ],
  suggestedActions: [
    { id: 'ac_1', type: 'distribution_preview', title: 'Record Distribution', status: 'pending', data: { beneficiary_name: 'Maya', amount: 1000 } },
  ],
  generatedAt: '2026-12-04',
};

function wrapped(component) {
  return <MemoryRouter>{component}</MemoryRouter>;
}

describe('WeeklyDigestView', () => {
  it('renders changed-this-week section', () => {
    render(wrapped(<WeeklyDigestView digest={mockDigest} />));
    expect(screen.getByTestId('digest-changed-this-week')).toBeInTheDocument();
    expect(screen.getByText(/Added bank account/i)).toBeInTheDocument();
  });

  it('renders due-next-week section', () => {
    render(wrapped(<WeeklyDigestView digest={mockDigest} />));
    expect(screen.getByTestId('digest-due-next-week')).toBeInTheDocument();
    expect(screen.getByText(/File Form 1041/i)).toBeInTheDocument();
  });

  it('renders suggested actions as ActionCards', () => {
    render(wrapped(<WeeklyDigestView digest={mockDigest} />));
    expect(screen.getByTestId('digest-suggested-actions')).toBeInTheDocument();
    expect(screen.getByText('Record Distribution')).toBeInTheDocument();
  });

  it('shows email button and confirm flow', async () => {
    const onEmailSend = jest.fn().mockResolvedValue();
    render(wrapped(<WeeklyDigestView digest={mockDigest} onEmailSend={onEmailSend} />));

    const emailBtn = screen.getByTestId('weekly-digest-email-btn');
    expect(emailBtn).toBeInTheDocument();

    fireEvent.click(emailBtn);
    expect(screen.getByTestId('weekly-digest-confirm')).toBeInTheDocument();

    fireEvent.click(screen.getByTestId('weekly-digest-confirm-send'));
    await waitFor(() => expect(screen.getByTestId('weekly-digest-sent')).toBeInTheDocument());
    expect(onEmailSend).toHaveBeenCalledTimes(1);
  });

  it('allows cancelling email confirm', () => {
    render(wrapped(<WeeklyDigestView digest={mockDigest} />));
    fireEvent.click(screen.getByTestId('weekly-digest-email-btn'));
    expect(screen.getByTestId('weekly-digest-confirm')).toBeInTheDocument();

    fireEvent.click(screen.getByTestId('weekly-digest-confirm-cancel'));
    expect(screen.queryByTestId('weekly-digest-confirm')).not.toBeInTheDocument();
  });

  it('shows empty state when no content', () => {
    render(wrapped(<WeeklyDigestView digest={{ changedThisWeek: [], dueNextWeek: [], suggestedActions: [] }} />));
    expect(screen.getByText(/Nothing to report/i)).toBeInTheDocument();
  });
});
