import React, { useState, useRef } from 'react';
import { Mail, Send, Reply, X, Bold, Italic, Underline, List, ListOrdered, Link as LinkIcon } from 'lucide-react';
import leadsEmailService from '@/lib/leadsEmail';

const LeadsEmailComposer = ({ onSend, onCancel, initialData = {}, replyTo = null }) => {
  const [to, setTo] = useState(initialData.to || '');
  const [subject, setSubject] = useState(initialData.subject || '');
  const [body, setBody] = useState(initialData.body || '');
  const [sending, setSending] = useState(false);
  const [error, setError] = useState(null);
  const [success, setSuccess] = useState(false);
  const textAreaRef = useRef(null);

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!to.trim() || !subject.trim() || !body.trim()) {
      setError('Please fill in To, Subject, and Message fields.');
      return;
    }

    setSending(true);
    setError(null);

    try {
      const data = { to, subject, html_body: body };
      if (replyTo) {
        data.message_uid = replyTo;
        await leadsEmailService.reply(data);
      } else {
        await leadsEmailService.compose(data);
      }

      setSuccess(true);
      if (onSend) onSend();
    } catch (err) {
      console.error('Failed to send email:', err);
      setError(err.message || 'Failed to send email. Please try again.');
    } finally {
      setSending(false);
    }
  };

  const wrapSelection = (prefix, suffix = '') => {
    if (!textAreaRef.current) return;
    const { selectionStart, selectionEnd } = textAreaRef.current;
    const before = body.substring(0, selectionStart);
    const selected = body.substring(selectionStart, selectionEnd);
    const after = body.substring(selectionEnd);
    const wrapped = selected || 'your text here';
    setBody(`${before}${prefix}${wrapped}${suffix}${after}`);
    setTimeout(() => {
      textAreaRef.current.focus();
      textAreaRef.current.selectionStart = selectionStart + prefix.length;
      textAreaRef.current.selectionEnd = selectionEnd + prefix.length;
    }, 10);
  };

  return (
    <div className="flex flex-col h-full">
      <div className="px-6 py-3 border-b bg-navy text-white">
        <div className="flex items-center gap-2">
          {replyTo ? (
            <>
              <Reply className="w-5 h-5" />
              <span className="text-sm font-semibold">Reply</span>
            </>
          ) : (
            <>
              <Mail className="w-5 h-5" />
              <span className="text-sm font-semibold">New Message</span>
            </>
          )}
        </div>
      </div>

      {error && (
        <div className="px-4 py-2 bg-red-50 border-b text-sm text-red-600 flex items-center justify-between">
          <span>{error}</span>
          <button onClick={() => setError(null)} className="text-red-500 hover:text-red-700">
            <X className="w-4 h-4" />
          </button>
        </div>
      )}
      {success && (
        <div className="px-4 py-2 bg-emerald-50 border-b text-sm text-emerald-700">
          Message sent successfully!
        </div>
      )}

      <form onSubmit={handleSubmit} className="flex flex-col flex-1">
        <div className="flex items-center gap-2 px-6 py-3 border-b">
          <label htmlFor="email-to" className="text-xs font-semibold text-muted-foreground uppercase w-8 shrink-0">
            To
          </label>
          <input
            id="email-to"
            type="email"
            value={to}
            onChange={(e) => setTo(e.target.value)}
            placeholder="Recipient email address"
            className="flex-1 text-sm py-1.5 outline-none bg-transparent placeholder:text-muted-foreground"
            required
          />
        </div>

        <div className="flex items-center gap-2 px-6 py-3 border-b">
          <label htmlFor="email-subject" className="text-xs font-semibold text-muted-foreground uppercase w-8 shrink-0">
            Subj
          </label>
          <input
            id="email-subject"
            type="text"
            value={subject}
            onChange={(e) => setSubject(e.target.value)}
            placeholder="Subject"
            className="flex-1 text-sm py-1.5 outline-none bg-transparent placeholder:text-muted-foreground"
            required
          />
        </div>

        <div className="flex items-center gap-1 px-4 py-2 border-b bg-muted/40">
          <button
            type="button"
            onClick={() => wrapSelection('<b>', '</b>')}
            className="min-w-[44px] min-h-[44px] flex items-center justify-center text-muted-foreground hover:text-navy rounded-md hover:bg-background transition-colors"
            title="Bold"
            aria-label="Bold"
          >
            <Bold className="w-4 h-4" />
          </button>
          <button
            type="button"
            onClick={() => wrapSelection('<em>', '</em>')}
            className="min-w-[44px] min-h-[44px] flex items-center justify-center text-muted-foreground hover:text-navy rounded-md hover:bg-background transition-colors"
            title="Italic"
            aria-label="Italic"
          >
            <Italic className="w-4 h-4" />
          </button>
          <button
            type="button"
            onClick={() => wrapSelection('<u>', '</u>')}
            className="min-w-[44px] min-h-[44px] flex items-center justify-center text-muted-foreground hover:text-navy rounded-md hover:bg-background transition-colors"
            title="Underline"
            aria-label="Underline"
          >
            <Underline className="w-4 h-4" />
          </button>
          <button
            type="button"
            onClick={() => wrapSelection('<ul><li>', '</li></ul>')}
            className="min-w-[44px] min-h-[44px] flex items-center justify-center text-muted-foreground hover:text-navy rounded-md hover:bg-background transition-colors"
            title="Bullet List"
            aria-label="Bullet list"
          >
            <List className="w-4 h-4" />
          </button>
          <button
            type="button"
            onClick={() => wrapSelection('<ol><li>', '</li></ol>')}
            className="min-w-[44px] min-h-[44px] flex items-center justify-center text-muted-foreground hover:text-navy rounded-md hover:bg-background transition-colors"
            title="Numbered List"
            aria-label="Numbered list"
          >
            <ListOrdered className="w-4 h-4" />
          </button>
          <button
            type="button"
            onClick={() => wrapSelection('<a href="https://">', '</a>')}
            className="min-w-[44px] min-h-[44px] flex items-center justify-center text-muted-foreground hover:text-navy rounded-md hover:bg-background transition-colors"
            title="Insert Link"
            aria-label="Insert link"
          >
            <LinkIcon className="w-4 h-4" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-4 sm:p-6 bg-background">
          <textarea
            ref={textAreaRef}
            value={body}
            onChange={(e) => setBody(e.target.value)}
            placeholder="Write your message…"
            className="w-full min-h-[180px] h-full text-base text-foreground outline-none resize-y leading-relaxed placeholder:text-muted-foreground"
            rows={8}
            required
          />
        </div>

        <div className="flex items-center justify-between px-6 py-3 border-t bg-background">
          <div className="flex items-center gap-3 text-sm text-muted-foreground">
            <span>{body.length || 0} chars</span>
          </div>
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={onCancel}
              className="px-4 py-2 text-sm font-medium text-muted-foreground hover:text-foreground transition-colors"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={sending}
              className="flex items-center gap-2 px-5 py-2 bg-navy hover:bg-navy/90 text-white text-sm font-medium rounded-lg transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
            >
              {sending ? (
                <>
                  <div className="w-4 h-4 border-2 border-white border-t-transparent rounded-full animate-spin" />
                  Sending…
                </>
              ) : (
                <>
                  <Send className="w-4 h-4" />
                  {replyTo ? 'Reply' : 'Send'}
                </>
              )}
            </button>
          </div>
        </div>
      </form>
    </div>
  );
};

export default LeadsEmailComposer;
