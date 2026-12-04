import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import MessageBubble from '@/components/MessageBubble';

jest.mock('lucide-react', () => {
  const Stub = (props) => <span data-testid="icon" {...props} />;
  return new Proxy({}, { get: () => Stub });
});

jest.mock('@/components/ActionCard', () => {
  return function ActionCardStub() {
    return <div data-testid="action-card" />;
  };
});

jest.mock('@/components/VideoCard', () => {
  return function VideoCardStub() {
    return <div data-testid="video-card" />;
  };
});

jest.mock('react-markdown', () => {
  return function MarkdownStub({ children }) {
    return <span data-testid="markdown-stub">{children}</span>;
  };
});

jest.mock('remark-gfm', () => ({}));

const Wrapper = ({ children }) => <MemoryRouter>{children}</MemoryRouter>;

describe('MessageBubble record-link rendering', () => {
  it('renders assistant content with record links as real inline links', () => {
    const message = {
      role: 'assistant',
      content: 'Done — Distribution has been created: /distributions',
      action_cards: [],
      video_cards: [],
      citations: [],
      caveat: null,
      isStreaming: false,
      timestamp: new Date().toISOString(),
    };

    render(<Wrapper><MessageBubble message={message} /></Wrapper>);

    const link = screen.getByRole('link', { name: '/distributions' });
    expect(link).toBeInTheDocument();
    expect(link.getAttribute('href')).toBe('/distributions');
  });

  it('renders a minutes detail link with record id', () => {
    const message = {
      role: 'assistant',
      content: 'Minutes saved: /minutes/min_abc123',
      action_cards: [],
      video_cards: [],
      citations: [],
      caveat: null,
      isStreaming: false,
      timestamp: new Date().toISOString(),
    };

    render(<Wrapper><MessageBubble message={message} /></Wrapper>);

    const link = screen.getByRole('link', { name: '/minutes/min_abc123' });
    expect(link.getAttribute('href')).toBe('/minutes/min_abc123');
  });

  it('does not create links in user messages', () => {
    const message = {
      role: 'user',
      content: 'Go to /settings please',
      timestamp: new Date().toISOString(),
    };

    render(<Wrapper><MessageBubble message={message} /></Wrapper>);
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
    expect(screen.getByText(/Go to \/settings please/i)).toBeInTheDocument();
  });
});
