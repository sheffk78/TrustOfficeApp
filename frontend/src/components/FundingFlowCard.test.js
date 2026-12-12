import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import FundingFlowCard from '@/components/FundingFlowCard';
import ChatPanel from '@/components/ChatPanel';
import VaultDocumentCard from '@/components/vault/VaultDocumentCard';

jest.mock('lucide-react', () => {
  const mReact = require('react');
  const Stub = (props) => mReact.createElement('span', { 'data-testid': 'icon', ...props });
  return new Proxy({}, { get: () => Stub });
});

jest.mock('react-router-dom', () => ({
  Link: ({ to, children, ...rest }) => {
    const mReact = require('react');
    return mReact.createElement('a', { href: to, ...rest }, children);
  },
  MemoryRouter: ({ children }) => {
    const mReact = require('react');
    return mReact.createElement(mReact.Fragment, null, children);
  },
  useNavigate: () => jest.fn(),
  useParams: () => ({}),
  useSearchParams: () => [new URLSearchParams(), jest.fn()],
  useLocation: () => ({ pathname: '/', search: '' }),
  Routes: ({ children }) => {
    const mReact = require('react');
    return mReact.createElement(mReact.Fragment, null, children);
  },
  Route: () => null,
  default: {},
}));

jest.mock('@/context/AuthContext', () => {
  const mReact = require('react');
  const AuthContext = mReact.createContext({
    activeTrust: { trust_id: 't1' },
    selectedTrust: { trust_id: 't1' },
    setActiveTrust: jest.fn(),
  });
  return { AuthContext };
});

jest.mock('@/context/TrustAssistantMaintenanceContext', () => ({
  useTrustAssistantMaintenance: () => ({ maintenance: false, message: '' }),
}));

jest.mock('@/components/AskTrustAssistantLink', () => {
  const mReact = require('react');
  return function AskTrustAssistantLinkStub({ prompt, className, children, ...rest }) {
    return mReact.createElement('a', { href: '/trust-assistant?prompt=' + encodeURIComponent(prompt || ''), className, ...rest }, children);
  };
});

jest.mock('@/components/MessageBubble', () => {
  const mReact = require('react');
  return function MessageBubbleStub(props) {
    return mReact.createElement('div', { 'data-testid': 'message-bubble' }, JSON.stringify(props));
  };
});

jest.mock('react-markdown', () => {
  const mReact = require('react');
  return function ReactMarkdownStub({ children }) {
    return mReact.createElement('div', { 'data-testid': 'markdown' }, children);
  };
});

jest.mock('remark-gfm', () => ({
  __esModule: true,
  default: () => null,
}));

jest.mock('@/components/TrustAssistantMaintenanceNotice', () => {
  const mReact = require('react');
  return function MaintenanceNoticeStub({ message }) {
    return mReact.createElement('div', { 'data-testid': 'maintenance-notice' }, message);
  };
});

jest.mock('@/utils/api', () => ({
  fetchWithAuth: jest.fn(() => Promise.resolve({ ok: true, json: () => Promise.resolve({ items: [] }) })),
}));

jest.mock('@/components/FileUploadCard', () => {
  const mReact = require('react');
  return function FileUploadCardStub({ onUploadComplete, onCancel }) {
    return mReact.createElement('div', { 'data-testid': 'file-upload-card' },
      mReact.createElement('button', { onClick: () => onUploadComplete?.({ docId: 'd1', category: 'deed' }), 'data-testid': 'mock-upload-btn' }, 'Upload to Vault'),
      mReact.createElement('button', { onClick: () => onCancel?.(), 'data-testid': 'mock-cancel-btn' }, 'Cancel')
    );
  };
});

/** Build a funding_flow action card for a given stage. */
function buildFundingCard(stage, overrides = {}) {
  return {
    id: `ac_f_${stage}`,
    type: 'funding_flow',
    status: 'pending',
    data: {
      stage,
      asset_class: overrides.asset_class || null,
      copy_version: overrides.copy_version || 'v1',
      fields: overrides.fields || {},
      ...(overrides.asset_classes ? { asset_classes: overrides.asset_classes } : {}),
    },
  };
}

