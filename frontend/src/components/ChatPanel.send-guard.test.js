import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import ChatPanel from '@/components/ChatPanel';

jest.mock('lucide-react', () => {
  const Stub = (props) => <span data-testid="icon" {...props} />;
  return new Proxy({}, { get: () => Stub });
});

jest.mock('react-markdown', () => {
  return function ReactMarkdown({ children }) {
    return <div data-testid="markdown">{children}</div>;
  };
});

jest.mock('remark-gfm', () => ({
  __esModule: true,
  default: () => null,
}));

describe('ChatPanel Send button never navigates cross-origin', () => {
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

  it('calls onSendMessage and prevents default/stopPropagation when Send is clicked', () => {
    render(<ChatPanel {...baseProps} />);
    const input = screen.getByPlaceholderText(/Ask about your trust/i);
    const sendBtn = screen.getByLabelText(/Send message/i);

    fireEvent.change(input, { target: { value: 'second message' } });

    const clickEvent = new MouseEvent('click', {
      bubbles: true,
      cancelable: true,
    });
    const preventDefault = jest.spyOn(clickEvent, 'preventDefault');
    const stopPropagation = jest.spyOn(clickEvent, 'stopPropagation');

    sendBtn.dispatchEvent(clickEvent);

    expect(baseProps.onSendMessage).toHaveBeenCalledWith('second message');
    expect(preventDefault).toHaveBeenCalled();
    expect(stopPropagation).toHaveBeenCalled();
  });

  it('blocks a cross-origin anchor click inside the chat input bar', () => {
    const { container } = render(<ChatPanel {...baseProps} />);
    const inputBar = container.querySelector('.chat-input-bar');
    const externalAnchor = document.createElement('a');
    externalAnchor.href = 'https://staging.lelandmills.com/checkout';
    externalAnchor.textContent = 'overlay';
    inputBar.appendChild(externalAnchor);

    const clickEvent = new MouseEvent('click', {
      bubbles: true,
      cancelable: true,
    });
    const preventDefault = jest.spyOn(clickEvent, 'preventDefault');
    const stopPropagation = jest.spyOn(clickEvent, 'stopPropagation');

    externalAnchor.dispatchEvent(clickEvent);

    expect(preventDefault).toHaveBeenCalled();
    expect(stopPropagation).toHaveBeenCalled();
    inputBar.removeChild(externalAnchor);
  });
});
