import { useState, useEffect, useCallback } from 'react';
import { useAuth } from '@/context/AuthContext';
import { Sidebar } from '@/components/Sidebar';
import { MobileBottomNav } from '@/components/MobileBottomNav';
import { fetchWithAuth } from '@/utils/api';
import { showError } from '@/utils/errors';
import { toast } from 'sonner';
import WeeklyDigestView from '@/components/WeeklyDigestView';
import PageHeader from '@/components/PageHeader';
import { Loader2 } from 'lucide-react';

/**
 * WeeklyDigestPage — full-page weekly digest view.
 * Fetches digest data for the selected trust and renders it via WeeklyDigestView.
 */
export default function WeeklyDigestPage() {
  const { selectedTrust } = useAuth();
  const [digest, setDigest] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(false);

  const loadDigest = useCallback(async () => {
    if (!selectedTrust?.trust_id) {
      setDigest(null);
      return;
    }
    setLoading(true);
    setError(false);
    try {
      const res = await fetchWithAuth(`/weekly-briefing?trust_id=${selectedTrust.trust_id}`);
      if (res.ok) {
        const data = await res.json();
        // Shape the weekly-briefing response into the digest format expected by WeeklyDigestView
        // NOTE: backend may provide a dedicated /trust-assistant/weekly-digest endpoint later.
        // For now we bridge from /weekly-briefing.
        setDigest({
          changedThisWeek: data.changed_this_week || [],
          dueNextWeek: data.due_next_week || [],
          suggestedActions: data.suggested_actions || [],
          generatedAt: data.generated_at,
        });
      } else {
        setError(true);
      }
    } catch (e) {
      console.error('[WeeklyDigestPage] failed to load digest:', e);
      setError(true);
    } finally {
      setLoading(false);
    }
  }, [selectedTrust]);

  useEffect(() => {
    loadDigest();
  }, [loadDigest]);

  const handleEmailSend = async () => {
    if (!selectedTrust?.trust_id) return;
    const res = await fetchWithAuth('/trust-assistant/weekly-digest/email', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ trust_id: selectedTrust.trust_id }),
    });
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      throw new Error(data.detail || 'Failed to send digest');
    }
  };

  return (
    <div className="flex h-screen bg-background">
      <Sidebar />
      <main className="flex-1 overflow-y-auto p-6 md:p-8 pb-24 md:pb-8">
        <PageHeader title="Weekly Digest" />
        {error && (
          <div className="mb-4 p-4 border border-error/20 bg-error/5 rounded-lg text-error text-sm">
            Unable to load weekly digest.{' '}
            <button onClick={loadDigest} className="underline underline-offset-2 hover:text-error/80">
              Retry
            </button>
          </div>
        )}
        {loading && !digest ? (
          <div className="flex items-center justify-center py-20 text-muted-foreground">
            <Loader2 className="w-5 h-5 animate-spin mr-2" />
            Loading digest…
          </div>
        ) : (
          <WeeklyDigestView
            digest={digest || {}}
            onEmailSend={handleEmailSend}
            className="max-w-3xl"
          />
        )}
      </main>
      <MobileBottomNav />
    </div>
  );
}
