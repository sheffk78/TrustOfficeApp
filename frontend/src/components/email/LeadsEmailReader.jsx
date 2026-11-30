import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  ArrowLeft, ArrowRight, Paperclip, FileText, Download, Star, StarOff, Trash2,
  UserCheck, Reply,
} from 'lucide-react';
import { sanitizeHtml } from '@/utils/sanitizeHtml';

const LeadsEmailReader = ({ message, onBack, onNext, onPrevious, onReply }) => {
  const [error, setError] = useState(null);
  const navigate = useNavigate();

  if (!message) {
    return (
      <div className="flex-1 flex items-center justify-center py-12">
        <div className="text-center">
          <p className="text-sm text-muted-foreground">Select a message to read</p>
        </div>
      </div>
    );
  }

  const {
    uid, subject, from_addr, to, date, body_html, body_text, attachments = [],
    flags = {}, is_known_lead, lead_id,
  } = message;
  const isFlagged = flags.flagged;

  const formatDate = (dateStr) => {
    if (!dateStr) return '';
    return new Date(dateStr).toLocaleString('en-US', {
      year: 'numeric', month: 'long', day: 'numeric', hour: '2-digit', minute: '2-digit',
    });
  };

  const downloadAttachment = (attachment) => {
    setError('Attachment downloads are not yet configured.');
    console.warn('Attachment download requested:', attachment);
  };

  const handleReply = () => {
    if (onReply) {
      onReply(uid);
    } else {
      navigate(`/leads/inbox/compose?replyTo=${uid}`);
    }
  };

  const sanitizedHtml = sanitizeHtml(body_html || body_text || '');

  return (
    <div className="flex flex-col h-full">
      <div className="flex items-center justify-between px-4 py-3 border-b bg-background">
        <div className="flex items-center gap-2">
          <button
            onClick={onBack}
            className="min-w-[44px] min-h-[44px] flex items-center justify-center text-muted-foreground hover:text-navy rounded-lg hover:bg-muted transition-colors"
            aria-label="Back"
          >
            <ArrowLeft className="w-5 h-5" />
          </button>
          <div className="flex items-center gap-1">
            <button
              onClick={onPrevious}
              disabled={!onPrevious}
              className="min-w-[44px] min-h-[44px] flex items-center justify-center text-muted-foreground/60 hover:text-navy rounded-md hover:bg-muted transition-colors disabled:opacity-30"
              aria-label="Previous message"
            >
              <ArrowLeft className="w-4 h-4" />
            </button>
            <button
              onClick={onNext}
              disabled={!onNext}
              className="min-w-[44px] min-h-[44px] flex items-center justify-center text-muted-foreground/60 hover:text-navy rounded-md hover:bg-muted transition-colors disabled:opacity-30"
              aria-label="Next message"
            >
              <ArrowRight className="w-4 h-4" />
            </button>
          </div>
        </div>
        <div className="flex items-center gap-1">
          <button
            onClick={handleReply}
            className="min-w-[44px] min-h-[44px] flex items-center justify-center text-muted-foreground hover:text-navy rounded-lg hover:bg-muted transition-colors"
            title="Reply"
            aria-label="Reply"
          >
            <Reply className="w-5 h-5" />
          </button>
          {is_known_lead && lead_id && (
            <button
              onClick={() => navigate(`/leads?lead=${lead_id}`)}
              className="min-w-[44px] min-h-[44px] flex items-center justify-center text-emerald-500 hover:text-emerald-700 rounded-lg hover:bg-emerald-50 transition-colors"
              title="View in Leads"
              aria-label="View in Leads"
            >
              <UserCheck className="w-5 h-5" />
            </button>
          )}
          <button
            className="min-w-[44px] min-h-[44px] flex items-center justify-center text-muted-foreground hover:text-amber-500 rounded-lg hover:bg-muted transition-colors"
            title={isFlagged ? 'Unstar' : 'Star'}
            aria-label={isFlagged ? 'Unstar' : 'Star'}
          >
            {isFlagged ? (
              <Star className="w-5 h-5 text-amber-400 fill-current" />
            ) : (
              <StarOff className="w-5 h-5" />
            )}
          </button>
          <button
            className="min-w-[44px] min-h-[44px] flex items-center justify-center text-muted-foreground hover:text-red-500 rounded-lg hover:bg-red-50 transition-colors"
            title="Delete"
            aria-label="Delete message"
          >
            <Trash2 className="w-5 h-5" />
          </button>
        </div>
      </div>

      <div className="px-6 py-4 border-b bg-muted/30">
        <div className="flex items-center justify-between">
          <h2 className="text-lg font-semibold text-foreground mb-3">{subject || '(No subject)'}</h2>
          {is_known_lead && lead_id && (
            <button
              onClick={() => navigate(`/leads?lead=${lead_id}`)}
              className="text-[10px] font-semibold bg-emerald-50 text-emerald-700 border border-emerald-200 rounded-full px-2 py-0.5 hover:bg-emerald-100 transition-colors"
            >
              View in Leads
            </button>
          )}
        </div>
        <div className="flex items-center gap-2 text-sm text-muted-foreground mb-1">
          <span className="font-medium text-foreground">{from_addr || 'Unknown'}</span>
          {is_known_lead ? (
            <span className="text-[10px] bg-emerald-100 text-emerald-700 rounded-full px-1.5 py-0.5 font-medium">known lead</span>
          ) : (
            <span className="text-[10px] bg-red-100 text-red-700 rounded-full px-1.5 py-0.5 font-medium">NEW LEAD</span>
          )}
          <span>→</span>
          <span>{Array.isArray(to) ? to.join(', ') : (to || '')}</span>
        </div>
        <div className="flex items-center gap-4 text-xs text-muted-foreground">
          <span>{formatDate(date)}</span>
          {attachments.length > 0 && (
            <span className="inline-flex items-center gap-1 text-navy">
              <Paperclip className="w-3.5 h-3.5" />
              {attachments.length} attachment{attachments.length !== 1 ? 's' : ''}
            </span>
          )}
        </div>
      </div>

      <div className="flex-1 overflow-y-auto px-4 sm:px-6 py-6 bg-background">
        <div className="max-w-full sm:max-w-2xl md:max-w-4xl mx-auto overflow-x-auto">
          {sanitizedHtml ? (
            <div
              className="prose prose-sm sm:prose-base max-w-none"
              dangerouslySetInnerHTML={{ __html: sanitizedHtml }}
            />
          ) : (
            <p className="text-muted-foreground italic">No content</p>
          )}
        </div>
      </div>

      {attachments.length > 0 && (
        <div className="px-4 sm:px-6 py-4 border-t bg-muted/30">
          <h3 className="text-sm font-semibold text-foreground mb-3 flex items-center gap-2">
            <Paperclip className="w-4 h-4" />
            Attachments
          </h3>
          <div className="flex flex-wrap gap-3">
            {attachments.map((att) => (
              <div
                key={att.id}
                className="flex items-center gap-2 px-3 py-2 bg-background rounded-lg border hover:border-navy/30 transition-colors cursor-pointer group max-w-full"
                onClick={() => downloadAttachment(att)}
              >
                <FileText className="w-4 h-4 text-muted-foreground group-hover:text-navy flex-shrink-0" />
                <span className="text-sm text-foreground truncate max-w-[140px] sm:max-w-[260px]">{att.filename}</span>
                <span className="text-xs text-muted-foreground flex-shrink-0">
                  {att.size ? `${(att.size / 1024).toFixed(1)} KB` : ''}
                </span>
                <Download className="w-3.5 h-3.5 text-muted-foreground group-hover:text-navy transition-colors ml-auto flex-shrink-0" />
              </div>
            ))}
          </div>
          {error && <p className="text-xs text-red-600 mt-2">{error}</p>}
        </div>
      )}
    </div>
  );
};

export default LeadsEmailReader;
