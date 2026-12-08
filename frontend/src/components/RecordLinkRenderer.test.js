import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import RecordLinkRenderer from '@/components/RecordLinkRenderer';

jest.mock('react-markdown', () => {
  return function MarkdownStub({ children }) {
    return <span data-testid="md-stub">{children}</span>;
  };
});

jest.mock('remark-gfm', () => ({}));

const Wrapper = ({ children }) => <MemoryRouter>{children}</MemoryRouter>;

describe('RecordLinkRenderer bare-path autolinking', () => {
  it('turns a bare internal path into a clickable Link', () => {
    render(<Wrapper><RecordLinkRenderer content="Done — saved to /distributions" /></Wrapper>);
    const link = screen.getByRole('link', { name: '/distributions' });
    expect(link).toBeInTheDocument();
    expect(link.getAttribute('href')).toBe('/distributions');
  });

  it('links a path with record id', () => {
    render(<Wrapper><RecordLinkRenderer content="Created minutes /minutes/min_abc123." /></Wrapper>);
    const link = screen.getByRole('link', { name: '/minutes/min_abc123' });
    expect(link.getAttribute('href')).toBe('/minutes/min_abc123');
  });

  it('preserves surrounding text', () => {
    render(<Wrapper><RecordLinkRenderer content="Before /distributions After" /></Wrapper>);
    expect(screen.getByText(/Before/i)).toBeInTheDocument();
    expect(screen.getByText(/After/i)).toBeInTheDocument();
  });

  it('handles multiple paths in one message', () => {
    render(
      <Wrapper>
        <RecordLinkRenderer content="See /distributions or /compensation for details." />
      </Wrapper>
    );
    expect(screen.getByRole('link', { name: '/distributions' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '/compensation' })).toBeInTheDocument();
  });

  it('renders nothing for empty content', () => {
    const { container } = render(<Wrapper><RecordLinkRenderer content="" /></Wrapper>);
    expect(container.firstChild).toBeNull();
  });

  it('renders plain text when no paths are present', () => {
    render(<Wrapper><RecordLinkRenderer content="No links here at all." /></Wrapper>);
    expect(screen.getByText(/No links here at all/i)).toBeInTheDocument();
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
  });
});
