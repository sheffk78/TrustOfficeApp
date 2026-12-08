import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import DeadlineInbox from '@/components/DeadlineInbox';

jest.mock('lucide-react', () => {
  const Stub = (props) => <span data-testid="icon" {...props} />;
  return new Proxy({}, { get: () => Stub });
});

// Use date strings with explicit T00:00:00 so date-fns differenceInDays is deterministic
const overdueStr = '2026-11-20';
const todayStr = '2026-12-04';
const thisWeekStr = '2026-12-08';
const laterStr = '2026-12-20';

const mockDeadlines = [
  { id: 'dl_1', title: 'File Form 1041', due_date: overdueStr, category: 'tax', priority: 'critical', status: 'overdue', link: '/calendar' },
  { id: 'dl_2', title: 'Review trust minutes', due_date: todayStr, category: 'review', priority: 'high', link: '/minutes' },
  { id: 'dl_3', title: 'Update asset valuations', due_date: thisWeekStr, category: 'compliance', priority: 'medium', link: '/schedule-a' },
  { id: 'dl_4', title: 'Annual review next quarter', due_date: laterStr, category: 'review', priority: 'low' },
];

function wrapped(component) {
  return <MemoryRouter>{component}</MemoryRouter>;
}

describe('DeadlineInbox', () => {
  it('renders all items and groups them into sections', () => {
    render(wrapped(<DeadlineInbox deadlines={mockDeadlines} />));

    expect(screen.getByText(/File Form 1041/i)).toBeInTheDocument();
    expect(screen.getByText(/Review trust minutes/i)).toBeInTheDocument();
    expect(screen.getByText(/Update asset valuations/i)).toBeInTheDocument();
    expect(screen.getByText(/Annual review next quarter/i)).toBeInTheDocument();

    // Section headers (getAllByText because "Overdue" appears in section header AND badges)
    const overdueHeaders = screen.getAllByText(/^Overdue$/i);
    expect(overdueHeaders.length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/This Week/i)).toBeInTheDocument();
    expect(screen.getByText(/Later/i)).toBeInTheDocument();
  });

  it('shows overdue badge for past-due items', () => {
    render(wrapped(<DeadlineInbox deadlines={mockDeadlines} />));
    const overdueBadges = screen.getAllByText('Overdue');
    expect(overdueBadges.length).toBeGreaterThanOrEqual(1);
  });

  it('deep-links items with a link', () => {
    render(wrapped(<DeadlineInbox deadlines={mockDeadlines} />));
    const item = screen.getByTestId('deadline-item-dl_1');
    expect(item.closest('a')).toHaveAttribute('href', '/calendar');
  });

  it('calls onItemClick when item clicked', () => {
    const onItemClick = jest.fn();
    render(wrapped(<DeadlineInbox deadlines={mockDeadlines} onItemClick={onItemClick} />));
    fireEvent.click(screen.getByTestId('deadline-item-dl_1'));
    expect(onItemClick).toHaveBeenCalledWith(expect.objectContaining({ id: 'dl_1' }));
  });

  it('shows loading skeleton when loading', () => {
    render(wrapped(<DeadlineInbox deadlines={[]} loading />));
    expect(screen.getByTestId('deadline-inbox-loading')).toBeInTheDocument();
  });

  it('shows empty state when no deadlines', () => {
    render(wrapped(<DeadlineInbox deadlines={[]} />));
    expect(screen.getByText(/No upcoming deadlines/i)).toBeInTheDocument();
  });
});