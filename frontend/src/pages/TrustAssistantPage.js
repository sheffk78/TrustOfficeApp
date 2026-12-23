import React, { useState, useEffect, useCallback, useRef } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useAuth } from '@/context/AuthContext';
import { Sidebar } from '@/components/Sidebar';
import { MobileBottomNav } from '@/components/MobileBottomNav';
import SnapshotColumn from '@/components/SnapshotColumn';
import ChatPanel from '@/components/ChatPanel';
import ActionEditModal from '@/components/ActionEditModal';
import { useChatStream } from '@/hooks/useChatStream';
import { useChatHistory } from '@/hooks/useChatHistory';
import PageHeader from '@/components/PageHeader';
import { useTrustAssistantMaintenance } from '@/context/TrustAssistantMaintenanceContext';
import { fetchTaMaintenance } from '@/utils/taMaintenance';
import { fetchWithAuth } from '@/utils/api';
import { toast } from 'sonner';

const COLLAPSED_KEY = 'trust_assistant_snapshot_collapsed';

const TrustAssistantPage = () => {
  const { activeTrust, activeTrustId } = useAuth();
  const [searchParams] = useSearchParams();
  const sentPrompts = useRef(new Set());
  // TA maintenance gate (2026-12-02): no new chat sessions can start while
  // Trust Assistant is under maintenance. See utils/taMaintenance.js.
  const { maintenance } = useTrustAssistantMaintenance();

  // Snapshot column collapse state — collapsed by default on revisit
  const [snapshotCollapsed, setSnapshotCollapsed] = useState(() => {
    const stored = localStorage.getItem(COLLAPSED_KEY);
    return stored === 'true'; // collapsed by default on revisit; undefined = expanded on first visit
  });

  const handleToggleSnapshot = useCallback(() => {
    setSnapshotCollapsed((prev) => {
      const next = !prev;
      localStorage.setItem(COLLAPSED_KEY, String(next));
      return next;
    });
  }, []);

  // Chat stream
  const {
    messages,
    loading,
    error,
    conversationId,
    trustContext,
    isStreaming,
    streamPhase,
    wasAutoThreaded,
    clearAutoThreadFlag,
    sendMessage,
    stopStreaming,
    loadConversation,
    resetConversation,
    clearError,
    setMessages,
  } = useChatStream();

  // Chat history
  const {
    conversations,
    loading: conversationsLoading,
    fetchConversations,
    getConversation,
    deleteConversation,
    confirmAction,
  } = useChatHistory();

  // Edit modal state
  const [editingCard, setEditingCard] = useState(null);

  // Conversation switching loading state
  const [loadingConversation, setLoadingConversation] = useState(false);

  // Load conversations on mount
  useEffect(() => {
    fetchConversations();
  }, [fetchConversations]);

  // Auto-send ?prompt= query parameter — fires even if arriving on an open conversation,
  // as long as this exact prompt hasn't been sent yet in this page session.
  // NOTE: `messages` is intentionally excluded from the dependency array to prevent
  // re-firing during streaming (which would triple-post the user message).
  // The sentPrompts ref guard prevents duplicate sends.
  useEffect(() => {
    const prompt = searchParams.get('prompt');
    if (prompt && !sentPrompts.current.has(prompt) && !loading) {
      sentPrompts.current.add(prompt);
      // Maintenance gate (2026-12-02): deep-link prompts must never race the
      // config fetch. Wait for it to settle, then refuse to start a chat
      // while Trust Assistant is under maintenance.
      fetchTaMaintenance().then((cfg) => {
        if (cfg.maintenance) return;
        sendMessage(prompt, conversationId, messages, () => {
          fetchConversations();
        }, activeTrustId || activeTrust?.trust_id);
      });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams, loading, sendMessage, conversationId, fetchConversations, activeTrust]);

  // Handle sending a message through the chat
  const handleSendMessage = useCallback(async (text) => {
    // Maintenance gate (2026-12-02): wait for the config fetch to settle
    // (single-flight, cached), then refuse to start or continue a chat
    // while Trust Assistant is under maintenance. Nothing is dropped
    // silently in the normal case -- the wait is a settled promise.
    const cfg = await fetchTaMaintenance();
    if (cfg.maintenance) return;
    await sendMessage(text, conversationId, messages, () => {
      // Refresh conversation list after streaming completes
      fetchConversations();
    }, activeTrustId || activeTrust?.trust_id);
  }, [sendMessage, conversationId, messages, fetchConversations, activeTrust]);

  // Show toast when the backend auto-threads into a new conversation
  useEffect(() => {
    if (wasAutoThreaded) {
      toast.info('New conversation started — your previous chat was saved to history');
      clearAutoThreadFlag();
    }
  }, [wasAutoThreaded, clearAutoThreadFlag]);

  // Handle selecting a conversation from history
  const handleConversationSelect = useCallback(async (conv) => {
    setLoadingConversation(true);
    try {
      const fullConv = await getConversation(conv.conversation_id || conv.id);
      loadConversation(fullConv);
    } catch (err) {
      console.error('[TrustAssistant] Failed to load conversation:', err);
    } finally {
      setLoadingConversation(false);
    }
  }, [getConversation, loadConversation]);

  // Handle deleting a conversation
  const handleConversationDelete = useCallback(async (id) => {
    try {
      await deleteConversation(id);
      // If it's the current conversation, reset
      if (conversationId === id) {
        resetConversation();
      }
    } catch (err) {
      console.error('[TrustAssistant] Failed to delete conversation:', err);
    }
  }, [deleteConversation, conversationId, resetConversation]);

  // Handle action approve — calls confirm endpoint, then updates local message state
  const handleActionApprove = useCallback(async (card) => {
    if (!conversationId || card.message_index == null) {
      console.warn('[TrustAssistant] Cannot approve: missing conversationId or message_index');
      return;
    }
    try {
      const result = await confirmAction(conversationId, card.message_index, 'approve');
      const executionFailedHere = result?.execution_result?.success === false;
      // Update local state to reflect the approved status
      setMessages(prev => prev.map((msg, idx) => {
        if (idx !== card.message_index) return msg;
        return {
          ...msg,
          action_cards: (msg.action_cards || []).map(ac =>
            ac.id === card.id
              ? {
                  ...ac,
                  // 2026-12-23 (kit): was hardcoded 'approved' regardless of the
                  // outcome, so a failed write still showed an Approved card while
                  // the toast below said "Action failed". On failure the backend
                  // rolls the card back to pending, so mirror that here.
                  status: executionFailedHere ? 'pending' : (result?.action_status || 'approved'),
                  execution_result: result?.execution_result || null,
                }
              : ac
          ),
        };
      }));
      // Confirmation toast with verified outcome — never a generic 'Done'
      const ex = result?.execution_result;
      if (ex?.success) {
        const recordName = ex.record_name || card.title || ex.record_id || 'Record';
        const recordId = ex.record_id || ex.minutes_id || ex.schedule_a_id || ex.distribution_id || ex.plan_id;
        toast.success(`Created ${recordName}${recordId ? ` (${recordId})` : ''}`, {
          description: result?.message || 'Action completed successfully',
          action: {
            label: 'View',
            onClick: () => {
              // Derive the member-facing route from the action type (mirrors ActionCard.getRecordRoute)
              const route = (() => {
                const type = card.type;
                if (!recordId) return null;
                if (type?.startsWith('minutes')) return `/minutes/${recordId}`;
                if (type?.startsWith('distribution')) return `/distributions`;
                if (type?.startsWith('compensation')) return `/compensation`;
                if (type?.startsWith('investment')) return `/investments`;
                if (type?.startsWith('asset')) return `/assets`;
                if (type?.startsWith('beneficiary') || type?.startsWith('class_beneficiary')) return `/trust/beneficiaries`;
                if (type?.startsWith('document')) return `/vault`;
                if (type?.startsWith('settings')) return `/settings`;
                if (type?.startsWith('trustee')) return `/trust-roles`;
                if (type?.startsWith('bank')) return `/banking`;
                return null;
              })();
              if (route) window.location.href = route;
            },
          },
        });
      } else if (ex?.success === false) {
        toast.error('Action failed', {
          description: ex.error || result?.message || 'Nothing was saved. Please try again.',
        });
      }
    } catch (err) {
      console.error('[TrustAssistant] Action approve error:', err);
      toast.error('Failed to approve action: ' + (err.message || 'Please try again'));
    }
  }, [confirmAction, conversationId, setMessages]);

  // Handle action retry — same as approve, called from failure receipt block
  const handleActionRetry = useCallback(async (card) => {
    if (!conversationId || card.message_index == null) {
      console.warn('[TrustAssistant] Cannot retry: missing conversationId or message_index');
      return;
    }
    try {
      const result = await confirmAction(conversationId, card.message_index, 'approve');
      const executionFailedHere = result?.execution_result?.success === false;
      setMessages(prev => prev.map((msg, idx) => {
        if (idx !== card.message_index) return msg;
        return {
          ...msg,
          action_cards: (msg.action_cards || []).map(ac =>
            ac.id === card.id
              ? {
                  ...ac,
                  // Same rule as handleActionApprove: never claim approved on failure.
                  status: executionFailedHere ? 'pending' : (result?.action_status || 'approved'),
                  execution_result: result?.execution_result || null,
                }
              : ac
          ),
        };
      }));
      // Confirmation toast with verified outcome — never a generic 'Done'
      const ex = result?.execution_result;
      if (ex?.success) {
        const recordName = ex.record_name || card.title || ex.record_id || 'Record';
        const recordId = ex.record_id || ex.minutes_id || ex.schedule_a_id || ex.distribution_id || ex.plan_id;
        toast.success(`Created ${recordName}${recordId ? ` (${recordId})` : ''}`, {
          description: result?.message || 'Action completed successfully',
          action: {
            label: 'View',
            onClick: () => {
              const route = (() => {
                const type = card.type;
                if (!recordId) return null;
                if (type?.startsWith('minutes')) return `/minutes/${recordId}`;
                if (type?.startsWith('distribution')) return `/distributions`;
                if (type?.startsWith('compensation')) return `/compensation`;
                if (type?.startsWith('investment')) return `/investments`;
                if (type?.startsWith('asset')) return `/assets`;
                if (type?.startsWith('beneficiary') || type?.startsWith('class_beneficiary')) return `/trust/beneficiaries`;
                if (type?.startsWith('document')) return `/vault`;
                if (type?.startsWith('settings')) return `/settings`;
                if (type?.startsWith('trustee')) return `/trust-roles`;
                if (type?.startsWith('bank')) return `/banking`;
                return null;
              })();
              if (route) window.location.href = route;
            },
          },
        });
      } else if (ex?.success === false) {
        toast.error('Action failed', {
          description: ex.error || result?.message || 'Nothing was saved. Please try again.',
        });
      }
    } catch (err) {
      console.error('[TrustAssistant] Action retry error:', err);
      toast.error('Failed to retry action: ' + (err.message || 'Please try again'));
    }
  }, [confirmAction, conversationId, setMessages]);

  // Handle action edit — opens the edit modal
  const handleActionEdit = useCallback((card) => {
    setEditingCard(card);
  }, []);

  // Handle save from edit modal — calls confirmAction with action='edit' and editedData
  const handleActionEditSave = useCallback(async (card, editedData) => {
    if (!conversationId || card.message_index == null) {
      console.warn('[TrustAssistant] Cannot edit: missing conversationId or message_index');
      setEditingCard(null);
      return;
    }
    try {
      await confirmAction(conversationId, card.message_index, 'edit', editedData);
      // Update local state to reflect the edited data
      setMessages(prev => prev.map((msg, idx) => {
        if (idx !== card.message_index) return msg;
        return {
          ...msg,
          action_cards: (msg.action_cards || []).map(ac =>
            ac.id === card.id
              ? {
                  ...ac,
                  data: { ...(ac.data || {}), ...editedData },
                  status: 'pending',
                }
              : ac
          ),
        };
      }));
    } catch (err) {
      console.error('[TrustAssistant] Action edit error:', err);
      toast.error('Failed to edit action: ' + (err.message || 'Please try again'));
    } finally {
      setEditingCard(null);
    }
  }, [confirmAction, conversationId, setMessages]);

  // Handle action discard — calls confirm endpoint with reject
  const handleActionDiscard = useCallback(async (card) => {
    if (!conversationId || card.message_index == null) {
      console.warn('[TrustAssistant] Cannot discard: missing conversationId or message_index');
      return;
    }
    try {
      await confirmAction(conversationId, card.message_index, 'reject');
      // Update local state to reflect the discarded status
      setMessages(prev => prev.map((msg, idx) => {
        if (idx !== card.message_index) return msg;
        return {
          ...msg,
          action_cards: (msg.action_cards || []).map(ac =>
            ac.id === card.id
              ? { ...ac, status: 'discarded' }
              : ac
          ),
        };
      }));
    } catch (err) {
      console.error('[TrustAssistant] Action discard error:', err);
      toast.error('Failed to discard action: ' + (err.message || 'Please try again'));
    }
  }, [confirmAction, conversationId, setMessages]);

  // Video card click handler placeholder
  const handleVideoClick = useCallback((card) => {
    toast.info('Video playback coming soon');
  }, []);

  // Start a new chat — resets conversation state
  const handleNewChat = useCallback(() => {
    // Maintenance gate (2026-12-02): no new chat sessions while TA is down.
    if (maintenance) return;
    resetConversation();
    // Refocus the textarea
    const textarea = document.querySelector('.input-trust');
    if (textarea) textarea.focus();
  }, [resetConversation, maintenance]);

  // Handle file uploaded to vault from chat
  const handleFileUploaded = useCallback(async (result) => {
    if (!result.success) return;
    // Local receipt message (same shape as persisted)
    const receiptMessage = {
      id: `upload-${Date.now()}`,
      role: 'assistant',
      content: `Document uploaded to vault: ${result.title}`,
      timestamp: new Date().toISOString(),
      card_type: 'upload_receipt',
      action_card: {
        type: 'upload_receipt',
        data: {
          doc_id: result.docId,
          title: result.title,
          category: result.category,
          confidence: result.confidence ?? null,
          needs_review: result.needsReview ?? false,
          file_name: result.fileName ?? null,
        },
        requires_confirmation: false,
      },
      action_cards: [],
      video_cards: [],
      citations: [],
      caveat: null,
    };
    setMessages(prev => [...prev, receiptMessage]);

    // Fire-and-forget persist to backend
    if (conversationId) {
      try {
        await fetchWithAuth(`/chat/conversations/${conversationId}/upload-receipt`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            doc_id: result.docId,
            title: result.title,
            category: result.category,
            confidence: result.confidence ?? null,
            needs_review: result.needsReview ?? false,
            file_name: result.fileName ?? null,
          }),
        });
      } catch {
        // failures never block
      }
    }
  }, [setMessages, conversationId]);

  return (
    <div className="main-layout" data-testid="trust-assistant-page">
      <Sidebar />
      <main className="main-content dot-grid flex flex-col">
        <div className="page-container flex flex-col flex-1 min-h-0">
          {/* Page header (shared component) */}
          <PageHeader
            title="Trust Assistant"
            subtitle="Ask questions, draft minutes, manage distributions, and get trust administration guidance — powered by AI"
            help={{
              items: [
                { text: 'Ask questions about trust administration in plain language' },
                { text: 'Draft minutes, manage distributions, and execute trust actions' },
                { text: 'Get guidance on fiduciary duties, deadlines, and best practices' },
              ],
              taPrompt: 'What can I ask you to help me with?',
            }}
          />
          <div className="trust-assistant-layout">
            {/* Snapshot column */}
            <SnapshotColumn
            collapsed={snapshotCollapsed}
            onToggle={handleToggleSnapshot}
            conversations={conversations}
            conversationsLoading={conversationsLoading}
            onConversationSelect={handleConversationSelect}
            onConversationDelete={handleConversationDelete}
            onSendSuggestion={handleSendMessage}
            onNewChat={handleNewChat}
            conversationId={conversationId}
          />

          {/* Chat panel */}
          <div className="flex-1 flex flex-col min-h-0">
            <ChatPanel
              messages={messages}
              loading={loading}
              error={error}
              isStreaming={isStreaming}
              streamPhase={streamPhase}
              onSendMessage={handleSendMessage}
              onStopStreaming={stopStreaming}
              onClearError={clearError}
              onNewChat={handleNewChat}
              onActionApprove={handleActionApprove}
              onActionEdit={handleActionEdit}
              onActionDiscard={handleActionDiscard}
              onActionRetry={handleActionRetry}
              onVideoClick={handleVideoClick}
              loadingConversation={loadingConversation}
              trustId={activeTrustId || activeTrust?.trust_id}
              onFileUploaded={handleFileUploaded}
              activeTrust={activeTrust}
            />
          </div>
        </div>
      </div>
      </main>
      <MobileBottomNav />

      {/* Edit modal overlay */}
      {editingCard && (
        <ActionEditModal
          card={editingCard}
          onSave={handleActionEditSave}
          onCancel={() => setEditingCard(null)}
        />
      )}
    </div>
  );
};

export default TrustAssistantPage;