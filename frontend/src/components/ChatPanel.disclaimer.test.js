import React from 'react';
import { render, screen } from '@testing-library/react';
import ChatPanel from '@/components/ChatPanel';

jest.mock('lucide-react', () => {
  const Stub = (props) => <span data-testid="icon" {...props} />;
  return new Proxy({}, { get: () => Stub });
});

jest.mock('@/components/MessageBubble', () => {
  return function MessageBubbleStub() {
    return <div data-testid="message-bubble" />;
  };
});

jest.mock('@/components/FileUploadCard', () => {
  return function FileUploadCardStub() {
    return <div data-testid="file-upload-card" />;
  };
});

const baseProps = {
  messages: [],
  loading: false,
  error: null,
  isStreaming: false,
  streamPhase: null,
  onSendMessage: jest.fn(),
  onStopStreaming: jest.fn(),
  onClearError: jest.fn(),
  onNewChat: jest.fn(),
  onActionApprove: jest.fn(),
  onActionEdit: jest.fn(),
  onActionDiscard: jest.fn(),
  onVideoClick: jest.fn(),
  loadingConversation: false,
  trustId: 'trust_abc',
  activeTrust: { name: 'QA Trust' },
};

describe('ChatPanel legal disclaimer footer', () => {
  it('renders the disclaimer under the input', () => {
    render(<ChatPanel {...baseProps} />);
    expect(screen.getByText(/trust assistant is not a lawyer or cpa/i)).toBeInTheDocument();
    expect(screen.getByText(/for legal or tax decisions, consult a professional/i)).toBeInTheDocument();
  });

  it('does not duplicate message.caveat content', () => {
    render(<ChatPanel {...baseProps} />);
    expect(screen.queryByText(/caveat content/i)).not.toBeInTheDocument();
  });
});
