import { useState, useEffect } from 'react';
import { useNavigate, Link } from 'react-router-dom';
import { useAuth } from '@/context/AuthContext';
import { useUpgradeModal } from '@/context/UpgradeModalContext';
import { Sidebar } from '@/components/Sidebar';
import { MobileBottomNav } from '@/components/MobileBottomNav';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { FieldLabel } from '@/components/FieldHelp';
import { Textarea } from '@/components/ui/textarea';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogTrigger, DialogDescription, DialogFooter } from '@/components/ui/dialog';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { Checkbox } from '@/components/ui/checkbox';
import { toast } from 'sonner';
import { showError } from '../utils/errors';
import { fetchWithAuth } from '@/utils/api';
import { isNonNegativeNumber, validateScheduleAForm } from '@/utils/formGuards';
import PageHeader from '@/components/PageHeader';
import { 
  Plus, 
  Home,
  Car,
  Wallet,
  Building2,
  Bitcoin,
  Lightbulb,
  FileText,
  Package,
  Edit,
  Trash2,
  FileDown,
  ArrowRight,
  ExternalLink,
  Ban,
  Gavel,
  CheckCircle2,
  X
} from 'lucide-react';
import { format, parseISO } from 'date-fns';

// Returns today's date as a YYYY-MM-DD string based on the user's LOCAL
// timezone (not UTC). Using new Date().toISOString().split('T')[0] produces
// a UTC date which, in timezones behind UTC (e.g. America/Denver), rolls
// over to tomorrow after late afternoon local time.
const getLocalDateStr = () => {
  const d = new Date();
  const year = d.getFullYear();
  const month = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
};

const ASSET_CATEGORIES = [
  { value: 'real_property', label: 'Real Property', icon: Home, description: 'Land, buildings, residences' },
  { value: 'personal_property', label: 'Personal Property (Tangible)', icon: Car, description: 'Vehicles, furnishings, equipment' },
  { value: 'financial_accounts', label: 'Financial Accounts', icon: Wallet, description: 'Bank accounts, investments, brokerage' },
  { value: 'business_interests', label: 'Business Interests', icon: Building2, description: 'LLCs, partnerships, corporations' },
  { value: 'digital_assets', label: 'Digital Assets', icon: Bitcoin, description: 'Cryptocurrency, NFTs, digital holdings' },
  { value: 'intellectual_property', label: 'Intellectual Property', icon: Lightbulb, description: 'Trademarks, copyrights, patents' },
  { value: 'notes_receivable', label: 'Notes Receivable', icon: FileText, description: 'Debts owed to grantor, promissory notes' },
  { value: 'other_property', label: 'Other Property', icon: Package, description: 'Precious metals, art, collectibles' }
];

