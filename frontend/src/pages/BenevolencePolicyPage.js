import { useState, useEffect, useCallback } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { useAuth } from '@/context/AuthContext';
import { useUpgradeModal } from '@/context/UpgradeModalContext';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Textarea } from '@/components/ui/textarea';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogTrigger, DialogFooter } from '@/components/ui/dialog';
import { toast } from 'sonner';
import { showError } from '@/utils/errors';
import { fetchWithAuth } from '@/utils/api';
import useTrustScopedRequest from '@/hooks/useTrustScopedRequest';
import PageHelpButton from '@/components/PageHelpButton';
import {
  Plus, Download, Upload, FileText,
  AlertCircle, CheckCircle2, Clock,
  Loader2, X, Save, Send,
  Info, ChevronDown, ChevronUp,
  Printer, Trash2, Link2
} from 'lucide-react';
import { format } from 'date-fns';
import { safeFormatDate } from '@/utils/safeDate';
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { Sidebar } from '@/components/Sidebar';
import { MobileBottomNav } from '@/components/MobileBottomNav';
import { HeartHandshake } from 'lucide-react';
import { PolicyViewTab } from '@/pages/benevolence-policy/PolicyViewTab';
import { PolicyDraftEditor } from '@/pages/benevolence-policy/PolicyDraftEditor';
import { VersionHistoryTab } from '@/pages/benevolence-policy/VersionHistoryTab';
import { ComplianceChecklist } from '@/pages/benevolence-policy/ComplianceChecklist';

const STATUS_OPTIONS = [
  { value: 'draft', label: 'Draft' },
  { value: 'published', label: 'Published' },
  { value: 'superseded', label: 'Superseded' },
];

