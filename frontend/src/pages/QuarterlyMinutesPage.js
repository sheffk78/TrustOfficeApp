/**
 * QuarterlyMinutesPage.js
 *
 * Phase-1 quarterly minutes auto-assembly digest.
 * Replaces the legacy QuarterlyReviewFields blank-scalar form with:
 *   - Quarter-detected scan (GET /quarterly-scan)
 *   - Overdue-quarter banner
 *   - 5-group digest with select-all / per-item uncheck + material-exclusion reasons
 *   - Manual off-system item add
 *   - Quiet-quarter screen
 *   - Totals pre-fill
 *   - Draft watermark + finalize block
 *   - Attestation checkbox
 *   - Duplicate-quarter warning
 */
import React, { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAuth } from '@/context/AuthContext';
import { Sidebar } from '@/components/Sidebar';
import { MobileBottomNav } from '@/components/MobileBottomNav';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Textarea } from '@/components/ui/textarea';
import { Checkbox } from '@/components/ui/checkbox';
import { Accordion, AccordionItem, AccordionTrigger, AccordionContent } from '@/components/ui/accordion';
import { fetchWithAuth } from '@/utils/api';
import { toast } from 'sonner';
import { showError } from '../utils/errors';
import { formatCurrency, parseCurrencyInput } from './minutesTemplateForm/constants';
import {
  ArrowLeft,
  AlertTriangle,
  FileText,
  CheckCircle2,
  ChevronRight,
  Plus,
  Save,
  Eye,
  Download,
  CalendarDays,
  AlertOctagon,
} from 'lucide-react';

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function getCurrentQuarter(d = new Date()) {
  const month = d.getMonth() + 1; // 1-12
  const year = d.getFullYear();
  const q = Math.ceil(month / 3);
  return { year, quarter: q };
}

function quarterLabel(q, year) {
  return `Q${q} ${year}`;
}

function formatDateShort(iso) {
  if (!iso) return '';
  const d = new Date(iso + 'T00:00:00');
  if (isNaN(d)) return iso;
  return d.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' });
}

