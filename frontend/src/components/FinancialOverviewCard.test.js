import React from 'react';
import { render, screen } from '@testing-library/react';
import FinancialOverviewCard from '@/components/FinancialOverviewCard';

jest.mock('lucide-react', () => {
  const Stub = (props) => <span data-testid="icon" {...props} />;
  return new Proxy({}, { get: () => Stub });
});

describe('FinancialOverviewCard', () => {
  it('parses bullet items and renders structured list', () => {
    const content = `## Financial Overview
• Schedule A assets: **3** active items, total **$150,000.00**
• Recent transactions: **5**`;
    render(<FinancialOverviewCard content={content} />);

    expect(screen.getByText('3 active items, total $150,000.00')).toBeInTheDocument();
    expect(screen.getByText('5')).toBeInTheDocument();
  });

  it('marks missing financial data honestly', () => {
    const content = `## Financial Overview
• Assets: **not on file** — add assets first
• Transactions: **none recorded**`;
    render(<FinancialOverviewCard content={content} />);

    const missingItems = screen.getAllByTestId('missing-item');
    expect(missingItems.length).toBe(2);
    expect(screen.getByText('not on file — add assets first')).toBeInTheDocument();
  });

  it('renders empty state for unparseable content', () => {
    render(<FinancialOverviewCard content="random text" />);
    expect(screen.getByText(/No structured data available/i)).toBeInTheDocument();
  });
});
