import React, { useState, useEffect, useCallback } from 'react';
import { AlertTriangle, ArrowRight, Loader2, Save, Eye, DollarSign, Users, Shield } from 'lucide-react';
import { cn } from '@/lib/utils';
import { fetchWithAuth } from '@/utils/api';

/**
 * DistributionSimulationCard — two-column before/after preview of how a
 * distribution would affect Schedule A, beneficiary units, and solvency.
 *
 * Displays a prominent "Preview only — nothing recorded yet" banner and
 * provides a Record button that POSTs to the real endpoint.
 *
 * Props
 * -----
 * trustId      : string
 * distribution : { amount, beneficiary_name, distribution_type, category }
 * onRecorded   : (record) => void   — called after successful POST
 * onCancel     : () => void
 */
export default function DistributionSimulationCard({
  trustId,
  distribution,
  onRecorded,
  onCancel,
}) {
  const [simulation, setSimulation] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [recording, setRecording] = useState(false);

  const loadSimulation = useCallback(() => {
    if (!trustId) return () => {};
    let active = true;
    setLoading(true);
    setError(null);

    fetchWithAuth('/distributions/simulate', {
      method: 'POST',
      body: JSON.stringify({ trust_id: trustId, ...distribution }),
    })
      .then(async (r) => {
        if (!active) return;
        if (!r.ok) {
          const body = await r.json().catch(() => ({}));
          throw new Error(body.detail || `Simulation failed (${r.status})`);
        }
        return r.json();
      })
      .then((data) => {
        if (!active) return;
        setSimulation(data);
        setError(null);
      })
      .catch((err) => {
        if (!active) return;
        setSimulation(null);
        setError(err.message || 'Unable to load simulation.');
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => { active = false; };
  }, [trustId, distribution?.amount, distribution?.beneficiary_name, distribution?.distribution_type, distribution?.category]);

  useEffect(() => {
    if (!trustId) return;
    return loadSimulation();
  }, [loadSimulation]);

  const handleRecord = useCallback(async () => {
    if (!trustId || !distribution) return;
    setRecording(true);
    setError(null);
    try {
      const res = await fetchWithAuth('/distributions', {
        method: 'POST',
        body: JSON.stringify({ trust_id: trustId, ...distribution }),
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.detail || `Failed to record (${res.status})`);
      }
      const record = await res.json();
      onRecorded?.(record);
    } catch (err) {
      setError(err.message || 'Failed to record distribution.');
    } finally {
      setRecording(false);
    }
  }, [trustId, distribution, onRecorded]);

  const beforeVal = simulation?.before ?? {};
  const afterVal = simulation?.after ?? {};
  const rows = [
    {
      label: 'Schedule A Value',
      icon: DollarSign,
      before: beforeVal.schedule_a_value,
      after: afterVal.schedule_a_value,
      fmt: (v) => (typeof v === 'number' ? `$${v.toLocaleString()}` : String(v ?? '—')),
    },
    {
      label: 'Beneficiary Units',
      icon: Users,
      before: beforeVal.beneficiary_units,
      after: afterVal.beneficiary_units,
      fmt: (v) => (typeof v === 'number' ? v.toLocaleString() : String(v ?? '—')),
    },
    {
      label: 'Solvency Status',
      icon: Shield,
      before: beforeVal.solvency_status,
      after: afterVal.solvency_status,
      fmt: (v) => String(v ?? '—'),
    },
  ];

  return (
    <div className="card-trust relative border border-navy/10" data-testid="distribution-simulation-card">
      {/* Preview-only banner */}
      <div className="mb-4 bg-gold/5 border border-gold/20 p-3 flex items-start gap-2" data-testid="preview-banner">
        <Eye className="w-4 h-4 text-gold flex-shrink-0 mt-0.5" />
        <div>
          <p className="font-mono text-xs text-gold font-medium">Preview only — nothing recorded yet</p>
          <p className="font-mono text-[10px] text-muted-foreground mt-0.5">
            Review the projected changes below. Click "Record Distribution" to persist.
          </p>
        </div>
      </div>

      {/* Header */}
      <div className="mb-4">
        <span className="label-trust block mb-1">Distribution Simulation</span>
        {distribution && (
          <div className="flex flex-wrap items-baseline gap-2">
            <span className="font-serif text-sm text-foreground">
              {distribution.beneficiary_name || 'Beneficiary'}
            </span>
            <span className="font-mono text-xs text-muted-foreground">
              {typeof distribution.amount === 'number'
                ? `$${distribution.amount.toLocaleString()}`
                : distribution.amount}
            </span>
            {distribution.category && (
              <span className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">
                {distribution.category}
              </span>
            )}
          </div>
        )}
      </div>

      {/* Loading */}
      {loading && (
        <div className="flex items-center justify-center py-6" data-testid="sim-loading">
          <Loader2 className="w-4 h-4 animate-spin text-muted-foreground" />
          <span className="font-mono text-xs text-muted-foreground ml-2">Running simulation…</span>
        </div>
      )}

      {/* Error */}
      {!loading && error && (
        <div className="mb-4 bg-error/5 border border-error/20 p-3 flex items-start gap-2" data-testid="sim-error">
          <AlertTriangle className="w-4 h-4 text-error flex-shrink-0 mt-0.5" />
          <p className="font-mono text-xs text-error">{error}</p>
        </div>
      )}

      {/* Two-column before/after */}
      {!loading && !error && (
        <div className="mb-4 border border-navy/10" data-testid="before-after-grid">
          <div className="grid grid-cols-2 divide-x divide-navy/10">
            {/* Before column */}
            <div className="p-3">
              <span className="label-trust block mb-2">Before</span>
              <div className="space-y-3">
                {rows.map((row) => (
                  <div key={row.label} data-testid={`before-${row.label.replace(/\s+/g, '-').toLowerCase()}`}>
                    <div className="flex items-center gap-1.5 mb-1">
                      <row.icon className="w-3 h-3 text-muted-foreground" />
                      <span className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">
                        {row.label}
                      </span>
                    </div>
                    <span className="font-mono text-sm text-foreground">
                      {row.fmt(row.before)}
                    </span>
                  </div>
                ))}
              </div>
            </div>

            {/* After column */}
            <div className="p-3 bg-navy/[0.02]">
              <span className="label-trust block mb-2">After</span>
              <div className="space-y-3">
                {rows.map((row) => {
                  const changed = JSON.stringify(row.before) !== JSON.stringify(row.after);
                  return (
                    <div key={row.label} data-testid={`after-${row.label.replace(/\s+/g, '-').toLowerCase()}`}>
                      <div className="flex items-center gap-1.5 mb-1">
                        <row.icon className="w-3 h-3 text-muted-foreground" />
                        <span className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">
                          {row.label}
                        </span>
                        {changed && (
                          <ArrowRight className="w-3 h-3 text-gold" />
                        )}
                      </div>
                      <span
                        className={cn(
                          'font-mono text-sm',
                          changed ? 'text-gold font-medium' : 'text-foreground'
                        )}
                      >
                        {row.fmt(row.after)}
                      </span>
                    </div>
                  );
                })}
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Actions */}
      {!loading && (
        <div className="flex flex-wrap items-center gap-2 pt-3 border-t border-navy/10 btn-group-mobile">
          <button
            onClick={onCancel}
            disabled={recording}
            className="inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-mono uppercase tracking-wider bg-navy/5 text-navy border border-navy/20 hover:bg-navy/10 transition-colors min-h-[40px] flex-1 min-w-[100px]"
            data-testid="sim-cancel-btn"
          >
            <ArrowRight className="w-3.5 h-3.5 rotate-180" />
            Back
          </button>
          <button
            onClick={handleRecord}
            disabled={recording || !!error}
            className="inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-mono uppercase tracking-wider bg-navy text-white border border-navy hover:bg-navy/90 transition-colors min-h-[40px] flex-1 min-w-[100px] disabled:opacity-50"
            data-testid="sim-record-btn"
          >
            {recording ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin" />
            ) : (
              <Save className="w-3.5 h-3.5" />
            )}
            {recording ? 'Recording…' : 'Record Distribution'}
          </button>
        </div>
      )}
    </div>
  );
}
