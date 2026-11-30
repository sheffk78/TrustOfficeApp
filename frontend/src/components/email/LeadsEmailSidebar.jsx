import React from 'react';
import { Link, useLocation } from 'react-router-dom';
import { Mail, Inbox, Send } from 'lucide-react';

const LeadsEmailSidebar = ({ unreadCount = 0 }) => {
  const location = useLocation();
  const isInbox = location.pathname === '/leads/inbox' || location.pathname.startsWith('/leads/inbox');

  return (
    <div className="w-64 flex-shrink-0 border-r bg-background h-[calc(100vh-64px)] sticky top-16 overflow-y-auto">
      <div className="p-4">
        <h2 className="text-sm font-semibold text-muted-foreground uppercase tracking-wider mb-4">
          Folders
        </h2>
        <nav className="space-y-1">
          <Link
            to="/leads/inbox"
            className={`flex items-center gap-3 px-3 py-2 rounded-lg text-sm font-medium transition-colors ${
              isInbox
                ? 'bg-navy/10 text-navy'
                : 'text-foreground hover:bg-muted hover:text-navy'
            }`}
          >
            <Inbox className="w-4 h-4" />
            <span>Inbox</span>
            {unreadCount > 0 && (
              <span className="ml-auto text-[10px] font-semibold bg-amber-500 text-white rounded-full px-1.5 py-0.5">
                {unreadCount}
              </span>
            )}
          </Link>
        </nav>
      </div>
      <div className="p-4 border-t mt-auto">
        <Link
          to="/leads/inbox/compose"
          className="flex items-center justify-center gap-2 w-full px-4 py-2 bg-navy hover:bg-navy/90 text-white text-sm font-medium rounded-lg transition-colors"
        >
          <Mail className="w-4 h-4" />
          New Message
        </Link>
      </div>
    </div>
  );
};

export default LeadsEmailSidebar;
