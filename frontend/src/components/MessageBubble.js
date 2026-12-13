import React, { useState, memo } from 'react';
import { Link } from 'react-router-dom';
import { ChevronDown, ChevronUp, AlertTriangle, Copy, Check, FileIcon } from 'lucide-react';
import ActionCard from './ActionCard';
import VideoCard from './VideoCard';
import RecordLinkRenderer from './RecordLinkRenderer';
import DocumentAnswerRenderer from './DocumentAnswerRenderer';
import ComplianceStatusCard from './ComplianceStatusCard';
import FinancialOverviewCard from './FinancialOverviewCard';
import ChangeBriefCard from './ChangeBriefCard';
import DeadlineInbox from './DeadlineInbox';
import WeeklyDigestView from './WeeklyDigestView';


const TypingCursor = () => (
  <span className="typing-cursor" aria-hidden="true" />
);

const CopyButton = ({ text }) => {
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch (e) {
      // Fallback for older browsers
      const textarea = document.createElement('textarea');
      textarea.value = text;
      textarea.style.position = 'fixed';
      textarea.style.opacity = '0';
      document.body.appendChild(textarea);
      textarea.select();
      try {
        document.execCommand('copy');
        setCopied(true);
        setTimeout(() => setCopied(false), 2000);
      } catch (err) {
        console.error('Copy failed:', err);
      }
      document.body.removeChild(textarea);
    }
  };

  return (
    <button
      onClick={handleCopy}
      className="copy-btn flex items-center gap-1 text-[10px] font-mono uppercase tracking-wider text-muted-foreground/40 hover:text-navy transition-colors"
      title="Copy to clipboard"
    >
      {copied ? (
        <>
          <Check className="w-3 h-3" />
          <span>Copied</span>
        </>
      ) : (
        <>
          <Copy className="w-3 h-3" />
          <span>Copy</span>
        </>
      )}
    </button>
  );
};

// Avatar for AI and user
const Avatar = ({ role }) => {
  const isAI = role === 'assistant';
  return (
    <div className={`chat-avatar ${isAI ? 'chat-avatar-ai' : 'chat-avatar-user'}`}>
      {isAI ? (
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <path d="M12 2a10 10 0 1 0 10 10A10 10 0 0 0 12 2z" />
          <path d="M12 6v6l4 2" />
        </svg>
      ) : (
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2" />
          <circle cx="12" cy="7" r="4" />
        </svg>
      )}
    </div>
  );
};

// Phrases that indicate the assistant expected an action card to be present.
const CARD_APPROVAL_PHRASES = [
  /approve the card below/i,
  /confirm the card below/i,
  /review the card below/i,
  /the card below/i,
];

function messageClaimsCardApproval(content) {
  if (!content) return false;
  return CARD_APPROVAL_PHRASES.some((re) => re.test(content));
}

function detectCardType(message) {
  if (message.card_type) return message.card_type;
  const content = message.content || '';
  if (content.includes('## Compliance Status')) return 'check_compliance';
  if (content.includes('## Financial Overview')) return 'financial_overview';
  if (
    content.includes('According to your trust instrument') ||
    content.includes("I checked your trust instrument, but I couldn't find") ||
    content.includes("I don't have a trust document on file")
  )
    return 'ask_document';
  if (message.action_card?.type === 'upload_receipt') return 'upload_receipt';
  return null;
}

