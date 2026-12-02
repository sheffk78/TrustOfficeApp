import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import ChatPanel from '@/components/ChatPanel';
import { TrustAssistantMaintenanceProvider } from '@/context/TrustAssistantMaintenanceContext';
import { resetTaMaintenanceState, TA_FALLBACK_MESSAGE } from '@/utils/taMaintenance';

// Mock heavy children (same approach as pages/ChatPanel.test.js) so this test
// targets ChatPanel's own maintenance gating.
jest.mock('@/components/MessageBubble', () => {
  return function MockMessageBubble() {
    return <div data-testid="message-bubble" />;
  };
});
jest.mock('@/components/FileUploadCard', () => {
  return function MockFileUploadCard() {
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
  trustId: 'trust-1',
  onFileUploaded: jest.fn(),
  activeTrust: null,
};

describe('ChatPanel maintenance state (owner decision 2026-12-02)', () => {
  beforeEach(() => {
    resetTaMaintenanceState();
    jest.clearAllMocks();
    global.fetch = jest.fn();
  });

  afterEach(() => {
    resetTaMaintenanceState();
    delete global.fetch;
  });

  it('shows the maintenance message in place of the input area when maintenance=true', async () => {
    global.fetch.mockResolvedValue({
      ok: true,
      json: () => Promise.resolve({
        trust_assistant: { maintenance: true, message: 'We are tuning the assistant.' },
      }),
    });

    render(
      <TrustAssistantMaintenanceProvider>
        <ChatPanel {...baseProps} />
      </TrustAssistantMaintenanceProvider>
    );

    // Server-provided message renders; byline always accompanies it.
    expect(await screen.findByText('We are tuning the assistant.')).toBeInTheDocument();
    expect(screen.getByText('\u2014 The TrustOffice Team')).toBeInTheDocument();
    expect(screen.getByTestId('ta-maintenance-notice')).toBeInTheDocument();

    // No chat input can start a session: no textarea, no send button,
    // no quick chips.
    expect(screen.queryByRole('textbox')).toBeNull();
    expect(screen.queryByLabelText('Send message')).toBeNull();
    expect(screen.queryByText('Check Deadlines')).toBeNull();
  });

  it('uses the fallback copy when maintenance=true but the message is empty', async () => {
    global.fetch.mockResolvedValue({
      ok: true,
      json: () => Promise.resolve({ trust_assistant: { maintenance: true, message: '' } }),
    });

    render(
      <TrustAssistantMaintenanceProvider>
        <ChatPanel {...baseProps} />
      </TrustAssistantMaintenanceProvider>
    );

    expect(await screen.findByText(TA_FALLBACK_MESSAGE)).toBeInTheDocument();
  });

  it('keeps the normal input UI when the config fetch fails (documented fallback)', async () => {
    global.fetch.mockRejectedValue(new Error('endpoint not shipped'));

    render(
      <TrustAssistantMaintenanceProvider>
        <ChatPanel {...baseProps} />
      </TrustAssistantMaintenanceProvider>
    );

    await waitFor(() => expect(screen.getByPlaceholderText('Ask about your trust\u2026')).toBeInTheDocument());
    expect(screen.queryByTestId('ta-maintenance-notice')).toBeNull();
    expect(screen.getByText('Check Deadlines')).toBeInTheDocument();
  });

  it('keeps the normal input UI when the endpoint omits the flag entirely', async () => {
    global.fetch.mockResolvedValue({
      ok: true,
      json: () => Promise.resolve({}),
    });

    render(
      <TrustAssistantMaintenanceProvider>
        <ChatPanel {...baseProps} />
      </TrustAssistantMaintenanceProvider>
    );

    await waitFor(() => expect(screen.getByPlaceholderText('Ask about your trust\u2026')).toBeInTheDocument());
    expect(screen.queryByTestId('ta-maintenance-notice')).toBeNull();
  });
});
