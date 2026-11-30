import React from 'react';
import { Link } from 'react-router-dom';
import { format, isToday, isYesterday } from 'date-fns';

const LeadsEmailListItem = ({ message, onClick, isSelected }) => {
  const { uid, subject, from_addr, date, snippet, flags = {}, is_known_lead } = message;
  const isUnread = !flags.seen;

  const formatDate = (dateStr) => {
    if (!dateStr) return '';
    const d = new Date(dateStr);
    if (isToday(d)) return format(d, 'h:mm a');
    if (isYesterday(d)) return 'Yesterday';
    return format(d, 'MMM d');
  };

  return (
    <Link
      to={`/leads/inbox/message/${uid}`}
      onClick={onClick}
      className={`flex items-center gap-3 px-4 py-3 border-b border-border hover:bg-muted/40 active:bg-muted/60 transition-colors cursor-pointer ${
        isSelected ? 'bg-muted/50' : ''
      } ${isUnread ? '' : 'opacity-75'}`}
    >
      <div className={`w-2.5 h-2.5 rounded-full flex-shrink-0 ${isUnread ? 'bg-navy' : 'bg-transparent'}`} />
      <div className="flex-1 min-w-0">
        <div className="flex items-center gap-2 mb-0.5">
          <span className={`text-sm font-medium truncate ${isUnread ? 'text-foreground' : 'text-muted-foreground'}`}>
            {from_addr || 'Unknown'}
          </span>
          {is_known_lead && (
            <span className="ml-auto text-[10px] font-semibold bg-emerald-50 text-emerald-700 border border-emerald-200 rounded-full px-1.5 py-0.5 flex-shrink-0">
              Lead
            </span>
          )}
          {!is_known_lead && (
            <span className="ml-auto text-[10px] font-semibold bg-red-50 text-red-600 border border-red-200 rounded-full px-1.5 py-0.5 flex-shrink-0">
              NEW
            </span>
          )}
          <span className="text-xs text-muted-foreground flex-shrink-0 ml-2">{formatDate(date)}</span>
        </div>
        <p className="text-xs text-muted-foreground truncate">{subject || '(No subject)'}</p>
        {snippet && <p className="text-xs text-muted-foreground/70 truncate">{snippet}</p>}
      </div>
    </Link>
  );
};

export default LeadsEmailListItem;
