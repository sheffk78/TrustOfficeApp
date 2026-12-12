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

jest.mock('@/context/TrustAssistantMaintenanceContext', () => ({
  useTrustAssistantMaintenance: () => ({ maintenance: false, message: null }),
}));

jest.mock('@/components/FileUploadCard', () => {
  return function MockFileUploadCard() {
    return <div data-testid="file-upload-card">Upload Card</div>;
  };
});

describe('ChatPanel attachment button', () => {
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
    trustId: 'trust-123',
    onFileUploaded: jest.fn(),
    activeTrust: null,
  };

  it('toggles the file upload card when paperclip is clicked in a conversation', () => {
    render(
      <ChatPanel
        {...baseProps}
        messages={[{ id: 'm1', role: 'user', content: 'Hello' }]}
      />
    );

    const paperclip = screen.getByLabelText(/Upload a document to the vault/i);
    expect(paperclip).toBeInTheDocument();

    // Card should not be visible initially
    expect(screen.queryByTestId('file-upload-card')).not.toBeInTheDocument();

    fireEvent.click(paperclip);

    // Card should now be visible
    expect(screen.getByTestId('file-upload-card')).toBeInTheDocument();

    // Click again to toggle off
    fireEvent.click(paperclip);
    expect(screen.queryByTestId('file-upload-card')).not.toBeInTheDocument();
  });

  // Fresh-chat regression (2026-12-13): the upload card used to render only
  // inside the messages-present branch, so on a brand-new conversation the
  // paperclip toggled gold but NO card appeared (Jeff hit this live).
  it('opens the upload card from a fresh conversation (empty state)', () => {
    render(<ChatPanel {...baseProps} />); // messages: [] -> empty state

    const paperclip = screen.getByLabelText(/Upload a document to the vault/i);
    expect(screen.queryByTestId('file-upload-card')).not.toBeInTheDocument();

    fireEvent.click(paperclip);
    expect(screen.getByTestId('file-upload-card')).toBeInTheDocument();
  });

  it('does not open upload card when trustId is missing (button disabled)', () => {
    render(<ChatPanel {...baseProps} trustId={null} />);

    const paperclip = screen.getByLabelText(/Select a trust first/i);
    expect(paperclip).toBeDisabled();
  });
});