function formatAmount(n) {
  if (n === null || n === undefined) return '';
  return formatCurrency(n);
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

export default function QuarterlyMinutesPage() {
  const navigate = useNavigate();
  const { selectedTrust } = useAuth();

  const [loading, setLoading] = useState(true);
  const [scanError, setScanError] = useState(null);

  // Quarter currently being viewed
  const [year, setYear] = useState(() => getCurrentQuarter().year);
  const [quarter, setQuarter] = useState(() => getCurrentQuarter().quarter);

  // Scan payload
  const [scanData, setScanData] = useState(null);

  // Existing minutes for this quarter (duplicate warning)
  const [existingMinutes, setExistingMinutes] = useState([]);

  // Selection state: Map<item_id, boolean>
  const [includedMap, setIncludedMap] = useState({});
  // Exclusion reasons: Map<item_id, string>
  const [reasonMap, setReasonMap] = useState({});
  // Manual items added by user
  const [manualItems, setManualItems] = useState([]);

  // Totals (pre-filled from scan summary, editable)
  const [totals, setTotals] = useState({
    total_income: '',
    total_expenses: '',
    total_distributions: '',
    beginning_balance: '',
    ending_balance: '',
  });

  // Attestation
  const [attestationChecked, setAttestationChecked] = useState(false);

  // Preview / generation
  const [previewMode, setPreviewMode] = useState(false);
  const [generatedDoc, setGeneratedDoc] = useState('');
  const [minutesId, setMinutesId] = useState(null);
  const [generating, setGenerating] = useState(false);

  // -------------------------------------------------------------------------
  // Load scan + existing minutes
  // -------------------------------------------------------------------------
  useEffect(() => {
    if (!selectedTrust?.trust_id) {
      setLoading(false);
      return;
    }
    loadScan(year, quarter);
    checkExisting(year, quarter);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedTrust?.trust_id, year, quarter]);

  const loadScan = async (y, q) => {
    setLoading(true);
    setScanError(null);
    try {
      const res = await fetchWithAuth(`/quarterly-scan/${selectedTrust.trust_id}?year=${y}&quarter=${q}`);
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || `Scan failed (${res.status})`);
      }
      const data = await res.json();
      setScanData(data);
      // Initialize inclusion map from included_default
      const map = {};
      (data.groups || []).forEach((g) => {
        (g.items || []).forEach((it) => {
          map[it.item_id] = it.included_default !== false;
        });
      });
      setIncludedMap(map);
      setReasonMap({});
      setManualItems([]);
      // Pre-fill totals from summary
      const s = data.summary || {};
      setTotals({
        total_income: s.total_income != null ? String(s.total_income) : '',
        total_expenses: s.total_expenses != null ? String(s.total_expenses) : '',
        total_distributions: s.total_distributions != null ? String(s.total_distributions) : '',
        beginning_balance: '',
        ending_balance: '',
      });
      setAttestationChecked(false);
      setPreviewMode(false);
      setGeneratedDoc('');
      setMinutesId(null);
    } catch (e) {
      setScanError(e.message);
      showError(toast, e, { operation: 'scan', page: 'QuarterlyMinutes' });
    } finally {
      setLoading(false);
    }
  };

  const checkExisting = async (y, q) => {
    if (!selectedTrust) return;
    try {
      const res = await fetchWithAuth(`/minutes?trust_id=${selectedTrust.trust_id}`);
      if (!res.ok) return;
      const all = await res.json();
      // Heuristic: filter to quarterly_review for same year/quarter
      const dupes = (all || []).filter((m) => {
        const td = m.template_data || {};
        return m.template_type === 'quarterly_review' && String(td.year) === String(y) && String(td.quarter) === `Q${q}`;
      });
      setExistingMinutes(dupes);
    } catch {
      // non-blocking
    }
  };

  // -------------------------------------------------------------------------
  // Selection helpers
  // -------------------------------------------------------------------------
  const allItems = useMemo(() => {
    const out = [];
    (scanData?.groups || []).forEach((g) => out.push(...(g.items || [])));
    return out;
  }, [scanData]);

  const includedCount = useMemo(() => {
    return allItems.filter((it) => includedMap[it.item_id]).length;
  }, [allItems, includedMap]);

  const totalCount = allItems.length;

  const groupIncludedCount = (groupItems) =>
    groupItems.filter((it) => includedMap[it.item_id]).length;

  const toggleItem = (item) => {
    const next = !includedMap[item.item_id];
    setIncludedMap((prev) => ({ ...prev, [item.item_id]: next }));
    if (next) {
      // re-including: clear any reason
      setReasonMap((prev) => {
        const copy = { ...prev };
        delete copy[item.item_id];
        return copy;
      });
    }
  };

  const setReason = (itemId, reason) => {
    setReasonMap((prev) => ({ ...prev, [itemId]: reason }));
  };

  const selectAll = () => {
    const next = {};
    allItems.forEach((it) => { next[it.item_id] = true; });
    setIncludedMap(next);
    setReasonMap({});
  };

  const clearAll = () => {
    const next = {};
    allItems.forEach((it) => { next[it.item_id] = false; });
    setIncludedMap(next);
  };

  const anyMaterialExcludedWithoutReason = useMemo(() => {
    return allItems.some((it) => {
      if (includedMap[it.item_id]) return false;
      if (!it.material) return false;
      const reason = (reasonMap[it.item_id] || '').trim();
      return !reason;
    });
  }, [allItems, includedMap, reasonMap]);

  // -------------------------------------------------------------------------
  // Manual items
  // -------------------------------------------------------------------------
  const addManualItem = () => {
    setManualItems((prev) => [
      ...prev,
      { tempId: `manual-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`, label: '', date: '', amount: '', note: '' },
    ]);
  };

  const updateManualItem = (tempId, field, value) => {
    setManualItems((prev) => prev.map((m) => (m.tempId === tempId ? { ...m, [field]: value } : m)));
  };

  const removeManualItem = (tempId) => {
    setManualItems((prev) => prev.filter((m) => m.tempId !== tempId));
  };

  // -------------------------------------------------------------------------
  // Generate
  // -------------------------------------------------------------------------
  const handleGenerate = async () => {
    if (!selectedTrust) return;
    if (anyMaterialExcludedWithoutReason) {
      toast.error('Please provide a reason for each excluded material item.');
      return;
    }

    setGenerating(true);
    try {
      const quarterlyChangeItems = [];
      // System items
      allItems.forEach((it) => {
        const status = includedMap[it.item_id] ? 'included' : 'excluded';
        const entry = {
          item_id: it.item_id,
          type: it.type,
          label: it.label,
          amount: it.amount,
          date: it.date,
          provenance: it.provenance,
          status,
          source_collection: it.source_collection,
          source_ref: it.source_ref,
        };
        if (status === 'excluded' && it.material) {
          entry.exclusion_reason = reasonMap[it.item_id] || '';
        }
        quarterlyChangeItems.push(entry);
      });
      // Manual items
      manualItems.forEach((m) => {
        quarterlyChangeItems.push({
          item_id: m.tempId,
          type: 'manual',
          label: m.label,
          amount: m.amount ? parseFloat(m.amount) || null : null,
          date: m.date || null,
          provenance: 'Manual entry',
          status: 'included',
          source_collection: 'manual',
          source_ref: null,
        });
      });

      const templateData = {
        quarter: `Q${quarter}`,
        year: String(year),
        beginning_balance: parseFloat(totals.beginning_balance) || 0,
        ending_balance: parseFloat(totals.ending_balance) || 0,
        income_received: parseFloat(totals.total_income) || 0,
        expenses_paid: parseFloat(totals.total_expenses) || 0,
        distributions_made: parseFloat(totals.total_distributions) || 0,
        discussion_items: [],
        action_items: [],
        quarterly_change_items: quarterlyChangeItems,
      };

      const res = await fetchWithAuth('/minutes-templates', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          trust_id: selectedTrust.trust_id,
          template_type: 'quarterly_review',
          template_data: templateData,
        }),
      });

      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || 'Generation failed');
      }
      const result = await res.json();
      setGeneratedDoc(result.generated_document);
      setMinutesId(result.minutes_id);
      setPreviewMode(true);
      toast.success('Quarterly record generated');
    } catch (e) {
      showError(toast, e, { operation: 'generate', page: 'QuarterlyMinutes' });
    } finally {
      setGenerating(false);
    }
  };

  const handleSaveMinutes = async () => {
    if (!minutesId) return;
    setGenerating(true);
    try {
      const res = await fetchWithAuth(`/minutes-templates/${minutesId}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ generated_document: generatedDoc, status: 'final' }),
      });
      if (res.ok) {
        toast.success('Quarterly record saved');
        navigate('/minutes');
      } else {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || 'Save failed');
      }
    } catch (e) {
      showError(toast, e, { operation: 'save', page: 'QuarterlyMinutes' });
    } finally {
      setGenerating(false);
    }
  };

  const handleDownloadPDF = async () => {
    if (!minutesId) return;
    try {
      const res = await fetchWithAuth(`/minutes-templates/${minutesId}/pdf`);
      if (res.ok) {
        const data = await res.json();
        const link = document.createElement('a');
        link.href = `data:application/pdf;base64,${data.pdf_base64}`;
        link.download = data.filename;
        link.click();
        toast.success('PDF downloaded');
      }
    } catch (e) {
      showError(toast, e, { operation: 'download', page: 'QuarterlyMinutes' });
    }
  };

  // -------------------------------------------------------------------------
  // Navigate to overdue quarter
  // -------------------------------------------------------------------------
  const switchToQuarter = (y, q) => {
    setYear(y);
    setQuarter(q);
  };

  // -------------------------------------------------------------------------
  // Derived UI state
  // -------------------------------------------------------------------------
  const periodClosed = scanData?.period?.closed !== false;
  const isQuiet = scanData?.quiet_quarter === true || totalCount === 0;
  const overdue = scanData?.open_overdue_quarters || [];

  // -------------------------------------------------------------------------
  // Render guards
  // -------------------------------------------------------------------------
  if (!selectedTrust) {
    return (
      <div className="main-layout">
        <Sidebar />
        <main className="main-content dot-grid">
          <div className="page-container">
            <div className="card-trust p-8 text-center">
              <p className="text-muted-foreground">Select a trust to create quarterly minutes</p>
            </div>
          </div>
        </main>
      </div>
    );
  }

  // -------------------------------------------------------------------------
  // Render: Overdue banner
  // -------------------------------------------------------------------------
  const renderOverdueBanner = () => {
    if (!overdue.length) return null;
    const first = overdue[0];
    return (
      <div className="rounded border border-red-200 bg-red-50 p-4 mb-6 flex flex-col sm:flex-row sm:items-center gap-3">
        <div className="flex items-start gap-3 flex-1">
          <AlertOctagon className="h-5 w-5 text-red-600 flex-shrink-0 mt-0.5" />
          <div>
            <p className="text-sm font-semibold text-red-800">
              Q{first.quarter} {first.year} minutes are past due — finish those first
            </p>
            <p className="text-xs text-red-700 mt-0.5">
              TrustOffice found an open quarterly minutes task for a prior quarter.
            </p>
          </div>
        </div>
        <Button
          variant="outline"
          size="sm"
          className="border-red-300 text-red-700 hover:bg-red-100"
          onClick={() => switchToQuarter(first.year, first.quarter)}
        >
          Switch to Q{first.quarter} {first.year}
        </Button>
      </div>
    );
  };

  // -------------------------------------------------------------------------
  // Render: Duplicate warning
  // -------------------------------------------------------------------------
  const renderDuplicateWarning = () => {
    if (!existingMinutes.length) return null;
    return (
      <div className="rounded border border-amber-200 bg-amber-50 p-4 mb-6 flex items-start gap-3">
        <AlertTriangle className="h-5 w-5 text-amber-600 flex-shrink-0 mt-0.5" />
        <p className="text-sm text-amber-800">
          A quarterly record for Q{quarter} {year} already exists — generating creates a new, separate record.
        </p>
      </div>
    );
  };

  // -------------------------------------------------------------------------
  // Render: Quiet quarter
  // -------------------------------------------------------------------------
  const renderQuietQuarter = () => (
    <div className="card-trust corner-mark p-8 text-center space-y-6">
      <CheckCircle2 className="h-12 w-12 text-green-500 mx-auto" />
      <div>
        <h2 className="font-serif text-2xl text-navy">Nothing happened this quarter</h2>
        <p className="text-muted-foreground mt-2 max-w-md mx-auto">
          And the system checked. No income, expenses, distributions, asset changes, or governance events were found for {quarterLabel(quarter, year)}.
        </p>
      </div>
      <div className="space-y-3 flex flex-col items-center">
        {periodClosed && (
          <div className="card-trust corner-mark p-4 max-w-md text-left">
            <div className="flex items-start gap-3">
              <Checkbox
                checked={attestationChecked}
                onCheckedChange={(c) => setAttestationChecked(!!c)}
                className="h-5 w-5 mt-0.5"
                id="attestation-quiet"
              />
              <Label htmlFor="attestation-quiet" className="text-sm text-navy cursor-pointer leading-relaxed">
                I have reviewed this quarter's activity, including activity outside this system, and affirm that this record is complete, or that omissions are listed in the exclusion list.
              </Label>
            </div>
          </div>
        )}
        <Button
          className="btn-primary"
          onClick={handleGenerate}
          disabled={generating || (periodClosed && !attestationChecked)}
        >
          {generating ? 'Generating…' : (periodClosed ? 'Finalize Quarterly Record of No Activity' : 'Save Draft')}
        </Button>
      </div>
      {!periodClosed && (
        <p className="text-xs text-muted-foreground">
          This quarter is still open — you can generate a draft now and finalize after the quarter ends.
        </p>
      )}
    </div>
  );

  // -------------------------------------------------------------------------
  // Render: Digest item row
  // -------------------------------------------------------------------------
  const renderItemRow = (it) => {
    const checked = !!includedMap[it.item_id];
    const needsReason = !checked && it.material;
    return (
      <div key={it.item_id} className="border-b border-navy/5 last:border-0 py-3">
        <div className="flex items-start gap-3">
          <div className="pt-1">
            <Checkbox
              checked={checked}
              onCheckedChange={() => toggleItem(it)}
              className="h-5 w-5"
              aria-label={`Include ${it.label}`}
            />
          </div>
          <div className="flex-1 min-w-0">
            <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-1">
              <p className="text-sm font-medium text-navy truncate">{it.label}</p>
              <div className="flex items-center gap-2 flex-shrink-0">
                {it.amount != null && (
                  <span className="text-sm font-mono text-navy/80">{formatAmount(it.amount)}</span>
                )}
                <span className="text-xs text-muted-foreground">{formatDateShort(it.date)}</span>
              </div>
            </div>
            <div className="flex items-center gap-2 mt-1 flex-wrap">
              <span className="inline-flex items-center rounded-full bg-navy/5 px-2 py-0.5 text-xs text-muted-foreground">
                {it.provenance}
              </span>
              {it.material && (
                <span className="inline-flex items-center rounded-full bg-gold/10 px-2 py-0.5 text-xs text-gold font-medium">
                  Material
                </span>
              )}
            </div>
            {needsReason && (
              <div className="mt-2">
                <Label className="text-xs text-red-600 font-medium">Reason for exclusion (required)</Label>
                <Input
                  value={reasonMap[it.item_id] || ''}
                  onChange={(e) => setReason(it.item_id, e.target.value)}
                  placeholder="e.g., duplicate of Schedule A record"
                  className="mt-1 input-trust text-sm"
                />
              </div>
            )}
          </div>
        </div>
      </div>
    );
  };

  // -------------------------------------------------------------------------
  // Render: Digest groups
  // -------------------------------------------------------------------------
  const renderDigest = () => {
    const groups = scanData?.groups || [];
    return (
      <div className="space-y-6">
        <p className="text-sm text-muted-foreground">
          TrustOffice pulled {totalCount} {totalCount === 1 ? 'item' : 'items'} from your records for this quarter. Tick what belongs in the record, untick anything that does not, and give a reason when you exclude a material item.
        </p>
        {/* Global select-all */}
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-3">
            <Button variant="outline" size="sm" onClick={selectAll}>Select all</Button>
            <Button variant="outline" size="sm" onClick={clearAll}>Clear</Button>
          </div>
          <span className="text-sm text-muted-foreground font-mono">
            Included {includedCount} of {totalCount}
          </span>
        </div>

        {/* Groups */}
        <Accordion type="multiple" defaultValue={[]} className="space-y-3">
          {groups.map((g) => {
            const inc = groupIncludedCount(g.items || []);
            const tot = (g.items || []).length;
            return (
              <AccordionItem key={g.group} value={g.group} className="border border-navy/10 rounded-lg overflow-hidden">
                <AccordionTrigger className="px-4 py-3 text-sm font-semibold text-navy hover:no-underline bg-navy/[0.02]">
                  <div className="flex items-center justify-between w-full pr-4">
                    <span>{g.label}</span>
                    <span className="text-xs font-mono text-muted-foreground ml-3">
                      Included {inc} of {tot}
                    </span>
                  </div>
                </AccordionTrigger>
                <AccordionContent className="px-4 pb-3">
                  <div className="space-y-0">
                    {(g.items || []).map(renderItemRow)}
                  </div>
                </AccordionContent>
              </AccordionItem>
            );
          })}
        </Accordion>

        {/* Manual items */}
        <div className="card-trust corner-mark p-4">
          <div className="flex items-center justify-between mb-3">
            <div>
              <h3 className="font-serif text-base text-navy">Off-system items</h3>
              <p className="text-xs text-muted-foreground mt-0.5">Anything that happened this quarter that TrustOffice did not track. It gets listed in the record with a trustee-declared marker.</p>
            </div>
            <Button variant="outline" size="sm" onClick={addManualItem}>
              <Plus className="h-4 w-4 mr-1" /> Add an item not tracked here
            </Button>
          </div>
          {manualItems.length === 0 && (
            <p className="text-xs text-muted-foreground">Nothing added yet.</p>
          )}
          <div className="space-y-3">
            {manualItems.map((m) => (
              <div key={m.tempId} className="border border-navy/10 rounded p-3 space-y-2">
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                  <Input
                    value={m.label}
                    onChange={(e) => updateManualItem(m.tempId, 'label', e.target.value)}
                    placeholder="What happened?"
                    className="input-trust text-sm"
                  />
                  <Input
                    type="date"
                    value={m.date}
                    onChange={(e) => updateManualItem(m.tempId, 'date', e.target.value)}
                    className="input-trust text-sm"
                  />
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                  <Input
                    type="text"
                    inputMode="numeric"
                    value={formatCurrency(m.amount)}
                    onChange={(e) => updateManualItem(m.tempId, 'amount', parseCurrencyInput(e.target.value))}
                    placeholder="Amount (optional)"
                    className="input-trust text-sm"
                  />
                  <Input
                    value={m.note}
                    onChange={(e) => updateManualItem(m.tempId, 'note', e.target.value)}
                    placeholder="Note (optional)"
                    className="input-trust text-sm"
                  />
                </div>
                <div className="flex justify-end">
                  <Button variant="ghost" size="sm" className="text-red-500" onClick={() => removeManualItem(m.tempId)}>
                    Remove
                  </Button>
                </div>
              </div>
            ))}
          </div>
        </div>

        {/* Totals */}
        <div className="card-trust corner-mark p-4">
          <h3 className="font-serif text-base text-navy mb-3">Quarter totals</h3>
          <p className="text-xs text-muted-foreground mb-3">Income, expenses, and distributions come from your records. Add the beginning and ending balances, then check the totals before finalizing.</p>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
            <div>
              <Label className="label-trust text-xs">Income Received ($)</Label>
              <Input
                type="text" inputMode="numeric"
                value={formatCurrency(totals.total_income)}
                onChange={(e) => setTotals((p) => ({ ...p, total_income: parseCurrencyInput(e.target.value) }))}
                className="mt-1 input-trust text-sm"
                placeholder="0"
              />
            </div>
            <div>
              <Label className="label-trust text-xs">Expenses Paid ($)</Label>
              <Input
                type="text" inputMode="numeric"
                value={formatCurrency(totals.total_expenses)}
                onChange={(e) => setTotals((p) => ({ ...p, total_expenses: parseCurrencyInput(e.target.value) }))}
                className="mt-1 input-trust text-sm"
                placeholder="0"
              />
            </div>
            <div>
              <Label className="label-trust text-xs">Distributions Made ($)</Label>
              <Input
                type="text" inputMode="numeric"
                value={formatCurrency(totals.total_distributions)}
                onChange={(e) => setTotals((p) => ({ ...p, total_distributions: parseCurrencyInput(e.target.value) }))}
                className="mt-1 input-trust text-sm"
                placeholder="0"
              />
            </div>
            <div>
              <Label className="label-trust text-xs">Beginning Balance ($)</Label>
              <Input
                type="text" inputMode="numeric"
                value={formatCurrency(totals.beginning_balance)}
                onChange={(e) => setTotals((p) => ({ ...p, beginning_balance: parseCurrencyInput(e.target.value) }))}
                className="mt-1 input-trust text-sm"
                placeholder="0"
              />
            </div>
            <div>
              <Label className="label-trust text-xs">Ending Balance ($)</Label>
              <Input
                type="text" inputMode="numeric"
                value={formatCurrency(totals.ending_balance)}
                onChange={(e) => setTotals((p) => ({ ...p, ending_balance: parseCurrencyInput(e.target.value) }))}
                className="mt-1 input-trust text-sm"
                placeholder="0"
              />
            </div>
          </div>
        </div>

        {/* Draft watermark + finalize */}
        {!periodClosed && (
          <div className="rounded border border-amber-200 bg-amber-50 p-4 flex items-start gap-3">
            <AlertTriangle className="h-5 w-5 text-amber-600 flex-shrink-0 mt-0.5" />
            <div>
              <p className="text-sm font-semibold text-amber-800">DRAFT — PARTIAL QUARTER</p>
              <p className="text-xs text-amber-700 mt-0.5">
                This quarter has not ended yet ({formatDateShort(scanData?.period?.end)}). You can save a draft, but finalization is disabled until the quarter closes.
              </p>
            </div>
          </div>
        )}

        {periodClosed && (
          <div className="card-trust corner-mark p-4">
            <div className="flex items-start gap-3">
              <Checkbox
                checked={attestationChecked}
                onCheckedChange={(c) => setAttestationChecked(!!c)}
                className="h-5 w-5 mt-0.5"
                id="attestation"
              />
              <Label htmlFor="attestation" className="text-sm text-navy cursor-pointer leading-relaxed">
                I have reviewed this quarter's activity, including activity outside this system, and affirm that this record is complete, or that omissions are listed in the exclusion list.
              </Label>
            </div>
          </div>
        )}

        {/* Actions */}
        <div className="flex items-center gap-3 pt-2">
          <Button
            className="btn-primary"
            onClick={handleGenerate}
            disabled={generating || (!periodClosed ? false : !attestationChecked) || anyMaterialExcludedWithoutReason}
          >
            {generating ? 'Generating…' : (periodClosed ? 'Finalize Quarterly Record' : 'Save Draft')}
          </Button>
          {!periodClosed && (
            <span className="text-xs text-muted-foreground">
              Finalize after {formatDateShort(scanData?.period?.end)}
            </span>
          )}
        </div>
      </div>
    );
  };

  // -------------------------------------------------------------------------
  // Render: Preview mode (reuses existing app preview pattern)
  // -------------------------------------------------------------------------
  const renderPreview = () => (
    <div className="space-y-6">
      <div className="flex justify-between items-center">
        <h2 className="font-serif text-xl text-navy">Quarterly Record Preview</h2>
        <div className="flex gap-3">
          <Button variant="outline" onClick={handleDownloadPDF}>
            <Download className="w-4 h-4 mr-2" />
            Download PDF
          </Button>
          <Button className="btn-primary" onClick={handleSaveMinutes} disabled={generating || !periodClosed}>
            <Save className="w-4 h-4 mr-2" />
            {generating ? 'Saving…' : 'Save Minutes'}
          </Button>
        </div>
      </div>
      <p className="text-sm text-muted-foreground">
        Read the record through. Fix anything that is wrong in the text box, then save it to the trust&rsquo;s minutes and download the PDF to sign and date.
      </p>
      {!periodClosed && (
        <div className="rounded border border-amber-200 bg-amber-50 p-3 text-sm text-amber-800">
          Draft only — finalize after the quarter ends.
        </div>
      )}
      <div className="card-trust p-6">
        <Textarea
          value={generatedDoc}
          onChange={(e) => setGeneratedDoc(e.target.value)}
          className="font-mono text-sm min-h-[600px] whitespace-pre-wrap"
        />
      </div>
    </div>
  );

  // -------------------------------------------------------------------------
  // Main render
  // -------------------------------------------------------------------------
  return (
    <div className="main-layout">
      <Sidebar />
      <main className="main-content dot-grid">
        <div className="page-container">
          {/* Header */}
          <div className="mb-6">
            <Button
              variant="ghost"
              className="mb-4 text-muted-foreground hover:text-navy font-mono text-xs uppercase tracking-widest"
              onClick={() => navigate('/minutes/create')}
            >
              <ArrowLeft className="w-3.5 h-3.5 mr-1.5" />
              Back to Minutes
            </Button>
            <h1 className="font-serif text-2xl lg:text-3xl text-navy mb-1">
              Quarterly Review — {quarterLabel(quarter, year)}
            </h1>
            <p className="text-muted-foreground text-sm">
              Quarterly minutes are the trustees&rsquo; record of what was decided and done each quarter, and they are what makes the trust&rsquo;s administration defensible if anyone ever asks. TrustOffice compiles the quarter for you: income and expenses, distributions, assets added or disposed of, and event minutes from other meetings, grouped and totaled. You review each item, exclude anything that does not belong, add the beginning and ending balances, then sign and date the record.
            </p>
          </div>

          {renderOverdueBanner()}
          {renderDuplicateWarning()}

          {loading && (
            <div className="flex items-center gap-2 text-sm text-muted-foreground py-10">
              <FileText className="h-4 w-4 animate-pulse" />
              Scanning trust records for {quarterLabel(quarter, year)}…
            </div>
          )}

          {scanError && !loading && (
            <div className="rounded border border-red-200 bg-red-50 p-4 text-sm text-red-700">
              {scanError}
            </div>
          )}

          {!loading && !scanError && scanData && (
            <>
              {isQuiet ? renderQuietQuarter() : (
                previewMode ? renderPreview() : renderDigest()
              )}
            </>
          )}
        </div>
      </main>
      <MobileBottomNav />
    </div>
  );
}
