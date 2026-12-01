import React from 'react';
import { render, screen } from '@testing-library/react';
import MessageBubble from '@/components/MessageBubble';

jest.mock('lucide-react', () => {
  const Stub = (props) => <span data-testid="icon" {...props} />;
  return new Proxy({}, { get: () => Stub });
});

jest.mock('@/components/VideoCard', () => {
  return function VideoCardStub({ card }) {
    return <div data-testid="video-card">{card?.title || 'video'}</div>;
  };
});

jest.mock('react-markdown', () => {
  return function MarkdownStub({ children }) {
    return <div data-testid="markdown-body">{children}</div>;
  };
});

jest.mock('remark-gfm', () => ({}));

describe('MessageBubble no-card guard', () => {
  it('suppresses card-approval text and shows error banner when no action card is present', () => {
    const message = {
      role: 'assistant',
      content: 'Please review and approve the card below to proceed.',
      action_cards: [],
      video_cards: [],
      citations: [],
      caveat: null,
      isStreaming: false,
      timestamp: new Date().toISOString(),
    };

    render(<MessageBubble message={message} />);

    expect(screen.queryByText(/approve the card below/i)).not.toBeInTheDocument();
    expect(screen.getByTestId('chat-missing-card-error')).toBeInTheDocument();
    expect(screen.getByText(/the approval card failed to load/i)).toBeInTheDocument();
    expect(screen.getByText(/it was NOT executed/i)).toBeInTheDocument();
  });

  it('does not trigger the guard when action cards are present', () => {
    const message = {
      role: 'assistant',
      content: 'Please approve the card below.',
      action_cards: [
        { id: 'ac_1', type: 'beneficiary_preview', data: { name: 'Maya' }, status: 'pending' },
      ],
      video_cards: [],
      citations: [],
      caveat: null,
      isStreaming: false,
      timestamp: new Date().toISOString(),
    };

    render(<MessageBubble message={message} />);

    expect(screen.queryByTestId('chat-missing-card-error')).not.toBeInTheDocument();
    expect(screen.getByText(/approve the card below/i)).toBeInTheDocument();
    expect(screen.getByTestId('action-cards-container')).toBeInTheDocument();
  });

  it('does not trigger the guard for unrelated assistant text', () => {
    const message = {
      role: 'assistant',
      content: 'Here is a summary of your trust activity.',
      action_cards: [],
      video_cards: [],
      citations: [],
      caveat: null,
      isStreaming: false,
      timestamp: new Date().toISOString(),
    };

    render(<MessageBubble message={message} />);

    expect(screen.queryByTestId('chat-missing-card-error')).not.toBeInTheDocument();
    expect(screen.getByText(/summary of your trust activity/i)).toBeInTheDocument();
  });

  it('does not trigger the guard while streaming', () => {
    const message = {
      role: 'assistant',
      content: 'Please approve the card below.',
      action_cards: [],
      video_cards: [],
      citations: [],
      caveat: null,
      isStreaming: true,
      timestamp: new Date().toISOString(),
    };

    render(<MessageBubble message={message} />);

    expect(screen.queryByTestId('chat-missing-card-error')).not.toBeInTheDocument();
    expect(screen.getByText(/approve the card below/i)).toBeInTheDocument();
  });
});
