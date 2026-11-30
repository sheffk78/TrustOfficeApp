import React, { useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { Sidebar } from '@/components/Sidebar';
import LeadsEmailSidebar from '@/components/email/LeadsEmailSidebar';
import LeadsEmailComposer from '@/components/email/LeadsEmailComposer';

const LeadsEmailComposePage = () => {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const [sent, setSent] = useState(false);
  const replyUid = searchParams.get('replyTo');

  const handleSend = () => {
    setSent(true);
    setTimeout(() => navigate('/leads/inbox'), 1500);
  };

  const handleCancel = () => navigate('/leads/inbox');

  return (
    <div className="min-h-screen bg-background flex">
      <Sidebar />
      <div className="hidden lg:block">
        <LeadsEmailSidebar />
      </div>

      <div className="flex-1 flex flex-col">
        <div className="lg:hidden px-4 py-3 border-b bg-background flex items-center gap-3">
          <button
            onClick={handleCancel}
            className="p-1.5 text-muted-foreground hover:text-navy rounded-md hover:bg-muted"
          >
            <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 19l-7-7 7-7" />
            </svg>
          </button>
          <span className="text-sm font-semibold text-navy">
            {replyUid ? 'Reply' : 'New Message'}
          </span>
        </div>

        {sent && (
          <div className="px-4 py-2 bg-emerald-50 border-b text-sm text-emerald-700">
            Message sent. Redirecting…
          </div>
        )}

        <LeadsEmailComposer
          onSend={handleSend}
          onCancel={handleCancel}
          replyTo={replyUid || undefined}
        />
      </div>
    </div>
  );
};

export default LeadsEmailComposePage;
