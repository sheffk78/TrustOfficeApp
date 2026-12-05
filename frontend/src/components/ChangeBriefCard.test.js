import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import ChangeBriefCard from '@/components/ChangeBriefCard';
import { MemoryRouter } from 'react-router-dom';

jest.mock('lucide-react', () => {
  const Stub = (props) => <span data-testid="icon" {...props} />;
  return new Proxy({}, { get: () => Stub });
});

const mockBrief = {
  whatChanged: 'Added successor trustee Jane Doe.',
  whatItMeans: 'Jane Doe is now designated as the successor trustee and will assume responsibility if the current trustee is unable to serve.',
  suggestedNextSteps: [
    { label: 'Review beneficiary designations', link: '/beneficiaries' },
    { label: 'Notify Jane Doe of her role' },
  ],
  timestamp: '2026-12-04',
  trustName: 'The Smith Family Trust',
};

function wrapped(component) {
  return <MemoryRouter>{component}</MemoryRouter>;
}

describe('ChangeBriefCard', () => {
  it('renders what changed, what it means, and suggested steps', () => {
    render(wrapped(<ChangeBriefCard brief={mockBrief} />));

    expect(screen.getByText(/Change Brief/i)).toBeInTheDocument();
    expect(screen.getByTestId('change-brief-what')).toHaveTextContent(mockBrief.whatChanged);
    expect(screen.getByTestId('change-brief-meaning')).toHaveTextContent(mockBrief.whatItMeans);
    expect(screen.getByTestId('change-brief-steps')).toBeInTheDocument();
    expect(screen.getByText(/Review beneficiary designations/i)).toBeInTheDocument();
    expect(screen.getByText(/Notify Jane Doe of her role/i)).toBeInTheDocument();
  });

  it('renders deep links for steps with a link', () => {
    render(wrapped(<ChangeBriefCard brief={mockBrief} />));
    expect(screen.getByTestId('change-brief-step-link-0')).toHaveAttribute('href', '/beneficiaries');
  });

  it('copies shareable text to clipboard', async () => {
    const writeText = jest.fn();
    Object.assign(navigator, { clipboard: { writeText: writeText } });

    render(wrapped(<ChangeBriefCard brief={mockBrief} />));
    const btn = screen.getByTestId('change-brief-copy-btn');
    fireEvent.click(btn);

    expect(writeText).toHaveBeenCalledTimes(1);
    const copiedText = writeText.mock.calls[0][0];
    expect(copiedText).toContain('Trust: The Smith Family Trust');
    expect(copiedText).toContain('What changed: Added successor trustee Jane Doe.');
    expect(copiedText).toContain('Suggested next steps');
    expect(copiedText).toContain('Review beneficiary designations');
  });

  it('handles missing optional fields gracefully', () => {
    render(wrapped(<ChangeBriefCard brief={{ whatChanged: 'Test', whatItMeans: 'Meaning' }} />));
    expect(screen.getByTestId('change-brief-what')).toHaveTextContent('Test');
    expect(screen.queryByTestId('change-brief-steps')).not.toBeInTheDocument();
  });

  it('renders nothing for empty brief object', () => {
    render(wrapped(<ChangeBriefCard brief={{}} />));
    expect(screen.getByText(/Change Brief/i)).toBeInTheDocument();
  });
});
