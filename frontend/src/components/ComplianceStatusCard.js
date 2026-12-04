import React from 'react';
import { Shield, AlertTriangle } from 'lucide-react';
import { cn } from '@/lib/utils';

const MISSING_RE = /not on file|none recorded|none scheduled|unknown|missing|not set|not found/i;

/**
 * Parse bullet-point lines into structured items.
 * Expects lines like: "• Label: **Value** rest…"
 */
function parseBulletItems(content) {
  if (!content) return [];
  const items = [];
  const lines = content.split('\n');
  for (const raw of lines) {
    const line = raw.trim();
    const match = line.match(/^•\s*(.+?)\s*:\s*(.+)$/);
    if (match) {
      const label = match[1].trim();
      let value = match[2].trim();
      // Strip markdown bold wrappers
      value = value.replace(/\*\*/g, '');
      const isMissing = MISSING_RE.test(value);
      items.push({ label, value, isMissing });
    }
  }
  return items;
}

/**
 * ComplianceStatusCard — renders a structured compliance-status card
 * with honest missing-data states.
 */
export default function ComplianceStatusCard({ content }) {
  const items = parseBulletItems(content);

  return (
    <div className="card-trust my-3 p-4" data-testid="compliance-status-card">
      <div className="flex items-center gap-2 mb-3">
        <Shield className="w-4 h-4 text-muted-foreground" />
        <span className="label-trust">Compliance Status</span>
      </div>
      {items.length === 0 ? (
        <p className="text-xs text-muted-foreground italic">No structured data available.</p>
      ) : (
        <div className="space-y-0.5">
          {items.map((item, i) => (
            <div
              key={i}
              className={cn(
                'flex items-start justify-between gap-2 py-1.5 border-b border-border/30 last:border-0',
                item.isMissing && 'bg-muted/30 -mx-2 px-2'
              )}
              data-testid={item.isMissing ? 'missing-item' : 'data-item'}
            >
              <span className="text-sm text-muted-foreground flex-shrink-0">{item.label}</span>
              <div className="flex items-center gap-1.5 text-right">
                <span
                  className={cn(
                    'text-sm font-medium',
                    item.isMissing ? 'text-muted-foreground' : 'text-foreground'
                  )}
                >
                  {item.value}
                </span>
                {item.isMissing && (
                  <AlertTriangle className="w-3 h-3 text-warning flex-shrink-0" />
                )}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
