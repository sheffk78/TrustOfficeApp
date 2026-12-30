import { useState, useEffect } from 'react';
import { useNavigate, useLocation } from 'react-router-dom';
import { useAuth } from '@/context/AuthContext';
import { Sidebar } from '@/components/Sidebar';
import { MobileBottomNav } from '@/components/MobileBottomNav';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Textarea } from '@/components/ui/textarea';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogTrigger, DialogFooter, DialogDescription } from '@/components/ui/dialog';
import { toast } from 'sonner';
import { showError } from '../utils/errors';
import { fetchWithAuth } from '@/utils/api';
import { validateTrustCreateForm, validateTrustUpdateForm } from '@/utils/formGuards';
import useTrustScopedRequest from '@/hooks/useTrustScopedRequest';
import PageHeader from '@/components/PageHeader';
import Spinner from '@/components/Spinner';
import EmailArchiveCard from '@/components/EmailArchiveCard';
import { 
  User,
  Building2,
  Bell,
  Trash2,
  Save,
  CreditCard,
  Download,
  FileText,
  ChevronRight,
  HeartHandshake,
  Mail,
  Clock,
  CheckCircle2,
  AlertCircle,
  MessageSquare,
  ExternalLink,
  Database,
  RefreshCw,
  Sparkles,
  Plus,
  Gift,
  Users,
  Copy,
  Check,
  DollarSign,
  Shield,
  Lock,
  Unlock,
  FileCheck
} from 'lucide-react';
import { Switch } from '@/components/ui/switch';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { TRUST_PROTECTOR_POWERS } from './trustProtectorPowers';
import { formatEIN } from '@/utils/formatters';
import { useLegalFacts } from '@/hooks/useLegalFacts';
import DevicesSessionsCard from '@/components/DevicesSessionsCard';
import AgentTokensCard from '@/components/AgentTokensCard';
import TwoFactorCard from '@/components/TwoFactorCard';
import KeyCustodySuggestionCard from '@/components/KeyCustodySuggestionCard';

const API_BASE = process.env.REACT_APP_BACKEND_URL || 'https://api.trustoffice.app';

