import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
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

describe('MessageBubble primary gold same-as-last-quarter chip', () => {
  it('styles same_as_last_quarter chip as primary (gold) by id', () => {
    const onSuggestedReply = jest.fn();
    const message = {
      role: 'assistant',
      content: 'Shall I use last quarter\u0027s values for the rest?',
      suggested_replies: [
        { id: 'same_as_last_quarter', label: 'Same as last quarter', message: 'Same as last quarter' },
        { id: 'review_one', label: 'Let me review one', message: 'Let me review one' },
      ],
      action_cards: [],
      video_cards: [],
      citations: [],
      caveat: null,
      isStreaming: false,
      timestamp: new Date().toISOString(),
    };

    render(
      <MessageBubble
        message={message}
        onSuggestedReply={onSuggestedReply}
      />
    );

    const primaryChip = screen.getByTestId('suggested-chip-0');
    expect(primaryChip.className).toContain('bg-gold');
    expect(primaryChip.className).toContain('text-navy');
    expect(primaryChip).toHaveTextContent('Same as last quarter');

    const normalChip = screen.getByTestId('suggested-chip-1');
    expect(normalChip.className).toContain('bg-navy');
    expect(normalChip).toHaveTextContent('Let me review one');

    fireEvent.click(primaryChip);
    expect(onSuggestedReply).toHaveBeenCalledWith('Same as last quarter');
  });

  it('falls back to text-match for primary styling when id is absent', () => {
    const message = {
      role: 'assistant',
      content: 'Question',
      suggested_replies: [
        { label: 'Same as last quarter', message: 'Same as last quarter' },
      ],
      action_cards: [],
      video_cards: [],
      citations: [],
      caveat: null,
      isStreaming: false,
      timestamp: new Date().toISOString(),
    };

    render(<MessageBubble message={message} />);
    const chip = screen.getByTestId('suggested-chip-0');
    expect(chip.className).toContain('bg-gold');
    expect(chip.className).toContain('text-navy');
  });

  it('sends onSuggestedReply payload, not just label', () => {
    const onSuggestedReply = jest.fn();
    const message = {
      role: 'assistant',
      content: 'Question',
      suggested_replies: [
        { id: 'same_as_last_quarter', label: 'Same as last quarter', message: 'Same as last quarter' },
      ],
      action_cards: [],
      video_cards: [],
      citations: [],
      caveat: null,
      isStreaming: false,
      timestamp: new Date().toISOString(),
    };

    render(<MessageBubble message={message} onSuggestedReply={onSuggestedReply} />);
    fireEvent.click(screen.getByTestId('suggested-chip-0'));
    expect(onSuggestedReply).toHaveBeenCalledWith('Same as last quarter');
  });
});