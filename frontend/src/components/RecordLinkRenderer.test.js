import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Link } from 'react-router-dom';
import RecordLinkRenderer from '@/components/RecordLinkRenderer';

jest.mock('react-markdown', () => {
  return function MarkdownStub({ children, components }) {
    const text = typeof children === 'string' ? children : '';
    const linkRegex = /\[([^\]]+)\]\(([^)]+)\)/g;
    const parts = [];
    let lastIndex = 0;
    let match;
    while ((match = linkRegex.exec(text)) !== null) {
      if (match.index > lastIndex) {
        parts.push(<span key={`text-${lastIndex}`}>{text.slice(lastIndex, match.index)}</span>);
      }
      const linkText = match[1];
      const href = match[2];
      const A = components?.a || 'a';
      parts.push(<A key={`link-${match.index}`} href={href}>{linkText}</A>);
      lastIndex = linkRegex.lastIndex;
    }
    if (lastIndex < text.length) {
      parts.push(<span key="text-end">{text.slice(lastIndex)}</span>);
    }
    return <span data-testid="md-stub">{parts.length > 0 ? parts : children}</span>;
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
    expect(link.tagName).toBe('A'); // react-router Link renders as <a>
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

describe('RecordLinkRenderer education links open in new window', () => {
  it('bare /course/lesson/3 renders an anchor with target=_blank', () => {
    render(<Wrapper><RecordLinkRenderer content="Open /course/lesson/3" /></Wrapper>);
    const link = screen.getByRole('link', { name: '/course/lesson/3' });
    expect(link).toBeInTheDocument();
    expect(link.getAttribute('target')).toBe('_blank');
    expect(link.getAttribute('rel')).toBe('noopener noreferrer');
    expect(link.getAttribute('href')).toBe('/course/lesson/3');
  });

  it('bare /knowledge renders anchor target=_blank', () => {
    render(<Wrapper><RecordLinkRenderer content="Visit /knowledge for info" /></Wrapper>);
    const link = screen.getByRole('link', { name: '/knowledge' });
    expect(link).toBeInTheDocument();
    expect(link.getAttribute('target')).toBe('_blank');
    expect(link.getAttribute('rel')).toBe('noopener noreferrer');
  });

  it('bare /distributions still renders react-router Link', () => {
    render(<Wrapper><RecordLinkRenderer content="Done — saved to /distributions" /></Wrapper>);
    const link = screen.getByRole('link', { name: '/distributions' });
    expect(link).toBeInTheDocument();
    expect(link.getAttribute('href')).toBe('/distributions');
    // React-router Link does not set target
    expect(link.getAttribute('target')).toBeNull();
  });

  it('markdown link [Course](/course) renders anchor target=_blank', () => {
    render(<Wrapper><RecordLinkRenderer content="Check out [Course](/course) today" /></Wrapper>);
    const link = screen.getByRole('link', { name: 'Course' });
    expect(link).toBeInTheDocument();
    expect(link.getAttribute('target')).toBe('_blank');
    expect(link.getAttribute('rel')).toBe('noopener noreferrer');
    expect(link.getAttribute('href')).toBe('/course');
  });

  it('markdown link [Trust Minutes](/minutes/min_1) still renders in-app Link', () => {
    render(<Wrapper><RecordLinkRenderer content="See [Trust Minutes](/minutes/min_1)" /></Wrapper>);
    const link = screen.getByRole('link', { name: 'Trust Minutes' });
    expect(link).toBeInTheDocument();
    expect(link.getAttribute('href')).toBe('/minutes/min_1');
    expect(link.getAttribute('target')).toBeNull();
  });
});
