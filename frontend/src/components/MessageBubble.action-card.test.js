import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import MessageBubble from '@/components/MessageBubble';

// Stub all lucide icons so the action card renders deterministically.
jest.mock('lucide-react', () => {
  const Stub = (props) => <span data-testid="icon" {...props} />;
  return new Proxy({}, { get: () => Stub });
});

// VideoCard is not under test; stub it to avoid pulling in its dependencies.
jest.mock('@/components/VideoCard', () => {
  return function VideoCardStub({ card }) {
    return <div data-testid="video-card">{card?.title || 'video'}</div>;
  };
});

// ReactMarkdown pulls in remark-gfm and can be slow in jsdom; pass content through.
jest.mock('react-markdown', () => {
  return function MarkdownStub({ children }) {
    return <div data-testid="markdown-body">{children}</div>;
  };
});

jest.mock('remark-gfm', () => ({}));

describe('MessageBubble with action cards', () => {
  it('renders an add-beneficiary action card and calls onActionApprove when Confirm is clicked', () => {
    const onActionApprove = jest.fn();
    const message = {
      role: 'assistant',
      content: 'Please review the beneficiary below.',
      action_cards: [
        {
          id: 'ac_1',
          type: 'beneficiary_preview',
          data: {
            name: 'Maya Addison',
            email: 'maya@example.com',
            allocation_pct: 25,
          },
          title: 'Add Beneficiary: Maya Addison',
          summary: 'Maya Addison — 25% allocation',
          status: 'pending',
          requires_confirmation: true,
        },
      ],
      video_cards: [],
      citations: [],
      caveat: null,
      isStreaming: false,
      timestamp: new Date().toISOString(),
    };

    render(
      <MessageBubble
        message={message}
        onActionApprove={onActionApprove}
        onActionEdit={jest.fn()}
        onActionDiscard={jest.fn()}
      />
    );

    // The action card title and data surface.
    expect(screen.getByText('Add Beneficiary: Maya Addison')).toBeInTheDocument();

    // Confirm button is available for pending cards.
    const confirmBtn = screen.getByRole('button', { name: /confirm/i });
    expect(confirmBtn).toBeInTheDocument();

    fireEvent.click(confirmBtn);
    expect(onActionApprove).toHaveBeenCalledTimes(1);
    expect(onActionApprove).toHaveBeenCalledWith(message.action_cards[0]);
  });

  it('does not render action cards while the message is streaming', () => {
    const message = {
      role: 'assistant',
      content: '',
      action_cards: [
        {
          id: 'ac_2',
          type: 'beneficiary_preview',
          data: { name: 'Streaming Test' },
          status: 'pending',
        },
      ],
      video_cards: [],
      citations: [],
      caveat: null,
      isStreaming: true,
      timestamp: new Date().toISOString(),
    };

    render(<MessageBubble message={message} />);

    expect(screen.queryByText(/Add Beneficiary/i)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /confirm/i })).not.toBeInTheDocument();
  });
});
