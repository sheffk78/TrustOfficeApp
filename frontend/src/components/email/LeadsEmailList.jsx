import React, { useEffect, useRef } from 'react';
import { Mail } from 'lucide-react';
import LeadsEmailListItem from './LeadsEmailListItem';

const LeadsEmailList = ({ messages, loading, error, onMessageClick, selectedUid, onScrollBottom }) => {
  const observerRef = useRef(null);
  const sentinelRef = useRef(null);

  useEffect(() => {
    if (loading || !sentinelRef.current) return;

    observerRef.current = new IntersectionObserver(
      (entries) => {
        if (entries[0].isIntersecting && onScrollBottom) {
          onScrollBottom();
        }
      },
      { rootMargin: '100px' }
    );

    observerRef.current.observe(sentinelRef.current);

    return () => {
      if (observerRef.current) observerRef.current.disconnect();
    };
  }, [loading, onScrollBottom]);

  if (loading && messages.length === 0) {
    return (
      <div className="flex-1 flex items-center justify-center py-12">
        <div className="text-center">
          <div className="w-8 h-8 border-2 border-navy border-t-transparent rounded-full animate-spin mx-auto mb-3" />
          <p className="text-sm text-muted-foreground">Loading messages…</p>
        </div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="flex-1 flex items-center justify-center py-12">
        <div className="text-center max-w-md">
          <p className="text-red-500 text-sm font-medium mb-2">Unable to load messages</p>
          <p className="text-sm text-muted-foreground">{error}</p>
        </div>
      </div>
    );
  }

  if (!loading && messages.length === 0) {
    return (
      <div className="flex-1 flex items-center justify-center py-12">
        <div className="text-center">
          <Mail className="w-12 h-12 text-muted-foreground/40 mx-auto mb-3" />
          <p className="text-sm text-muted-foreground font-medium">No messages</p>
          <p className="text-xs text-muted-foreground/70 mt-1">This folder is empty</p>
        </div>
      </div>
    );
  }

  return (
    <div className="flex-1 overflow-y-auto">
      {messages.map((msg) => (
        <LeadsEmailListItem
          key={msg.uid}
          message={msg}
          isSelected={msg.uid === selectedUid}
          onClick={() => onMessageClick(msg.uid)}
        />
      ))}
      {loading && messages.length > 0 && (
        <div className="flex justify-center py-4">
          <div className="w-6 h-6 border-2 border-navy border-t-transparent rounded-full animate-spin" />
        </div>
      )}
      <div ref={sentinelRef} className="h-1" />
    </div>
  );
};

export default LeadsEmailList;