const MessageBubble = ({ message, onActionApprove, onActionEdit, onActionDiscard, onActionRetry, onVideoClick, onSuggestedReply, onSendMessage }) => {
  const isUser = message.role === 'user';
  const [citationsExpanded, setCitationsExpanded] = useState(false);
  const isStreaming = message.isStreaming;
  const hasActionCards = (message.action_cards?.length || 0) > 0;
  const missingCard = !isUser && !isStreaming && messageClaimsCardApproval(message.content) && !hasActionCards;
  const cardType = !isUser ? detectCardType(message) : null;

  return (
    <div className={`chat-message-row ${isUser ? 'chat-message-user' : 'chat-message-ai'}`}>
      {/* Avatar */}
      <Avatar role={message.role} />

      {/* Message bubble */}
      <div className={`chat-bubble ${isUser ? 'chat-bubble-user' : 'chat-bubble-ai'} ${isStreaming ? 'chat-bubble-streaming' : ''}`}>
        {/* Message content */}
        <div className="chat-content">
          {isUser ? (
            <div className="whitespace-pre-wrap text-sm leading-relaxed text-foreground">
              {message.content}
            </div>
          ) : (
            <>
              {missingCard ? (
                <div className="chat-error-banner !border-0 !bg-warning/5 !text-warning !items-start"
                  data-testid="chat-missing-card-error"
                >
                  <AlertTriangle className="w-4 h-4 text-warning flex-shrink-0 mt-0.5" />
                  <p className="font-mono text-xs text-warning">
                    The action card didn't load, so nothing was changed. You can make this change from the relevant page, or send your request again.
                  </p>
                </div>
              ) : (
                <>
                  {cardType === 'ask_document' && (
                    <DocumentAnswerRenderer
                      content={message.content}
                      citationNote={message.citation_note}
                      unknownNote={message.unknown_note}
                      documentGrounded={message.document_grounded}
                      sectionCitations={message.section_citations}
                    />
                  )}
                  {cardType === 'check_compliance' && <ComplianceStatusCard content={message.content} />}
                  {cardType === 'financial_overview' && <FinancialOverviewCard content={message.content} />}
                  {cardType === 'change_brief' && (
                    <ChangeBriefCard brief={message.brief || {}} />
                  )}
                  {cardType === 'deadline_inbox' && (
                    <DeadlineInbox
                      deadlines={message.deadlines || []}
                      loading={message.deadlines_loading}
                    />
                  )}
                  {cardType === 'weekly_digest' && (
                    <WeeklyDigestView
                      digest={message.digest || {}}
                      onEmailSend={message.on_email_send}
                      onActionApprove={onActionApprove}
                      onActionEdit={onActionEdit}
                      onActionDiscard={onActionDiscard}
                      onActionRetry={onActionRetry}
                    />
                  )}
                  {cardType === 'upload_receipt' && message.action_card && (
                    <div className="mb-2">
                      <div className="inline-flex items-center gap-2 px-2.5 py-1.5 border border-navy/10 bg-navy/5 text-foreground">
                        <FileIcon className="w-3.5 h-3.5 text-muted-foreground flex-shrink-0" />
                        <span className="text-sm">{message.action_card.data?.title}</span>
                        <span className="font-mono text-[10px] text-muted-foreground">
                          {message.action_card.data?.category_label || message.action_card.data?.category?.replace(/_/g, ' ').replace(/\b\w/g, c => c.toUpperCase())}
                        </span>
                        <Link
                          to="/vault"
                          className="font-mono text-[10px] text-navy hover:text-navy/70 underline"
                        >
                          View in Vault
                        </Link>
                        <button
                          onClick={() => onSendMessage?.(`Please recategorize the document titled ${message.action_card.data?.title}`)}
                          className="font-mono text-[10px] text-navy hover:text-navy/70 underline ml-1"
                        >
                          Change
                        </button>
                      </div>
                      <div className="markdown-body text-sm leading-relaxed text-foreground mt-2">
                        <RecordLinkRenderer content={message.content} />
                      </div>
                    </div>
                  )}
                  {!cardType && (
                    <div className="markdown-body text-sm leading-relaxed text-foreground">
                      <RecordLinkRenderer content={message.content} />
                      {isStreaming && <TypingCursor />}
                    </div>
                  )}
                </>
              )}
              {/* Show subtle "generating..." indicator when streaming and no content yet */}
              {isStreaming && !message.content && (
                <div className="flex items-center gap-1.5 py-1">
                  <span className="typing-dot" />
                  <span className="typing-dot" style={{ animationDelay: '0.15s' }} />
                  <span className="typing-dot" style={{ animationDelay: '0.3s' }} />
                </div>
              )}
            </>
          )}
        </div>

        {/* Action cards */}
        {hasActionCards && !isStreaming && (
          <div className="mt-3 space-y-3" data-testid="action-cards-container">
            {message.action_cards.length > 1 && (
              <p className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground mb-1">
                {message.action_cards.length} actions require approval
              </p>
            )}
            {message.action_cards.map((card, i) => (
              <ActionCard
                key={card.id || `action-${i}`}
                card={card}
                onApprove={onActionApprove}
                onEdit={onActionEdit}
                onDiscard={onActionDiscard}
                onRetry={onActionRetry}
                onSendMessage={onSendMessage}
                disabled={card.status === 'approved' || card.status === 'discarded'}
              />
            ))}
          </div>
        )}

        {/* Suggested reply chips (guided minutes quick chips) */}
        {message.suggested_replies?.length > 0 && !isStreaming && (
          <div className="mt-3 flex flex-wrap gap-2" data-testid="suggested-replies-container">
            {message.suggested_replies.map((chip, i) => {
              const isPrimary = chip.id === 'same_as_last_quarter' || /same as last quarter/i.test(chip.label || '');
              return (
                <button
                  key={`chip-${i}`}
                  onClick={() => onSuggestedReply?.(chip.message)}
                  className={`text-[10px] uppercase tracking-wider px-3 py-1.5 border transition-colors dark:border-white/10 dark:text-white/80 dark:hover:bg-gold/10 dark:hover:border-gold/30 ${
                    isPrimary
                      ? 'border-gold bg-gold text-navy hover:bg-gold/90'
                      : 'border-navy/10 bg-navy/5 text-navy hover:bg-gold/10 hover:border-gold/30 hover:text-navy/70'
                  }`}
                  data-testid={`suggested-chip-${i}`}
                >
                  {chip.label}
                </button>
              );
            })}
          </div>
        )}

        {/* Video cards */}
        {message.video_cards?.length > 0 && !isStreaming && (
          <div className="mt-3 space-y-2">
            {message.video_cards.map((card, i) => (
              <VideoCard
                key={card.id || `video-${i}`}
                card={card}
                onClick={onVideoClick}
              />
            ))}
          </div>
        )}

        {/* Citations */}
        {message.citations?.length > 0 && !isStreaming && (
          <div className="mt-3 border-t border-navy/5 pt-2">
            <button
              onClick={() => setCitationsExpanded(!citationsExpanded)}
              className="flex items-center gap-1 font-mono text-[10px] uppercase tracking-wider text-muted-foreground hover:text-navy transition-colors"
            >
              {citationsExpanded ? <ChevronUp className="w-3 h-3" /> : <ChevronDown className="w-3 h-3" />}
              What I'm basing this on...
            </button>
            {citationsExpanded && (
              <div className="mt-1 space-y-1">
                {message.citations.map((citation, i) => (
                  <p key={i} className="font-mono text-[11px] text-muted-foreground leading-relaxed">
                    • {citation.source || citation}{citation.relevance ? ` — ${citation.relevance}` : ''}
                  </p>
                ))}
              </div>
            )}
          </div>
        )}

        {/* Caveat */}
        {message.caveat && !isStreaming && (
          <div className="mt-2 flex items-start gap-1.5">
            <AlertTriangle className="w-3.5 h-3.5 text-warning flex-shrink-0 mt-0.5" />
            <p className="font-mono text-[11px] text-warning/70 leading-relaxed">{message.caveat}</p>
          </div>
        )}

        {/* Footer: timestamp + copy (only for AI, not while streaming) */}
        {!isStreaming && (
          <div className="flex items-center justify-between mt-2">
            <p className="font-mono text-[10px] text-muted-foreground/40">
              {message.timestamp
                ? new Date(message.timestamp).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
                : ''}
            </p>
            {!isUser && message.content && <CopyButton text={message.content} />}
          </div>
        )}
      </div>
    </div>
  );
};

export default memo(MessageBubble);
