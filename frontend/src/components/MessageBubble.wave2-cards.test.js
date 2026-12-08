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

jest.mock('@/components/DocumentAnswerRenderer', () => {
  return function DocumentAnswerRendererStub(props) {
    return <div data-testid="document-answer-renderer">{props.content}</div>;
  };
});

jest.mock('@/components/ComplianceStatusCard', () => {
  return function ComplianceStatusCardStub(props) {
    return <div data-testid="compliance-status-card">{props.content}</div>;
  };
});

jest.mock('@/components/FinancialOverviewCard', () => {
  return function FinancialOverviewCardStub(props) {
    return <div data-testid="financial-overview-card">{props.content}</div>;
  };
});

jest.mock('@/components/RecordLinkRenderer', () => {
  return function RecordLinkRendererStub({ content }) {
    return <span data-testid="record-link-renderer">{content}</span>;
  };
});

jest.mock('react-markdown', () => {
  return function MarkdownStub({ children }) {
    return <div data-testid="md-stub">{children}</div>;
  };
});

jest.mock('remark-gfm', () => ({}));

describe('MessageBubble Wave 2 card rendering', () => {
  it('renders DocumentAnswerRenderer for ask_document card_type', () => {
    const message = {
      role: 'assistant',
      content: 'According to your trust instrument...',
      card_type: 'ask_document',
      citation_note: 'Answer drawn from trust document',
      action_cards: [],
      video_cards: [],
      citations: [],
      caveat: null,
      isStreaming: false,
      timestamp: new Date().toISOString(),
    };
    render(<MessageBubble message={message} />);
    expect(screen.getByTestId('document-answer-renderer')).toBeInTheDocument();
    expect(screen.queryByTestId('record-link-renderer')).not.toBeInTheDocument();
  });

  it('renders ComplianceStatusCard for check_compliance card_type', () => {
    const message = {
      role: 'assistant',
      content: '## Compliance Status\n• Trust: **My Trust**',
      card_type: 'check_compliance',
      action_cards: [],
      video_cards: [],
      citations: [],
      caveat: null,
      isStreaming: false,
      timestamp: new Date().toISOString(),
    };
    render(<MessageBubble message={message} />);
    expect(screen.getByTestId('compliance-status-card')).toBeInTheDocument();
    expect(screen.queryByTestId('record-link-renderer')).not.toBeInTheDocument();
  });

  it('renders FinancialOverviewCard for financial_overview card_type', () => {
    const message = {
      role: 'assistant',
      content: '## Financial Overview\n• Assets: **$1M**',
      card_type: 'financial_overview',
      action_cards: [],
      video_cards: [],
      citations: [],
      caveat: null,
      isStreaming: false,
      timestamp: new Date().toISOString(),
    };
    render(<MessageBubble message={message} />);
    expect(screen.getByTestId('financial-overview-card')).toBeInTheDocument();
    expect(screen.queryByTestId('record-link-renderer')).not.toBeInTheDocument();
  });

  it('falls back to RecordLinkRenderer for unknown messages', () => {
    const message = {
      role: 'assistant',
      content: 'Hello world',
      action_cards: [],
      video_cards: [],
      citations: [],
      caveat: null,
      isStreaming: false,
      timestamp: new Date().toISOString(),
    };
    render(<MessageBubble message={message} />);
    expect(screen.getByTestId('record-link-renderer')).toBeInTheDocument();
  });

  it('infers ask_document from content when card_type is absent', () => {
    const message = {
      role: 'assistant',
      content: "I don't have a trust document on file for this trust yet.",
      action_cards: [],
      video_cards: [],
      citations: [],
      caveat: null,
      isStreaming: false,
      timestamp: new Date().toISOString(),
    };
    render(<MessageBubble message={message} />);
    expect(screen.getByTestId('document-answer-renderer')).toBeInTheDocument();
  });

  it('infers compliance from content when card_type is absent', () => {
    const message = {
      role: 'assistant',
      content: '## Compliance Status\n• State: **CA**',
      action_cards: [],
      video_cards: [],
      citations: [],
      caveat: null,
      isStreaming: false,
      timestamp: new Date().toISOString(),
    };
    render(<MessageBubble message={message} />);
    expect(screen.getByTestId('compliance-status-card')).toBeInTheDocument();
  });

  it('infers financial from content when card_type is absent', () => {
    const message = {
      role: 'assistant',
      content: '## Financial Overview\n• Assets: **$0**',
      action_cards: [],
      video_cards: [],
      citations: [],
      caveat: null,
      isStreaming: false,
      timestamp: new Date().toISOString(),
    };
    render(<MessageBubble message={message} />);
    expect(screen.getByTestId('financial-overview-card')).toBeInTheDocument();
  });
});