describe('FundingFlowCard stage rendering', () => {
  afterEach(() => {
    jest.clearAllMocks();
  });

  const renderWithCard = (card) => {
    const onSendMessage = jest.fn();
    render(
      <FundingFlowCard card={card} onSendMessage={onSendMessage} />
    );
    return { onSendMessage };
  };

  it('intro stage: renders headline + body + asset-class chips', () => {
    const card = buildFundingCard('intro', {
      fields: {
        headline: 'Prepare to fund your trust',
        body: 'Select an asset class to get started.',
      },
    });
    renderWithCard(card);
    expect(screen.getByText('Prepare to fund your trust')).toBeInTheDocument();
    expect(screen.getByText('Select an asset class to get started.')).toBeInTheDocument();
    expect(screen.getByTestId('funding-asset-class-real_property')).toBeInTheDocument();
    expect(screen.getByTestId('funding-asset-class-securities')).toBeInTheDocument();
    expect(screen.getByTestId('funding-asset-class-vehicle')).toBeInTheDocument();
    expect(screen.getByTestId('funding-asset-class-tangible')).toBeInTheDocument();
  });

  it('asset_select stage with inline assets: renders asset list and tapping sends asset id', () => {
    const card = buildFundingCard('asset_select', {
      asset_class: 'real_property',
      fields: {
        headline: 'Choose an asset',
        body: 'Tap the asset you want to fund.',
        assets: [
          { item_id: 'a1', description: '123 Main St', category: 'real_property', approximate_value: 500000 },
          { item_id: 'a2', description: '456 Oak Ave', category: 'real_property', approximate_value: 300000 },
        ],
      },
    });
    const { onSendMessage } = renderWithCard(card);
    expect(screen.getByText('123 Main St')).toBeInTheDocument();
    expect(screen.getByText('456 Oak Ave')).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('funding-asset-a1'));
    expect(onSendMessage).toHaveBeenCalledWith('a1');
  });

  it('asset_select stage with empty assets: shows add a new asset first link', async () => {
    const card = buildFundingCard('asset_select', {
      asset_class: 'securities',
      fields: {
        headline: 'No securities yet',
        no_assets_text: 'No securities found in this category yet.',
      },
    });
    renderWithCard(card);
    await waitFor(() => expect(screen.getByText('No securities found in this category yet.')).toBeInTheDocument());
    expect(screen.getByTestId('funding-add-asset-link')).toHaveAttribute('href', '/assets');
  });

  it('trust_confirm stage: renders confirm + cancel buttons', () => {
    const card = buildFundingCard('trust_confirm', {
      fields: {
        headline: 'Confirm trust details',
        body: 'Review the details below.',
        details: { trust_name: 'Test Trust', ein: '12-3456789' },
        confirm_label: 'Looks good',
        cancel_label: 'Not right',
      },
    });
    const { onSendMessage } = renderWithCard(card);
    expect(screen.getByText('Test Trust')).toBeInTheDocument();
    expect(screen.getByText('12-3456789')).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('funding-confirm-yes'));
    expect(onSendMessage).toHaveBeenCalledWith('confirm');
    fireEvent.click(screen.getByTestId('funding-confirm-no'));
    expect(onSendMessage).toHaveBeenCalledWith('cancel');
  });

  it('doc_attach stage: renders upload card before upload', () => {
    const card = buildFundingCard('doc_attach', {
      fields: {
        headline: 'Attach supporting document',
        body: 'Upload a deed, statement, or title document.',
      },
    });
    renderWithCard(card);
    expect(screen.getByText('Attach supporting document')).toBeInTheDocument();
    expect(screen.getByText('Upload to Vault')).toBeInTheDocument();
  });

  it('checklist stage: renders items + continue button', () => {
    const card = buildFundingCard('checklist', {
      fields: {
        headline: 'Funding checklist',
        body: 'Complete these steps.',
        items: ['Step one', 'Step two', 'Step three'],
        continue_label: 'All set',
      },
    });
    const { onSendMessage } = renderWithCard(card);
    expect(screen.getByText('Step one')).toBeInTheDocument();
    expect(screen.getByText('Step two')).toBeInTheDocument();
    expect(screen.getByText('Step three')).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('funding-checklist-continue'));
    expect(onSendMessage).toHaveBeenCalledWith('continue');
  });

  it('resolution_offer stage: renders accept + decline buttons', () => {
    const card = buildFundingCard('resolution_offer', {
      fields: {
        headline: 'Resolution offer',
        body: 'Would you like to accept this resolution?',
        resolution_text: 'The trustee will sign a resolution confirming the transfer.',
        accept_label: 'Accept resolution',
        decline_label: 'Decline',
      },
    });
    const { onSendMessage } = renderWithCard(card);
    expect(screen.getByText('The trustee will sign a resolution confirming the transfer.')).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('funding-resolution-accept'));
    expect(onSendMessage).toHaveBeenCalledWith('accept_resolution');
    fireEvent.click(screen.getByTestId('funding-resolution-decline'));
    expect(onSendMessage).toHaveBeenCalledWith('decline_resolution');
  });

  it('done stage: renders neutral terminal card (no success imagery)', () => {
    const card = buildFundingCard('done', {
      fields: {
        headline: 'Funding preparation started',
        body: 'Your funding steps have been recorded.',
        next_steps: ['Trustee review scheduled', 'Document filings queued'],
        footer: 'Funding preparation is in progress.',
      },
    });
    renderWithCard(card);
    expect(screen.getByText('Funding preparation started')).toBeInTheDocument();
    expect(screen.getByText('Trustee review scheduled')).toBeInTheDocument();
    expect(screen.getByText('Document filings queued')).toBeInTheDocument();
    const terminal = screen.getByTestId('funding-terminal');
    expect(terminal).toBeInTheDocument();
    expect(terminal.querySelector('[data-testid="icon"][x-component="Check"]')).toBeNull();
  });
});

