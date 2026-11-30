import React, { useState, useEffect, useCallback } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { Mail } from 'lucide-react';
import { Sidebar } from '@/components/Sidebar';
import LeadsEmailSidebar from '@/components/email/LeadsEmailSidebar';
import LeadsEmailReader from '@/components/email/LeadsEmailReader';
import LeadsEmailListItem from '@/components/email/LeadsEmailListItem';
import leadsEmailService from '@/lib/leadsEmail';

const LeadsEmailMessagePage = () => {
  const { uid } = useParams();
  const navigate = useNavigate();
  const [message, setMessage] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [allMessages, setAllMessages] = useState([]);

  const fetchMessage = useCallback(async () => {
    if (!uid) return;
    setLoading(true);
    setError(null);
    try {
      const data = await leadsEmailService.message(uid);
      setMessage(data);
      await leadsEmailService.markSeen(uid).catch(() => {});
    } catch (err) {
      console.error('Failed to fetch message:', err);
      setError(err.message || 'Failed to load message');
    } finally {
      setLoading(false);
    }
  }, [uid]);

  const fetchAllMessages = useCallback(async () => {
    try {
      const data = await leadsEmailService.inbox(1, 25, false);
      setAllMessages(data.messages || []);
    } catch {
      setAllMessages([]);
    }
  }, []);

  useEffect(() => {
    fetchMessage();
    fetchAllMessages();
  }, [fetchMessage, fetchAllMessages]);

  const handleBack = () => navigate('/leads/inbox');

  const handleNext = () => {
    const idx = allMessages.findIndex((m) => String(m.uid) === uid);
    if (idx >= 0 && idx < allMessages.length - 1) {
      navigate(`/leads/inbox/message/${allMessages[idx + 1].uid}`);
    }
  };

  const handlePrevious = () => {
    const idx = allMessages.findIndex((m) => String(m.uid) === uid);
    if (idx > 0) {
      navigate(`/leads/inbox/message/${allMessages[idx - 1].uid}`);
    }
  };

  const handleReply = () => {
    navigate(`/leads/inbox/compose?replyTo=${uid}`);
  };

  if (loading) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-background">
        <div className="text-center">
          <div className="w-8 h-8 border-2 border-navy border-t-transparent rounded-full animate-spin mx-auto mb-3" />
          <p className="text-sm text-muted-foreground">Loading message…</p>
        </div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-background">
        <div className="text-center max-w-md">
          <p className="text-red-500 text-lg font-semibold mb-2">Error</p>
          <p className="text-foreground">{error}</p>
          <button
            onClick={() => fetchMessage()}
            className="mt-4 px-4 py-2 bg-navy hover:bg-navy/90 text-white text-sm font-medium rounded-lg transition-colors"
          >
            Retry
          </button>
          <button
            onClick={handleBack}
            className="mt-2 ml-2 px-4 py-2 text-sm font-medium text-muted-foreground hover:text-foreground transition-colors"
          >
            Back to inbox
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-background flex">
      <Sidebar />
      <div className="hidden lg:block">
        <LeadsEmailSidebar />
      </div>

      <div className="flex-1 flex flex-col">
        <div className="lg:hidden px-4 py-3 border-b bg-background flex items-center gap-3">
          <button
            onClick={handleBack}
            className="min-w-[44px] min-h-[44px] flex items-center justify-center text-muted-foreground hover:text-navy rounded-md hover:bg-muted"
            aria-label="Back to inbox"
          >
            <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 19l-7-7 7-7" />
            </svg>
          </button>
          <span className="text-sm font-semibold text-navy">Message</span>
        </div>

        <LeadsEmailReader
          message={message}
          onBack={handleBack}
          onNext={handleNext}
          onPrevious={handlePrevious}
          onReply={handleReply}
        />
      </div>

      <div className="hidden xl:block w-96 border-l bg-background overflow-y-auto">
        <div className="px-4 py-3 border-b">
          <h3 className="text-sm font-semibold text-foreground">Messages</h3>
        </div>
        <div className="py-2">
          <button
            onClick={() => navigate('/leads/inbox/compose')}
            className="w-full mx-3 mb-2 flex items-center justify-center gap-2 px-3 py-2 bg-navy hover:bg-navy/90 text-white text-sm font-medium rounded-lg transition-colors"
          >
            <Mail className="w-4 h-4" />
            New Message
          </button>
          {allMessages.map((msg) => (
            <LeadsEmailListItem
              key={msg.uid}
              message={msg}
              isSelected={String(msg.uid) === uid}
              onClick={() => navigate(`/leads/inbox/message/${msg.uid}`)}
            />
          ))}
        </div>
      </div>
    </div>
  );
};

export default LeadsEmailMessagePage;
