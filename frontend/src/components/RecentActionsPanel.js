import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { fetchWithAuth } from '@/utils/api';
import {
  ClipboardList,
  CheckCircle2,
  XCircle,
  Clock,
  AlertTriangle,
  Loader2,
  ArrowRight,
} from 'lucide-react';

const STATUS_CONFIG = {
  pending: {
    label: 'Pending',
    icon: Clock,
    color: 'text-gold',
    border: 'border-gold/30',
    bg: 'bg-gold/5',
  },
  approved: {
    label: 'Approved',
    icon: CheckCircle2,
    color: 'text-emerald-600',
    border: 'border-emerald-300',
    bg: 'bg-emerald-50',
  },
  rejected: {
    label: 'Discarded',
    icon: XCircle,
    color: 'text-muted-foreground',
    border: 'border-muted',
    bg: 'bg-muted/30',
  },
  failed: {
    label: 'Failed',
    icon: AlertTriangle,
    color: 'text-rust',
    border: 'border-rust/30',
    bg: 'bg-rust/5',
  },
  partial: {
    label: 'Partial',
    icon: AlertTriangle,
    color: 'text-warning',
    border: 'border-warning/30',
    bg: 'bg-warning/5',
  },
};

function getStatusConfig(status) {
  const key = (status || '').toLowerCase();
  return STATUS_CONFIG[key] || STATUS_CONFIG.pending;
}

function formatTimeAgo(timestamp) {
  if (!timestamp) return '';
  const date = new Date(timestamp);
  const now = new Date();
  const diffMs = now - date;
  const diffMins = Math.round(diffMs / 60000);
  const diffHours = Math.round(diffMs / 3600000);
  const diffDays = Math.round(diffMs / 86400000);

  if (diffMins < 1) return 'just now';
  if (diffMins < 60) return `${diffMins}m ago`;
  if (diffHours < 24) return `${diffHours}h ago`;
  if (diffDays < 7) return `${diffDays}d ago`;
  return date.toLocaleDateString('en-US', { month: 'short', day: 'numeric' });
}

const RecentActionsPanel = () => {
  const [actions, setActions] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  useEffect(() => {
    let mounted = true;
    const load = async () => {
      try {
        const resp = await fetchWithAuth('/ai/chat/actions/recent');
        if (!resp.ok) {
          throw new Error('Failed to load recent actions');
        }
        const data = await resp.json();
        if (mounted) {
          setActions(Array.isArray(data) ? data : data.actions || []);
        }
      } catch (err) {
        if (mounted) {
          setError(err.message);
          // Graceful degradation: leave empty, don't block sidebar
          setActions([]);
        }
      } finally {
        if (mounted) setLoading(false);
      }
    };
    load();
    return () => { mounted = false; };
  }, []);

  if (loading) {
    return (
      <div className="card-trust m-3 p-4">
        <div className="flex items-center gap-2 mb-2">
          <ClipboardList className="w-4 h-4 text-muted-foreground" />
          <span className="label-trust">Recent Actions</span>
        </div>
        <div className="flex items-center gap-2">
          <Loader2 className="w-4 h-4 animate-spin text-muted-foreground" />
          <span className="text-xs text-muted-foreground">Loading…</span>
        </div>
      </div>
    );
  }

  if (error && actions.length === 0) {
    return (
      <div className="card-trust m-3 p-4">
        <div className="flex items-center gap-2 mb-2">
          <ClipboardList className="w-4 h-4 text-muted-foreground" />
          <span className="label-trust">Recent Actions</span>
        </div>
        <p className="text-xs text-muted-foreground">No recent actions</p>
      </div>
    );
  }

  if (actions.length === 0) {
    return (
      <div className="card-trust m-3 p-4">
        <div className="flex items-center gap-2 mb-2">
          <ClipboardList className="w-4 h-4 text-muted-foreground" />
          <span className="label-trust">Recent Actions</span>
        </div>
        <p className="text-xs text-muted-foreground">No recent actions</p>
      </div>
    );
  }

  return (
    <div className="card-trust m-3 p-4">
      <div className="flex items-center gap-2 mb-3">
        <ClipboardList className="w-4 h-4 text-muted-foreground" />
        <span className="label-trust">Recent Actions</span>
      </div>
      <div className="space-y-2.5">
        {actions.slice(0, 6).map((action) => {
          const cfg = getStatusConfig(action.status);
          const StatusIcon = cfg.icon;
          const link = action.deep_link || action.record_link;
          return (
            <div
              key={action.id || action.conversation_id + action.timestamp}
              className={`flex items-start gap-2 p-2 border ${cfg.border} ${cfg.bg} transition-colors`}
            >
              <StatusIcon className={`w-3.5 h-3.5 mt-0.5 flex-shrink-0 ${cfg.color}`} />
              <div className="flex-1 min-w-0">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-medium text-foreground truncate">
                    {action.title || action.summary || 'Action'}
                  </span>
                  <span className={`text-[10px] font-mono uppercase tracking-wider flex-shrink-0 ${cfg.color}`}>
                    {cfg.label}
                  </span>
                </div>
                <div className="flex items-center justify-between gap-2 mt-0.5">
                  <span className="text-[10px] text-muted-foreground">
                    {formatTimeAgo(action.timestamp || action.executed_at || action.created_at)}
                  </span>
                  {link && (
                    <Link
                      to={link}
                      className="inline-flex items-center gap-0.5 text-[10px] text-gold hover:underline font-medium flex-shrink-0"
                    >
                      Open <ArrowRight className="w-2.5 h-2.5" />
                    </Link>
                  )}
                  {action.record_id && !link && (
                    <span className="text-[10px] text-muted-foreground font-mono">
                      {action.record_id}
                    </span>
                  )}
                </div>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
};

export default RecentActionsPanel;