export default function BenevolencePolicyPage({ tab, onTabChange }) {
  const { selectedTrust, isReadOnly } = useAuth();
  const { showUpgradeModal } = useUpgradeModal();
  const [activeTab, setActiveTab] = useState('view'); // 'view' | 'edit' | 'history'
  const [loading, setLoading] = useState(true);
  const [policy, setPolicy] = useState(null);       // policy container
  const [versions, setVersions] = useState([]);
  const [activeVersion, setActiveVersion] = useState(null);
  const [summary, setSummary] = useState(null);

  const trustId = selectedTrust?.trust_id;
  // This page stays mounted while the user switches trusts, so a policy/
  // versions/summary response issued for trust A can land after the switch
  // and show trust A's policy text and compliance status under trust B's name.
  // Guard the loader so only the newest request for the current trust writes.
  const beginRequest = useTrustScopedRequest(trustId);

  const loadData = useCallback(async () => {
    if (!trustId) return;
    // Declared before `try` so catch/finally can see it.
    const isCurrent = beginRequest('policy');
    setLoading(true);
    try {
      const [policyRes, versionsRes, summaryRes] = await Promise.all([
        fetchWithAuth(`/benevolence/policies/${trustId}`).catch(() => null),
        fetchWithAuth(`/benevolence/policies/${trustId}/versions`).catch(() => null),
        fetchWithAuth(`/benevolence/summary/${trustId}`).catch(() => null),
      ]);
      if (!isCurrent()) return;

      const p = policyRes?.ok ? await policyRes.json() : null;
      if (!isCurrent()) return;
      setPolicy(p);

      if (versionsRes?.ok) {
        const vData = await versionsRes.json();
        if (!isCurrent()) return;
        setVersions(vData);
        if (p?.current_version_id) {
          const active = vData.find(v => v.policy_version_id === p.current_version_id);
          setActiveVersion(active || null);
        }
      }

      if (summaryRes?.ok) {
        const s = await summaryRes.json();
        if (!isCurrent()) return;
        setSummary(s);
      }
    } catch (err) {
      if (!isCurrent()) return; // stale — don't surface another trust's failure
      showError(toast, err, { operation: 'load_benevolence_policy', page: 'BenevolencePolicy', silent: true });
    } finally {
      if (isCurrent()) setLoading(false);
    }
  }, [trustId, beginRequest]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const handleCreatePolicy = async () => {
    try {
      const today = format(new Date(), 'yyyy-MM-dd');
      const res = await fetchWithAuth(`/benevolence/policies`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          trust_id: trustId,
          version_label: '1.0',
          charitable_class: '',
          charitable_class_description: '',
          eligibility_criteria: [],
          assistance_types: [],
          per_recipient_annual_limit: null,
          approval_process: '',
          approval_threshold: null,
          committee_members: [],
          documentation_requirements: [],
          designated_gift_prohibition: 'No earmarked contributions for specific individuals will be accepted.',
          employee_benevolence_note: '',
          effective_date: today,
          notes: '',
        }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        toast.error(err.detail || 'Failed to create policy');
        return;
      }
      toast.success('Policy created successfully');
      loadData();
      setActiveTab('edit');
    } catch (err) {
      showError(toast, err, { operation: 'create_benevolence_policy', page: 'BenevolencePolicy', silent: true });
    }
  };

  const handleAmend = async () => {
    try {
      const res = await fetchWithAuth(`/benevolence/policies/${trustId}/amend`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ version_label: '', notes: '' }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        toast.error(err.detail || 'Failed to create amendment');
        return;
      }
      toast.success('Draft amendment created');
      await loadData();
      setActiveTab('edit');
    } catch (err) {
      showError(toast, err, { operation: 'amend_benevolence_policy', page: 'BenevolencePolicy', silent: true });
    }
  };

  const handlePublish = async (versionId) => {
    try {
      const res = await fetchWithAuth(`/benevolence/policies/versions/${versionId}/publish`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({}),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        toast.error(err.detail || 'Failed to publish');
        return;
      }
      toast.success('Policy published successfully');
      loadData();
      setActiveTab('view');
    } catch (err) {
      showError(toast, err, { operation: 'publish_benevolence_policy', page: 'BenevolencePolicy', silent: true });
    }
  };

  if (loading) {
    return (
      <div className="flex items-center justify-center h-64">
        <Loader2 className="h-8 w-8 animate-spin text-blue-600" />
      </div>
    );
  }

  return (
    <div className="main-layout">
      <Sidebar />
      <main className="main-content dot-grid">
        <div className="page-container">
          {/* Tab switcher (Benevolence ↔ Policy) */}
          {onTabChange && (
            <Tabs value={tab || 'policy'} onValueChange={onTabChange} className="mb-6">
              <TabsList>
                <TabsTrigger value="distributions" className="flex items-center gap-2">
                  <HeartHandshake className="w-4 h-4" />
                  Distributions
                </TabsTrigger>
                <TabsTrigger value="policy" className="flex items-center gap-2">
                  <FileText className="w-4 h-4" />
                  Policy
                </TabsTrigger>
              </TabsList>
            </Tabs>
          )}
    <div className="space-y-6">
      {/* Header */}
      <div className="page-header flex items-center justify-between">
        <div>
          <h1 className="page-title">Benevolence Policy</h1>
          <p className="page-subtitle">
            Create, manage, and publish your written benevolence policy
          </p>
        </div>
        <div className="flex flex-wrap gap-3 mt-4 md:mt-0 items-center">
          <PageHelpButton
            items={[
              { text: 'Create, manage, and publish your written benevolence policy' },
              { text: 'Draft, amend, and publish policy versions with version history' },
              { text: 'Review the IRS compliance checklist before publishing' },
            ]}
            taPrompt="Walk me through the Benevolence Policy page and how to create or amend a policy"
          />
          {activeTab === 'view' && policy && (
            <Button onClick={handleAmend} variant="outline">
              <Plus className="h-4 w-4 mr-2" /> Amend Policy
            </Button>
          )}
          {activeVersion?.status === 'draft' && (
            <Button onClick={() => handlePublish(activeVersion.policy_version_id)}>
              <Send className="h-4 w-4 mr-2" /> Publish v{activeVersion.version_label}
            </Button>
          )}
          {!policy && (
            <Button onClick={handleCreatePolicy}>
              <Plus className="h-4 w-4 mr-2" /> Create Policy
            </Button>
          )}
        </div>
      </div>

      {/* Status Banner */}
      <div className="card-trust border p-4">
        {!policy ? (
          <div className="flex items-center gap-3 text-amber-600">
            <AlertCircle className="h-5 w-5" />
            <span className="font-medium">No benevolence policy on file.</span>
            <span className="text-sm text-amber-500">
              Creating and publishing a written policy is required for IRS compliance. Click "Create Policy" to get started.
            </span>
          </div>
        ) : (
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-4">
              <div className="flex items-center gap-2">
                <FileText className="h-5 w-5 text-gray-400" />
                <span className="font-medium">Policy v{activeVersion?.version_label || policy.current_version_label}</span>
              </div>
              <span className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-semibold ${
                activeVersion?.status === 'published'
                  ? 'bg-emerald-50 text-emerald-700 border border-emerald-600'
                  : activeVersion?.status === 'draft'
                  ? 'bg-gold/10 text-gold border border-gold'
                  : 'bg-navy/10 text-navy border border-navy/30'
              }`}>
                {activeVersion?.status?.toUpperCase() || policy.current_version_status?.toUpperCase()}
              </span>
              {activeVersion?.published_at && (
                <span className="text-sm text-muted-foreground">
                  Published {safeFormatDate(activeVersion.published_at, 'MMM d, yyyy')}
                </span>
              )}
            </div>
            <div className="flex gap-2">
              <Button
                variant="outline"
                size="sm"
                onClick={() => setActiveTab(activeTab === 'view' ? 'history' : 'view')}
              >
                {activeTab === 'view' ? 'Version History' : 'Back to View'}
              </Button>
              {activeVersion && (
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => setActiveTab(activeTab === 'view' ? 'edit' : 'view')}
                  disabled={activeVersion.status !== 'draft' && activeTab === 'edit'}
                >
                  {activeTab === 'edit' ? 'View' : 'Edit Draft'}
                </Button>
              )}
              <Button
                variant="outline"
                size="sm"
                disabled={!activeVersion}
                onClick={() => activeVersion && window.open(`/api/benevolence/policies/${trustId}/export/pdf?version_id=${activeVersion.policy_version_id}`, '_blank')}
                title="Download PDF"
              >
                <Download className="h-4 w-4" />
              </Button>
            </div>
          </div>
        )}
      </div>

      {/* Tab Content */}
      {activeTab === 'view' && activeVersion && (
        <PolicyViewTab version={activeVersion} summary={summary} />
      )}
      {activeTab === 'edit' && activeVersion?.status === 'draft' && (
        <PolicyDraftEditor
          version={activeVersion}
          onSave={loadData}
          trustId={trustId}
        />
      )}
      {activeTab === 'edit' && activeVersion?.status !== 'draft' && (
        <div className="text-center py-12 text-muted-foreground">
          <AlertCircle className="h-12 w-12 mx-auto mb-3 text-navy/40" />
          <p className="font-medium">Cannot edit a {activeVersion.status} version</p>
          <p className="text-sm">Create a new draft via "Amend Policy" or view the published version.</p>
        </div>
      )}
      {activeTab === 'history' && (
        <VersionHistoryTab
          versions={versions}
          activeVersionId={policy?.current_version_id}
          onSelectVersion={(v) => {
            setActiveVersion(v);
            setActiveTab('view');
          }}
          trustId={trustId}
        />
      )}

      {/* IRS Compliance Checklist */}
      {activeVersion && (
        <ComplianceChecklist version={activeVersion} />
      )}
    </div>
        </div>
      </main>
      <MobileBottomNav />
    </div>
  );
}