// EinConflictBanner — surfaces a document-extracted EIN that differs from the
// value entered for this trust (Jeff 2026-12-09: CP575 letters / trust docs
// can supply or correct the EIN). Confirm applies the extracted EIN to the
// trust and confirms the legal fact; Dismiss rejects the suggestion.
function EinConflictBanner({ trustId, currentEin, onApplied }) {
  const { data: legalFacts, confirmFact, rejectFact } = useLegalFacts(trustId);
  // Stale-response guard: this banner stays mounted across a trust switch. If
  // the user confirms A's EIN and switches to B before the PUT resolves, the
  // late response would otherwise call onApplied(A's EIN), painting it into
  // B's form and B's selectedTrust — a record-integrity failure. (P2a.)
  const beginRequest = useTrustScopedRequest(trustId);
  const einFact = legalFacts?.facts?.find(f => f.field_key === 'ein' && f.status === 'suggested');
  if (!einFact) return null;
  const suggested = formatEIN(einFact.suggested_value || '');
  const current = formatEIN(currentEin || '');
  if (!suggested || suggested.replace(/-/g, '') === current.replace(/-/g, '')) return null;

  const handleConfirm = async () => {
    const isCurrent = beginRequest('apply-ein');
    try {
      const resp = await fetchWithAuth(`/trusts/${trustId}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ein: suggested }),
      });
      if (!isCurrent()) return;
      if (resp.ok) {
        const updated = await resp.json();
        const accepted = updated.ein || suggested;
        await confirmFact('ein');
        // A mutation that the server accepted must report success even if the
        // user switched trusts mid-flight — otherwise a real write looks like
        // it silently did nothing. Only the view update is trust-scoped, so
        // onApplied is the one thing still gated.
        toast.success('EIN updated from document');
        if (isCurrent()) onApplied?.(accepted);
      } else {
        const errBody = await resp.json().catch(() => ({}));
        if (!isCurrent()) return;
        showError(toast, new Error(errBody.detail || `Update failed (${resp.status})`), { operation: 'update', page: 'Settings' });
      }
    } catch (error) {
      if (!isCurrent()) return;
      showError(toast, error, { operation: 'update', page: 'Settings' });
    }
  };

  const handleDismiss = async () => {
    try {
      await rejectFact('ein');
      toast.info('Suggestion dismissed');
    } catch (error) {
      showError(toast, error, { operation: 'update', page: 'Settings' });
    }
  };

  return (
    <div className="mb-2 p-2.5 bg-amber-50 border border-amber-200 text-amber-900 text-sm flex items-center justify-between gap-2" data-testid="ein-conflict-banner">
      <div className="flex-1">
        <p className="font-medium">Document shows different EIN</p>
        <p className="text-xs text-amber-800">
          A document shows EIN <span className="font-mono font-semibold">{suggested}</span>{' '}
          which differs from the entered EIN{' '}
          <span className="font-mono font-semibold">{current}</span>.
        </p>
      </div>
      <div className="flex gap-2 shrink-0">
        <Button
          size="sm"
          variant="outline"
          className="text-xs h-8 border-amber-300 hover:bg-amber-100"
          onClick={handleConfirm}
        >
          Confirm
        </Button>
        <Button
          size="sm"
          variant="ghost"
          className="text-xs h-8 text-muted-foreground hover:text-navy"
          onClick={handleDismiss}
        >
          Dismiss
        </Button>
      </div>
    </div>
  );
}

// Trust protector powers — single source of truth is backend/data/trust_protector_powers.json.
// This constant is AUTO-GENERATED by backend/scripts/generate_trust_protector_powers.py.

export default function SettingsPage() {

  const navigate = useNavigate();
  const location = useLocation();
  const { user, setUser, selectedTrust, setSelectedTrust, switchActiveTrust, loadTrusts, isReadOnly } = useAuth();
  const rolePage = location.pathname === '/trust-roles';
  const [loading, setLoading] = useState(false);
  const [exportLoading, setExportLoading] = useState(null);
  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false);
  const [editingProfile, setEditingProfile] = useState(false);
  const [profileName, setProfileName] = useState(user?.name || '');
  const [notificationPrefs, setNotificationPrefs] = useState({
    minutes_created: true,
    distribution_created: true,
    distribution_approved: true,
    task_reminders: true,
    task_overdue: true,
    subscription_updates: true,
    weekly_digest: false
  });
  const [notificationLoading, setNotificationLoading] = useState(false);
  const [userPrefs, setUserPrefs] = useState({ hide_watermark: false, admin_access_locked: false, show_demo_trusts: false });
  const [userPrefsLoading, setUserPrefsLoading] = useState(false);
  
  // Demo data management state
  const [demoStatus, setDemoStatus] = useState(null);
  const [demoLoading, setDemoLoading] = useState(false);
  const [deleteDemoDialogOpen, setDeleteDemoDialogOpen] = useState(false);
  
  // Create trust modal state
  const [createTrustOpen, setCreateTrustOpen] = useState(false);
  const [newTrustData, setNewTrustData] = useState({
    name: '',
    trust_type: 'revocable_living',
    jurisdiction: '',
    role: 'Trustee',
    start_date: '',
    trustees: [''],
    authority_clause: '',
    ein: '',
    state_code: '',
    tax_year_end_month: '',
    tax_year_end_day: '',
    is_fiscal_year: false
  });
  const [createTrustLoading, setCreateTrustLoading] = useState(false);
  
  // Referral state
  const [referralData, setReferralData] = useState(null);
  const [referralStats, setReferralStats] = useState(null);
  const [referralLoading, setReferralLoading] = useState(false);
  const [linkCopied, setLinkCopied] = useState(false);
  
  const [trustData, setTrustData] = useState({
    name: selectedTrust?.name || '',
    role: selectedTrust?.role || 'Trustee',
    review_cadence: selectedTrust?.review_cadence || 'quarterly',
    description: selectedTrust?.description || '',
    benevolence_enabled: selectedTrust?.benevolence_enabled || false,
    tax_status: selectedTrust?.tax_status || 'private',
    benevolence_mission: selectedTrust?.benevolence_mission || '',
    determination_letter_date: selectedTrust?.determination_letter_date || '',
    ein: selectedTrust?.ein || '',
    state_code: selectedTrust?.state_code || '',
    start_date: selectedTrust?.start_date || '',
    tax_year_end_month: selectedTrust?.tax_year_end_month?.toString() || '',
    tax_year_end_day: selectedTrust?.tax_year_end_day?.toString() || '',
    is_fiscal_year: selectedTrust?.is_fiscal_year || false,
    trustees: selectedTrust?.trustees || '',
    successor_trustee_name: selectedTrust?.successor_trustee_name || '',
    successor_trustee_email: selectedTrust?.successor_trustee_email || '',
    successor_trustee_phone: selectedTrust?.successor_trustee_phone || '',
    successor_trustee_relationship: selectedTrust?.successor_trustee_relationship || '',
    successor_trustee_notes: selectedTrust?.successor_trustee_notes || '',
    secondary_successor_trustee_name: selectedTrust?.secondary_successor_trustee_name || '',
    secondary_successor_trustee_email: selectedTrust?.secondary_successor_trustee_email || '',
    secondary_successor_trustee_phone: selectedTrust?.secondary_successor_trustee_phone || '',
    secondary_successor_trustee_relationship: selectedTrust?.secondary_successor_trustee_relationship || '',
    trust_protector_name: selectedTrust?.trust_protector_name || '',
    trust_protector_email: selectedTrust?.trust_protector_email || '',
    trust_protector_phone: selectedTrust?.trust_protector_phone || '',
    trust_protector_relationship: selectedTrust?.trust_protector_relationship || '',
    trust_protector_powers: selectedTrust?.trust_protector_powers || [],
    trust_protector_status: selectedTrust?.trust_protector_status || '',
    grantor_name: selectedTrust?.grantor_name || '',
    attorney_name: selectedTrust?.attorney_name || '',
    attorney_phone: selectedTrust?.attorney_phone || '',
    attorney_email: selectedTrust?.attorney_email || '',
    cpa_name: selectedTrust?.cpa_name || '',
    cpa_phone: selectedTrust?.cpa_phone || '',
    cpa_email: selectedTrust?.cpa_email || '',
    financial_advisor_name: selectedTrust?.financial_advisor_name || '',
    financial_advisor_phone: selectedTrust?.financial_advisor_phone || '',
    financial_advisor_email: selectedTrust?.financial_advisor_email || '',
    successor_instructions: selectedTrust?.successor_instructions || '',
    document_location: selectedTrust?.document_location || '',
    minutes_slug: selectedTrust?.minutes_slug || '',
    minutes_email_enabled: selectedTrust?.minutes_email_enabled || false,
  });

  // Settings tab state (Fix 15: split single scroll wall into 4 tabs)
  const [settingsTab, setSettingsTab] = useState(rolePage ? 'people' : 'profile');

  useEffect(() => {
    setSettingsTab(location.pathname === '/trust-roles' ? 'people' : 'profile');
  }, [location.pathname]);

  // Keep the canonical Trust Roles route focused on the roles surface.
  useEffect(() => {
    if (rolePage && settingsTab !== 'people') setSettingsTab('people');
  }, [rolePage, settingsTab]);

  // Preserve old dashboard/deep links while keeping Trust Roles canonical.
  useEffect(() => {
    const legacyRoleHash = ['successor-trustee', 'trust-protector', 'successor-instructions', 'key-contacts'];
    const hash = location.hash.slice(1);
    if (!rolePage && legacyRoleHash.includes(hash)) {
      navigate(`/trust-roles#${hash}`, { replace: true });
    }
  }, [location.hash, navigate, rolePage]);

  // Hash anchor → tab mapping for deep links from dashboard
  const hashToTab = {
    'formation-date': 'profile', 'ein': 'profile', 'grantor': 'profile',
    'successor-trustee': 'people', 'key-contacts': 'people', 'successor-instructions': 'people',
    'trust-protector': 'people',
    'governance': 'compliance',
    'notifications': 'account', 'billing': 'account',
  };

  // Trustees array state (Fix 12: replace comma-separated string with array)
  // Handles both string (legacy) and array (new) formats from the API
  const [trustees, setTrustees] = useState(() => {
    const raw = selectedTrust?.trustees;
    if (Array.isArray(raw)) return raw.length > 0 ? raw : [''];
    if (typeof raw === 'string' && raw.trim()) return raw.split(',').map(t => t.trim()).filter(Boolean);
    return [''];
  });

  const addTrustee = () => setTrustees(prev => [...prev, '']);
  const updateTrustee = (index, value) => setTrustees(prev => prev.map((t, i) => i === index ? value : t));
  const removeTrustee = (index) => setTrustees(prev => prev.filter((_, i) => i !== index));

  const addNewTrustee = () => setNewTrustData(prev => ({ ...prev, trustees: [...prev.trustees, ''] }));
  const updateNewTrustee = (index, value) => setNewTrustData(prev => ({ ...prev, trustees: prev.trustees.map((t, i) => i === index ? value : t) }));
  const removeNewTrustee = (index) => setNewTrustData(prev => ({ ...prev, trustees: prev.trustees.filter((_, i) => i !== index) }));

  // Governance: Spending Threshold state (synced from selectedTrust.governance_settings)
  const GOVERNANCE_CLASSIFICATIONS = [
    'Distribution', 'Compensation', 'Inter-Entity Transfer',
    'Operational Expense', 'Capital Contribution', 'Tax Payment', 'Other'
  ];
  const CLASSIFICATION_DESCRIPTIONS = {
    'Distribution': 'Funds distributed to beneficiaries',
    'Compensation': 'Payments to trustees for services',
    'Inter-Entity Transfer': 'Transfers between trust entities',
    'Operational Expense': 'Day-to-day trust operating costs',
    'Capital Contribution': 'Adding capital to trust investments',
    'Tax Payment': 'Tax payments made by the trust',
    'Other': 'Any other transaction type'
  };
  const [spendingThreshold, setSpendingThreshold] = useState(() => {
    const st = selectedTrust?.governance_settings?.spending_threshold;
    return {
      amount: st?.amount ?? '',
      requires_minutes: st?.requires_minutes ?? false,
      scope_classifications: st?.scope_classifications || ['Operational Expense', 'Other'],
    };
  });
  // Show the threshold amount with thousands separators (e.g. "10,000").
  // Kept as raw number in state; formatted only while the field isn't focused.
  const [thresholdFocused, setThresholdFocused] = useState(false);
  const [thresholdRaw, setThresholdRaw] = useState(null);
  const thresholdDisplayValue = thresholdFocused
    ? (thresholdRaw !== null ? thresholdRaw : (spendingThreshold.amount === '' || spendingThreshold.amount == null ? '' : String(spendingThreshold.amount)))
    : (spendingThreshold.amount === '' || spendingThreshold.amount == null ? '' : spendingThreshold.amount.toLocaleString('en-US'));

  const updateSpendingThreshold = (field, value) => {
    setSpendingThreshold(prev => ({ ...prev, [field]: value }));
  };

  const toggleScopeClassification = (cls) => {
    setSpendingThreshold(prev => {
      const current = prev.scope_classifications || [];
      const next = current.includes(cls)
        ? current.filter(c => c !== cls)
        : [...current, cls];
      return { ...prev, scope_classifications: next };
    });
  };

  // Scroll to section from dashboard hash (e.g., /settings#ein, /settings#formation-date)
  // Also switches to the correct tab (Fix 15)
  useEffect(() => {
    if (location.hash) {
      const targetId = location.hash.slice(1); // remove '#'
      // Switch to the right tab if the hash maps to one
      if (hashToTab[targetId]) {
        setSettingsTab(hashToTab[targetId]);
      }
      // Map hash to the data-section attribute on the wrapper div
      // (slight delay so the tab content has time to render)
      setTimeout(() => {
        const el = document.querySelector(`[data-section="${targetId}"]`);
        if (el) {
          el.scrollIntoView({ behavior: 'smooth', block: 'center' });
          el.classList.add('ring-2', 'ring-navy/30');
          setTimeout(() => el.classList.remove('ring-2', 'ring-navy/30'), 3000);
        }
      }, 350);
    }
  }, [location.hash]);

  // Re-sync trustData when selectedTrust changes (e.g., after initial load)
  useEffect(() => {
    if (selectedTrust) {
      // Auto-populate trustees from the account creator's name if not set
      let trusteesStr = selectedTrust.trustees || '';
      if (!trusteesStr && user?.name) {
        trusteesStr = user.name;
      }
      // Initialize trustees array state (Fix 12: array-based, not comma-split)
      const rawTrustees = selectedTrust.trustees;
      if (Array.isArray(rawTrustees)) {
        setTrustees(rawTrustees.length > 0 ? rawTrustees : (user?.name ? [user.name] : ['']));
      } else if (typeof rawTrustees === 'string' && rawTrustees.trim()) {
        setTrustees(rawTrustees.split(',').map(t => t.trim()).filter(Boolean));
      } else if (user?.name) {
        setTrustees([user.name]);
      } else {
        setTrustees(['']);
      }
      setTrustData({
        name: selectedTrust.name || '',
        role: selectedTrust.role || 'Trustee',
        review_cadence: selectedTrust.review_cadence || 'quarterly',
        description: selectedTrust.description || '',
        benevolence_enabled: selectedTrust.benevolence_enabled || false,
        tax_status: selectedTrust.tax_status || 'private',
        benevolence_mission: selectedTrust.benevolence_mission || '',
        determination_letter_date: selectedTrust.determination_letter_date || '',
        ein: selectedTrust.ein || '',
        state_code: selectedTrust.state_code || '',
        start_date: selectedTrust.start_date || '',
        tax_year_end_month: selectedTrust.tax_year_end_month?.toString() || '',
        tax_year_end_day: selectedTrust.tax_year_end_day?.toString() || '',
        is_fiscal_year: selectedTrust.is_fiscal_year || false,
        trustees: trusteesStr,
        successor_trustee_name: selectedTrust.successor_trustee_name || '',
        successor_trustee_email: selectedTrust.successor_trustee_email || '',
        successor_trustee_phone: selectedTrust.successor_trustee_phone || '',
        successor_trustee_relationship: selectedTrust.successor_trustee_relationship || '',
        successor_trustee_notes: selectedTrust.successor_trustee_notes || '',
        secondary_successor_trustee_name: selectedTrust.secondary_successor_trustee_name || '',
        secondary_successor_trustee_email: selectedTrust.secondary_successor_trustee_email || '',
        secondary_successor_trustee_phone: selectedTrust.secondary_successor_trustee_phone || '',
        secondary_successor_trustee_relationship: selectedTrust.secondary_successor_trustee_relationship || '',
        trust_protector_name: selectedTrust.trust_protector_name || '',
        trust_protector_email: selectedTrust.trust_protector_email || '',
        trust_protector_phone: selectedTrust.trust_protector_phone || '',
        trust_protector_relationship: selectedTrust.trust_protector_relationship || '',
        trust_protector_powers: selectedTrust.trust_protector_powers || [],
        trust_protector_status: selectedTrust.trust_protector_status || '',
        grantor_name: selectedTrust.grantor_name || '',
        attorney_name: selectedTrust.attorney_name || '',
        attorney_phone: selectedTrust.attorney_phone || '',
        attorney_email: selectedTrust.attorney_email || '',
        cpa_name: selectedTrust.cpa_name || '',
        cpa_phone: selectedTrust.cpa_phone || '',
        cpa_email: selectedTrust.cpa_email || '',
        financial_advisor_name: selectedTrust.financial_advisor_name || '',
        financial_advisor_phone: selectedTrust.financial_advisor_phone || '',
        financial_advisor_email: selectedTrust.financial_advisor_email || '',
        successor_instructions: selectedTrust.successor_instructions || '',
        document_location: selectedTrust.document_location || '',
      });
      // Sync spending threshold from trust governance_settings
      const st = selectedTrust.governance_settings?.spending_threshold;
      setSpendingThreshold({
        amount: st?.amount ?? '',
        requires_minutes: st?.requires_minutes ?? false,
        scope_classifications: st?.scope_classifications || ['Operational Expense', 'Other'],
      });
    }
  }, [selectedTrust?.trust_id, user?.name]);

  // Load notification preferences on mount
  useEffect(() => {
    loadNotificationPreferences();
    loadUserPreferences();
    loadDemoStatus();
    loadReferralData();
  }, []);

  const loadReferralData = async () => {
    setReferralLoading(true);
    try {
      // Load referral code and stats in parallel
      const [codeRes, statsRes] = await Promise.all([
        fetchWithAuth('/referrals/my-code'),
        fetchWithAuth('/referrals/stats')
      ]);
      
      if (codeRes.ok) {
        const codeData = await codeRes.json();
        setReferralData(codeData);
      }
      
      if (statsRes.ok) {
        const statsData = await statsRes.json();
        setReferralStats(statsData);
      }
    } catch (error) {
      console.error('Failed to load referral data:', error);
    } finally {
      setReferralLoading(false);
    }
  };

  const copyReferralLink = async () => {
    if (!referralData?.referral_link) return;
    
    try {
      await navigator.clipboard.writeText(referralData.referral_link);
      setLinkCopied(true);
      toast.success('Referral link copied!', {
        description: 'Share this link with friends to earn rewards.'
      });
      setTimeout(() => setLinkCopied(false), 3000);
    } catch (error) {
      showError(toast, error, { operation: 'copy', page: 'Settings' });
    }
  };

  const loadDemoStatus = async () => {
    try {
      const response = await fetchWithAuth('/demo/status');
      if (response.ok) {
        const data = await response.json();
        setDemoStatus(data);
      }
    } catch (error) {
      console.error('Failed to load demo status:', error);
    }
  };

  const handleSeedDemoData = async () => {
    setDemoLoading(true);
    try {
      const response = await fetchWithAuth('/demo/seed', { method: 'POST' });
      if (response.ok) {
        const data = await response.json();
        if (data.seeded) {
          toast.success('Demo data created successfully!', {
            description: 'Your account now has sample trusts and data to explore all features.'
          });
          await loadDemoStatus();
          await loadTrusts();
          // Reload the page to show new data
          window.location.reload();
        } else {
          toast.info('You already have data', {
            description: 'Delete existing data first to seed demo data.'
          });
        }
      } else {
        const error = await response.json().catch(() => ({}));
        showError(toast, new Error(error.detail || 'Failed to seed demo data'), { operation: 'seed', page: 'Settings' });
      }
    } catch (error) {
      showError(toast, error, { operation: 'seed', page: 'Settings' });
    } finally {
      setDemoLoading(false);
    }
  };

  const handleDeleteDemoData = async () => {
    setDemoLoading(true);
    try {
      const response = await fetchWithAuth('/demo/data', { method: 'DELETE' });
      if (response.ok) {
        const data = await response.json();
        toast.success('All data deleted', {
          description: `Removed ${data.deleted_counts?.trusts || 0} trusts and associated records.`
        });
        setDeleteDemoDialogOpen(false);
        await loadDemoStatus();
        await loadTrusts();
        setSelectedTrust(null);
      } else {
        const error = await response.json().catch(() => ({}));
        showError(toast, new Error(error.detail || 'Failed to delete data'), { operation: 'delete', page: 'Settings' });
      }
    } catch (error) {
      showError(toast, error, { operation: 'delete', page: 'Settings' });
    } finally {
      setDemoLoading(false);
    }
  };

  const loadNotificationPreferences = async () => {
    try {
      const response = await fetchWithAuth('/notifications/preferences');
      if (response.ok) {
        const data = await response.json();
        setNotificationPrefs(data);
      }
    } catch (error) {
      console.error('Failed to load notification preferences:', error);
    }
  };

  const loadUserPreferences = async () => {
    try {
      const response = await fetchWithAuth('/user/preferences');
      if (response.ok) {
        const data = await response.json();
        setUserPrefs(data);
      }
    } catch (error) {
      console.error('Failed to load user preferences:', error);
    }
  };

  const handleWatermarkToggle = async (checked) => {
    try {
      setUserPrefsLoading(true);
      const response = await fetchWithAuth('/user/preferences', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ hide_watermark: checked })
      });
      
      if (response.ok) {
        setUserPrefs({ ...userPrefs, hide_watermark: checked });
        toast.success(checked ? 'Watermark hidden' : 'Watermark enabled');
      } else {
        const errBody = await response.json().catch(() => ({}));
        showError(toast, errBody || { detail: `Update failed (${response.status})` }, { operation: 'update', page: 'Settings' });
      }
    } catch (error) {
      showError(toast, error, { operation: 'update', page: 'Settings' });
    } finally {
      setUserPrefsLoading(false);
    }
  };

  // Show-demo-trusts toggle (TO-F14, 2026-09-19): re-reveals demo trusts for
  // accounts that hold BOTH real and demo data. Persists in user_preferences.
  const handleShowDemoToggle = async (checked) => {
    try {
      setUserPrefsLoading(true);
      const response = await fetchWithAuth('/user/preferences', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ show_demo_trusts: checked })
      });

      if (response.ok) {
        setUserPrefs({ ...userPrefs, show_demo_trusts: checked });
        toast.success(checked ? 'Demo trusts visible' : 'Demo trusts hidden', {
          description: checked
            ? 'Demo data is shown alongside your real data (marked DEMO).'
            : 'Your trust selector shows only your real trusts.'
        });
        // Refresh the trust list so the sidebar selector reflects it immediately.
        if (typeof loadTrusts === 'function') await loadTrusts();
      } else {
        const errBody = await response.json().catch(() => ({}));
        showError(toast, errBody || { detail: `Update failed (${response.status})` }, { operation: 'update', page: 'Settings' });
      }
    } catch (error) {
      showError(toast, error, { operation: 'update', page: 'Settings' });
    } finally {
      setUserPrefsLoading(false);
    }
  };

  const handleAdminAccessLockToggle = async () => {
    const newValue = !userPrefs.admin_access_locked;
    try {
      setUserPrefsLoading(true);
      const response = await fetchWithAuth('/user/preferences', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ admin_access_locked: newValue })
      });

      if (response.ok) {
        setUserPrefs({ ...userPrefs, admin_access_locked: newValue });
        toast.success(newValue ? 'Admin access locked' : 'Admin access unlocked');
      } else {
        const errBody = await response.json().catch(() => ({}));
        showError(toast, errBody || { detail: `Update failed (${response.status})` }, { operation: 'update', page: 'Settings' });
      }
    } catch (error) {
      showError(toast, error, { operation: 'update', page: 'Settings' });
    } finally {
      setUserPrefsLoading(false);
    }
  };

  const handleNotificationChange = async (key, value) => {
    const newPrefs = { ...notificationPrefs, [key]: value };
    setNotificationPrefs(newPrefs);
    
    try {
      setNotificationLoading(true);
      const response = await fetchWithAuth('/notifications/preferences', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ [key]: value })
      });
      
      if (!response.ok) {
        // Revert on error — use functional updater to avoid stale closure
        setNotificationPrefs(prev => ({ ...prev, [key]: !value }));
        const errBody = await response.json().catch(() => ({}));
        showError(toast, errBody || { detail: `Update failed (${response.status})` }, { operation: 'update', page: 'Settings' });
      }
    } catch (error) {
      setNotificationPrefs(prev => ({ ...prev, [key]: !value }));
      showError(toast, error, { operation: 'update', page: 'Settings' });
    } finally {
      setNotificationLoading(false);
    }
  };

  const handleUpdateProfile = async () => {
    if (!profileName.trim()) {
      toast.error('Name cannot be empty');
      return;
    }
    
    setLoading(true);
    try {
      const response = await fetchWithAuth('/auth/profile', {
        method: 'PUT',
        body: JSON.stringify({ name: profileName.trim() })
      });
      
      if (response.ok) {
        const data = await response.json();
        setUser(prev => ({ ...prev, name: data.user.name }));
        setEditingProfile(false);
        toast.success('Profile updated');
      } else {
        const error = await response.json().catch(() => ({}));
        showError(toast, error, { operation: 'update', page: 'Settings' });
      }
    } catch (error) {
      showError(toast, error, { operation: 'update', page: 'Settings' });
    } finally {
      setLoading(false);
    }
  };

  const handleExport = async (type) => {
    setExportLoading(type);
    try {
      const token = localStorage.getItem('auth_token') || document.cookie.split('; ').find(row => row.startsWith('session_token='))?.split('=')[1];
      const trustParam = selectedTrust ? `?trust_id=${selectedTrust.trust_id}` : '';
      
      const response = await fetch(`${API_BASE}/api/export/${type}${trustParam}`, {
        headers: {
          'Authorization': `Bearer ${token}`
        },
        credentials: 'include'
      });
      
      if (response.ok) {
        const blob = await response.blob();
        const url = window.URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `${type}_export_${new Date().toISOString().split('T')[0]}.csv`;
        document.body.appendChild(a);
        a.click();
        window.URL.revokeObjectURL(url);
        document.body.removeChild(a);
        toast.success(`${type.charAt(0).toUpperCase() + type.slice(1)} exported successfully`);
      } else {
        toast.error('Export failed');
      }
    } catch (error) {
      showError(toast, error, { operation: 'export', page: 'Settings' });
    } finally {
      setExportLoading(null);
    }
  };

  const handleFullExport = async () => {
    if (!selectedTrust) {
      toast.error('Select a trust to export');
      return;
    }
    setExportLoading('full');
    try {
      const token = localStorage.getItem('auth_token') || document.cookie.split('; ').find(row => row.startsWith('session_token='))?.split('=')[1];
      const response = await fetch(`${API_BASE}/api/export?trust_id=${selectedTrust.trust_id}`, {
        headers: { 'Authorization': `Bearer ${token}` },
        credentials: 'include'
      });
      if (response.ok) {
        const blob = await response.blob();
        const url = window.URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        const trustName = (selectedTrust.name || 'Trust').replace(/[^A-Za-z0-9._ -]/g, '').replace(/\s+/g, '_');
        a.download = `TrustOffice_Export_${trustName}_${new Date().toISOString().split('T')[0]}.zip`;
        document.body.appendChild(a);
        a.click();
        window.URL.revokeObjectURL(url);
        document.body.removeChild(a);
        toast.success('Full trust export downloaded');
      } else {
        toast.error('Export failed. Please try again.');
      }
    } catch (error) {
      showError(toast, error, { operation: 'full-export', page: 'Settings' });
    } finally {
      setExportLoading(null);
    }
  };

  const handleUpdateTrust = async () => {
    if (!selectedTrust) {
      toast.error('No trust selected');
      return;
    }

    // Read-only guard: don't attempt API call if subscription is inactive
    if (isReadOnly) {
      toast.error('Subscription required', {
        description: 'Your subscription is inactive. Please subscribe to save changes.',
        action: {
          label: 'Subscribe',
          onClick: () => navigate('/settings/billing')
        }
      });
      return;
    }

    // Auto-compute is_fiscal_year from the date
    const month = Number(trustData.tax_year_end_month);
    const day = Number(trustData.tax_year_end_day);
    const computedFiscalYear = (month && day) ? !(month === 12 && day === 31) : false;

    // Pre-submit guard (TICKET-20261001-CLIENT-GUARDS): contact emails, EIN,
    // and tax month/day checked against the same rules the backend's
    // TrustCreate/TrustUpdate validators enforce — a bad value stops at the
    // form instead of returning a 422. Full rule set: utils/formGuards.
    const guardError = validateTrustUpdateForm(trustData);
    if (guardError) {
      toast.error(guardError);
      setLoading(false);
      return;
    }

    setLoading(true);
    try {
      // Merge spending threshold into governance_settings so it persists on save
      // Convert string state values to numbers/null for backend (mirrors CREATE path).
      // Without this, empty strings cause Pydantic 422 errors and numeric strings
      // may fail validation on certain fields. (TO-002 fix)
      const numericTrustData = {
        ...trustData,
        tax_year_end_month: trustData.tax_year_end_month ? parseInt(trustData.tax_year_end_month, 10) : null,
        tax_year_end_day: trustData.tax_year_end_day ? parseInt(trustData.tax_year_end_day, 10) : null,
      };
      const governance_settings = {
        ...(selectedTrust.governance_settings || {}),
        spending_threshold: {
          amount: spendingThreshold.amount === '' || spendingThreshold.amount == null || isNaN(Number(spendingThreshold.amount)) ? null : Number(spendingThreshold.amount),
          requires_minutes: spendingThreshold.requires_minutes ?? false,
          scope_classifications: spendingThreshold.scope_classifications || [],
        },
      };
      const payload = { ...numericTrustData, trustees: trustees.filter(Boolean), is_fiscal_year: computedFiscalYear, governance_settings };
      const response = await fetchWithAuth(`/trusts/${selectedTrust.trust_id}`, {
        method: 'PUT',
        body: JSON.stringify(payload)
      });

      if (!response.ok) {
        // On 401 (session expired), fetchWithAuth has already dispatched the
        // 'session-expired' event which clears the token and redirects to
        // /login. Don't show a misleading "Failed to update trust" toast on
        // top of that redirect — just bail out silently.
        if (response.status === 401) {
          return;
        }

        // Extract the real error message from the API response.
        // FastAPI validation errors come back as { detail: [{ msg }, ...] };
        // other errors use { detail: "string" } or { message: "string" }.
        const errData = await response.json().catch(() => ({}));
        let backendMessage = '';
        if (typeof errData.detail === 'string') {
          backendMessage = errData.detail;
        } else if (Array.isArray(errData.detail)) {
          // FastAPI validation error: array of { loc, msg, type }
          backendMessage = errData.detail
            .map(e => e?.msg || (typeof e === 'string' ? e : JSON.stringify(e)))
            .filter(Boolean)
            .join('; ');
        } else if (typeof errData.message === 'string') {
          backendMessage = errData.message;
        }
        throw new Error(backendMessage || 'Failed to update trust. Please try again.');
      }

      const updatedTrust = await response.json();
      // FIX 3 hardening: merge the persisted response back into the form state
      // immediately, so a stale selectedTrust or a future re-sync effect cannot
      // overwrite the just-saved values before the UI repaints.
      setTrustData(prev => ({
        ...prev,
        name: updatedTrust.name ?? prev.name,
        start_date: updatedTrust.start_date ?? prev.start_date,
        successor_trustee_name: updatedTrust.successor_trustee_name ?? prev.successor_trustee_name,
        successor_trustee_email: updatedTrust.successor_trustee_email ?? prev.successor_trustee_email,
        successor_trustee_phone: updatedTrust.successor_trustee_phone ?? prev.successor_trustee_phone,
        successor_trustee_relationship: updatedTrust.successor_trustee_relationship ?? prev.successor_trustee_relationship,
        successor_trustee_notes: updatedTrust.successor_trustee_notes ?? prev.successor_trustee_notes,
        secondary_successor_trustee_name: updatedTrust.secondary_successor_trustee_name ?? prev.secondary_successor_trustee_name,
        secondary_successor_trustee_email: updatedTrust.secondary_successor_trustee_email ?? prev.secondary_successor_trustee_email,
        secondary_successor_trustee_phone: updatedTrust.secondary_successor_trustee_phone ?? prev.secondary_successor_trustee_phone,
        secondary_successor_trustee_relationship: updatedTrust.secondary_successor_trustee_relationship ?? prev.secondary_successor_trustee_relationship,
      }));
      setSelectedTrust(updatedTrust);
      await loadTrusts();
      toast.success('Trust updated');
    } catch (error) {
      showError(toast, error, { operation: 'update_trust', page: 'Settings' });
    } finally {
      setLoading(false);
    }
  };

  const handleSendTrustProtectorNotice = async () => {
    if (!selectedTrust) return;
    if (!trustData.trust_protector_email) {
      toast.error('Add a trust protector email first');
      return;
    }
    if (trustData.trust_protector_powers.length === 0) {
      toast.error('Select at least one trust protector power');
      return;
    }
    setLoading(true);
    try {
      const response = await fetchWithAuth(`/trusts/${selectedTrust.trust_id}/trust-protector/send`, {
        method: 'POST',
      });
      if (!response.ok) {
        const err = await response.json().catch(() => ({}));
        throw new Error(err.detail || 'Failed to send appointment notice');
      }
      toast.success('Appointment notice sent to the trust protector');
    } catch (error) {
      showError(toast, error, { operation: 'send_trust_protector_notice', page: 'Settings' });
    } finally {
      setLoading(false);
    }
  };

  const handleDeleteTrust = async () => {
    if (!selectedTrust) return;

    setLoading(true);
    try {
      const response = await fetchWithAuth(`/trusts/${selectedTrust.trust_id}`, {
        method: 'DELETE'
      });

      if (!response.ok) {
        throw new Error('Failed to delete trust');
      }

      toast.success('Trust deleted');
      setDeleteDialogOpen(false);
      setSelectedTrust(null);
      await loadTrusts();
      navigate('/dashboard');
    } catch (error) {
      showError(toast, error, { operation: 'delete_trust', page: 'Settings' });
    } finally {
      setLoading(false);
    }
  };

  const handleCreateTrust = async () => {
    // Pre-submit guard (TICKET-20261001-CLIENT-GUARDS): full rule set lives in
    // utils/formGuards.validateTrustCreateForm (mirrors backend TrustCreate).
    const guardError = validateTrustCreateForm(newTrustData);
    if (guardError) {
      toast.error(guardError);
      return;
    }

    setCreateTrustLoading(true);
    try {
      // Create the trust
      const response = await fetchWithAuth('/trusts', {
        method: 'POST',
        body: JSON.stringify({
          name: newTrustData.name.trim(),
          trust_type: newTrustData.trust_type,
          jurisdiction: newTrustData.jurisdiction.trim(),
          role: newTrustData.role,
          start_date: newTrustData.start_date || null,
          trustees: newTrustData.trustees.filter(Boolean).length > 0 ? newTrustData.trustees.filter(Boolean) : null,
          authority_clause: newTrustData.authority_clause.trim() || null,
          ein: newTrustData.ein.trim() || null,
          state_code: newTrustData.state_code.trim().toUpperCase() || null,
          tax_year_end_month: newTrustData.tax_year_end_month ? parseInt(newTrustData.tax_year_end_month) : null,
          tax_year_end_day: newTrustData.tax_year_end_day ? parseInt(newTrustData.tax_year_end_day) : null,
          is_fiscal_year: newTrustData.tax_year_end_month && newTrustData.tax_year_end_day
            ? !(Number(newTrustData.tax_year_end_month) === 12 && Number(newTrustData.tax_year_end_day) === 31)
            : false
        })
      });

      if (!response.ok) {
        const error = await response.json().catch(() => ({}));
        throw new Error(error.detail || 'Failed to create trust');
      }

      const createdTrust = await response.json();
      
      // Backend auto-creates the trust entity with trustee_names synced from trust.trustees
      // No need to create a separate entity from the frontend
      
      toast.success('Trust created successfully!');
      setCreateTrustOpen(false);
      setNewTrustData({ name: '', trust_type: 'family', jurisdiction: '', role: 'Trustee', start_date: '', trustees: '', authority_clause: '', ein: '', state_code: '', tax_year_end_month: '', tax_year_end_day: '', is_fiscal_year: false });

      // P2a ordered post-creation entry (multi-trust record integrity).
      // Failure this prevents: a SECOND trust is created, but the app keeps
      // the previous trust active in one of its two trust states, so an
      // uploaded deed files under the wrong trust with no error shown.
      //
      // (1) createdTrust.trust_id received above.
      // (2)+(3) Canonical switch FIRST, then refresh. The switch writes
      //         selectedTrust + activeTrustId + both localStorage keys in ONE
      //         call; it must precede loadTrusts() because the loader
      //         reconciles against the closure's current selectedTrust.
      // (4)   Refreshing the collection re-renders every trust-scoped page
      //         effect keyed on selectedTrust, which refetches for the NEW
      //         trust. Late responses from the OLD trust are dropped by the
      //         stale-response guards.
      // (5)   Navigate to the trust-scoped dashboard — the app has no
      //         per-trust URL (one active trust, many feature pages), so the
      //         dashboard IS the new trust's own view.
      // (6)   The shell's Active Trust selector (Sidebar TrustSelector, which
      //         renders activeTrust.name) and the dashboard header (which
      //         renders selectedTrust.name) now name the SAME trust, so the
      //         user sees which trust they are in. Before P2a these could
      //         disagree — the sidebar named the new trust while every page
      //         still rendered the previous one.
      switchActiveTrust(createdTrust);
      await loadTrusts();
      navigate('/dashboard');
    } catch (error) {
      showError(toast, error, { operation: 'create_trust', page: 'Settings' });
    } finally {
      setCreateTrustLoading(false);
    }
  };

  return (
    <div className="main-layout" data-testid="settings-page">
      <Sidebar />
      <main className="main-content">
        <div className="page-container max-w-3xl">
          <Tabs value={settingsTab} onValueChange={setSettingsTab} className="mb-2">
            {!rolePage && (
              <TabsList className="inline-flex mb-6 mobile-tabs-scroll">
                <TabsTrigger value="profile">Trust Profile</TabsTrigger>
                <TabsTrigger value="compliance">Governance</TabsTrigger>
                <TabsTrigger value="account">Account &amp; Billing</TabsTrigger>
              </TabsList>
            )}
          {/* Page Header */}
          <PageHeader
            title={rolePage ? 'Trust Roles' : 'Settings'}
            subtitle={rolePage
              ? 'Keep every trustee, successor, protector, and handoff instruction in one place.'
              : 'Configure trust settings, preferences, and account details — manage notifications, security, and trust profile information'}
            actions={rolePage ? (
              <Button type="button" className="btn-secondary" onClick={() => navigate('/successor-packet')}>
                <FileText className="w-4 h-4 mr-2" />
                View Successor Packet
              </Button>
            ) : null}
            help={{
              items: [
                ...(rolePage ? [
                  { text: 'Record the current trustees, successor trustees, and trust protector' },
                  { text: 'Add the locations and instructions a successor will need' },
                  { text: 'Use the Successor Trustee Packet to print or send the handoff information' },
                ] : [
                  { text: 'Configure trust settings, preferences, and account details' },
                  { text: 'Manage notifications, security, and trust profile information' },
                  { text: 'Update your personal and billing information' },
                ]),
              ],
              taPrompt: 'Walk me through the Settings page and what I can configure',
            }}
          />
          {/* NOW-phase security package: explicit SSN-intake warning. */}
          <p className="text-xs text-muted-foreground mt-2">
            Never enter SSNs — TrustOffice does not support SSN storage. EIN fields accept the 9-digit Tax ID format (XX-XXXXXXX).
          </p>
          {rolePage && (
            <div className="flex flex-col items-end gap-2">
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="text-xs text-muted-foreground hover:text-navy underline underline-offset-2"
                onClick={() => navigate('/authority')}
              >
                View recorded trustee powers (Legal Powers page)
              </Button>
            </div>
          )}

          <TabsContent value="profile">
          {/* Trust Settings */}
          {selectedTrust && (
            <>
            <div className="card-trust corner-mark mb-8">
              <div className="flex items-center gap-2 mb-6">
                <Building2 className="w-5 h-5 text-navy" />
                <h2 className="font-serif text-xl text-navy">Trust Profile</h2>
              </div>

              <div className="space-y-6">
                <div>
                  <Label className="label-trust">Trust Name</Label>
                  <Input
                    value={trustData.name}
                    onChange={(e) => setTrustData({ ...trustData, name: e.target.value })}
                    className="mt-1 input-trust"
                    data-testid="settings-trust-name"
                  />
                </div>

                {/* Trustees Management - shown first, auto-populated with account creator's name */}
                <div className="p-4 border-2 border-navy/20 bg-navy/5">
                  <div className="flex items-center justify-between mb-2">
                    <div>
                      <div className="flex items-center gap-2">
                        <Users className="w-4 h-4 text-navy" />
                        <Label className="label-trust">Trustees</Label>
                      </div>
                      <p className="text-xs text-muted-foreground mt-1">
                        We auto-filled your name from your account. Update it or add co-trustees. These names appear in meeting minutes.
                      </p>
                    </div>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      onClick={addTrustee}
                    >
                      <Plus className="w-4 h-4 mr-1" />
                      Add Trustee
                    </Button>
                  </div>
                  <div className="space-y-2">
                    {trustees.map((trustee, index) => (
                      <div key={index} className="flex gap-2">
                        <Input
                          value={trustee}
                          onChange={(e) => updateTrustee(index, e.target.value)}
                          className="input-trust"
                          placeholder={index === 0 ? "Your name (as trustee)" : "Co-trustee name"}
                        />
                        {trustees.length > 1 && (
                          <Button
                            type="button"
                            variant="ghost"
                            size="icon"
                            className="h-10 w-10 shrink-0 text-muted-foreground hover:text-error hover:bg-error/10"
                            onClick={() => removeTrustee(index)}
                          >
                            <Trash2 className="w-4 h-4" />
                          </Button>
                        )}
                      </div>
                    ))}
                  </div>
                </div>

                <div>
                  <Label className="label-trust">Review Cadence</Label>
                  <Select
                    value={trustData.review_cadence}
                    onValueChange={(value) => setTrustData({ ...trustData, review_cadence: value })}
                  >
                    <SelectTrigger className="mt-1 input-trust" data-testid="settings-cadence-select">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="monthly">Monthly</SelectItem>
                      <SelectItem value="quarterly">Quarterly</SelectItem>
                      <SelectItem value="annual">Annual</SelectItem>
                    </SelectContent>
                  </Select>
                </div>

                <div>
                  <Label className="label-trust">Description / Mission</Label>
                  <Textarea
                    value={trustData.description}
                    onChange={(e) => setTrustData({ ...trustData, description: e.target.value })}
                    className="mt-1 input-trust min-h-[100px]"
                    placeholder="Brief description of the trust's purpose and mission..."
                    data-testid="settings-trust-description"
                  />
                </div>

                {/* Benevolence Mode Section */}
                <div className="p-4 border border-navy/10 bg-navy/5">
                  <div className="flex items-start justify-between">
                    <div className="flex items-start gap-3">
                      <HeartHandshake className="w-5 h-5 text-navy mt-0.5" />
                      <div>
                        <h3 className="font-medium text-navy">Benevolence Mode</h3>
                        <p className="text-sm text-muted-foreground mt-1">
                          Enable charitable assistance tracking for 501(c)(3) / 508 type trust.
                          This adds a dedicated benevolence log and specialized minutes templates.
                        </p>
                      </div>
                    </div>
                    <Switch
                      checked={trustData.benevolence_enabled}
                      onCheckedChange={(checked) => setTrustData({ ...trustData, benevolence_enabled: checked })}
                      data-testid="benevolence-toggle"
                      aria-label="Toggle benevolence mode for charitable trusts"
                    />
                  </div>
                  {trustData.benevolence_enabled && (
                    <div className="mt-4 pl-8 space-y-4">
                      <div>
                        <Label className="label-trust">Tax Status</Label>
                        <Select 
                          value={trustData.tax_status} 
                          onValueChange={(value) => setTrustData({ ...trustData, tax_status: value })}
                        >
                          <SelectTrigger className="mt-1 input-trust max-w-xs" data-testid="tax-status-select">
                            <SelectValue />
                          </SelectTrigger>
                          <SelectContent>
                            <SelectItem value="501c3">501(c)(3) Organization — tax-exempt, files Form 990</SelectItem>
                            <SelectItem value="508">508 Church/Religious Org — tax exempt, no IRS filings</SelectItem>
                            <SelectItem value="private">Private Trust — full tax calendar (Form 1041)</SelectItem>
                          </SelectContent>
                        </Select>
                      </div>

                      <div>
                        <Label className="label-trust">IRS Determination Letter Date</Label>
                        <Input
                          type="date"
                          value={trustData.determination_letter_date}
                          onChange={(e) => setTrustData({ ...trustData, determination_letter_date: e.target.value })}
                          className="mt-1 input-trust max-w-xs"
                          data-testid="settings-determination-letter-date"
                        />
                        <p className="text-xs text-muted-foreground mt-1">
                          The date the IRS issued the 501(c)(3) determination letter.
                        </p>
                      </div>

                      <div>
                        <Label className="label-trust">IRS Determination Letter</Label>
                        <p className="text-sm text-muted-foreground mt-1">
                          Upload your IRS determination letter in the{' '}
                          <Button
                            type="button"
                            variant="ghost"
                            className="text-navy underline hover:text-navy/80"
                            onClick={() => navigate('/vault')}
                            data-testid="settings-vault-link"
                          >
                            Vault
                          </Button>
                          {' '}— it will be stored securely with your other trust documents.
                        </p>
                      </div>
                    </div>
                  )}
                </div>

                {/* Tax & Compliance Fields */}
                <div className="p-4 border border-navy/10 bg-navy/5">
                  <div className="flex items-start gap-3 mb-4">
                    <DollarSign className="w-5 h-5 text-navy mt-0.5" />
                    <div>
                      <h3 className="font-medium text-navy">Tax & Compliance Profile</h3>
                      <p className="text-sm text-muted-foreground mt-1">
                        Required for Tax Calendar, State Compliance, and Risk Dashboard.
                      </p>
                    </div>
                  </div>

                  <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
                    <div data-section="formation-date">
                      <Label className="label-trust">Formation Date</Label>
                      <Input
                        type="date"
                        value={trustData.start_date}
                        onChange={(e) => setTrustData({ ...trustData, start_date: e.target.value })}
                        className="mt-1 input-trust"
                        data-testid="settings-formation-date"
                      />
                      <p className="text-xs text-muted-foreground mt-1">When the trust was established</p>
                    </div>
                    <div data-section="ein">
                      <Label className="label-trust">EIN</Label>
                      {/* EIN conflict banner — Jeff 2026-12-09 */}
                      {selectedTrust?.trust_id && (
                        <EinConflictBanner
                          trustId={selectedTrust.trust_id}
                          currentEin={trustData.ein}
                          onApplied={(accepted) => {
                            setTrustData(prev => ({ ...prev, ein: accepted }));
                            setSelectedTrust(prev => ({ ...prev, ein: accepted }));
                          }}
                        />
                      )}
                      <Input
                        value={trustData.ein}
                        onChange={(e) => setTrustData({ ...trustData, ein: formatEIN(e.target.value) })}
                        className="mt-1 input-trust"
                        placeholder="XX-XXXXXXX"
                        data-testid="settings-ein"
                      />
                    </div>
                    <div>
                      <Label className="label-trust">State / Jurisdiction</Label>
                      <Select 
                        value={trustData.state_code} 
                        onValueChange={(value) => setTrustData({ ...trustData, state_code: value })}
                      >
                        <SelectTrigger className="mt-1 input-trust" data-testid="settings-state-code">
                          <SelectValue placeholder="Select state..." />
                        </SelectTrigger>
                        <SelectContent className="max-h-72">
                          <SelectItem value="AL">Alabama</SelectItem>
                          <SelectItem value="AK">Alaska</SelectItem>
                          <SelectItem value="AZ">Arizona</SelectItem>
                          <SelectItem value="AR">Arkansas</SelectItem>
                          <SelectItem value="CA">California</SelectItem>
                          <SelectItem value="CO">Colorado</SelectItem>
                          <SelectItem value="CT">Connecticut</SelectItem>
                          <SelectItem value="DE">Delaware</SelectItem>
                          <SelectItem value="FL">Florida</SelectItem>
                          <SelectItem value="GA">Georgia</SelectItem>
                          <SelectItem value="HI">Hawaii</SelectItem>
                          <SelectItem value="ID">Idaho</SelectItem>
                          <SelectItem value="IL">Illinois</SelectItem>
                          <SelectItem value="IN">Indiana</SelectItem>
                          <SelectItem value="IA">Iowa</SelectItem>
                          <SelectItem value="KS">Kansas</SelectItem>
                          <SelectItem value="KY">Kentucky</SelectItem>
                          <SelectItem value="LA">Louisiana</SelectItem>
                          <SelectItem value="ME">Maine</SelectItem>
                          <SelectItem value="MD">Maryland</SelectItem>
                          <SelectItem value="MA">Massachusetts</SelectItem>
                          <SelectItem value="MI">Michigan</SelectItem>
                          <SelectItem value="MN">Minnesota</SelectItem>
                          <SelectItem value="MS">Mississippi</SelectItem>
                          <SelectItem value="MO">Missouri</SelectItem>
                          <SelectItem value="MT">Montana</SelectItem>
                          <SelectItem value="NE">Nebraska</SelectItem>
                          <SelectItem value="NV">Nevada</SelectItem>
                          <SelectItem value="NH">New Hampshire</SelectItem>
                          <SelectItem value="NJ">New Jersey</SelectItem>
                          <SelectItem value="NM">New Mexico</SelectItem>
                          <SelectItem value="NY">New York</SelectItem>
                          <SelectItem value="NC">North Carolina</SelectItem>
                          <SelectItem value="ND">North Dakota</SelectItem>
                          <SelectItem value="OH">Ohio</SelectItem>
                          <SelectItem value="OK">Oklahoma</SelectItem>
                          <SelectItem value="OR">Oregon</SelectItem>
                          <SelectItem value="PA">Pennsylvania</SelectItem>
                          <SelectItem value="RI">Rhode Island</SelectItem>
                          <SelectItem value="SC">South Carolina</SelectItem>
                          <SelectItem value="SD">South Dakota</SelectItem>
                          <SelectItem value="TN">Tennessee</SelectItem>
                          <SelectItem value="TX">Texas</SelectItem>
                          <SelectItem value="UT">Utah</SelectItem>
                          <SelectItem value="VT">Vermont</SelectItem>
                          <SelectItem value="VA">Virginia</SelectItem>
                          <SelectItem value="WA">Washington</SelectItem>
                          <SelectItem value="WV">West Virginia</SelectItem>
                          <SelectItem value="WI">Wisconsin</SelectItem>
                          <SelectItem value="WY">Wyoming</SelectItem>
                          <SelectItem value="DC">District of Columbia</SelectItem>
                        </SelectContent>
                      </Select>
                    </div>
                    <div>
                      <Label className="label-trust">Tax Year End — Month</Label>
                      <Select 
                        value={trustData.tax_year_end_month} 
                        onValueChange={(value) => setTrustData({ ...trustData, tax_year_end_month: value })}
                      >
                        <SelectTrigger className="mt-1 input-trust" data-testid="settings-tax-month">
                          <SelectValue placeholder="Month" />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value="12">DEC (Calendar)</SelectItem>
                          <SelectItem value="1">JAN</SelectItem>
                          <SelectItem value="2">FEB</SelectItem>
                          <SelectItem value="3">MAR</SelectItem>
                          <SelectItem value="4">APR</SelectItem>
                          <SelectItem value="5">MAY</SelectItem>
                          <SelectItem value="6">JUN</SelectItem>
                          <SelectItem value="7">JUL</SelectItem>
                          <SelectItem value="8">AUG</SelectItem>
                          <SelectItem value="9">SEP</SelectItem>
                          <SelectItem value="10">OCT</SelectItem>
                          <SelectItem value="11">NOV</SelectItem>
                        </SelectContent>
                      </Select>
                    </div>
                    <div>
                      <Label className="label-trust">Day</Label>
                      <Input
                        type="number"
                        min={1}
                        max={31}
                        value={trustData.tax_year_end_day}
                        onChange={(e) => setTrustData({ ...trustData, tax_year_end_day: e.target.value })}
                        className="mt-1 input-trust"
                        placeholder="31"
                        data-testid="settings-tax-day"
                      />
                    </div>
                  </div>

                  {trustData.tax_year_end_month && trustData.tax_year_end_day && 
                   !(Number(trustData.tax_year_end_month) === 12 && Number(trustData.tax_year_end_day) === 31) && (
                    <p className="text-xs text-muted-foreground mt-2">
                      Fiscal year — tax deadlines are calculated from this date.
                    </p>
                  )}
                </div>

                <div className="flex items-center justify-between pt-4 border-t border-navy/10 mt-6">
                  {isReadOnly && (
                    <p className="text-sm text-warning flex items-center gap-1.5">
                      <AlertCircle className="w-4 h-4" />
                      Subscribe to save changes
                    </p>
                  )}
                  <Button
                    onClick={handleUpdateTrust}
                    disabled={loading || isReadOnly}
                    className="btn-primary"
                    data-testid="save-trust-profile-btn"
                  >
                    <Save className="w-4 h-4 mr-2" />
                    {loading ? 'Saving...' : 'Save Trust Profile'}
                  </Button>
                </div>
              </div>
            </div>

            {/* Email Archive — BCC capture card */}
            <div className="mb-8">
              <EmailArchiveCard trustId={selectedTrust.trust_id} trustName={selectedTrust.name} />
            </div>
            </>
          )}
          </TabsContent>

          {/* ============ PEOPLE TAB ============ */}
          <TabsContent value="people">
                {/* Grantor */}
                <div className="card-trust corner-mark mb-8">
                  <div className="flex items-center gap-2 mb-6">
                    <Users className="w-5 h-5 text-navy" />
                    <h2 className="font-serif text-xl text-navy">Grantor</h2>
                  </div>
                  <p className="text-sm text-muted-foreground mb-6">
                    The person who created the trust.
                  </p>

                  <div data-section="grantor" className="space-y-6">
                    <div>
                      <Label className="label-trust">Grantor Name</Label>
                      <Input
                        type="text"
                        value={trustData.grantor_name}
                        onChange={(e) => setTrustData({ ...trustData, grantor_name: e.target.value })}
                        className="mt-1 input-trust"
                        placeholder="Who created the trust?"
                      />
                      <p className="text-xs text-muted-foreground mt-1">The person who established the trust</p>
                    </div>
                  </div>
                </div>

                {/* Successor Trustee */}
                <div className="card-trust corner-mark mb-8">
                  <div className="flex items-center gap-2 mb-6">
                    <Shield className="w-5 h-5 text-navy" />
                    <h2 className="font-serif text-xl text-navy">Successor Trustee</h2>
                  </div>
                  <p className="text-sm text-muted-foreground mb-6">
                    Designate who steps in if the trustee can no longer serve.
                  </p>

                  <div data-section="successor-trustee" className="space-y-6">
                    <div>
                      <Label className="label-trust">Successor Trustee Name</Label>
                      <Input
                        type="text"
                        value={trustData.successor_trustee_name}
                        onChange={(e) => setTrustData({ ...trustData, successor_trustee_name: e.target.value })}
                        className="mt-1 input-trust"
                        placeholder="Who steps in if you can't serve?"
                      />
                      <p className="text-xs text-muted-foreground mt-1">The person named to take over if the trustee dies or becomes incapacitated</p>
                    </div>
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                      <div>
                        <Label className="label-trust">Successor Trustee Email</Label>
                        <Input
                          type="email"
                          value={trustData.successor_trustee_email}
                          onChange={(e) => setTrustData({ ...trustData, successor_trustee_email: e.target.value })}
                          className="mt-1 input-trust"
                          placeholder="email@example.com"
                        />
                      </div>
                      <div>
                        <Label className="label-trust">Successor Trustee Phone</Label>
                        <Input
                          type="tel"
                          value={trustData.successor_trustee_phone}
                          onChange={(e) => setTrustData({ ...trustData, successor_trustee_phone: e.target.value })}
                          className="mt-1 input-trust"
                          placeholder="(555) 123-4567"
                        />
                      </div>
                    </div>
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                      <div>
                        <Label className="label-trust">Relationship to Grantor</Label>
                        <Input
                          type="text"
                          value={trustData.successor_trustee_relationship}
                          onChange={(e) => setTrustData({ ...trustData, successor_trustee_relationship: e.target.value })}
                          className="mt-1 input-trust"
                          placeholder="Spouse, adult child, sibling, etc."
                        />
                      </div>
                      <div>
                        <Label className="label-trust">Notes</Label>
                        <Input
                          type="text"
                          value={trustData.successor_trustee_notes}
                          onChange={(e) => setTrustData({ ...trustData, successor_trustee_notes: e.target.value })}
                          className="mt-1 input-trust"
                          placeholder="Any special instructions about the successor trustee"
                        />
                      </div>
                    </div>
                  </div>
                </div>

                {/* Secondary Successor Trustee */}
                <div className="card-trust corner-mark mb-8 opacity-90 border border-navy/10">
                  <div className="flex items-center gap-2 mb-4">
                    <Shield className="w-5 h-5 text-navy/60" />
                    <h2 className="font-serif text-xl text-navy">Secondary Successor Trustee</h2>
                  </div>
                  <p className="text-sm text-muted-foreground mb-6">
                    Backup — steps in if the primary successor cannot serve.
                  </p>

                  <div data-section="secondary-successor-trustee" className="space-y-6">
                    <div>
                      <Label className="label-trust">Secondary Successor Trustee Name</Label>
                      <Input
                        type="text"
                        value={trustData.secondary_successor_trustee_name}
                        onChange={(e) => setTrustData({ ...trustData, secondary_successor_trustee_name: e.target.value })}
                        className="mt-1 input-trust"
                        placeholder="Backup person if the primary successor can't serve?"
                      />
                      <p className="text-xs text-muted-foreground mt-1">The backup person named to take over if the primary successor trustee declines, predeceases the grantor, or cannot serve</p>
                    </div>
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                      <div>
                        <Label className="label-trust">Secondary Successor Trustee Email</Label>
                        <Input
                          type="email"
                          value={trustData.secondary_successor_trustee_email}
                          onChange={(e) => setTrustData({ ...trustData, secondary_successor_trustee_email: e.target.value })}
                          className="mt-1 input-trust"
                          placeholder="email@example.com"
                        />
                      </div>
                      <div>
                        <Label className="label-trust">Secondary Successor Trustee Phone</Label>
                        <Input
                          type="tel"
                          value={trustData.secondary_successor_trustee_phone}
                          onChange={(e) => setTrustData({ ...trustData, secondary_successor_trustee_phone: e.target.value })}
                          className="mt-1 input-trust"
                          placeholder="(555) 123-4567"
                        />
                      </div>
                    </div>
                    <div>
                      <Label className="label-trust">Relationship to Grantor</Label>
                      <Input
                        type="text"
                        value={trustData.secondary_successor_trustee_relationship}
                        onChange={(e) => setTrustData({ ...trustData, secondary_successor_trustee_relationship: e.target.value })}
                        className="mt-1 input-trust"
                        placeholder="Spouse, adult child, sibling, etc."
                      />
                    </div>
                  </div>
                </div>

                {/* Successor Instructions */}
                <div className="card-trust corner-mark mb-8">
                  <div className="flex items-center gap-2 mb-6">
                    <FileText className="w-5 h-5 text-navy" />
                    <h2 className="font-serif text-xl text-navy">Successor Instructions</h2>
                  </div>
                  <p className="text-sm text-muted-foreground mb-6">
                    A letter of guidance and document location for your successor trustee.
                  </p>

                  <div data-section="successor-instructions" className="space-y-6">
                    <div>
                      <Label className="label-trust">Letter of Guidance for Successor Trustee</Label>
                      <textarea
                        value={trustData.successor_instructions}
                        onChange={(e) => setTrustData({ ...trustData, successor_instructions: e.target.value })}
                        className="mt-1 w-full border border-input bg-background px-3 py-2 text-sm min-h-[120px]"
                        placeholder="Personal wishes, priorities, values, and guidance for your successor trustee. This is your voice to them."
                      />
                      <p className="text-xs text-muted-foreground mt-1">This will be included in the Successor Trustee Packet</p>
                    </div>
                    <div>
                      <Label className="label-trust">Physical Document Location</Label>
                      <Input
                        type="text"
                        value={trustData.document_location}
                        onChange={(e) => setTrustData({ ...trustData, document_location: e.target.value })}
                        className="mt-1 input-trust"
                        placeholder="Where are the original paper documents stored? (safe deposit box, filing cabinet, etc.)"
                      />
                    </div>
                    <KeyCustodySuggestionCard />
                  </div>
                </div>

                {/* Trust Protector */}
                <div className="card-trust corner-mark mb-8">
                  <div className="flex items-center gap-2 mb-6">
                    <Shield className="w-5 h-5 text-gold" />
                    <h2 className="font-serif text-xl text-navy">Trust Protector</h2>
                  </div>
                  <p className="text-sm text-muted-foreground mb-6">
                    A trust protector is an independent person you ask to help keep your trust on track — they do not manage
                    day-to-day assets, but they hold specific powers to act if something goes wrong or needs to change.
                  </p>

                  <div data-section="trust-protector" className="space-y-6">
                    {/* Defer / Add decision */}
                    <div className="flex items-center justify-between p-4 border border-navy/15 bg-navy/[0.02]">
                      <div className="flex-1 mr-4">
                        <p className="font-mono text-xs font-medium text-navy">
                          {trustData.trust_protector_status === 'none'
                            ? 'You\'ve chosen to defer for now'
                            : trustData.trust_protector_name
                              ? 'Trust protector set'
                              : 'Set up a trust protector'}
                        </p>
                        <p className="text-xs text-muted-foreground mt-0.5">
                          You can always come back and add or change a trust protector later. Deferring is a valid choice.
                        </p>
                      </div>
                      <div className="flex items-center gap-2 flex-shrink-0">
                        <span className="text-xs text-muted-foreground">Set up a trust protector</span>
                        <Switch
                          aria-label="Set up a trust protector"
                          checked={trustData.trust_protector_status !== 'none'}
                          onCheckedChange={(checked) => {
                            if (!checked) {
                              // Defer: mark the decision made but keep any entered details so
                              // the user can reopen without losing their work.
                              setTrustData({ ...trustData, trust_protector_status: 'none' });
                            } else {
                              // Reopen setup (from defer or first decision)
                              setTrustData({
                                ...trustData,
                                trust_protector_status: trustData.trust_protector_status === 'none' ? 'pending' : trustData.trust_protector_status,
                              });
                            }
                          }}
                        />
                      </div>
                    </div>

                    {/* Protector details — only shown when not deferred */}
                    {trustData.trust_protector_status !== 'none' && (
                      <>
                        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                          <div>
                            <Label className="label-trust">Trust Protector Name</Label>
                            <Input
                              type="text"
                              value={trustData.trust_protector_name}
                              onChange={(e) => setTrustData({ ...trustData, trust_protector_name: e.target.value })}
                              className="mt-1 input-trust"
                              placeholder="Who will help oversee the trust?"
                            />
                          </div>
                          <div>
                            <Label className="label-trust">Trust Protector Email</Label>
                            <Input
                              type="email"
                              value={trustData.trust_protector_email}
                              onChange={(e) => setTrustData({ ...trustData, trust_protector_email: e.target.value })}
                              className="mt-1 input-trust"
                              placeholder="email@example.com"
                            />
                          </div>
                          <div>
                            <Label className="label-trust">Trust Protector Phone</Label>
                            <Input
                              type="tel"
                              value={trustData.trust_protector_phone}
                              onChange={(e) => setTrustData({ ...trustData, trust_protector_phone: e.target.value })}
                              className="mt-1 input-trust"
                              placeholder="(555) 123-4567"
                            />
                          </div>
                          <div>
                            <Label className="label-trust">Relationship to Grantor</Label>
                            <Input
                              type="text"
                              value={trustData.trust_protector_relationship}
                              onChange={(e) => setTrustData({ ...trustData, trust_protector_relationship: e.target.value })}
                              className="mt-1 input-trust"
                              placeholder="Trusted friend, advisor, attorney, etc."
                            />
                          </div>
                        </div>

                        {/* Powers checklist */}
                        <div>
                          <Label className="label-trust">Powers to Grant (select all that apply)</Label>
                          <p className="text-xs text-muted-foreground mt-1 mb-3">
                            Check the specific things you want your trust protector to be able to do. Leave unchecked anything
                            you don't want them to handle. These powers shape the notice we send them.
                          </p>
                          <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
                            {TRUST_PROTECTOR_POWERS.map((power) => {
                              const active = trustData.trust_protector_powers.includes(power.value);
                              return (
                                <label
                                  key={power.value}
                                  className={`flex items-start gap-3 p-3 border cursor-pointer transition-colors ${
                                    active ? 'border-gold bg-gold/5' : 'border-navy/15 hover:border-navy/30'
                                  }`}
                                >
                                  <input
                                    type="checkbox"
                                    checked={active}
                                    aria-label={power.label}
                                    onChange={() => {
                                      const powers = active
                                        ? trustData.trust_protector_powers.filter((p) => p !== power.value)
                                        : [...trustData.trust_protector_powers, power.value];
                                      setTrustData({ ...trustData, trust_protector_powers: powers });
                                    }}
                                    className="mt-0.5 h-5 w-5 accent-gold"
                                  />
                                  <div>
                                    <p className="text-xs font-medium text-navy">{power.label}</p>
                                    <p className="text-[11px] text-muted-foreground mt-0.5">{power.description}</p>
                                  </div>
                                </label>
                              );
                            })}
                          </div>
                        </div>

                        {/* Send appointment notice */}
                        <div className="flex items-center justify-between p-4 border border-navy/10 bg-navy/[0.02]">
                          <div className="flex-1 mr-4">
                            <p className="text-xs font-medium text-navy">Notify your trust protector</p>
                            <p className="text-xs text-muted-foreground mt-0.5">
                              Sends them an email outlining their role, the powers you selected, and a request to confirm.
                              Save your changes first so the details are up to date.
                            </p>
                          </div>
                          <Button
                            type="button"
                            className="btn-primary"
                            onClick={handleSendTrustProtectorNotice}
                            disabled={loading || isReadOnly}
                          >
                            {loading ? <Spinner size={16} /> : <Mail className="w-4 h-4" />}
                            Send Notice
                          </Button>
                        </div>
                      </>
                    )}
                  </div>
                </div>

                {/* Key Contacts */}
                <div className="card-trust corner-mark mb-8">
                  <div className="flex items-center gap-2 mb-6">
                    <Mail className="w-5 h-5 text-navy" />
                    <h2 className="font-serif text-xl text-navy">Key Contacts</h2>
                  </div>
                  <p className="text-sm text-muted-foreground mb-6">
                    Trusted professionals associated with this trust.
                  </p>

                  <div data-section="key-contacts" className="space-y-6">
                    <div>
                      <Label className="label-trust">Trust Attorney</Label>
                      <div className="grid grid-cols-1 md:grid-cols-3 gap-2 mt-1">
                        <Input type="text" value={trustData.attorney_name} onChange={(e) => setTrustData({ ...trustData, attorney_name: e.target.value })} className="input-trust" placeholder="Name" />
                        <Input type="tel" value={trustData.attorney_phone} onChange={(e) => setTrustData({ ...trustData, attorney_phone: e.target.value })} className="input-trust" placeholder="Phone" />
                        <Input type="email" value={trustData.attorney_email} onChange={(e) => setTrustData({ ...trustData, attorney_email: e.target.value })} className="input-trust" placeholder="Email" />
                      </div>
                    </div>
                    <div>
                      <Label className="label-trust">CPA / Tax Preparer</Label>
                      <div className="grid grid-cols-1 md:grid-cols-3 gap-2 mt-1">
                        <Input type="text" value={trustData.cpa_name} onChange={(e) => setTrustData({ ...trustData, cpa_name: e.target.value })} className="input-trust" placeholder="Name" />
                        <Input type="tel" value={trustData.cpa_phone} onChange={(e) => setTrustData({ ...trustData, cpa_phone: e.target.value })} className="input-trust" placeholder="Phone" />
                        <Input type="email" value={trustData.cpa_email} onChange={(e) => setTrustData({ ...trustData, cpa_email: e.target.value })} className="input-trust" placeholder="Email" />
                      </div>
                    </div>
                    <div>
                      <Label className="label-trust">Financial Advisor</Label>
                      <div className="grid grid-cols-1 md:grid-cols-3 gap-2 mt-1">
                        <Input type="text" value={trustData.financial_advisor_name} onChange={(e) => setTrustData({ ...trustData, financial_advisor_name: e.target.value })} className="input-trust" placeholder="Name" />
                        <Input type="tel" value={trustData.financial_advisor_phone} onChange={(e) => setTrustData({ ...trustData, financial_advisor_phone: e.target.value })} className="input-trust" placeholder="Phone" />
                        <Input type="email" value={trustData.financial_advisor_email} onChange={(e) => setTrustData({ ...trustData, financial_advisor_email: e.target.value })} className="input-trust" placeholder="Email" />
                      </div>
                    </div>
                  </div>
                </div>

                {/* Save button for People tab */}
                {selectedTrust && (
                  <div className="flex items-center justify-end pt-4 border-t border-navy/10">
                    {isReadOnly && (
                      <p className="text-sm text-warning mr-auto flex items-center gap-1.5">
                        <AlertCircle className="w-4 h-4" />
                        Subscribe to save changes
                      </p>
                    )}
                    <Button
                      onClick={handleUpdateTrust}
                      disabled={loading || isReadOnly}
                      className="btn-primary"
                      data-testid="save-people-settings"
                    >
                      <Save className="w-4 h-4 mr-2" />
                      {loading ? 'Saving...' : 'Save Changes'}
                    </Button>
                  </div>
                )}
          </TabsContent>

          {/* ============ COMPLIANCE TAB ============ */}
          <TabsContent value="compliance">
          {/* Compliance tab — only shown when a trust is selected */}
          {selectedTrust && (
            <div className="card-trust corner-mark mb-8">
              <div className="flex items-center gap-2 mb-6">
                <Shield className="w-5 h-5 text-navy" />
                <h2 className="font-serif text-xl text-navy">Governance</h2>
              </div>
              <div className="space-y-6">
              {/* Governance Settings — Spending Threshold */}
              <div className="pt-4 border-t border-navy/10" data-section="governance">
                  <div className="flex items-center gap-2 mb-4">
                    <Label className="label-trust">Spending Threshold</Label>
                  </div>
                  <p className="text-xs text-muted-foreground mb-4">
                    Set a spending threshold — transactions above this amount in the selected categories will trigger an alert that can be resolved by linking meeting minutes documenting the trustee decision.
                  </p>
                  <div className="space-y-4">
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                      <div>
                        <Label className="text-xs text-muted-foreground">Spending Threshold Amount ($)</Label>
                        <Input
                          type="text"
                          inputMode="decimal"
                          placeholder="e.g., 10,000"
                          value={thresholdDisplayValue}
                          onChange={(e) => {
                            const digits = e.target.value.replace(/[^0-9.]/g, '');
                            setThresholdRaw(e.target.value);
                            updateSpendingThreshold('amount', digits === '' ? '' : parseFloat(digits));
                          }}
                          onFocus={(e) => { setThresholdRaw(e.target.value.replace(/[^0-9.]/g, '')); setThresholdFocused(true); }}
                          onBlur={(e) => {
                            setThresholdRaw(null);
                            const digits = e.target.value.replace(/[^0-9.]/g, '');
                            updateSpendingThreshold('amount', digits === '' ? '' : parseFloat(digits));
                            setThresholdFocused(false);
                          }}
                          className="mt-1 input-trust"
                          data-testid="spending-threshold-amount"
                        />
                      </div>
                      <div className="flex items-center gap-2 mt-6">
                        <Switch
                          checked={spendingThreshold.requires_minutes ?? false}
                          onCheckedChange={(checked) => updateSpendingThreshold('requires_minutes', checked)}
                          aria-label="Toggle requiring meeting minutes documentation for spending threshold"
                        />
                        <Label className="text-sm text-navy cursor-pointer" onClick={() => updateSpendingThreshold('requires_minutes', !spendingThreshold.requires_minutes)}>
                          Requires meeting minutes documentation
                        </Label>
                      </div>
                    </div>
                    <div>
                      <Label className="text-xs text-muted-foreground mb-2 block">In-Scope Transaction Classifications</Label>
                      <div className="flex flex-wrap gap-2">
                        {GOVERNANCE_CLASSIFICATIONS.map(cls => {
                          const selected = (spendingThreshold.scope_classifications || []).includes(cls);
                          return (
                            <div key={cls} className="flex flex-col items-start">
                              <Button
                                type="button"
                                onClick={() => toggleScopeClassification(cls)}
                                className={selected
                                  ? 'bg-navy text-white border-navy px-3 py-1.5 text-xs font-medium border transition-colors'
                                  : 'bg-white text-navy border-navy/30 hover:border-navy px-3 py-1.5 text-xs font-medium border transition-colors'}
                                data-testid={`scope-classification-${cls.replace(/\s+/g, '-').toLowerCase()}`}
                              >
                                {cls}
                              </Button>
                              <span className="text-[10px] text-muted-foreground mt-0.5 max-w-[140px] leading-tight">
                                {CLASSIFICATION_DESCRIPTIONS[cls]}
                              </span>
                            </div>
                          );
                        })}
                      </div>
                      <p className="text-xs text-muted-foreground mt-2">
                        Transactions classified as these types will be checked against the threshold.
                      </p>
                    </div>
                  </div>
                </div>

                {/* Minutes by Email (email→minutes capture, 2026-09-25): the trust's
                    inbound address + opt-in toggle. Slug normalizes server-side
                    (lowercase, [a-z0-9-]); duplicates get a 409 with a clear message. */}
                <div className="pt-4 border-t border-navy/10" data-testid="minutes-email-section">
                  <Label className="text-xs text-muted-foreground mb-2 block">Minutes by Email</Label>
                  <p className="text-xs text-muted-foreground mb-3">
                    Email meeting notes to your trust's address and a minutes draft is created for your review.
                    This address is only for emailing in meeting notes — spending-threshold notifications are not sent here.
                  </p>
                  <div className="flex items-center gap-3 flex-wrap">
                    <Input
                      value={trustData.minutes_slug || ''}
                      onChange={(e) => setTrustData({ ...trustData, minutes_slug: e.target.value })}
                      placeholder="e-g-your-trust-name"
                      className="max-w-xs"
                      data-testid="minutes-slug-input"
                    />
                    <span className="text-sm text-muted-foreground">@minutes.trustoffice.app</span>
                    <Switch
                      checked={trustData.minutes_email_enabled ?? false}
                      onCheckedChange={(checked) => setTrustData({ ...trustData, minutes_email_enabled: checked })}
                      aria-label="Toggle minutes by email capture"
                      data-testid="minutes-email-toggle"
                    />
                    <Label className="text-sm text-navy cursor-pointer" onClick={() => setTrustData({ ...trustData, minutes_email_enabled: !(trustData.minutes_email_enabled ?? false) })}>
                      Capture on
                    </Label>
                  </div>
                  {trustData.minutes_slug && trustData.minutes_email_enabled && (
                    <p className="text-xs text-muted-foreground mt-2" data-testid="minutes-address-preview">
                      Send to: {(trustData.minutes_slug || '').toLowerCase().replace(/[^a-z0-9-]/g, '-').replace(/^-+|-+$/g, '')}@minutes.trustoffice.app
                    </p>
                  )}
                </div>

                <div className="flex items-center justify-between pt-4 border-t border-navy/10">
                  {isReadOnly && (
                    <p className="text-sm text-warning flex items-center gap-1.5">
                      <AlertCircle className="w-4 h-4" />
                      Subscribe to save changes
                    </p>
                  )}
                  <Button
                    onClick={handleUpdateTrust}
                    disabled={loading || isReadOnly}
                    className="btn-primary"
                    data-testid="save-trust-settings"
                  >
                    <Save className="w-4 h-4 mr-2" />
                    {loading ? 'Saving...' : 'Save Changes'}
                  </Button>

                  <Dialog open={deleteDialogOpen} onOpenChange={setDeleteDialogOpen}>
                    <DialogTrigger asChild>
                      <Button variant="ghost" className="text-error hover:bg-error/10">
                        <Trash2 className="w-4 h-4 mr-2" />
                        Delete Trust
                      </Button>
                    </DialogTrigger>
                    <DialogContent>
                      <DialogHeader>
                        <DialogTitle className="font-serif text-2xl text-navy">Delete Trust?</DialogTitle>
                      </DialogHeader>
                      <div className="py-4">
                        <p className="text-muted-foreground">
                          Are you sure you want to delete <strong>{selectedTrust.name}</strong>? 
                          This will permanently remove all minutes, distributions, and expenses associated with this trust.
                        </p>
                        <p className="mt-4 text-sm text-error font-medium">
                          This action cannot be undone.
                        </p>
                      </div>
                      <DialogFooter>
                        <Button variant="outline" onClick={() => setDeleteDialogOpen(false)}>
                          Cancel
                        </Button>
                        <Button 
                          onClick={handleDeleteTrust}
                          disabled={loading}
                          className="bg-error hover:bg-error/90 text-white"
                          data-testid="confirm-delete-trust"
                        >
                          {loading ? 'Deleting...' : 'Delete Trust'}
                        </Button>
                      </DialogFooter>
                    </DialogContent>
                  </Dialog>
                </div>
              </div>
            </div>
          )}
          </TabsContent>

          <TabsContent value="account">
          {/* Profile Section */}
          <div className="card-trust corner-mark mb-8">
            <div className="flex items-center gap-2 mb-6">
              <User className="w-5 h-5 text-navy" />
              <h2 className="font-serif text-xl text-navy">Profile</h2>
            </div>

            <div className="flex items-center gap-6">
              {user?.picture ? (
                <img src={user.picture} alt={user.name} className="w-20 h-20 object-cover" />
              ) : (
                <div className="w-20 h-20 bg-gold flex items-center justify-center">
                  <span className="font-serif text-3xl text-navy font-bold">
                    {user?.name?.charAt(0) || 'U'}
                  </span>
                </div>
              )}
              <div className="flex-1">
                {editingProfile ? (
                  <div className="space-y-3">
                    <div>
                      <Label className="label-trust">Display Name</Label>
                      <Input
                        value={profileName}
                        onChange={(e) => setProfileName(e.target.value)}
                        className="mt-1 input-trust max-w-xs"
                        placeholder="Your name"
                        data-testid="profile-name-input"
                      />
                    </div>
                    <div className="flex gap-2">
                      <Button
                        onClick={handleUpdateProfile}
                        disabled={loading}
                        className="btn-primary text-sm"
                        data-testid="save-profile-btn"
                      >
                        <Save className="w-4 h-4 mr-1" />
                        {loading ? 'Saving...' : 'Save'}
                      </Button>
                      <Button
                        onClick={() => {
                          setEditingProfile(false);
                          setProfileName(user?.name || '');
                        }}
                        variant="outline"
                        className="btn-secondary text-sm"
                        data-testid="cancel-profile-edit-btn"
                      >
                        Cancel
                      </Button>
                    </div>
                  </div>
                ) : (
                  <>
                    <div className="flex items-center gap-2">
                      <p className="font-medium text-lg text-navy">{user?.name}</p>
                      <Button
                        onClick={() => setEditingProfile(true)}
                        variant="ghost"
                        size="sm"
                        className="text-muted-foreground hover:text-navy"
                        data-testid="edit-profile-btn"
                      >
                        Edit
                      </Button>
                    </div>
                    <p className="font-mono text-sm text-muted-foreground">{user?.email}</p>
                    <p className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground mt-2">
                      User ID: {user?.user_id}
                    </p>
                  </>
                )}
              </div>
            </div>
          </div>

          {/* ============ PROFILE TAB ============ */}
          {/* Billing Section */}
          <div className="card-trust corner-mark mb-8">
            <div className="flex items-center gap-2 mb-4">
              <CreditCard className="w-5 h-5 text-navy" />
              <h2 className="font-serif text-xl text-navy">Billing & Subscription</h2>
            </div>
            <p className="text-sm text-muted-foreground mb-4">
              Manage your subscription, view billing history, and update payment methods.
            </p>
            <Button
              onClick={() => navigate('/settings/billing')}
              className="btn-secondary"
              data-testid="go-to-billing-btn"
            >
              Manage Subscription
              <ChevronRight className="w-4 h-4 ml-2" />
            </Button>
          </div>

          {/* Refer a Friend Section */}
          <div className="card-trust corner-mark mb-8" data-testid="referral-section">
            <div className="flex items-center gap-2 mb-4">
              <Gift className="w-5 h-5 text-gold" />
              <h2 className="font-serif text-xl text-navy">Refer a Friend</h2>
              <span className="bg-gold/20 text-gold px-2 py-0.5 text-xs font-medium font-mono uppercase tracking-wider">
                $50 CREDIT
              </span>
            </div>
            <p className="text-sm text-muted-foreground mb-4">
              Share TrustOffice with friends. They get <span className="font-semibold text-navy">50% off</span> their first payment, 
              and you get a <span className="font-semibold text-navy">$50 credit</span> on your next bill when they subscribe.
            </p>
            
            {referralLoading ? (
              <div className="flex items-center justify-center py-8">
                <Spinner size={24} />
              </div>
            ) : (
              <div className="space-y-4">
                {/* Referral Link */}
                <div className="bg-navy/5 p-4 rounded">
                  <Label className="text-xs uppercase tracking-wider text-muted-foreground mb-2 block">
                    Your Referral Link
                  </Label>
                  <div className="flex items-center gap-2">
                    <Input
                      value={referralData?.referral_link || ''}
                      readOnly
                      className="font-mono text-sm bg-white"
                      data-testid="referral-link-input"
                    />
                    <Button
                      onClick={copyReferralLink}
                      variant="outline"
                      className="shrink-0"
                      data-testid="copy-referral-link-btn"
                    >
                      {linkCopied ? (
                        <Check className="w-4 h-4 text-success" />
                      ) : (
                        <Copy className="w-4 h-4" />
                      )}
                    </Button>
                  </div>
                  {referralData?.referral_code && (
                    <p className="text-xs text-muted-foreground mt-2">
                      Or share your code: <span className="font-mono font-semibold text-navy">{referralData.referral_code}</span>
                    </p>
                  )}
                </div>
                
                {/* Credit Balance */}
                {referralStats && (
                  <div className="grid grid-cols-3 gap-4">
                    <div className="text-center p-3 bg-gold/10">
                      <p className="font-mono text-2xl font-bold text-gold">${referralStats.available_credit || 0}</p>
                      <p className="text-xs text-muted-foreground">Available Credit</p>
                    </div>
                    <div className="text-center p-3 bg-navy/5 rounded">
                      <p className="font-mono text-2xl font-bold text-navy">{referralStats.total_referred || 0}</p>
                      <p className="text-xs text-muted-foreground">Friends Invited</p>
                    </div>
                    <div className="text-center p-3 bg-success/10">
                      <p className="font-mono text-2xl font-bold text-success">{referralStats.successful_conversions || 0}</p>
                      <p className="text-xs text-muted-foreground">Subscribed</p>
                    </div>
                  </div>
                )}
                
                {/* Lifetime + Expiring */}
                {referralStats && (referralStats.lifetime_credits_earned > 0 || referralStats.credits_expiring) && (
                  <div className="flex items-center justify-between text-xs text-muted-foreground px-1">
                    <span>Lifetime credits earned: <span className="font-semibold text-navy">${referralStats.lifetime_credits_earned || 0}</span> / <span className="font-mono">${referralStats.lifetime_cap || 500}</span></span>
                    {referralStats.credits_expiring && (
                      <span className="text-warning">
                        <span className="font-mono">${referralStats.credits_expiring.amount}</span> credit expires <span className="font-mono">{new Date(referralStats.credits_expiring.expires_at).toLocaleDateString()}</span>
                      </span>
                    )}
                  </div>
                )}
                
                {/* Recent Referrals */}
                {referralStats?.referrals && referralStats.referrals.length > 0 && (
                  <div className="mt-4">
                    <h3 className="text-sm font-medium text-navy mb-2 flex items-center gap-2">
                      <Users className="w-4 h-4" />
                      Recent Referrals
                    </h3>
                    <div className="space-y-2">
                      {referralStats.referrals.slice(0, 5).map((ref, idx) => (
                        <div key={idx} className="flex items-center justify-between text-sm py-2 border-b border-navy/10 last:border-0">
                          <div>
                            <p className="font-medium">{ref.name}</p>
                            <p className="text-xs text-muted-foreground">{ref.email}</p>
                          </div>
                          <div className="text-right">
                            {ref.status === 'converted' ? (
                              <span className="inline-flex items-center gap-1 text-xs bg-success/10 text-success px-2 py-1">
                                <CheckCircle2 className="w-3 h-3" />
                                Subscribed
                              </span>
                            ) : (
                              <span className="inline-flex items-center gap-1 text-xs bg-warning/10 text-warning px-2 py-1">
                                <Clock className="w-3 h-3" />
                                Pending
                              </span>
                            )}
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
                
                {/* How it works */}
                <div className="bg-navy/5 p-4 mt-4">
                  <h3 className="text-sm font-medium text-navy mb-2">How it works</h3>
                  <ol className="text-xs text-muted-foreground space-y-1 list-decimal list-inside">
                    <li>Share your unique referral link with friends</li>
                    <li>They sign up and get 50% off their first payment</li>
                    <li>When they subscribe, you earn a $50 credit</li>
                    <li>Credits apply automatically to your next bill — <span className="font-mono">${referralStats?.lifetime_cap || 500}</span> lifetime max</li>
                  </ol>
                </div>
              </div>
            )}
          </div>

          {/* Notification Preferences Section */}
          <div className="card-trust corner-mark mb-8" data-testid="notification-preferences-section">
            <div className="flex items-center gap-2 mb-4">
              <Bell className="w-5 h-5 text-navy" />
              <h2 className="font-serif text-xl text-navy">Notification Preferences</h2>
            </div>
            <p className="text-sm text-muted-foreground mb-6">
              Control which email notifications you receive from TrustOffice.
            </p>
            
            <div className="space-y-4">
              {/* Document Notifications */}
              <div className="border-b border-navy/10 pb-4">
                <h3 className="text-sm font-medium text-navy mb-3 flex items-center gap-2">
                  <FileText className="w-4 h-4" />
                  Document Notifications
                </h3>
                <div className="space-y-3 pl-6">
                  <div className="flex items-center justify-between">
                    <div>
                      <Label className="text-sm font-normal">Minutes Created</Label>
                      <p className="text-xs text-muted-foreground">Receive an email when new minutes are recorded</p>
                    </div>
                    <Switch
                      checked={notificationPrefs.minutes_created}
                      onCheckedChange={(v) => handleNotificationChange('minutes_created', v)}
                      disabled={notificationLoading}
                      data-testid="notif-minutes-created"
                      aria-label="Toggle notification for minutes created"
                    />
                  </div>
                  <div className="flex items-center justify-between">
                    <div>
                      <Label className="text-sm font-normal">Distribution Created</Label>
                      <p className="text-xs text-muted-foreground">Receive an email when a distribution is recorded</p>
                    </div>
                    <Switch
                      checked={notificationPrefs.distribution_created}
                      onCheckedChange={(v) => handleNotificationChange('distribution_created', v)}
                      disabled={notificationLoading}
                      data-testid="notif-distribution-created"
                      aria-label="Toggle notification for distributions created"
                    />
                  </div>
                  <div className="flex items-center justify-between">
                    <div>
                      <Label className="text-sm font-normal">Distribution Approved</Label>
                      <p className="text-xs text-muted-foreground">Receive an email when a distribution is approved</p>
                    </div>
                    <Switch
                      checked={notificationPrefs.distribution_approved}
                      onCheckedChange={(v) => handleNotificationChange('distribution_approved', v)}
                      disabled={notificationLoading}
                      aria-label="Toggle notification for distribution approved"
                      data-testid="notif-distribution-approved"
                    />
                  </div>
                </div>
              </div>

              {/* Task Notifications */}
              <div className="border-b border-navy/10 pb-4">
                <h3 className="text-sm font-medium text-navy mb-3 flex items-center gap-2">
                  <Clock className="w-4 h-4" />
                  Task Reminders
                </h3>
                <div className="space-y-3 pl-6">
                  <div className="flex items-center justify-between">
                    <div>
                      <Label className="text-sm font-normal">Task Reminder</Label>
                      <p className="text-xs text-muted-foreground">One-time reminder when a task is due within 7 days</p>
                    </div>
                    <Switch
                      checked={notificationPrefs.task_reminders}
                      onCheckedChange={(v) => handleNotificationChange('task_reminders', v)}
                      disabled={notificationLoading}
                      data-testid="notif-task-reminders"
                      aria-label="Toggle task reminder notifications"
                    />
                  </div>
                  <div className="flex items-center justify-between">
                    <div>
                      <Label className="text-sm font-normal">Overdue Task Alert</Label>
                      <p className="text-xs text-muted-foreground">One-time notification when a task becomes past due</p>
                    </div>
                    <Switch
                      checked={notificationPrefs.task_overdue}
                      onCheckedChange={(v) => handleNotificationChange('task_overdue', v)}
                      disabled={notificationLoading}
                      data-testid="notif-task-overdue"
                      aria-label="Toggle overdue task alert notifications"
                    />
                  </div>
                </div>
              </div>

              {/* Account Notifications */}
              <div>
                <h3 className="text-sm font-medium text-navy mb-3 flex items-center gap-2">
                  <Mail className="w-4 h-4" />
                  Account & Subscription
                </h3>
                <div className="space-y-3 pl-6">
                  <div className="flex items-center justify-between">
                    <div>
                      <Label className="text-sm font-normal">Subscription Updates</Label>
                      <p className="text-xs text-muted-foreground">Payment confirmations, renewal notices, and billing alerts</p>
                    </div>
                    <Switch
                      checked={notificationPrefs.subscription_updates}
                      onCheckedChange={(v) => handleNotificationChange('subscription_updates', v)}
                      disabled={notificationLoading}
                      data-testid="notif-subscription-updates"
                      aria-label="Toggle subscription update notifications"
                    />
                  </div>
                  <div className="flex items-center justify-between">
                    <div>
                      <Label className="text-sm font-normal">Weekly Digest</Label>
                      <p className="text-xs text-muted-foreground">A weekly summary of trust activity and upcoming tasks</p>
                    </div>
                    <Switch
                      checked={notificationPrefs.weekly_digest}
                      onCheckedChange={(v) => handleNotificationChange('weekly_digest', v)}
                      disabled={notificationLoading}
                      data-testid="notif-weekly-digest"
                      aria-label="Toggle weekly digest notifications"
                    />
                  </div>
                </div>
              </div>
            </div>
          </div>

          {/* Export Data Section */}
          <div className="card-trust mb-8">
            <div className="flex items-center gap-2 mb-4">
              <Download className="w-5 h-5 text-navy" />
              <h2 className="font-serif text-xl text-navy">Export Data</h2>
            </div>
            <p className="text-sm text-muted-foreground mb-4">
              Download your data as CSV files for backup or reporting purposes.
              {selectedTrust && <span className="text-navy font-medium"> Exporting for: {selectedTrust.name}</span>}
            </p>
            
            <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
              <Button
                onClick={() => handleExport('minutes')}
                variant="outline"
                className="flex items-center justify-center gap-2"
                disabled={exportLoading === 'minutes'}
                data-testid="export-minutes-btn"
              >
                {exportLoading === 'minutes' ? (
                  <Spinner size={16} />
                ) : (
                  <FileText className="w-4 h-4" />
                )}
                Minutes
              </Button>
              
              <Button
                onClick={() => handleExport('distributions')}
                variant="outline"
                className="flex items-center justify-center gap-2"
                disabled={exportLoading === 'distributions'}
                data-testid="export-distributions-btn"
              >
                {exportLoading === 'distributions' ? (
                  <Spinner size={16} />
                ) : (
                  <FileText className="w-4 h-4" />
                )}
                Distributions
              </Button>
              
              <Button
                onClick={() => handleExport('compensation')}
                variant="outline"
                className="flex items-center justify-center gap-2"
                disabled={exportLoading === 'compensation'}
                data-testid="export-compensation-btn"
              >
                {exportLoading === 'compensation' ? (
                  <Spinner size={16} />
                ) : (
                  <FileText className="w-4 h-4" />
                )}
                Compensation
              </Button>
              
              <Button
                onClick={() => handleExport('tasks')}
                variant="outline"
                className="flex items-center justify-center gap-2"
                disabled={exportLoading === 'tasks'}
                data-testid="export-tasks-btn"
              >
                {exportLoading === 'tasks' ? (
                  <Spinner size={16} />
                ) : (
                  <FileText className="w-4 h-4" />
                )}
                Tasks
              </Button>
              
              <Button
                onClick={() => handleExport('expenses')}
                variant="outline"
                className="flex items-center justify-center gap-2"
                disabled={exportLoading === 'expenses'}
                data-testid="export-expenses-btn"
              >
                {exportLoading === 'expenses' ? (
                  <Spinner size={16} />
                ) : (
                  <FileText className="w-4 h-4" />
                )}
                Expenses
              </Button>
            </div>

            {/* Full Trust Export — ZIP with all data + vault files + audit trail */}
            <div className="mt-6 pt-6 border-t border-navy/10">
              <div className="flex items-start gap-4">
                <div className="flex-1">
                  <h3 className="font-medium text-navy">Full Trust Export (ZIP)</h3>
                  <p className="text-sm text-muted-foreground mt-1">
                    Download a complete archive of your trust data — trust profile, beneficiaries, assets, minutes, distributions, vault documents (original files), audit trail, and AI chat history. Generated as a ZIP with structured JSON and original PDFs.
                  </p>
                  {!selectedTrust && (
                    <p className="text-xs text-warning mt-2">Select a trust to enable full export</p>
                  )}
                </div>
                <Button
                  onClick={handleFullExport}
                  className="btn-primary flex items-center gap-2 flex-shrink-0"
                  disabled={exportLoading === 'full' || !selectedTrust}
                  data-testid="full-export-btn"
                >
                  {exportLoading === 'full' ? (
                    <>
                      <Spinner size={16} />
                      Generating...
                    </>
                  ) : (
                    <>
                      <Download className="w-4 h-4" />
                      Download Full Export
                    </>
                  )}
                </Button>
              </div>
            </div>
          </div>

          {/* PDF Settings Section - Paid Members Only */}
          <div className="card-trust mb-8" data-testid="pdf-settings-section">
            <div className="flex items-center gap-2 mb-4">
              <FileText className="w-5 h-5 text-navy" />
              <h2 className="font-serif text-xl text-navy">PDF Settings</h2>
            </div>
            <p className="text-sm text-muted-foreground mb-4">
              Customize how your exported PDF documents appear.
            </p>
            
            <div className="p-4 border border-navy/10 bg-navy/5">
              <div className="flex items-start justify-between">
                <div>
                  <h3 className="font-medium text-navy">Hide TrustOffice Watermark</h3>
                  <p className="text-sm text-muted-foreground mt-1">
                    Remove the "Generated by TrustOffice" footer from all exported PDFs.
                    <span className="block text-xs text-gold mt-1">Available for paid, gift, and free-forever accounts</span>
                  </p>
                </div>
                <Switch
                  checked={userPrefs.hide_watermark}
                  onCheckedChange={handleWatermarkToggle}
                  disabled={userPrefsLoading}
                  data-testid="hide-watermark-toggle"
                  aria-label="Toggle hiding TrustOffice watermark on exported PDFs"
                />
              </div>
            </div>
          </div>

          {/* Demo Data Management Section */}
          <div className="card-trust mb-8" data-testid="demo-data-section">
            <div className="flex items-center gap-2 mb-4">
              <Database className="w-5 h-5 text-navy" />
              <h2 className="font-serif text-xl text-navy">Demo Data Management</h2>
            </div>
            <p className="text-sm text-muted-foreground mb-4">
              Load sample data to explore TrustOffice features. Demo data can be removed at any time without affecting your own trusts and records.
            </p>

            {/* Show-demo-trusts toggle (TO-F14, 2026-09-19) */}
            {demoStatus?.has_demo_data && (
              <div className="p-4 border border-navy/10 bg-navy/5 mb-4" data-testid="show-demo-toggle-row">
                <div className="flex items-start justify-between">
                  <div>
                    <h3 className="font-medium text-navy">Show demo trusts in selector</h3>
                    <p className="text-sm text-muted-foreground mt-1">
                      Reveal your demo trusts alongside your real trusts. They are always marked DEMO and never affect your real data.
                    </p>
                  </div>
                  <Switch
                    checked={!!userPrefs.show_demo_trusts}
                    onCheckedChange={handleShowDemoToggle}
                    disabled={userPrefsLoading}
                    data-testid="show-demo-toggle"
                    aria-label="Toggle showing demo trusts in the trust selector"
                  />
                </div>
              </div>
            )}
            
            {demoStatus && (
              <div className="mb-4 p-4 bg-navy/5 border border-navy/10">
                <p className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground mb-3">Current Data in Your Account</p>
                <div className="grid grid-cols-2 md:grid-cols-4 gap-4 text-center">
                  <div>
                    <p className="font-mono text-lg text-navy">{demoStatus.counts?.trusts || 0}</p>
                    <p className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">Trusts</p>
                    {demoStatus.demo_counts?.trusts > 0 && (
                      <p className="font-mono text-[9px] text-gold">({demoStatus.demo_counts.trusts} demo)</p>
                    )}
                  </div>
                  <div>
                    <p className="font-mono text-lg text-navy">{demoStatus.counts?.minutes_records || 0}</p>
                    <p className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">Minutes</p>
                    {demoStatus.demo_counts?.minutes_records > 0 && (
                      <p className="font-mono text-[9px] text-gold">({demoStatus.demo_counts.minutes_records} demo)</p>
                    )}
                  </div>
                  <div>
                    <p className="font-mono text-lg text-navy">{demoStatus.counts?.schedule_a_items || 0}</p>
                    <p className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">Assets</p>
                    {demoStatus.demo_counts?.schedule_a_items > 0 && (
                      <p className="font-mono text-[9px] text-gold">({demoStatus.demo_counts.schedule_a_items} demo)</p>
                    )}
                  </div>
                  <div>
                    <p className="font-mono text-lg text-navy">{demoStatus.total_records || 0}</p>
                    <p className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">Total Records</p>
                    {demoStatus.total_demo_records > 0 && (
                      <p className="font-mono text-[9px] text-gold">({demoStatus.total_demo_records} demo)</p>
                    )}
                  </div>
                </div>
              </div>
            )}
            
            <div className="flex flex-wrap gap-3">
              <Button
                onClick={handleSeedDemoData}
                disabled={demoLoading || (demoStatus?.has_demo_data)}
                className="btn-primary"
                data-testid="seed-demo-btn"
              >
                {demoLoading ? (
                  <Spinner size={16} className="mr-2" />
                ) : (
                  <Sparkles className="w-4 h-4 mr-2" />
                )}
                Load Demo Data
              </Button>
              
              <Dialog open={deleteDemoDialogOpen} onOpenChange={setDeleteDemoDialogOpen}>
                <DialogTrigger asChild>
                  <Button
                    variant="outline"
                    disabled={demoLoading || !demoStatus?.has_demo_data}
                    className="border-error/30 text-error hover:bg-error/10 hover:text-error"
                    data-testid="delete-data-btn"
                  >
                    <Trash2 className="w-4 h-4 mr-2" />
                    Remove Demo Data
                  </Button>
                </DialogTrigger>
                <DialogContent>
                  <DialogHeader>
                    <DialogTitle className="font-serif text-xl text-error">Remove Demo Data?</DialogTitle>
                    <DialogDescription>
                      This will remove all sample/demo data from your account. Your own trusts and records will NOT be affected.
                    </DialogDescription>
                  </DialogHeader>
                  <div className="py-4">
                    <p className="text-sm text-muted-foreground mb-3">
                      The following demo/sample items will be removed:
                    </p>
                    <ul className="list-disc list-inside text-sm text-muted-foreground space-y-1">
                      <li>Demo trusts and entities</li>
                      <li>Demo Schedule A assets</li>
                      <li>Demo meeting minutes</li>
                      <li>Demo distribution records</li>
                      <li>Demo benevolence records</li>
                      <li>Demo compensation plans and payments</li>
                      <li>Demo governance tasks</li>
                      <li>Demo trust unit certificates</li>
                    </ul>
                    <div className="mt-4 p-3 bg-success/5 border border-success/20">
                      <p className="text-sm font-medium text-success">
                        Your custom data is safe!
                      </p>
                      <p className="mt-1 text-xs text-success/80">
                        Any trusts, minutes, or records you created yourself will NOT be deleted.
                      </p>
                    </div>
                  </div>
                  <DialogFooter>
                    <Button variant="outline" onClick={() => setDeleteDemoDialogOpen(false)}>
                      Cancel
                    </Button>
                    <Button 
                      onClick={handleDeleteDemoData}
                      disabled={demoLoading}
                      className="bg-error hover:bg-error/90 text-white"
                      data-testid="confirm-delete-data-btn"
                    >
                      {demoLoading ? (
                        <Spinner size={16} className="mr-2" />
                      ) : (
                        <Trash2 className="w-4 h-4 mr-2" />
                      )}
                      Remove Demo Data
                    </Button>
                  </DialogFooter>
                </DialogContent>
              </Dialog>
              
              <Button
                variant="ghost"
                onClick={loadDemoStatus}
                disabled={demoLoading}
                className="text-muted-foreground"
              >
                {demoLoading ? <Spinner size={16} className="mr-2" /> : <RefreshCw className="w-4 h-4 mr-2" />}
                Refresh
              </Button>
            </div>
            
            {!demoStatus?.has_demo_data && (
              <p className="mt-4 text-xs text-muted-foreground">
                Demo data includes 2 trusts, entity hierarchy, Schedule A with active & disposed assets, 
                minutes of various types (quarterly, annual, disposition, benevolence), distributions, 
                benevolence records, compensation plans, trust certificates, and governance tasks.
              </p>
            )}
          </div>

          {/* Support & Feedback Section */}
          <div className="card-trust mb-8" data-testid="support-section">
            <div className="flex items-center gap-2 mb-4">
              <MessageSquare className="w-5 h-5 text-navy" />
              <h2 className="font-serif text-xl text-navy">Support & Feedback</h2>
            </div>
            <p className="text-sm text-muted-foreground mb-4">
              Have questions, need help, or want to share feedback? Use the feedback button
              (bottom-right corner on any page) to send us a message — we'll get back to you by email.
            </p>
            <p className="text-xs text-muted-foreground">
              <span className="font-mono">Tip:</span> The feedback form automatically includes
              your account info, the page you're on, and your trust context so we can help faster.
            </p>
          </div>

          {/* Privacy & Security Section */}
          <div className="card-trust mb-8" data-testid="privacy-security-section">
            <div className="flex items-center gap-2 mb-4">
              <Shield className="w-5 h-5 text-navy" />
              <h2 className="font-serif text-xl text-navy">Privacy & Security</h2>
            </div>
            <p className="text-sm text-muted-foreground mb-6">
              Manage your account security and data privacy preferences.
            </p>

            <div className="space-y-4">
              {/* Admin Access Lock */}
              <div className="flex items-center justify-between p-4 border border-navy/10">
                <div className="flex items-start gap-3">
                  {userPrefs.admin_access_locked ? (
                    <Lock className="w-5 h-5 text-success mt-0.5 flex-shrink-0" />
                  ) : (
                    <Unlock className="w-5 h-5 text-muted-foreground mt-0.5 flex-shrink-0" />
                  )}
                  <div>
                    <p className="font-medium text-navy">Admin Access Lock</p>
                    <p className="text-sm text-muted-foreground">
                      When enabled, TrustOffice administrators cannot access your account or view your trust data. You can still contact support for help.
                    </p>
                  </div>
                </div>
                <Switch
                  checked={userPrefs.admin_access_locked}
                  onCheckedChange={() => handleAdminAccessLockToggle()}
                  disabled={userPrefsLoading}
                  data-testid="admin-access-lock-toggle"
                  aria-label="Admin access lock"
                />
              </div>

              {/* Two-factor management (enrollment / recovery codes / disable) */}
              <TwoFactorCard />

              {/* Devices & sessions (FEATURE 5 item 2) */}
              <DevicesSessionsCard />

              {/* AI agent connections (read-only MCP bridge, JOB-20261018-TO-AGENT-BRIDGE) */}
              <AgentTokensCard />

              {/* Data retention */}
              <div className="flex items-center justify-between p-4 border border-navy/10">
                <div>
                  <p className="font-medium text-navy">Data Retention</p>
                  <p className="text-sm text-muted-foreground">
                    Your trust data is retained for 90 days after subscription cancellation. 
                    Delete your trust at any time to remove all associated records immediately.
                  </p>
                </div>
              </div>

              {/* Privacy policy link */}
              <div className="flex items-center justify-between p-4 border border-navy/10">
                <div>
                  <p className="font-medium text-navy">Privacy Policy</p>
                  <p className="text-sm text-muted-foreground">
                    Review how TrustOffice handles your data and privacy.
                  </p>
                </div>
                <Button
                  onClick={() => window.open('https://trustoffice.app/privacy', '_blank')}
                  variant="ghost"
                  className="text-navy hover:text-navy/70"
                  data-testid="privacy-policy-link"
                >
                  <ExternalLink className="w-4 h-4 mr-2" />
                  View
                </Button>
              </div>

              {/* Terms of Service link */}
              <div className="flex items-center justify-between p-4 border border-navy/10">
                <div>
                  <p className="font-medium text-navy">Terms of Service</p>
                  <p className="text-sm text-muted-foreground">
                    Review the terms and conditions for using TrustOffice.
                  </p>
                </div>
                <Button
                  onClick={() => window.open('https://trustoffice.app/terms', '_blank')}
                  variant="ghost"
                  className="text-navy hover:text-navy/70"
                  data-testid="terms-of-service-link"
                >
                  <ExternalLink className="w-4 h-4 mr-2" />
                  View
                </Button>
              </div>
            </div>
          </div>

          {/* Trust ID for reference */}
          {selectedTrust && (
            <div className="mt-8 p-4 bg-navy/5 border border-navy/10">
              <p className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">
                Trust ID: {selectedTrust.trust_id}
              </p>
            </div>
          )}
          </TabsContent>
          </Tabs>
        </div>
      </main>
      <MobileBottomNav />
    </div>
  );
}
