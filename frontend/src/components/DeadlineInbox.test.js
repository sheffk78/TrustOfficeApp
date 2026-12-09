import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import DeadlineInbox from '@/components/DeadlineInbox';

jest.mock('lucide-react', () => {
  const Stub = (props) => <span data-testid="icon" {...props} />;
  return new Proxy({}, { get: () => Stub });
});

// Dates relative to the real clock — hardcoded calendar strings drift as time
// passes (this file broke 2026-12-09 when its 'this week' date became
// yesterday). addDays offsets keep every bucket stable forever:
//   dl_1 = 5 days ago (status overdue) → Overdue
//   dl_2 = today (daysRemaining 0, ≤7) → This Week
//   dl_3 = 3 days out (≤7, and safe even if it crosses a Sunday — the
//          daysRemaining<=7 rule buckets it This Week regardless of calendar week)
//   dl_4 = 25 days out (>7) → Later
import { addDays, format } from 'date-fns';
const rel = (n) => format(addDays(new Date(), n), 'yyyy-MM-dd');
const overdueStr = rel(-5);
const todayStr = rel(0);
const thisWeekStr = rel(3);
const laterStr = rel(25);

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