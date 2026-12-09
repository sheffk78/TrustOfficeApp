import React from 'react';
import { render, screen } from '@testing-library/react';
import ComplianceStatusCard from '@/components/ComplianceStatusCard';

jest.mock('lucide-react', () => {
  const Stub = (props) => <span data-testid="icon" {...props} />;
  return new Proxy({}, { get: () => Stub });
});

describe('ComplianceStatusCard', () => {
  it('parses bullet items and renders structured list', () => {
    const content = `## Compliance Status
• Trust: **My Trust**
• State: **CA**
• UTC adopted: **yes**`;
    render(<ComplianceStatusCard content={content} />);

    expect(screen.getByText('My Trust')).toBeInTheDocument();
    expect(screen.getByText('CA')).toBeInTheDocument();
    expect(screen.getByText('yes')).toBeInTheDocument();
  });

  it('marks missing items with honest styling', () => {
    const content = `## Compliance Status
• Profile: **not on file** — missing data
• Assets: **none recorded**
• Unknown: **unknown**`;
    render(<ComplianceStatusCard content={content} />);

    const missingItems = screen.getAllByTestId('missing-item');
    expect(missingItems.length).toBe(3);
    expect(screen.getByText('not on file — missing data')).toBeInTheDocument();
    expect(screen.getByText('none recorded')).toBeInTheDocument();
  });

  it('does not mark present items as missing', () => {
    const content = `## Compliance Status
• Trust: **My Trust**
• State: **CA**`;
    render(<ComplianceStatusCard content={content} />);

    expect(screen.queryByTestId('missing-item')).not.toBeInTheDocument();
    expect(screen.getAllByTestId('data-item').length).toBe(2);
  });

  it('renders empty state for unparseable content', () => {
    render(<ComplianceStatusCard content="random text" />);
    expect(screen.getByText(/No structured data available/i)).toBeInTheDocument();
  });
});
