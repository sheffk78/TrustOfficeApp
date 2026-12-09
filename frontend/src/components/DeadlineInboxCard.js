import { useState, useEffect, useCallback } from 'react';
import { useAuth } from '@/context/AuthContext';
import { fetchWithAuth } from '@/utils/api';
import { showError } from '@/utils/errors';
import { toast } from 'sonner';
import DeadlineInbox from './DeadlineInbox';

/**
 * DeadlineInboxCard — dashboard card wrapper that fetches deadlines
 * and renders them via DeadlineInbox. Shows up to 5 items by default
 * with a "View all" link.
 */
export default function DeadlineInboxCard({ maxItems = 5, className }) {
  const { selectedTrust } = useAuth();
  const [deadlines, setDeadlines] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);

  const loadDeadlines = useCallback(async () => {
    if (!selectedTrust?.trust_id) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(false);
    try {
      const [upcomingRes, overdueRes] = await Promise.all([
        fetchWithAuth(`/deadlines/upcoming?days=30&trust_id=${selectedTrust.trust_id}`).catch(() => null),
        fetchWithAuth(`/deadlines/overdue?trust_id=${selectedTrust.trust_id}`).catch(() => null),
      ]);

      let all = [];
      if (upcomingRes?.ok) {
        const upcoming = await upcomingRes.json();
        all = all.concat(Array.isArray(upcoming) ? upcoming : upcoming.deadlines || []);
      }
      if (overdueRes?.ok) {
        const overdue = await overdueRes.json();
        all = all.concat(Array.isArray(overdue) ? overdue : overdue.deadlines || []);
      }

      // Deduplicate by id
      const seen = new Set();
      const deduped = [];
      for (const d of all) {
        const id = d.id || d.deadline_id;
        if (!seen.has(id)) {
          seen.add(id);
          deduped.push({
            id,
            title: d.title || d.description || 'Untitled',
            due_date: d.due_date,
            category: d.category,
            priority: d.priority,
            status: d.status,
            link: d.link || `/calendar?deadline=${id}`,
          });
        }
      }
      setDeadlines(deduped.slice(0, maxItems));
    } catch (e) {
      console.error('[DeadlineInboxCard] failed to load deadlines:', e);
      setError(true);
    } finally {
      setLoading(false);
    }
  }, [selectedTrust, maxItems]);

  useEffect(() => {
    loadDeadlines();
  }, [loadDeadlines]);

  if (error) {
    return (
      <div className={`rounded-xl border bg-card text-card-foreground shadow p-4 ${className || ''}`}>
        <p className="text-sm text-muted-foreground">Unable to load deadlines.</p>
        <button onClick={loadDeadlines} className="text-xs text-navy underline mt-1">Retry</button>
      </div>
    );
  }

  return (
    <DeadlineInbox
      deadlines={deadlines}
      loading={loading}
      className={className}
    />
  );
}
