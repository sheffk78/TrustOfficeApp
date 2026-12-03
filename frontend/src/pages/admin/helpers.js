// Shared helpers for AdminPage sub-components

export function formatLastActive(lastLogin) {
  if (!lastLogin) return '—';
  const now = new Date();
  const date = new Date(lastLogin);
  const diffMs = now - date;
  const diffDays = Math.floor(diffMs / (1000 * 60 * 60 * 24));
  if (diffDays === 0) {
    const diffHours = Math.floor(diffMs / (1000 * 60 * 60));
    if (diffHours === 0) {
      const diffMinutes = Math.floor(diffMs / (1000 * 60));
      if (diffMinutes === 0) return 'Just now';
      return `${diffMinutes} min ago`;
    }
    if (diffHours === 1) return '1 hour ago';
    return `${diffHours} hours ago`;
  }
  if (diffDays === 1) return 'Yesterday';
  if (diffDays < 30) return `${diffDays} days ago`;
  return date.toLocaleDateString();
}

export function formatDate(dateStr) {
  if (!dateStr) return '—';
  const d = new Date(dateStr);
  if (isNaN(d.getTime())) return '—';
  return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
}

const STATUS_STYLES = {
  active: 'bg-success/10 text-success',
  trialing: 'bg-gold/20 text-gold dark:bg-gold/30 dark:text-gold',
  expired: 'bg-red-100 text-red-800 dark:bg-red-900/30 dark:text-red-400',
  canceled: 'bg-gray-100 text-gray-800 dark:bg-gray-900/30 dark:text-gray-400',
  none: 'bg-yellow-100 text-yellow-800 dark:bg-yellow-900/30 dark:text-yellow-400',
};

export function getStatusBadgeClass(status) {
  return STATUS_STYLES[status] || STATUS_STYLES.none;
}

export function getLeadStageBadgeClass(stage) {
  switch (stage) {
    case 'new': return 'bg-blue-100 text-blue-800';
    case 'engaged': return 'bg-purple-100 text-purple-800';
    case 'warm': return 'bg-warning/10 text-warning';
    case 'converted': return 'bg-success/10 text-success';
    default: return 'bg-gray-100 text-gray-800';
  }
}

export function getScoreColorClass(score) {
  if (score >= 70) return 'bg-success';
  if (score >= 40) return 'bg-warning';
  return 'bg-rust';
}

export function getRatioColorClass(ratio) {
  if (ratio >= 0.7) return 'bg-success';
  if (ratio >= 0.4) return 'bg-warning';
  return 'bg-rust';
}

export function formatStageLabel(stage) {
  return stage.replace('_', ' ').replace(/\b\w/g, l => l.toUpperCase());
}

export const REVENUE_PRESETS = [
  { key: 'today', label: 'Today' },
  { key: 'this_week', label: 'This Week' },
  { key: 'this_month', label: 'This Month' },
  { key: 'last_30_days', label: 'Last 30 Days' },
  { key: 'last_90_days', label: 'Last 90 Days' },
  { key: 'all_time', label: 'All Time' },
];

export const LEAD_STAGE_FILTERS = [
  { key: 'all', label: 'All' },
  { key: 'booked_call', label: '📞 Booked Call' },
  { key: 'new', label: 'New' },
  { key: 'engaged', label: 'Engaged' },
  { key: 'warm', label: 'Warm' },
  { key: 'converted', label: 'Converted' },
  { key: 'lost', label: 'Lost' },
];

// Source label helper for customer acquisition display. Maps stored source
// tokens (WingPoint referral, friend referral, UTM source, direct) to readable labels.
const SOURCE_LABELS = {
  wingpoint_referral: 'WingPoint referral',
  friend_referral: 'Friend referral',
  referral: 'Referral',
  'trustee-101': 'Trustee 101',
  facebook: 'Facebook ad',
  'facebook-lead-ad': 'Facebook ad',
  google: 'Google',
  organic: 'Organic search',
  email: 'Email',
  direct: 'Direct',
  manual: 'Manual',
};

export function formatSourceLabel(source) {
  if (!source) return null;
  const found = SOURCE_LABELS[source] || SOURCE_LABELS[source.toLowerCase()];
  if (found) return found;
  // Heuristic fallback: humanize snake/kebab case
  return source.replace(/[-_]+/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
}

export const LEAD_STAGES = ['new', 'engaged', 'warm', 'converted', 'lost'];

// Map lead capture source → short resource word shown in the table's Next Action column.
const RESOURCE_WORDS = [
  { topic: '101', re: /101|trustee-101/i },
  { topic: 'webinar', re: /webinar/i },
  { topic: 'PDF', re: /pdf|kit|guide|template|checklist/i },
  { topic: 'blog', re: /blog|article|subscribe/i },
  { topic: 'call', re: /booked-call|call/i },
  { topic: 'facebook', re: /facebook|fb/i },
  { topic: 'manual', re: /manual|direct/i },
];

// Return a short noun describing which marketing resource the lead interacted with.
export function getResourceWord(source) {
  if (!source) return null;
  const s = source.toLowerCase();
  for (const { topic, re } of RESOURCE_WORDS) {
    if (re.test(s)) return topic;
  }
  return null;
}

// Show/no-show shorthand for the Next Action / detail view.
export function formatCallOutcome(outcome) {
  if (outcome === 'show') return { label: 'Showed', cls: 'bg-success/10 text-success' };
  if (outcome === 'no_show') return { label: 'No-show', cls: 'bg-error/10 text-error' };
  return { label: 'Pending', cls: 'bg-gold/10 text-gold' };
}

export const FUNNEL_STAGES = [
  { key: 'new', label: 'New', color: 'bg-blue-500' },
  { key: 'engaged', label: 'Engaged', color: 'bg-purple-500' },
  { key: 'warm', label: 'Warm', color: 'bg-warning' },
  { key: 'converted', label: 'Converted', color: 'bg-success' },
  { key: 'lost', label: 'Lost', color: 'bg-error' },
];

// LinkedIn lookup for sales outreach (Marty Jensen, 2026-11-30): TrustOffice leads
// almost never have a stored linkedin_url, so this builds a prefilled people-search
// URL from what we DO store. Human-click only — no LinkedIn automation (UA §8.2).
// 2026-12-02 null-safety (linkedin crash alert b4326b59): selectedLead can be
// null during dialog close/refetch races — never deref a null lead here.
export function getLinkedInSearchUrl(lead) {
  if (!lead) return '';
  if (lead.linkedin_url) return lead.linkedin_url;
  const parts = [lead.name, lead.job_title, lead.city].filter(Boolean).join(' ').trim();
  if (!parts) return null;
  return `https://www.linkedin.com/search/results/people/?keywords=${encodeURIComponent(parts)}`;
}
