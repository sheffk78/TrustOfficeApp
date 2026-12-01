import React from 'react';
import { render, screen } from '@testing-library/react';
import TrustAssistantPage from '@/pages/TrustAssistantPage';
import { AuthContext } from '@/context/AuthContext';

jest.mock('lucide-react', () => {
  const Stub = (props) => <span data-testid="icon" {...props} />;
  return new Proxy({}, { get: () => Stub });
});

jest.mock('@/components/Sidebar', () => ({ Sidebar: function SidebarStub() { return <div data-testid="sidebar" />; } }));
jest.mock('@/components/MobileBottomNav', () => ({ MobileBottomNav: function MobileBottomNavStub() { return <div data-testid="mobile-nav" />; } }));
jest.mock('@/components/SnapshotColumn', () => function SnapshotColumnStub() { return <div data-testid="snapshot" />; });
jest.mock('@/components/PageHeader', () => function PageHeaderStub() { return <div data-testid="page-header" />; });
jest.mock('@/components/ChatPanel', () => function ChatPanelStub(props) {
  return <div data-testid="chat-panel">
    <span data-testid="trust-id-prop">{props.trustId || 'none'}</span>
    <span data-testid="active-trust-name">{props.activeTrust?.name || 'none'}</span>
  </div>;
});

jest.mock('@/hooks/useChatStream', () => ({
  useChatStream: () => ({
    messages: [],
    loading: false,
    error: null,
    conversationId: null,
    trustContext: null,
    isStreaming: false,
    streamPhase: null,
    wasAutoThreaded: false,
    clearAutoThreadFlag: jest.fn(),
    sendMessage: jest.fn(),
    stopStreaming: jest.fn(),
    loadConversation: jest.fn(),
    resetConversation: jest.fn(),
    clearError: jest.fn(),
    setMessages: jest.fn(),
  }),
}));

jest.mock('@/hooks/useChatHistory', () => ({
  useChatHistory: () => ({
    conversations: [],
    loading: false,
    fetchConversations: jest.fn(),
    getConversation: jest.fn(),
    deleteConversation: jest.fn(),
    confirmAction: jest.fn(),
  }),
}));

jest.mock('sonner', () => ({ toast: { info: jest.fn(), error: jest.fn() } }));

const Wrapper = ({ children, authValue }) => (
  <AuthContext.Provider value={authValue}>{children}</AuthContext.Provider>
);

describe('TrustAssistantPage chat scoping', () => {
  it('passes activeTrust and trustId to ChatPanel', () => {
    const authValue = {
      activeTrust: { trust_id: 't_1', name: 'Alpha Trust' },
      activeTrustId: 't_1',
    };
    render(<TrustAssistantPage />, {
      wrapper: ({ children }) => <Wrapper authValue={authValue}>{children}</Wrapper>,
    });
    expect(screen.getByTestId('trust-id-prop').textContent).toBe('t_1');
    expect(screen.getByTestId('active-trust-name').textContent).toBe('Alpha Trust');
  });
});
