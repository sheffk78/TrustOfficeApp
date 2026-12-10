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

describe('MessageBubble suggested reply chips (guided minutes)', () => {
  it('renders suggested reply chips and calls onSuggestedReply when clicked', () => {
    const onSuggestedReply = jest.fn();
    const message = {
      role: 'assistant',
      content: 'Shall I walk you through a draft?',
      suggested_replies: [
        { label: 'Start quarterly draft', message: 'Start quarterly draft' },
        { label: 'Still $312k', message: 'Still $312k' },
        { label: 'Update', message: 'Update' },
        { label: 'Skip this one', message: 'Skip this one' },
        { label: 'Confirm all unchanged', message: 'Confirm all unchanged' },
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

    const container = screen.getByTestId('suggested-replies-container');
    expect(container).toBeInTheDocument();

    const chips = screen.getAllByTestId(/suggested-chip-/);
    expect(chips.length).toBe(5);
    expect(chips[0]).toHaveTextContent('Start quarterly draft');
    expect(chips[1]).toHaveTextContent('Still $312k');
    expect(chips[4]).toHaveTextContent('Confirm all unchanged');

    fireEvent.click(chips[0]);
    expect(onSuggestedReply).toHaveBeenCalledWith('Start quarterly draft');

    fireEvent.click(chips[2]);
    expect(onSuggestedReply).toHaveBeenCalledWith('Update');
  });

  it('hides suggested replies while streaming', () => {
    const message = {
      role: 'assistant',
      content: '',
      suggested_replies: [{ label: 'Start quarterly draft', message: 'Start quarterly draft' }],
      action_cards: [],
      video_cards: [],
      citations: [],
      caveat: null,
      isStreaming: true,
      timestamp: new Date().toISOString(),
    };

    render(<MessageBubble message={message} />);
    expect(screen.queryByTestId('suggested-replies-container')).not.toBeInTheDocument();
  });

  it('does not render suggested replies container when array is empty', () => {
    const message = {
      role: 'assistant',
      content: 'Hello',
      suggested_replies: [],
      action_cards: [],
      video_cards: [],
      citations: [],
      caveat: null,
      isStreaming: false,
      timestamp: new Date().toISOString(),
    };

    render(<MessageBubble message={message} />);
    expect(screen.queryByTestId('suggested-replies-container')).not.toBeInTheDocument();
  });

  it('uses navy/gold chip styling consistent with empty-state quick chips', () => {
    const message = {
      role: 'assistant',
      content: 'Question',
      suggested_replies: [
        { label: 'Confirm', message: 'Confirm' },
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
    // Assert on the Tailwind class tokens used in the chip
    expect(chip.className).toContain('border-navy');
    expect(chip.className).toContain('bg-navy');
    expect(chip.className).toContain('text-navy');
    expect(chip.className).toContain('hover:bg-gold');
  });
});