export default function ScheduleAPage() {
  const navigate = useNavigate();
  const { selectedTrust, isReadOnly } = useAuth();
  const { showUpgradeModal } = useUpgradeModal();
  const [assets, setAssets] = useState([]);
  const [summary, setSummary] = useState(null);
  const [loading, setLoading] = useState(true);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [editingAsset, setEditingAsset] = useState(null);
  const [activeTab, setActiveTab] = useState('active');
  const [assetsTotal, setAssetsTotal] = useState(0);
  const [loadingMore, setLoadingMore] = useState(false);
  const PAGE_SIZE = 50;
  const [formData, setFormData] = useState({
    category: 'real_property',
    description: '',
    identifier: '',
    location: '',
    approximate_value: '',
    date_conveyed: getLocalDateStr(),
    last_valued_date: getLocalDateStr(),
    notes: '',
    minutes_ref: null
  });
  const [exporting, setExporting] = useState(false);

  // Per-asset resolution (Phase 1) — print → wet-ink sign → record assertion
  const [resolutionBusy, setResolutionBusy] = useState({}); // item_id → bool
  const [execDialogAsset, setExecDialogAsset] = useState(null);
  const [execForm, setExecForm] = useState({ executed_at: getLocalDateStr(), executed_by: '', confirm: false });
  const [historyAsset, setHistoryAsset] = useState(null);
  const [historyData, setHistoryData] = useState(null);
  
  // Show a "create resolution" suggestion banner after adding an asset via direct CRUD
  const [showResolutionPrompt, setShowResolutionPrompt] = useState(false);
  const [recentAssetName, setRecentAssetName] = useState('');
  
  // Disposition modal state
  const [disposeDialogOpen, setDisposeDialogOpen] = useState(false);
  const [assetToDispose, setAssetToDispose] = useState(null);
  const [disposeFormData, setDisposeFormData] = useState({
    disposition_date: getLocalDateStr(),
    disposition_reason: 'sale',
    disposition_value: '',
    disposition_recipient: '',
    disposition_notes: '',
    create_minutes: true
  });

  useEffect(() => {
    if (selectedTrust) {
      loadAssets();
      loadSummary();
    }
  }, [selectedTrust, activeTab]);

  const loadAssets = async (append = false) => {
    if (!selectedTrust) return;
    if (!append) setLoading(true);
    else setLoadingMore(true);
    try {
      const status = activeTab === 'all' ? 'all' : 'active';
      const skip = append ? assets.length : 0;
      const response = await fetchWithAuth(`/schedule-a?trust_id=${selectedTrust.trust_id}&status=${status}&skip=${skip}&limit=${PAGE_SIZE}`);
      if (response.ok) {
        const data = await response.json();
        if (append) {
          setAssets(prev => [...prev, ...(data.items || data || [])]);
        } else {
          setAssets(data.items || data || []);
        }
        setAssetsTotal(data.total || 0);
      }
    } catch (error) {
      console.error('Failed to load assets:', error);
    } finally {
      setLoading(false);
      setLoadingMore(false);
    }
  };

  const handleLoadMoreAssets = () => {
    loadAssets(true);
  };

  const loadSummary = async () => {
    if (!selectedTrust) return;
    try {
      const response = await fetchWithAuth(`/schedule-a/summary/${selectedTrust.trust_id}`);
      if (response.ok) {
        setSummary(await response.json());
      }
    } catch (error) {
      console.error('Failed to load summary:', error);
    }
  };

  const handleDialogOpenChange = (open) => {
    if (open && isReadOnly) {
      showUpgradeModal('add assets to Trust Assets', 'button_click', 'schedule_a_page');
      return;
    }
    setDialogOpen(open);
    if (!open) resetForm();
  };

  const handleSubmit = async (e) => {
    e.preventDefault();

    // Pre-submit guard (TICKET-20261001-CLIENT-GUARDS): category required,
    // description required (server model field), value non-negative, date
    // parses — stops client-bad-input at the dialog instead of a 422.
    const guardError = validateScheduleAForm(formData);
    if (guardError) {
      toast.error(guardError);
      return;
    }
    
    const payload = {
      ...formData,
      trust_id: selectedTrust.trust_id,
      approximate_value: formData.approximate_value ? parseFloat(formData.approximate_value) : null
    };

    try {
      let response;
      if (editingAsset) {
        response = await fetchWithAuth(`/schedule-a/${editingAsset.item_id}`, {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload)
        });
      } else {
        response = await fetchWithAuth('/schedule-a', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload)
        });
      }

      if (response.ok) {
        toast.success(editingAsset ? 'Asset updated' : 'Asset added to Trust Assets');
        setDialogOpen(false);
        resetForm();
        loadAssets();
        loadSummary();
        // After a NEW asset is added via direct CRUD, prompt the user to document it with a resolution
        if (!editingAsset && formData.description) {
          setRecentAssetName(formData.description);
          setShowResolutionPrompt(true);
        }
      } else {
        const errBody = await response.json().catch(() => ({}));
        showError(toast, errBody || { detail: `Failed to save asset (${response.status})` }, { operation: 'save', page: 'ScheduleA' });
      }
    } catch (error) {
      showError(toast, error, { operation: 'save', page: 'ScheduleA' });
    }
  };

  const handleDelete = async (itemId) => {
    if (isReadOnly) {
      showUpgradeModal('delete assets', 'button_click', 'schedule_a_page');
      return;
    }
    if (!confirm('Are you sure you want to remove this asset from Trust Assets?')) return;
    
    try {
      const response = await fetchWithAuth(`/schedule-a/${itemId}`, { method: 'DELETE' });
      if (response.ok) {
        toast.success('Asset removed');
        loadAssets();
        loadSummary();
      } else {
        const errBody = await response.json().catch(() => ({}));
        showError(toast, errBody || { detail: 'Failed to delete asset' }, { operation: 'delete', page: 'ScheduleA' });
      }
    } catch (error) {
      showError(toast, error, { operation: 'delete', page: 'ScheduleA' });
    }
  };

  const handleConfirmDraft = async (itemId) => {
    try {
      const response = await fetchWithAuth(`/schedule-a/${itemId}/confirm`, { method: 'POST' });
      if (response.ok) {
        toast.success('Draft asset confirmed and activated');
        await loadAssets();
      } else {
        const errBody = await response.json().catch(() => ({}));
        showError(toast, errBody || { detail: 'Failed to confirm draft' }, { operation: 'confirm', page: 'ScheduleA' });
      }
    } catch (error) {
      showError(toast, error, { operation: 'confirm', page: 'ScheduleA' });
    }
  };

  const handleEdit = (asset) => {
    if (isReadOnly) {
      showUpgradeModal('edit assets', 'button_click', 'schedule_a_page');
      return;
    }
    setEditingAsset(asset);
    setFormData({
      category: asset.category,
      description: asset.description,
      identifier: asset.identifier,
      location: asset.location,
      approximate_value: asset.approximate_value || '',
      date_conveyed: asset.date_conveyed,
      last_valued_date: asset.last_valued_date || asset.date_conveyed || '',
      notes: asset.notes,
      minutes_ref: asset.minutes_ref || null
    });
    setDialogOpen(true);
  };

  // Quick action: record a fresh valuation as of today (resets the health-score
  // freshness clock without opening the full edit dialog).
  const handleMarkValued = async (asset) => {
    if (isReadOnly) {
      showUpgradeModal('update asset valuations', 'button_click', 'schedule_a_page');
      return;
    }
    try {
      const response = await fetchWithAuth(`/schedule-a/${asset.item_id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ last_valued_date: getLocalDateStr() })
      });
      if (response.ok) {
        toast.success(`Valuation recorded for ${asset.description}`);
        loadAssets();
        loadSummary();
      } else {
        const errBody = await response.json().catch(() => ({}));
        showError(toast, errBody || { detail: 'Failed to record valuation' }, { operation: 'mark-valued', page: 'ScheduleA' });
      }
    } catch (error) {
      showError(toast, error, { operation: 'mark-valued', page: 'ScheduleA' });
    }
  };

  const handleDisposeClick = (asset) => {
    if (isReadOnly) {
      showUpgradeModal('dispose assets', 'button_click', 'schedule_a_page');
      return;
    }
    setAssetToDispose(asset);
    setDisposeFormData({
      disposition_date: getLocalDateStr(),
      disposition_reason: 'sale',
      disposition_value: asset.approximate_value || '',
      disposition_recipient: '',
      disposition_notes: '',
      create_minutes: true
    });
    setDisposeDialogOpen(true);
  };

  const handleDisposeSubmit = async () => {
    if (!assetToDispose) return;

    if (disposeFormData.create_minutes) {
      // Navigate to disposition minutes template with pre-filled data
      const params = new URLSearchParams({
        asset_id: assetToDispose.item_id,
        asset_description: assetToDispose.description,
        disposition_date: disposeFormData.disposition_date,
        disposition_reason: disposeFormData.disposition_reason,
        disposition_value: disposeFormData.disposition_value || '',
        disposition_recipient: disposeFormData.disposition_recipient || '',
        disposition_notes: disposeFormData.disposition_notes || ''
      });
      navigate(`/minutes/template/disposition_of_asset?${params.toString()}`);
    } else {
      // Direct disposition without minutes
      try {
        const response = await fetchWithAuth(`/schedule-a/${assetToDispose.item_id}/dispose`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            disposition_date: disposeFormData.disposition_date,
            disposition_reason: disposeFormData.disposition_reason,
            disposition_value: disposeFormData.disposition_value ? parseFloat(disposeFormData.disposition_value) : null,
            disposition_recipient: disposeFormData.disposition_recipient,
            disposition_notes: disposeFormData.disposition_notes
          })
        });

        if (response.ok) {
          toast.success('Asset marked as disposed');
          setDisposeDialogOpen(false);
          setAssetToDispose(null);
          loadAssets();
          loadSummary();
        } else {
          const errBody = await response.json().catch(() => ({}));
          showError(toast, errBody || { detail: 'Failed to dispose asset' }, { operation: 'dispose', page: 'ScheduleA' });
        }
      } catch (error) {
        showError(toast, error, { operation: 'dispose', page: 'ScheduleA' });
      }
    }
  };

  const resetForm = () => {
    setEditingAsset(null);
    setFormData({
      category: 'real_property',
      description: '',
      identifier: '',
      location: '',
      approximate_value: '',
      date_conveyed: getLocalDateStr(),
      last_valued_date: getLocalDateStr(),
      notes: '',
      minutes_ref: null
    });
  };

  const formatValue = (value) => {
    if (!value) return 'Not disclosed';
    return new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' }).format(value);
  };

  const formatDate = (dateStr) => {
    if (!dateStr) return '—';
    try {
      const date = parseISO(dateStr);
      if (isNaN(date.getTime())) {
        const plainDate = new Date(dateStr);
        if (isNaN(plainDate.getTime())) {
          return dateStr;
        }
        return format(plainDate, 'MMM d, yyyy');
      }
      return format(date, 'MMM d, yyyy');
    } catch {
      return dateStr;
    }
  };

  const getCategoryInfo = (categoryValue) => {
    return ASSET_CATEGORIES.find(c => c.value === categoryValue) || ASSET_CATEGORIES[7];
  };

  const handleExportPDF = async () => {
    if (!selectedTrust) return;
    
    setExporting(true);
    try {
      const response = await fetchWithAuth(`/schedule-a/export/${selectedTrust.trust_id}/pdf`);
      if (response.ok) {
        const data = await response.json();
        const link = document.createElement('a');
        link.href = `data:application/pdf;base64,${data.pdf_base64}`;
        link.download = data.filename;
        document.body.appendChild(link);
        link.click();
        document.body.removeChild(link);
        toast.success('Trust Assets PDF downloaded');
      } else {
        toast.error('Failed to generate PDF. Please try again. If the problem continues, contact support@trustoffice.app.');
      }
    } catch (error) {
      console.error('Failed to export PDF:', error);
      showError(toast, error, { operation: 'export', page: 'ScheduleA' });
    } finally {
      setExporting(false);
    }
  };

  // ---- Per-asset resolution handlers (Phase 1) ----
  // Print = render a pinned DRAFT-watermarked PDF and open it for printing.
  // Printing never advances state; Record Execution is a separate explicit act.
  const handlePrintResolution = async (asset) => {
    setResolutionBusy(prev => ({ ...prev, [asset.item_id]: true }));
    try {
      const response = await fetchWithAuth(`/schedule-a/${asset.item_id}/resolution`);
      if (response.ok) {
        const data = await response.json();
        const blob = await (await fetch(`data:application/pdf;base64,${data.pdf_base64}`)).blob();
        const url = URL.createObjectURL(blob);
        window.open(url, '_blank');
        toast.success(`Resolution draft v${data.draft_version} rendered — DRAFT watermark until you record execution`);
        loadAssets();
      } else {
        const errBody = await response.json().catch(() => ({}));
        showError(toast, errBody || { detail: 'Failed to render resolution' }, { operation: 'print-resolution', page: 'ScheduleA' });
      }
    } catch (error) {
      showError(toast, error, { operation: 'print-resolution', page: 'ScheduleA' });
    } finally {
      setResolutionBusy(prev => ({ ...prev, [asset.item_id]: false }));
    }
  };

  const handleOpenExecute = (asset) => {
    setExecForm({ executed_at: getLocalDateStr(), executed_by: (selectedTrust?.trustees || [])[0] || '', confirm: false });
    setExecDialogAsset(asset);
  };

  const handleExecuteSubmit = async () => {
    if (!execDialogAsset || !execForm.confirm || !execForm.executed_by.trim()) return;
    try {
      const response = await fetchWithAuth(`/schedule-a/${execDialogAsset.item_id}/resolution/execute`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          executed_at: execForm.executed_at,
          executed_by: execForm.executed_by.trim(),
          confirm_user_assertion: execForm.confirm
        })
      });
      if (response.ok) {
        toast.success('Execution recorded (your assertion — TrustOffice cannot verify signing)');
        setExecDialogAsset(null);
        loadAssets();
      } else {
        const errBody = await response.json().catch(() => ({}));
        showError(toast, errBody || { detail: 'Failed to record execution' }, { operation: 'execute-resolution', page: 'ScheduleA' });
      }
    } catch (error) {
      showError(toast, error, { operation: 'execute-resolution', page: 'ScheduleA' });
    }
  };

  const handleOpenHistory = async (asset) => {
    setHistoryAsset(asset);
    setHistoryData(null);
    try {
      const response = await fetchWithAuth(`/schedule-a/${asset.item_id}/resolution/history`);
      if (response.ok) setHistoryData(await response.json());
    } catch (error) {
      console.error('Failed to load resolution history:', error);
    }
  };

  // Count assets by status
  const activeAssets = assets.filter(a => a.status !== 'disposed');
  const disposedAssets = assets.filter(a => a.status === 'disposed');

  // Group assets by category
  const groupedAssets = assets.reduce((acc, asset) => {
    const cat = asset.category;
    if (!acc[cat]) acc[cat] = [];
    acc[cat].push(asset);
    return acc;
  }, {});

  if (!selectedTrust) {
    return (
      <div className="main-layout">
        <Sidebar />
        <div className="main-content dot-grid">
          <div className="page-container">
            <div className="card-trust p-8 text-center">
              <p className="text-muted-foreground">Select a trust to view Trust Assets</p>
            </div>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="main-layout" data-testid="schedule-a-page">
      <Sidebar />
      <div className="main-content dot-grid mobile-layout-offset">
        
        <div className="page-container">
          {/* Header */}
          {/* Page Header (shared component) — actions include a Dialog, so it
              rides in the slot as a fragment (Dialog state stays page-level) */}
          <PageHeader
            title="Trust Assets"
            subtitle="Manage trust assets and corpus — add, update, or dispose of trust property with proper documentation"
            actions={
              <>
                <Button
                  variant="outline"
                  onClick={() => navigate('/minutes/template/acceptance_of_property?from=schedule-a')}
                  data-testid="create-resolution-btn"
                  className="btn-gold"
                >
                  <Gavel className="w-4 h-4 mr-2" />
                  Create Resolution
                </Button>
                <Dialog open={dialogOpen} onOpenChange={handleDialogOpenChange}>
                  <DialogTrigger asChild>
                    <Button className="btn-primary" data-testid="add-asset-btn">
                      <Plus className="w-4 h-4 mr-2" />
                      Add Asset
                    </Button>
                  </DialogTrigger>
                <DialogContent className="max-w-lg">
                  <DialogHeader>
                    <DialogTitle className="font-serif text-xl text-navy">
                      {editingAsset ? 'Edit Asset' : 'Add Asset to Trust Assets'}
                    </DialogTitle>
                  </DialogHeader>
                  <form onSubmit={handleSubmit} className="space-y-4 mt-4">
                    <div>
                      <FieldLabel
                        htmlFor="asset-category"
                        help={{
                          fieldId: 'asset-category',
                          label: 'Asset Category',
                          explanation: 'Choose the category that best describes the asset.',
                          example: 'Real estate for a house or land',
                          note: 'Each category includes a short description to help you choose.',
                        }}
                      >
                        Asset Category
                      </FieldLabel>
                      <Select value={formData.category} onValueChange={(v) => setFormData({ ...formData, category: v })}>
                        <SelectTrigger id="asset-category" className="mt-1">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          {ASSET_CATEGORIES.map(cat => (
                            <SelectItem key={cat.value} value={cat.value}>
                              <div className="flex flex-col">
                                <div className="flex items-center gap-2">
                                  <cat.icon className="w-4 h-4" />
                                  {cat.label}
                                </div>
                                <span className="text-xs text-muted-foreground">{cat.description}</span>
                              </div>
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </div>
                    
                    <div>
                      <FieldLabel
                        htmlFor="asset-description"
                        help={{
                          fieldId: 'asset-description',
                          label: 'Description',
                          explanation: 'Describe the asset so someone else could identify it.',
                          example: '2020 Toyota Camry, silver, four-door sedan',
                          note: 'For real estate, include the street address.',
                          usedIn: 'Schedule A',
                        }}
                      >
                        Description *
                      </FieldLabel>
                      <Input
                        id="asset-description"
                        value={formData.description}
                        onChange={(e) => setFormData({ ...formData, description: e.target.value })}
                        placeholder="2020 Toyota Camry, silver"
                        className="mt-1 input-trust"
                        required
                        aria-describedby="asset-description-micro"
                        data-testid="asset-description-input"
                      />
                      <p id="asset-description-micro" className="field-micro">
                        This description appears on Schedule A.
                      </p>
                    </div>

                    <div>
                      <FieldLabel
                        htmlFor="asset-identifier"
                        help={{
                          fieldId: 'asset-identifier',
                          label: 'Identifier / Serial Number',
                          explanation: 'Enter a number that identifies this specific asset.',
                          example: 'VIN: 1HGBH41JXMN109186',
                          note: 'Other identifiers include account numbers, serial numbers and trademark registration numbers. Leave blank if none applies.',
                        }}
                      >
                        Identifier / Serial Number
                      </FieldLabel>
                      <Input
                        id="asset-identifier"
                        value={formData.identifier}
                        onChange={(e) => setFormData({ ...formData, identifier: e.target.value })}
                        placeholder="VIN: 1HGBH41JXMN109186"
                        className="mt-1 input-trust"
                      />
                    </div>

                    <div>
                      <FieldLabel
                        htmlFor="asset-location"
                        help={{
                          fieldId: 'asset-location',
                          label: 'Location / Legal Description',
                          explanation: "Enter the property's address, legal description or financial institution.",
                          example: 'Lot 4, Block 2, Sunny Meadows Subdivision',
                          note: 'For financial accounts, enter the bank or brokerage name.',
                        }}
                      >
                        Location / Legal Description
                      </FieldLabel>
                      <Input
                        id="asset-location"
                        value={formData.location}
                        onChange={(e) => setFormData({ ...formData, location: e.target.value })}
                        placeholder="123 Main St, Provo, UT"
                        className="mt-1 input-trust"
                      />
                    </div>

                    <div className="grid grid-cols-2 gap-4">
                      <div>
                        <FieldLabel
                          htmlFor="asset-value"
                          help={{
                            fieldId: 'asset-value',
                            label: 'Approximate Value',
                            explanation: "Enter your best estimate of the asset's current market value.",
                            example: '$250,000',
                            note: 'An estimate is sufficient.',
                          }}
                        >
                          Approximate Value
                        </FieldLabel>
                        <Input
                          id="asset-value"
                          type="number"
                          value={formData.approximate_value}
                          onChange={(e) => setFormData({ ...formData, approximate_value: e.target.value })}
                          placeholder="250,000"
                          className="mt-1 input-trust"
                        />
                      </div>
                      <div>
                        <FieldLabel
                          htmlFor="asset-date-conveyed"
                          help={{
                            fieldId: 'asset-date-conveyed',
                            label: 'Date Conveyed',
                            explanation: 'Enter the transfer date, which may differ from the date you are adding this record.',
                            example: 'February 23, 2024',
                            note: 'Check the transfer documents if you are unsure.',
                          }}
                        >
                          Date Conveyed *
                        </FieldLabel>
                        <Input
                          id="asset-date-conveyed"
                          type="date"
                          value={formData.date_conveyed}
                          onChange={(e) => setFormData({ ...formData, date_conveyed: e.target.value })}
                          className="mt-1 input-trust"
                          required
                          aria-describedby="asset-date-conveyed-micro"
                        />
                        <p id="asset-date-conveyed-micro" className="field-micro">
                          Use the date ownership transferred to the trust.
                        </p>
                      </div>
                    </div>

                    <div>
                      <FieldLabel
                        htmlFor="asset-last-valued"
                        help={{
                          fieldId: 'asset-last-valued',
                          label: 'Last Valued',
                          explanation: "Enter the date you last reviewed the asset's value.",
                          example: 'February 23, 2024',
                          note: 'Update this date whenever you reassess the value.',
                          usedIn: 'Trust health score',
                        }}
                      >
                        Last Valued
                      </FieldLabel>
                      <Input
                        id="asset-last-valued"
                        type="date"
                        value={formData.last_valued_date}
                        onChange={(e) => setFormData({ ...formData, last_valued_date: e.target.value })}
                        className="mt-1 input-trust"
                        aria-describedby="asset-last-valued-micro"
                      />
                      <p id="asset-last-valued-micro" className="field-micro">
                        This date affects the trust&apos;s health score.
                      </p>
                    </div>

                    <div>
                      <FieldLabel
                        htmlFor="asset-notes"
                        help={{
                          fieldId: 'asset-notes',
                          label: 'Notes',
                          explanation: 'Add useful details that do not fit in the other fields.',
                          example: 'Appraisal dated February 23, 2024, stored in the Document Vault.',
                        }}
                      >
                        Notes
                      </FieldLabel>
                      <Textarea
                        id="asset-notes"
                        value={formData.notes}
                        onChange={(e) => setFormData({ ...formData, notes: e.target.value })}
                        placeholder="Additional details about this asset"
                        className="mt-1"
                        rows={2}
                      />
                    </div>

                    <div className="flex justify-end gap-3 pt-4">
                      <Button type="button" variant="outline" onClick={() => { setDialogOpen(false); resetForm(); }}>
                        Cancel
                      </Button>
                      <Button type="submit" className="btn-primary" data-testid="save-asset-btn">
                        {editingAsset ? 'Update Asset' : 'Add Asset'}
                      </Button>
                    </div>
                  </form>
                </DialogContent>
                </Dialog>
                </>
                }
                />

                {/* Resolution suggestion banner — shown after a direct asset add */}
          {showResolutionPrompt && (
            <div className="card-trust p-4 mb-6 border-gold/30" data-testid="resolution-prompt-banner">
              <div className="flex items-start gap-3">
                <div className="w-10 h-10 bg-gold/10 flex items-center justify-center flex-shrink-0">
                  <Gavel className="w-5 h-5 text-gold" />
                </div>
                <div className="flex-1">
                  <h3 className="font-serif text-navy text-sm font-semibold mb-1">
                    Document this contribution with a trustee resolution?
                  </h3>
                  <p className="text-sm text-muted-foreground mb-3">
                    {recentAssetName ? `"${recentAssetName}" was ` : 'An asset was '}added directly to Trust Assets. 
                    Generate a formal trustee resolution with WHEREAS/RESOLVED language to properly document the contribution into the trust.
                  </p>
                  <div className="flex flex-wrap gap-3">
                    <Button
                      className="btn-gold"
                      size="sm"
                      onClick={() => navigate(`/minutes/template/acceptance_of_property?from=schedule-a${recentAssetName ? `&asset_name=${encodeURIComponent(recentAssetName)}` : ''}`)}
                      data-testid="resolution-prompt-create"
                    >
                      <Gavel className="w-4 h-4 mr-2" />
                      Create Resolution
                    </Button>
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => setShowResolutionPrompt(false)}
                    >
                      Maybe later
                    </Button>
                  </div>
                </div>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => setShowResolutionPrompt(false)}
                  className="text-muted-foreground hover:text-navy flex-shrink-0"
                  aria-label="Dismiss"
                  data-testid="resolution-prompt-dismiss"
                >
                  <X className="w-4 h-4" />
                </Button>
              </div>
            </div>
          )}

          {/* Summary Cards */}
          {summary && (
            <div className="mb-8">
              <div className="flex items-center justify-between mb-4">
                <p className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">Trust Assets Summary</p>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={handleExportPDF}
                  disabled={exporting || assets.length === 0}
                  data-testid="export-pdf-btn"
                >
                  <FileDown className="w-4 h-4 mr-2" />
                  {exporting ? 'Exporting...' : 'Export PDF'}
                </Button>
              </div>
              <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
                <div className="card-trust p-4">
                  <p className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground mb-1">Active Assets</p>
                  <p className="font-serif text-2xl text-navy">{activeAssets.length}</p>
                </div>
                <div className="card-trust p-4">
                  <p className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground mb-1">Total Value</p>
                  <p className="font-serif text-2xl text-navy">{formatValue(summary.total_value)}</p>
                </div>
                <div className="card-trust p-4">
                  <p className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground mb-1">Categories</p>
                  <p className="font-serif text-2xl text-navy">{Object.keys(summary.categories || {}).length}</p>
                </div>
                <div className="card-trust p-4">
                  <p className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground mb-1">Disposed</p>
                  <p className="font-serif text-2xl text-warning">{disposedAssets.length}</p>
                </div>
              </div>
            </div>
          )}

          {/* Tabs for Active/All */}
          <Tabs value={activeTab} onValueChange={setActiveTab} className="mb-6">
            <TabsList className="grid w-full max-w-xs grid-cols-2">
              <TabsTrigger value="active" data-testid="tab-active">
                Active ({activeAssets.length})
              </TabsTrigger>
              <TabsTrigger value="all" data-testid="tab-all">
                All ({assets.length})
              </TabsTrigger>
            </TabsList>
          </Tabs>

          {/* Assets by Category */}
          {loading ? (
            <div className="space-y-4">
              {[1, 2, 3].map(i => (
                <div key={i} className="card-trust p-6 animate-pulse">
                  <div className="h-6 bg-muted rounded w-1/4 mb-4"></div>
                  <div className="h-4 bg-muted rounded w-3/4"></div>
                </div>
              ))}
            </div>
          ) : assets.length === 0 ? (
            <div className="card-trust corner-mark p-12 text-center">
              <Package className="w-12 h-12 mx-auto mb-4 text-muted-foreground" />
              <h3 className="font-serif text-xl text-navy mb-2">No Assets Yet</h3>
              <p className="text-muted-foreground mb-6">
                Add assets to Trust Assets to track the trust corpus
              </p>
              <Button className="btn-primary" onClick={() => handleDialogOpenChange(true)}>
                <Plus className="w-4 h-4 mr-2" />
                Add First Asset
              </Button>
            </div>
          ) : (
            <div className="space-y-6">
              {ASSET_CATEGORIES.map(category => {
                const categoryAssets = groupedAssets[category.value] || [];
                if (categoryAssets.length === 0) return null;
                
                const CategoryIcon = category.icon;
                const categoryTotal = categoryAssets
                  .filter(a => a.status !== 'disposed')
                  .reduce((sum, a) => sum + (a.approximate_value || 0), 0);
                
                return (
                  <div key={category.value} className="card-trust">
                    <div className="flex items-center justify-between p-4 border-b border-border">
                      <div className="flex items-center gap-3">
                        <div className="w-10 h-10 bg-navy/10 flex items-center justify-center">
                          <CategoryIcon className="w-5 h-5 text-navy" />
                        </div>
                        <div>
                          <h3 className="font-serif text-lg text-navy">{category.label}</h3>
                          <p className="text-xs text-muted-foreground">{category.description} · {categoryAssets.length} item{categoryAssets.length !== 1 ? 's' : ''}</p>
                        </div>
                      </div>
                      <div className="text-right">
                        <p className="font-mono text-sm text-navy">{formatValue(categoryTotal)}</p>
                        <p className="text-xs text-muted-foreground">active value</p>
                      </div>
                    </div>
                    <div className="overflow-x-auto table-scroll-wrapper">
                      <table className="trust-table w-full">
                        <thead>
                          <tr>
                            <th className="text-left p-3">Description</th>
                            <th className="text-left p-3 hidden md:table-cell">Identifier</th>
                            <th className="text-left p-3 hidden lg:table-cell">Location</th>
                            <th className="text-right p-3">Value</th>
                            <th className="text-center p-3 hidden md:table-cell">Date</th>
                            <th className="text-center p-3">Status</th>
                            <th className="text-center p-3">Actions</th>
                          </tr>
                        </thead>
                        <tbody>
                          {categoryAssets.map(asset => (
                            <tr key={asset.item_id} className={`border-t border-border ${asset.status === 'disposed' ? 'opacity-60 bg-muted/30' : ''}`}>
                              <td className="p-3">
                                <p className="font-medium text-navy">{asset.description}</p>
                                {asset.notes && <p className="text-xs text-muted-foreground mt-1 line-clamp-1">{asset.notes}</p>}
                                {asset.minutes_ref && (
                                  <Link 
                                    to={`/minutes/${asset.minutes_ref}`}
                                    className="text-xs text-gold hover:underline mt-1 flex items-center gap-1"
                                  >
                                    Added via Minutes <ExternalLink className="w-3 h-3" />
                                  </Link>
                                )}
                                {asset.disposition_minutes_ref && (
                                  <Link 
                                    to={`/minutes/${asset.disposition_minutes_ref}`}
                                    className="text-xs text-warning hover:underline mt-1 flex items-center gap-1"
                                    data-testid={`disposition-minutes-link-${asset.item_id}`}
                                  >
                                    Disposition Minutes <ExternalLink className="w-3 h-3" />
                                  </Link>
                                )}
                              </td>
                              <td className="p-3 font-mono text-sm hidden md:table-cell">{asset.identifier || '—'}</td>
                              <td className="p-3 text-sm hidden lg:table-cell">{asset.location || '—'}</td>
                              <td className="p-3 text-right font-mono">{formatValue(asset.approximate_value)}</td>
                              <td className="p-3 text-center text-sm hidden md:table-cell">
                                {formatDate(asset.date_conveyed)}
                                {asset.disposition_date && (
                                  <div className="text-xs text-warning">
                                    Disposed: {formatDate(asset.disposition_date)}
                                  </div>
                                )}
                              </td>
                              <td className="p-3 text-center">
                                {asset.status === 'disposed' ? (
                                  <span className="inline-flex items-center px-2 py-1 rounded-full text-xs font-medium bg-warning/10 text-warning dark:bg-warning/20 dark:text-warning" data-testid={`status-badge-${asset.item_id}`}>
                                    Disposed
                                  </span>
                                ) : asset.status === 'draft' ? (
                                  <span className="inline-flex items-center px-2 py-1 rounded-full text-xs font-medium bg-gold/10 text-gold dark:bg-gold/20 dark:text-gold" data-testid={`status-badge-${asset.item_id}`}>
                                    Draft from Minutes
                                  </span>
                                ) : (
                                  <span className="inline-flex items-center px-2 py-1 rounded-full text-xs font-medium bg-success/10 text-success dark:bg-success/20 dark:text-success" data-testid={`status-badge-${asset.item_id}`}>
                                    Active
                                  </span>
                                )}
                                {/* Per-asset resolution chip (Phase 1) — "Executed" is a recorded
                                    trustee assertion, never a verified signature. */}
                                <div className="mt-1">
                                  {(asset.resolution_status || 'none') === 'none' ? (
                                    <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-medium bg-muted text-muted-foreground" data-testid={`resolution-chip-${asset.item_id}`}>
                                      Resolution: None
                                    </span>
                                  ) : asset.resolution_status === 'draft' ? (
                                    <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-medium bg-gold/10 text-gold" data-testid={`resolution-chip-${asset.item_id}`}>
                                      Resolution: Draft v{asset.resolution_draft_version}
                                    </span>
                                  ) : asset.resolution_status === 'executed' ? (
                                    <span
                                      className="inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-medium bg-success/10 text-success"
                                      title="TrustOffice cannot verify signing; the signed paper original is the instrument"
                                      data-testid={`resolution-chip-${asset.item_id}`}
                                    >
                                      Executed{asset.resolution_stale ? ' • Stale' : ''} — as recorded by trustee
                                    </span>
                                  ) : (
                                    <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-medium bg-muted text-muted-foreground" data-testid={`resolution-chip-${asset.item_id}`}>
                                      Resolution: Void
                                    </span>
                                  )}
                                </div>
                              </td>
                              <td className="p-3 text-center">
                                {asset.status === 'draft' ? (
                                  <div className="flex justify-center gap-1">
                                    <Button
                                      size="sm"
                                      className="btn-primary"
                                      onClick={() => handleConfirmDraft(asset.item_id)}
                                      title="Confirm this draft asset"
                                      data-testid={`confirm-asset-${asset.item_id}`}
                                    >
                                      Confirm
                                    </Button>
                                    <Button
                                      size="sm"
                                      variant="ghost"
                                      className="text-error hover:text-error"
                                      onClick={() => handleDelete(asset.item_id)}
                                      title="Delete draft"
                                      data-testid={`delete-asset-${asset.item_id}`}
                                    >
                                      <Trash2 className="w-4 h-4" />
                                    </Button>
                                  </div>
                                ) : asset.status !== 'disposed' ? (
                                  <div className="flex justify-center gap-1">
                                    <Button
                                      size="sm"
                                      variant="ghost"
                                      onClick={() => handleEdit(asset)}
                                      title="Edit asset"
                                      data-testid={`edit-asset-${asset.item_id}`}
                                    >
                                      <Edit className="w-4 h-4" />
                                    </Button>
                                    <Button
                                      size="sm"
                                      variant="ghost"
                                      onClick={() => handleMarkValued(asset)}
                                      title="Mark valued today"
                                      data-testid={`mark-valued-${asset.item_id}`}
                                    >
                                      <CheckCircle2 className="w-4 h-4" />
                                    </Button>
                                    <Button
                                      size="sm"
                                      variant="ghost"
                                      className="text-warning hover:text-warning hover:bg-warning/10"
                                      onClick={() => handleDisposeClick(asset)}
                                      title="Dispose/Sell asset"
                                      data-testid={`dispose-asset-${asset.item_id}`}
                                    >
                                      <Ban className="w-4 h-4" />
                                    </Button>
                                    <Button
                                      size="sm"
                                      variant="ghost"
                                      className="text-error hover:text-error"
                                      onClick={() => handleDelete(asset.item_id)}
                                      title="Delete asset"
                                      data-testid={`delete-asset-${asset.item_id}`}
                                    >
                                      <Trash2 className="w-4 h-4" />
                                    </Button>
                                  </div>
                                ) : (
                                  <span className="text-xs text-muted-foreground">—</span>
                                )}
                                {/* Per-asset resolution actions (Phase 1) */}
                                {asset.status !== 'draft' && asset.status !== 'disposed' && (
                                  <div className="flex flex-wrap justify-center gap-1 mt-2">
                                    <Button
                                      size="sm"
                                      variant="outline"
                                      className="text-xs px-2 py-1 h-7"
                                      disabled={!!resolutionBusy[asset.item_id]}
                                      onClick={() => handlePrintResolution(asset)}
                                      title="Render a DRAFT-watermarked one-page resolution for wet-ink signing"
                                      data-testid={`print-resolution-${asset.item_id}`}
                                    >
                                      <FileDown className="w-3 h-3 mr-1" />
                                      {resolutionBusy[asset.item_id] ? 'Rendering…' : 'Print Resolution'}
                                    </Button>
                                    {(asset.resolution_status === 'draft' || asset.resolution_stale) && (
                                      <Button
                                        size="sm"
                                        variant="outline"
                                        className="text-xs px-2 py-1 h-7 text-gold border-gold/40"
                                        onClick={() => handleOpenExecute(asset)}
                                        data-testid={`record-execution-${asset.item_id}`}
                                      >
                                        Record Execution
                                      </Button>
                                    )}
                                    {asset.resolution_status && asset.resolution_status !== 'none' && (
                                      <Button
                                        size="sm"
                                        variant="ghost"
                                        className="text-xs px-2 py-1 h-7"
                                        onClick={() => handleOpenHistory(asset)}
                                        data-testid={`resolution-history-${asset.item_id}`}
                                      >
                                        History
                                      </Button>
                                    )}
                                  </div>
                                )}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                );
              })}
            </div>
          )}

          {/* Load More button for assets */}
          {assets.length > 0 && assets.length < assetsTotal && (
            <div className="flex justify-center mt-6">
              <Button
                onClick={handleLoadMoreAssets}
                disabled={loadingMore}
                className="btn-secondary"
                data-testid="load-more-assets"
              >
                {loadingMore ? 'Loading...' : `Load More (${assetsTotal - assets.length} remaining)`}
              </Button>
            </div>
          )}
        </div>
      </div>
      <MobileBottomNav />

      {/* Dispose Asset Dialog */}
      <Dialog open={disposeDialogOpen} onOpenChange={setDisposeDialogOpen}>
        <DialogContent className="max-w-md" data-testid="dispose-asset-dialog">
          <DialogHeader>
            <DialogTitle className="font-serif text-xl text-navy">
              Dispose / Sell Asset
            </DialogTitle>
            <DialogDescription>
              Mark this asset as disposed and optionally create minutes to document the transaction.
            </DialogDescription>
          </DialogHeader>
          
          {assetToDispose && (
            <div className="space-y-4 mt-4">
              <div className="bg-muted/50 p-3 rounded">
                <p className="font-mono text-xs uppercase tracking-widest text-muted-foreground mb-1">Asset</p>
                <p className="font-medium text-navy">{assetToDispose.description}</p>
                <p className="text-sm text-muted-foreground">{getCategoryInfo(assetToDispose.category).label}</p>
                {assetToDispose.approximate_value && (
                  <p className="text-sm font-mono mt-1">{formatValue(assetToDispose.approximate_value)}</p>
                )}
              </div>

              <div>
                <Label className="label-trust">Disposition Type</Label>
                <Select 
                  value={disposeFormData.disposition_reason} 
                  onValueChange={(v) => setDisposeFormData({ ...disposeFormData, disposition_reason: v })}
                >
                  <SelectTrigger className="mt-1">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="sale">Sale</SelectItem>
                    <SelectItem value="transfer">Transfer</SelectItem>
                    <SelectItem value="donation">Donation</SelectItem>
                    <SelectItem value="destruction">Destruction/Loss</SelectItem>
                  </SelectContent>
                </Select>
              </div>

              <div>
                <Label className="label-trust">Disposition Date</Label>
                <Input
                  type="date"
                  value={disposeFormData.disposition_date}
                  onChange={(e) => setDisposeFormData({ ...disposeFormData, disposition_date: e.target.value })}
                  className="mt-1 input-trust"
                />
              </div>

              <div>
                <Label className="label-trust">
                  {disposeFormData.disposition_reason === 'sale' ? 'Sale Price' : 'Fair Market Value'}
                </Label>
                <Input
                  type="number"
                  value={disposeFormData.disposition_value}
                  onChange={(e) => setDisposeFormData({ ...disposeFormData, disposition_value: e.target.value })}
                  placeholder="$0.00"
                  className="mt-1 input-trust"
                />
              </div>

              {disposeFormData.disposition_reason !== 'destruction' && (
                <div>
                  <Label className="label-trust">
                    {disposeFormData.disposition_reason === 'sale' ? 'Buyer Name' : 'Recipient Name'}
                  </Label>
                  <Input
                    value={disposeFormData.disposition_recipient}
                    onChange={(e) => setDisposeFormData({ ...disposeFormData, disposition_recipient: e.target.value })}
                    placeholder="Optional"
                    className="mt-1 input-trust"
                  />
                </div>
              )}

              <div>
                <Label className="label-trust">Notes</Label>
                <Textarea
                  value={disposeFormData.disposition_notes}
                  onChange={(e) => setDisposeFormData({ ...disposeFormData, disposition_notes: e.target.value })}
                  placeholder="Additional details about the disposition..."
                  className="mt-1"
                  rows={2}
                />
              </div>

              <div className="flex items-center space-x-2 pt-2 border-t">
                <Checkbox
                  id="create-minutes"
                  checked={disposeFormData.create_minutes}
                  onCheckedChange={(checked) => setDisposeFormData({ ...disposeFormData, create_minutes: checked })}
                />
                <label
                  htmlFor="create-minutes"
                  className="text-sm font-medium leading-none cursor-pointer"
                >
                  Create minutes for this disposition
                </label>
              </div>
              
              {disposeFormData.create_minutes && (
                <p className="text-xs text-muted-foreground pl-6">
                  You'll be taken to the disposition minutes template with this information pre-filled.
                </p>
              )}
            </div>
          )}

          <DialogFooter className="mt-6">
            <Button variant="outline" onClick={() => setDisposeDialogOpen(false)}>
              Cancel
            </Button>
            <Button 
              onClick={handleDisposeSubmit}
              className={disposeFormData.create_minutes ? "btn-primary" : "btn-gold"}
              data-testid="confirm-dispose-btn"
            >
              {disposeFormData.create_minutes ? (
                <>
                  Continue to Minutes
                  <ArrowRight className="w-4 h-4 ml-2" />
                </>
              ) : (
                'Mark as Disposed'
              )}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      {/* Record Execution Dialog — records the trustee's ASSERTION of wet-ink
          signing. TrustOffice never claims or verifies a signature. */}
      <Dialog open={!!execDialogAsset} onOpenChange={(open) => { if (!open) setExecDialogAsset(null); }}>
        <DialogContent className="max-w-md" data-testid="record-execution-dialog">
          <DialogHeader>
            <DialogTitle className="font-serif text-xl text-navy">Record Execution</DialogTitle>
            <DialogDescription>
              This records that you signed the printed resolution. TrustOffice cannot verify signing;
              the signed paper original is the instrument.
            </DialogDescription>
          </DialogHeader>
          {execDialogAsset && (
            <div className="space-y-4 mt-4">
              <div className="bg-muted/50 p-3 rounded">
                <p className="font-medium text-navy">{execDialogAsset.description}</p>
                <p className="text-xs text-muted-foreground">Draft v{execDialogAsset.resolution_draft_version}</p>
              </div>
              <div>
                <Label className="label-trust">Date Signed</Label>
                <Input
                  type="date"
                  value={execForm.executed_at}
                  onChange={(e) => setExecForm({ ...execForm, executed_at: e.target.value })}
                  className="mt-1 input-trust"
                  data-testid="execution-date-input"
                />
              </div>
              <div>
                <Label className="label-trust">Signed By (trustee)</Label>
                <Input
                  value={execForm.executed_by}
                  onChange={(e) => setExecForm({ ...execForm, executed_by: e.target.value })}
                  placeholder="Trustee name"
                  className="mt-1 input-trust"
                  data-testid="execution-by-input"
                />
              </div>
              <div className="flex items-start space-x-2 pt-2 border-t">
                <Checkbox
                  id="confirm-execution"
                  checked={execForm.confirm}
                  onCheckedChange={(checked) => setExecForm({ ...execForm, confirm: !!checked })}
                  data-testid="confirm-execution-checkbox"
                />
                <label htmlFor="confirm-execution" className="text-sm leading-snug cursor-pointer">
                  I confirm that I signed the printed resolution in wet ink. I understand TrustOffice
                  only records my assertion and cannot verify signing.
                </label>
              </div>
            </div>
          )}
          <DialogFooter className="mt-6">
            <Button variant="outline" onClick={() => setExecDialogAsset(null)}>Cancel</Button>
            <Button
              className="btn-gold"
              disabled={!execForm.confirm || !execForm.executed_by.trim()}
              onClick={handleExecuteSubmit}
              data-testid="confirm-execution-submit"
            >
              Record Execution
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Resolution History — compact popover-style dialog, newest first */}
      <Dialog open={!!historyAsset} onOpenChange={(open) => { if (!open) setHistoryAsset(null); }}>
        <DialogContent className="max-w-md" data-testid="resolution-history-dialog">
          <DialogHeader>
            <DialogTitle className="font-serif text-xl text-navy">Resolution History</DialogTitle>
            <DialogDescription>{historyAsset?.description}</DialogDescription>
          </DialogHeader>
          <div className="mt-2 max-h-80 overflow-y-auto">
            {!historyData ? (
              <p className="text-sm text-muted-foreground">Loading…</p>
            ) : historyData.events.length === 0 ? (
              <p className="text-sm text-muted-foreground">No resolution events yet.</p>
            ) : (
              <ul className="space-y-2">
                {historyData.events.map((evt, i) => (
                  <li key={i} className="text-sm border-l-2 border-gold/40 pl-3 py-1">
                    <p className="font-medium text-navy capitalize">{evt.event.replace('_', ' ')}</p>
                    <p className="text-xs text-muted-foreground">{evt.at || ''}</p>
                    {evt.draft_version && <p className="text-xs">Draft v{evt.draft_version}</p>}
                    {evt.executed_by && <p className="text-xs">By: {evt.executed_by} (user assertion)</p>}
                    {evt.reason && <p className="text-xs">Reason: {evt.reason}</p>}
                    {evt.pdf_hash && <p className="text-[10px] font-mono text-muted-foreground">hash {evt.pdf_hash.slice(0, 16)}…</p>}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}