describe('FundingFlowCard quick chip', () => {
  afterEach(() => {
    jest.clearAllMocks();
  });

  it('sends prepare_funding when Help me fund my trust chip is clicked', () => {
    const onSendMessage = jest.fn();
    render(
      <ChatPanel
        messages={[]}
        loading={false}
        error={null}
        isStreaming={false}
        streamPhase={null}
        onSendMessage={onSendMessage}
        onStopStreaming={jest.fn()}
        onClearError={jest.fn()}
        onNewChat={jest.fn()}
        onActionApprove={jest.fn()}
        onActionEdit={jest.fn()}
        onActionDiscard={jest.fn()}
        onVideoClick={jest.fn()}
        loadingConversation={false}
        trustId="t1"
        activeTrust={{ name: 'QA Trust' }}
      />
    );
    const chip = screen.getByText('Help me fund my trust');
    expect(chip).toBeInTheDocument();
    fireEvent.click(chip);
    expect(onSendMessage).toHaveBeenCalledWith('prepare_funding');
  });
});

describe('FundingFlowCard CTA gating', () => {
  afterEach(() => {
    jest.clearAllMocks();
  });

  const renderCard = (docOverrides = {}) => {
    const doc = {
      doc_id: 'd1',
      title: 'Test Doc',
      category: 'deed',
      doc_classification_confidence: 0.85,
      doc_needs_review: false,
      ...docOverrides,
    };
    render(
      <VaultDocumentCard
        doc={doc}
        selectedTrustId="t1"
        copiedLinkId={null}
        onCopyLink={jest.fn()}
        onDelete={jest.fn()}
        onDownload={jest.fn()}
        onStepUpRequired={jest.fn()}
      />
    );
    return { doc };
  };

  it('shows Prepare trust funding steps for deed with confidence >= 0.6 and needs_review=false', () => {
    renderCard({ category: 'deed', doc_classification_confidence: 0.85, doc_needs_review: false });
    expect(screen.getByTestId('ta-funding-d1')).toBeInTheDocument();
  });

  it('hides CTA when confidence < 0.6', () => {
    renderCard({ category: 'deed', doc_classification_confidence: 0.45, doc_needs_review: false });
    expect(screen.queryByTestId('ta-funding-d1')).not.toBeInTheDocument();
  });

  it('hides CTA when needs_review=true', () => {
    renderCard({ category: 'deed', doc_classification_confidence: 0.85, doc_needs_review: true });
    expect(screen.queryByTestId('ta-funding-d1')).not.toBeInTheDocument();
  });

  it('hides CTA for ineligible category', () => {
    renderCard({ category: 'tax_return', doc_classification_confidence: 0.85, doc_needs_review: false });
    expect(screen.queryByTestId('ta-funding-d1')).not.toBeInTheDocument();
  });
});
