import React, { useEffect, useState, useCallback } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import {
  Mail, Search, Filter, ArrowDown, ArrowUp, ArrowUpDown, X, Menu,
} from 'lucide-react';
import { Sidebar } from '@/components/Sidebar';
import LeadsEmailSidebar from '@/components/email/LeadsEmailSidebar';
import LeadsEmailList from '@/components/email/LeadsEmailList';
import leadsEmailService from '@/lib/leadsEmail';

const LeadsInboxPage = () => {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const [messages, setMessages] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [totalMessages, setTotalMessages] = useState(0);
  const [currentPage, setCurrentPage] = useState(1);
  const [perPage] = useState(25);
  const [selectedUid, setSelectedUid] = useState(null);
  const [searchQuery, setSearchQuery] = useState('');
  const [filterUnread, setFilterUnread] = useState(false);
  const [sortOrder, setSortOrder] = useState('desc');
  const [searchActive, setSearchActive] = useState(false);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  const fetchMessages = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      let data;
      if (searchActive && searchQuery.trim()) {
        data = await leadsEmailService.search(searchQuery);
        setMessages(data.results || []);
        setTotalMessages(data.count || 0);
      } else {
        data = await leadsEmailService.inbox(currentPage, perPage, filterUnread);
        setMessages(data.messages || []);
        setTotalMessages(data.total || 0);
      }
    } catch (err) {
      console.error('Failed to fetch messages:', err);
      setError(err.message || 'Failed to load messages');
    } finally {
      setLoading(false);
    }
  }, [currentPage, perPage, searchQuery, filterUnread, searchActive]);

  useEffect(() => {
    const uid = searchParams.get('msg');
    if (uid) setSelectedUid(parseInt(uid, 10));
    fetchMessages();
  }, [fetchMessages, searchParams]);

  const handleMessageClick = (uid) => {
    setSelectedUid(uid);
    navigate(`/leads/inbox/message/${uid}`);
  };

  const handleLoadMore = () => {
    if (!loading && messages.length < totalMessages) {
      setCurrentPage((prev) => prev + 1);
    }
  };

  const handleSearch = (e) => {
    e.preventDefault();
    setSearchActive(true);
    setCurrentPage(1);
    setMessages([]);
    fetchMessages();
  };

  const clearSearch = () => {
    setSearchQuery('');
    setSearchActive(false);
    setCurrentPage(1);
    setMessages([]);
    fetchMessages();
  };

  const toggleSort = () => {
    setSortOrder((prev) => (prev === 'desc' ? 'asc' : 'desc'));
    setMessages((prev) => [...prev].reverse());
  };

  const unreadCount = messages.filter((m) => !m.flags?.seen).length;

  return (
    <div className="min-h-screen bg-background flex">
      <Sidebar />
      <div className="hidden lg:block">
        <LeadsEmailSidebar unreadCount={unreadCount} />
      </div>

      <div className="flex-1 flex flex-col min-h-screen">
        <div className="lg:hidden px-4 py-3 border-b bg-background flex items-center gap-3">
          <button
            onClick={() => setMobileMenuOpen(true)}
            className="p-2 -ml-1 text-muted-foreground hover:text-navy rounded-lg hover:bg-muted"
            aria-label="Open folders"
          >
            <Menu className="w-5 h-5" />
          </button>
          <span className="text-sm font-semibold text-navy">Inbox</span>
        </div>

        {mobileMenuOpen && (
          <div className="lg:hidden fixed inset-0 z-50">
            <div
              className="absolute inset-0 bg-black/30"
              onClick={() => setMobileMenuOpen(false)}
              aria-hidden="true"
            />
            <div className="absolute left-0 top-0 bottom-0 w-72 max-w-[85vw] bg-background shadow-xl">
              <div className="flex items-center justify-between px-4 py-3 border-b">
                <span className="text-sm font-semibold text-navy">Folders</span>
                <button
                  onClick={() => setMobileMenuOpen(false)}
                  className="p-2 -mr-1 text-muted-foreground hover:text-navy rounded-lg hover:bg-muted"
                  aria-label="Close folders"
                >
                  <X className="w-5 h-5" />
                </button>
              </div>
              <LeadsEmailSidebar unreadCount={unreadCount} />
            </div>
          </div>
        )}

        <div className="px-4 sm:px-6 py-3 border-b bg-background">
          <div className="flex items-center gap-3 flex-wrap">
            <h1 className="text-lg font-semibold text-navy">Leads Inbox</h1>
            <div className="flex-1" />

            <form onSubmit={handleSearch} className="relative w-full sm:w-auto sm:max-w-md">
              <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 w-4 h-4 text-muted-foreground" />
              <input
                type="search"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Search emails…"
                className="w-full pl-8 pr-8 py-2 text-sm border rounded-lg bg-muted focus:bg-background focus:border-navy focus:outline-none focus:ring-1 focus:ring-navy/20 transition-colors"
              />
              {searchQuery && (
                <button
                  type="button"
                  onClick={clearSearch}
                  className="absolute right-2 top-1/2 -translate-y-1/2 min-w-[36px] min-h-[36px] flex items-center justify-center text-muted-foreground hover:text-foreground"
                  aria-label="Clear search"
                >
                  <X className="w-4 h-4" />
                </button>
              )}
            </form>

            <div className="flex items-center gap-2">
              <button
                onClick={() => setFilterUnread(!filterUnread)}
                className={`min-w-[44px] min-h-[44px] flex items-center justify-center rounded-md transition-colors ${
                  filterUnread ? 'bg-navy/10 text-navy' : 'text-muted-foreground hover:bg-muted'
                }`}
                title="Unread only"
                aria-label="Toggle unread filter"
              >
                <Filter className="w-4 h-4" />
              </button>
              <button
                onClick={toggleSort}
                className="min-w-[44px] min-h-[44px] flex items-center justify-center text-muted-foreground hover:text-navy rounded-md hover:bg-muted transition-colors"
                title="Toggle sort order"
                aria-label="Toggle sort order"
              >
                {sortOrder === 'desc' ? <ArrowDown className="w-4 h-4" /> : <ArrowUp className="w-4 h-4" />}
              </button>
            </div>

            <button
              onClick={() => navigate('/leads/inbox/compose')}
              className="flex items-center gap-1.5 px-4 py-2 bg-navy hover:bg-navy/90 text-white text-sm font-medium rounded-lg transition-colors whitespace-nowrap"
            >
              <Mail className="w-4 h-4" />
              <span className="hidden sm:inline">Compose</span>
            </button>
          </div>
        </div>

        <LeadsEmailList
          messages={messages}
          loading={loading}
          error={error}
          onMessageClick={handleMessageClick}
          selectedUid={selectedUid}
          onScrollBottom={handleLoadMore}
        />
      </div>
    </div>
  );
};

export default LeadsInboxPage;
