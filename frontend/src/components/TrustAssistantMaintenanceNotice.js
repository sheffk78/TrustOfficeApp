import React from 'react';
import { Bot } from 'lucide-react';
import { TA_FALLBACK_MESSAGE, TA_FALLBACK_BYLINE } from '@/utils/taMaintenance';

/**
 * TrustAssistantMaintenanceNotice -- the shared "under maintenance" block.
 *
 * Rendered in place of every Trust Assistant chat surface (FAB popover,
 * chat input area) while GET /api/config/public reports
 * trust_assistant.maintenance === true. Matches the existing design
 * language: serif headline copy, mono microcopy, navy/gold neutrals with
 * dark-mode remaps (no hard-coded hex, per ui-consistency-scan).
 */
const TrustAssistantMaintenanceNotice = ({ message, className = '' }) => (
  <div
    className={`rounded-lg border border-navy/10 bg-navy/5 p-4 text-center dark:border-white/10 dark:bg-white/5 ${className}`}
    data-testid="ta-maintenance-notice"
    role="status"
  >
    <div className="flex items-center justify-center gap-2 mb-2">
      <Bot className="w-4 h-4 text-muted-foreground" />
      <span className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">
        Under maintenance
      </span>
    </div>
    <p className="font-serif text-sm text-navy dark:text-white leading-relaxed">
      {message || TA_FALLBACK_MESSAGE}
    </p>
    <p className="font-mono text-[10px] text-muted-foreground/70 mt-2">{TA_FALLBACK_BYLINE}</p>
  </div>
);

export default TrustAssistantMaintenanceNotice;
