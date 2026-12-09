/**
 * AnnualMinutesPage.js
 *
 * Phase-1 annual minutes auto-assembly wizard.
 *   - Asset walk (confirm-or-correct with stale sentinel + batch affirm)
 *   - Year activity digest (5-group with exclusion gating + manual add)
 *   - Totals + reconciliation (quarterly variance panel)
 *   - Attestation gating + quiet-year handling
 *   - Duplicate/resume draft support
 */
import React, { useEffect, useMemo, useRef, useState } from 'react';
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
  Plus,
  Save,
  Download,
} from 'lucide-react';

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function getCurrentYear(d = new Date()) {
  return d.getFullYear();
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

function todayIso() {
  return new Date().toISOString().slice(0, 10);
}

const BASIS_BY_CATEGORY = {
  real_property: [
    { value: 'comparable_sale', label: 'Comparable sale' },
    { value: 'assessed_value', label: 'Assessed value' },
    { value: 'professional_appraisal', label: 'Professional appraisal' },
    { value: 'trustee_estimate', label: 'Trustee estimate' },
  ],
  financial_accounts: [
    { value: 'brokerage_statement', label: 'Brokerage/statement value' },
    { value: 'trustee_estimate', label: 'Trustee estimate' },
  ],
  personal_property: [
    { value: 'replacement_cost', label: 'Replacement cost' },
    { value: 'recent_sale', label: 'Recent sale' },
    { value: 'trustee_estimate', label: 'Trustee estimate' },
  ],
  business_interests: [
    { value: 'cpa_letter', label: 'CPA letter' },
    { value: 'trustee_estimate', label: 'Trustee estimate' },
  ],
};

function getBasisOptions(category) {
  return BASIS_BY_CATEGORY[category] || BASIS_BY_CATEGORY.personal_property;
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

export default function AnnualMinutesPage() {
  const navigate = useNavigate();
  const { selectedTrust } = useAuth();

  const [loading, setLoading] = useState(true);
  const [scanError, setScanError] = useState(null);

  const [year, setYear] = useState(() => getCurrentYear());
  const [scanData, setScanData] = useState(null);

  // Existing minutes for duplicate / resume
  const [existingMinutes, setExistingMinutes] = useState([]);
  const [resumeChoice, setResumeChoice] = useState(null); // null | 'resume' | 'fresh'
  const [draftMinutesId, setDraftMinutesId] = useState(null);

  // Walk state: Map<item_id, walkItemState>
  const [walkMap, setWalkMap] = useState({});

  // Activity state
  const [includedMap, setIncludedMap] = useState({});
  const [reasonMap, setReasonMap] = useState({});
  const [manualItems, setManualItems] = useState([]);

  // Totals
  const [totals, setTotals] = useState({
    total_income: '',
    total_expenses: '',
    total_distributions: '',
    total_assets: '',
    investment_return: '',
  });

  // Reconciliation
  const [reconciliationAcknowledged, setReconciliationAcknowledged] = useState(false);

  // Attestation
  const [attestationChecked, setAttestationChecked] = useState(false);

  // Preview / generation
  const [previewMode, setPreviewMode] = useState(false);
  const [generatedDoc, setGeneratedDoc] = useState('');
  const [minutesId, setMinutesId] = useState(null);
  const [generating, setGenerating] = useState(false);

  // Autosave
  const [autosaveStatus, setAutosaveStatus] = useState(''); // '' | 'Saving…' | 'Saved'
  const autosaveTimer = useRef(null);

  // One-shot guard: resume snapshot must not be applied more than once
  const hasAppliedSnapshotRef = useRef(false);

  // In-flight guard: prevent duplicate network calls on double-click
  const isSubmittingRef = useRef(false);

  // -------------------------------------------------------------------------
  // Load scan + existing minutes
  // -------------------------------------------------------------------------
  useEffect(() => {
    if (!selectedTrust?.trust_id) {
      setLoading(false);
      return;
    }
    loadScan(year);
    checkExisting(year);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedTrust?.trust_id, year]);

  const loadScan = async (y) => {
    setLoading(true);
    setScanError(null);
    // Reset one-shot guard on fresh scan load (year/trust change)
    hasAppliedSnapshotRef.current = false;
    try {
      const res = await fetchWithAuth(`/annual-scan/${selectedTrust.trust_id}?year=${y}`);
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || `Scan failed (${res.status})`);
      }
      const data = await res.json();
      setScanData(data);

      // Initialize walk map from scan
      const wMap = {};
      (data.asset_walk_list || []).forEach((it) => {
        wMap[it.item_id] = {
          item_id: it.item_id,
          label: it.label,
          category: it.category,
          current_value: it.current_value,
          last_valued_date: it.last_valued_date,
          stale: !!it.stale,
          status: 'unchanged',
          new_value: '',
          change_basis: '',
          valuation_date: todayIso(),
          staleAcknowledged: false,
        };
      });
      setWalkMap(wMap);

      // Initialize activity inclusion from included_default
      const iMap = {};
      (data.groups || []).forEach((g) => {
        (g.items || []).forEach((it) => {
          iMap[it.item_id] = it.included_default !== false;
        });
      });
      setIncludedMap(iMap);
      setReasonMap({});
      setManualItems([]);

      // Pre-fill totals from summary + quarter_totals
      const s = data.summary || {};
      const qt = data.quarter_totals || [];
      const sumIncome = qt.reduce((a, q) => a + (q.total_income || 0), 0);
      const sumExpenses = qt.reduce((a, q) => a + (q.total_expenses || 0), 0);
      const sumDistributions = qt.reduce((a, q) => a + (q.total_distributions || 0), 0);
      setTotals({
        total_income: s.total_income != null ? String(s.total_income) : String(sumIncome || ''),
        total_expenses: s.total_expenses != null ? String(s.total_expenses) : String(sumExpenses || ''),
        total_distributions: s.total_distributions != null ? String(s.total_distributions) : String(sumDistributions || ''),
        total_assets: s.total_value != null ? String(s.total_value) : '',
        investment_return: '',
      });

      setReconciliationAcknowledged(false);
      setAttestationChecked(false);
      setPreviewMode(false);
      setGeneratedDoc('');
      setMinutesId(null);
      setResumeChoice(null);
      setDraftMinutesId(null);
    } catch (e) {
      setScanError(e.message);
      showError(toast, e, { operation: 'scan', page: 'AnnualMinutes' });
    } finally {
      setLoading(false);
    }
  };

  const checkExisting = async (y) => {
    if (!selectedTrust) return;
    try {
      const res = await fetchWithAuth(`/minutes?trust_id=${selectedTrust.trust_id}`);
      if (!res.ok) return;
      const all = await res.json();
      const dupes = (all || []).filter((m) => {
        const td = m.template_data || {};
        return m.template_type === 'annual_review' && String(td.fiscal_year) === String(y);
      });
      setExistingMinutes(dupes);
    } catch {
      // non-blocking
    }
  };

  // -------------------------------------------------------------------------
  // Resume draft: merge draft annual_review_items over scan defaults
  // -------------------------------------------------------------------------
  useEffect(() => {
    if (!scanData || !existingMinutes.length) return;
    const draft = existingMinutes.find((m) => m.status === 'draft');
    if (!draft) return;
    // If user hasn't chosen yet, don't auto-merge
    if (resumeChoice === null) return;
    if (resumeChoice === 'fresh') return;
    // D2: one-shot guard — prevent stale/resumed snapshot from overwriting later edits
    if (hasAppliedSnapshotRef.current) return;
    hasAppliedSnapshotRef.current = true;

    const td = draft.template_data || {};
    const items = td.annual_review_items || [];

    // Merge walk state
    setWalkMap((prev) => {
      const next = { ...prev };
      items.forEach((it) => {
        if (!it.walk_item) return;
        if (!next[it.item_id]) return;
        next[it.item_id] = {
          ...next[it.item_id],
          status: it.status || 'unchanged',
          new_value: it.new_value != null ? String(it.new_value) : '',
          change_basis: it.change_basis || '',
          valuation_date: it.valuation_date || todayIso(),
          staleAcknowledged: it.status === 'unchanged' && next[it.item_id].stale ? true : next[it.item_id].staleAcknowledged,
        };
      });
      return next;
    });

    // Merge activity inclusion
    setIncludedMap((prev) => {
      const next = { ...prev };
      items.forEach((it) => {
        if (it.walk_item) return;
        if (it.item_id && next[it.item_id] !== undefined) {
          next[it.item_id] = it.status === 'included';
        }
      });
      return next;
    });

    setReasonMap((prev) => {
      const next = { ...prev };
      items.forEach((it) => {
        if (it.exclusion_reason) next[it.item_id] = it.exclusion_reason;
      });
      return next;
    });

    // Restore manual items from draft (review fix 2026-12-08: were previously lost on resume)
    setManualItems(() => items
      .filter((it) => it.source_collection === 'manual')
      .map((it) => ({
        tempId: it.item_id || `manual-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
        label: it.label || '',
        date: it.date || '',
        amount: it.amount != null ? String(it.amount) : '',
        note: it.note || '',
      })));

    // Merge totals
    setTotals((prev) => ({
      total_income: td.total_income != null ? String(td.total_income) : prev.total_income,
      total_expenses: td.total_expenses != null ? String(td.total_expenses) : prev.total_expenses,
      total_distributions: td.total_distributions != null ? String(td.total_distributions) : prev.total_distributions,
      total_assets: td.total_assets != null ? String(td.total_assets) : prev.total_assets,
      investment_return: td.investment_return != null ? String(td.investment_return) : prev.investment_return,
    }));

    setDraftMinutesId(draft.minutes_id || draft.id || null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scanData, existingMinutes, resumeChoice]);

  // -------------------------------------------------------------------------
  // Autosave draft
  // -------------------------------------------------------------------------
  const buildAnnualReviewItems = () => {
    const arr = [];
    // Walk items
    Object.values(walkMap).forEach((w) => {
      arr.push({
        item_id: w.item_id,
        type: 'asset_walk',
        label: w.label,
        status: w.status,
        old_value: w.current_value,
        new_value: w.status === 'revalued' ? (parseFloat(w.new_value) || null) : w.current_value,
        change_basis: w.status === 'revalued' ? w.change_basis : null,
        valuation_date: w.valuation_date || todayIso(),
        walk_item: true,
      });
    });
    // Activity items
    allActivityItems.forEach((it) => {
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
      arr.push(entry);
    });
    // Manual items
    manualItems.forEach((m) => {
      arr.push({
        item_id: m.tempId,
        type: 'manual',
        label: m.label,
        amount: m.amount ? parseFloat(m.amount) || null : null,
        date: m.date || null,
        note: m.note || '',
        provenance: 'Manual entry',
        status: 'included',
        source_collection: 'manual',
        source_ref: null,
      });
    });
    return arr;
  };

  const autosaveDraft = async () => {
    if (!draftMinutesId) return;
    setAutosaveStatus('Saving…');
    try {
      const templateData = {
        fiscal_year: String(year),
        total_assets: parseFloat(totals.total_assets) || 0,
        total_income: parseFloat(totals.total_income) || 0,
        total_expenses: parseFloat(totals.total_expenses) || 0,
        total_distributions: parseFloat(totals.total_distributions) || 0,
        investment_return: parseFloat(totals.investment_return) || 0,
        quarter_totals: scanData?.quarter_totals || [],
        quiet_year: scanData?.quiet_year === true,
        annual_review_items: buildAnnualReviewItems(),
      };
      const res = await fetchWithAuth(`/minutes-templates/${draftMinutesId}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ template_data: templateData }),
      });
      if (res.ok) {
        setAutosaveStatus('Saved');
        setTimeout(() => setAutosaveStatus(''), 2000);
      } else {
        setAutosaveStatus('');
      }
    } catch {
      setAutosaveStatus('');
    }
  };

  useEffect(() => {
    if (!draftMinutesId) return;
    if (autosaveTimer.current) clearTimeout(autosaveTimer.current);
    autosaveTimer.current = setTimeout(() => {
      autosaveDraft();
    }, 1500);
    return () => {
      if (autosaveTimer.current) clearTimeout(autosaveTimer.current);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [walkMap, includedMap, reasonMap, manualItems, totals, draftMinutesId]);

  // -------------------------------------------------------------------------
  // Walk helpers
  // -------------------------------------------------------------------------
  const walkItems = useMemo(() => Object.values(walkMap), [walkMap]);
  const walkCompleted = useMemo(() => {
    return walkItems.every((w) => {
      if (w.status === 'excluded') return true;
      if (w.status === 'revalued') return !!w.change_basis;
      if (w.status === 'unchanged' && w.stale) return w.staleAcknowledged;
      return true;
    });
  }, [walkItems]);

  const walkCompletedCount = useMemo(() => {
    return walkItems.filter((w) => {
      if (w.status === 'excluded') return true;
      if (w.status === 'revalued') return !!w.change_basis;
      if (w.status === 'unchanged' && w.stale) return w.staleAcknowledged;
      return true;
    }).length;
  }, [walkItems]);

  const updateWalkItem = (itemId, patch) => {
    setWalkMap((prev) => {
      if (!prev[itemId]) return prev;
      return { ...prev, [itemId]: { ...prev[itemId], ...patch } };
    });
  };

  const affirmAllUnchangedInCategory = (category) => {
    setWalkMap((prev) => {
      const next = { ...prev };
      Object.values(next).forEach((w) => {
        if (w.category === category && !w.stale && w.status !== 'excluded') {
          next[w.item_id] = { ...w, status: 'unchanged', new_value: '', change_basis: '', valuation_date: todayIso() };
        }
      });
      return next;
    });
  };

  const categoriesInWalk = useMemo(() => {
    const cats = new Set();
    walkItems.forEach((w) => cats.add(w.category));
    return Array.from(cats);
  }, [walkItems]);

  // -------------------------------------------------------------------------
  // Activity helpers
  // -------------------------------------------------------------------------
  const allActivityItems = useMemo(() => {
    const out = [];
    (scanData?.groups || []).forEach((g) => out.push(...(g.items || [])));
    return out;
  }, [scanData]);

  const activityIncludedCount = useMemo(() => {
    return allActivityItems.filter((it) => includedMap[it.item_id]).length;
  }, [allActivityItems, includedMap]);

  const activityTotalCount = allActivityItems.length;

  const toggleActivityItem = (item) => {
    const next = !includedMap[item.item_id];
    setIncludedMap((prev) => ({ ...prev, [item.item_id]: next }));
    if (next) {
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

  const anyMaterialExcludedWithoutReason = useMemo(() => {
    return allActivityItems.some((it) => {
      if (includedMap[it.item_id]) return false;
      if (!it.material) return false;
      const reason = (reasonMap[it.item_id] || '').trim();
      return !reason;
    });
  }, [allActivityItems, includedMap, reasonMap]);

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
  // Reconciliation
  // -------------------------------------------------------------------------
  const quarterTotals = scanData?.quarter_totals || [];
  const qIncome = {};
  const qExpenses = {};
  const qDistributions = {};
  quarterTotals.forEach((q) => {
    qIncome[q.quarter] = q.total_income || 0;
    qExpenses[q.quarter] = q.total_expenses || 0;
    qDistributions[q.quarter] = q.total_distributions || 0;
  });

  const annualIncome = parseFloat(totals.total_income) || 0;
  const annualExpenses = parseFloat(totals.total_expenses) || 0;
  const annualDistributions = parseFloat(totals.total_distributions) || 0;

  const sumQIncome = [1, 2, 3, 4].reduce((a, q) => a + (qIncome[q] || 0), 0);
  const sumQExpenses = [1, 2, 3, 4].reduce((a, q) => a + (qExpenses[q] || 0), 0);
  const sumQDistributions = [1, 2, 3, 4].reduce((a, q) => a + (qDistributions[q] || 0), 0);

  const varIncome = annualIncome - sumQIncome;
  const varExpenses = annualExpenses - sumQExpenses;
  const varDistributions = annualDistributions - sumQDistributions;

  const hasVariance = varIncome !== 0 || varExpenses !== 0 || varDistributions !== 0;

  // -------------------------------------------------------------------------
  // Generate
  // -------------------------------------------------------------------------
  const handleGenerate = async () => {
    if (!selectedTrust) return;
    // D3: double-click idempotency — guard while request in flight
    if (isSubmittingRef.current) return;
    isSubmittingRef.current = true;
    if (anyMaterialExcludedWithoutReason) {
      isSubmittingRef.current = false;
      toast.error('Please provide a reason for each excluded material item.');
      return;
    }

    setGenerating(true);
    try {
      const annualReviewItems = buildAnnualReviewItems();

      const templateData = {
        fiscal_year: String(year),
        total_assets: parseFloat(totals.total_assets) || 0,
        total_income: parseFloat(totals.total_income) || 0,
        total_expenses: parseFloat(totals.total_expenses) || 0,
        total_distributions: parseFloat(totals.total_distributions) || 0,
        investment_return: parseFloat(totals.investment_return) || 0,
        quarter_totals: scanData?.quarter_totals || [],
        quiet_year: scanData?.quiet_year === true,
        annual_review_items: annualReviewItems,
      };

      const res = await fetchWithAuth('/minutes-templates', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          trust_id: selectedTrust.trust_id,
          template_type: 'annual_review',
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
      toast.success('Annual record generated');
    } catch (e) {
      showError(toast, e, { operation: 'generate', page: 'AnnualMinutes' });
    } finally {
      setGenerating(false);
      isSubmittingRef.current = false;
    }
  };

  const handleSaveMinutes = async () => {
    if (!minutesId) return;
    // D3: double-click idempotency — guard while request in flight
    if (isSubmittingRef.current) return;
    isSubmittingRef.current = true;
    setGenerating(true);
    try {
      const res = await fetchWithAuth(`/minutes-templates/${minutesId}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ generated_document: generatedDoc, status: 'final' }),
      });
      if (res.ok) {
        toast.success('Annual record saved');
        navigate('/minutes');
      } else {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || 'Save failed');
      }
    } catch (e) {
      showError(toast, e, { operation: 'save', page: 'AnnualMinutes' });
    } finally {
      setGenerating(false);
      isSubmittingRef.current = false;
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
      showError(toast, e, { operation: 'download', page: 'AnnualMinutes' });
    }
  };

  // -------------------------------------------------------------------------
  // Derived UI state
  // -------------------------------------------------------------------------
  const fiscalPeriod = scanData?.fiscal_period || {};
  const periodClosed = fiscalPeriod.closed !== false;
  const isQuiet = scanData?.quiet_year === true && walkItems.length === 0 && allActivityItems.length === 0;

  const canFinalize = periodClosed
    && walkCompleted
    && !anyMaterialExcludedWithoutReason
    && (!hasVariance || reconciliationAcknowledged)
    && attestationChecked;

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
              <p className="text-muted-foreground">Select a trust to create annual minutes</p>
            </div>
          </div>
        </main>
      </div>
    );
  }

  // -------------------------------------------------------------------------
  // Render: Resume prompt
  // -------------------------------------------------------------------------
  const renderResumePrompt = () => {
    if (!existingMinutes.length || resumeChoice !== null) return null;
    const draft = existingMinutes.find((m) => m.status === 'draft');
    if (!draft) return null;
    return (
      <div className="rounded border border-amber-200 bg-amber-50 p-4 mb-6">
        <p className="text-sm text-amber-800 mb-3">
          A draft annual record for {year} already exists. Would you like to resume it or start fresh?
        </p>
        <div className="flex items-center gap-3">
          <Button variant="outline" size="sm" onClick={() => setResumeChoice('resume')}>Resume draft</Button>
          <Button variant="ghost" size="sm" onClick={() => setResumeChoice('fresh')}>Start fresh</Button>
        </div>
      </div>
    );
  };

  // -------------------------------------------------------------------------
  // Render: Duplicate warning (non-draft existing minutes)
  // -------------------------------------------------------------------------
  const renderDuplicateWarning = () => {
    const hasNonDraft = existingMinutes.some((m) => m.status !== 'draft');
    if (!hasNonDraft) return null;
    return (
      <div className="rounded border border-amber-200 bg-amber-50 p-4 mb-6 flex items-start gap-3">
        <AlertTriangle className="h-5 w-5 text-amber-600 flex-shrink-0 mt-0.5" />
        <p className="text-sm text-amber-800">
          An annual record for {year} already exists — generating creates a new, separate record.
        </p>
      </div>
    );
  };

  // -------------------------------------------------------------------------
  // Render: Quiet year
  // -------------------------------------------------------------------------
  const renderQuietYear = () => (
    <div className="card-trust corner-mark p-8 text-center space-y-6">
      <CheckCircle2 className="h-12 w-12 text-green-500 mx-auto" />
      <div>
        <h2 className="font-serif text-2xl text-navy">Nothing happened this fiscal year</h2>
        <p className="text-muted-foreground mt-2 max-w-md mx-auto">
          And the system checked. No income, expenses, distributions, asset changes, or governance events were found for fiscal year {year}.
        </p>
        <p className="text-sm text-muted-foreground mt-3 max-w-md mx-auto">
          No assets are on Schedule A either. An annual review with nothing to walk through does not tell you much. Add your assets first, then come back and record the review.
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
                I affirm this full-year accounting is complete as recorded in TrustOffice, that asset valuations reflect my best knowledge as of today, and that the reconciliation to the quarterly records shown above is accurate.
              </Label>
            </div>
          </div>
        )}
        {periodClosed && (
          <p className="text-xs text-muted-foreground max-w-md mx-auto">
            Asset values are estimated fair market values: a good-faith estimate by the trustee, not a qualified appraisal.
          </p>
        )}
        <Button
          className="btn-primary"
          onClick={handleGenerate}
          disabled={generating || (periodClosed && !attestationChecked)}
        >
          {generating ? 'Generating…' : (periodClosed ? 'Finalize Annual Record of No Activity' : 'Save Draft')}
        </Button>
      </div>
      {!periodClosed && (
        <p className="text-xs text-muted-foreground">
          This fiscal year is still open — you can generate a draft now and finalize after the year ends.
        </p>
      )}
    </div>
  );

  // -------------------------------------------------------------------------
  // Render: Walk
  // -------------------------------------------------------------------------
  const renderWalkItem = (w) => {
    const basisOptions = getBasisOptions(w.category);
    const isRevalued = w.status === 'revalued';
    const isStale = w.stale;
    return (
      <div key={w.item_id} className="border border-navy/10 rounded-lg p-4 space-y-3">
        <div className="flex items-start justify-between gap-3">
          <div className="flex-1 min-w-0">
            <p className="text-sm font-medium text-navy">{w.label}</p>
            <p className="text-xs text-muted-foreground mt-0.5">
              Current value: {formatAmount(w.current_value)} · Last valued: {formatDateShort(w.last_valued_date)}
            </p>
          </div>
          {isStale && (
            <div className="flex-shrink-0">
              <span className="inline-flex items-center rounded bg-red-50 px-2 py-0.5 text-xs text-red-700 font-medium">
                Unreviewed for over a year
              </span>
            </div>
          )}
        </div>

        {/* Stale ack */}
        {isStale && w.status === 'unchanged' && (
          <div className="flex items-start gap-3 rounded bg-amber-50 p-3">
            <Checkbox
              checked={w.staleAcknowledged}
              onCheckedChange={(c) => updateWalkItem(w.item_id, { staleAcknowledged: !!c })}
              className="h-5 w-5 mt-0.5"
              id={`stale-ack-${w.item_id}`}
            />
            <Label htmlFor={`stale-ack-${w.item_id}`} className="text-xs text-amber-800 cursor-pointer leading-relaxed">
              Value is unchanged despite being unreviewed for over a year
            </Label>
          </div>
        )}

        {/* Controls */}
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant={w.status === 'unchanged' ? 'default' : 'outline'}
            size="sm"
            className="text-xs"
            onClick={() => updateWalkItem(w.item_id, { status: 'unchanged', new_value: '', change_basis: '', valuation_date: todayIso() })}
          >
            Unchanged — carry forward
          </Button>
          <Button
            variant={isRevalued ? 'default' : 'outline'}
            size="sm"
            className="text-xs"
            onClick={() => updateWalkItem(w.item_id, { status: 'revalued', valuation_date: todayIso() })}
          >
            Enter a new value
          </Button>
        </div>

        {/* Revalue form */}
        {isRevalued && (
          <div className="space-y-3 pt-1">
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <Label className="label-trust text-xs">New value ($)</Label>
                <Input
                  type="text" inputMode="numeric"
                  value={formatCurrency(w.new_value)}
                  onChange={(e) => updateWalkItem(w.item_id, { new_value: parseCurrencyInput(e.target.value) })}
                  placeholder="0"
                  className="mt-1 input-trust text-sm"
                />
              </div>
              <div>
                <Label className="label-trust text-xs">Valuation date</Label>
                <Input
                  type="date"
                  value={w.valuation_date || todayIso()}
                  onChange={(e) => updateWalkItem(w.item_id, { valuation_date: e.target.value })}
                  className="mt-1 input-trust text-sm"
                />
              </div>
            </div>
            <div>
              <Label className="label-trust text-xs">Basis for change</Label>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 mt-1">
                {basisOptions.map((opt) => (
                  <Button
                    key={opt.value}
                    variant={w.change_basis === opt.value ? 'default' : 'outline'}
                    size="sm"
                    className="text-xs justify-start"
                    onClick={() => updateWalkItem(w.item_id, { change_basis: opt.value })}
                  >
                    {opt.label}
                  </Button>
                ))}
              </div>
            </div>
          </div>
        )}
      </div>
    );
  };

  const renderWalk = () => {
    if (!walkItems.length) return null;
    return (
      <div className="space-y-6">
        <div className="flex items-center justify-between">
          <div>
            <h2 className="font-serif text-xl text-navy">Asset Walk</h2>
            <p className="text-sm text-muted-foreground mt-1">
              Every active asset on Schedule A, with its current value and the date you last valued it. Carry a value forward, or enter a new one and say what it is based on.
            </p>
          </div>
          <div className="flex items-center gap-3">
            {autosaveStatus && (
              <span className="text-xs text-muted-foreground font-mono">{autosaveStatus}</span>
            )}
            <span className="text-sm text-muted-foreground font-mono">
              Completed {walkCompletedCount} of {walkItems.length}
            </span>
          </div>
        </div>

        {/* Batch affirm per category */}
        <div className="flex flex-wrap items-center gap-2">
          {categoriesInWalk.map((cat) => {
            const affected = walkItems.filter((w) => w.category === cat && !w.stale && w.status !== 'excluded').length;
            if (!affected) return null;
            return (
              <Button
                key={cat}
                variant="outline"
                size="sm"
                className="text-xs"
                onClick={() => affirmAllUnchangedInCategory(cat)}
              >
                Affirm all unchanged ({cat.replace(/_/g, ' ')}) · {affected}
              </Button>
            );
          })}
        </div>

        <div className="space-y-3">
          {walkItems.map(renderWalkItem)}
        </div>
      </div>
    );
  };

  // -------------------------------------------------------------------------
  // Render: Activity item row
  // -------------------------------------------------------------------------
  const renderActivityItemRow = (it) => {
    const checked = !!includedMap[it.item_id];
    const needsReason = !checked && it.material;
    return (
      <div key={it.item_id} className="border-b border-navy/5 last:border-0 py-3">
        <div className="flex items-start gap-3">
          <div className="pt-1">
            <Checkbox
              checked={checked}
              onCheckedChange={() => toggleActivityItem(it)}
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
  // Render: Activity digest
  // -------------------------------------------------------------------------
  const renderActivityDigest = () => {
    const groups = scanData?.groups || [];
    if (!groups.length && !manualItems.length) return null;
    return (
      <div className="space-y-6">
        <div className="flex items-center justify-between">
          <div>
            <h2 className="font-serif text-xl text-navy">Year Activity</h2>
            <p className="text-sm text-muted-foreground mt-1">
              What happened across the fiscal year: income and expenses, distributions, assets added or disposed of, and event minutes from other meetings.
            </p>
          </div>
          <span className="text-sm text-muted-foreground font-mono">
            Included {activityIncludedCount} of {activityTotalCount}
          </span>
        </div>

        <Accordion type="multiple" defaultValue={[]} className="space-y-3">
          {groups.map((g) => {
            const inc = (g.items || []).filter((it) => includedMap[it.item_id]).length;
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
                    {(g.items || []).map(renderActivityItemRow)}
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
              <p className="text-xs text-muted-foreground mt-0.5">Anything that happened this year that TrustOffice did not track. It gets listed in the record with a trustee-declared marker.</p>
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
      </div>
    );
  };

  // -------------------------------------------------------------------------
  // Render: Totals + Reconciliation
  // -------------------------------------------------------------------------
  const renderTotals = () => {
    return (
      <div className="space-y-6">
        <h2 className="font-serif text-xl text-navy">Totals + Reconciliation</h2>
        <p className="text-sm text-muted-foreground mt-1">
          The year&rsquo;s totals sit beside the four quarterly records. Any difference shows up as a variance for you to explain or correct.
        </p>

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
          <div>
            <Label className="label-trust text-xs">Total Income ($)</Label>
            <Input
              type="text" inputMode="numeric"
              value={formatCurrency(totals.total_income)}
              onChange={(e) => setTotals((p) => ({ ...p, total_income: parseCurrencyInput(e.target.value) }))}
              className="mt-1 input-trust text-sm"
              placeholder="0"
            />
          </div>
          <div>
            <Label className="label-trust text-xs">Total Expenses ($)</Label>
            <Input
              type="text" inputMode="numeric"
              value={formatCurrency(totals.total_expenses)}
              onChange={(e) => setTotals((p) => ({ ...p, total_expenses: parseCurrencyInput(e.target.value) }))}
              className="mt-1 input-trust text-sm"
              placeholder="0"
            />
          </div>
          <div>
            <Label className="label-trust text-xs">Total Distributions ($)</Label>
            <Input
              type="text" inputMode="numeric"
              value={formatCurrency(totals.total_distributions)}
              onChange={(e) => setTotals((p) => ({ ...p, total_distributions: parseCurrencyInput(e.target.value) }))}
              className="mt-1 input-trust text-sm"
              placeholder="0"
            />
          </div>
          <div>
            <Label className="label-trust text-xs">Total Asset Value ($)</Label>
            <Input
              type="text" inputMode="numeric"
              value={formatCurrency(totals.total_assets)}
              onChange={(e) => setTotals((p) => ({ ...p, total_assets: parseCurrencyInput(e.target.value) }))}
              className="mt-1 input-trust text-sm"
              placeholder="0"
            />
          </div>
          <div>
            <Label className="label-trust text-xs">Investment Return ($)</Label>
            <Input
              type="text" inputMode="numeric"
              value={formatCurrency(totals.investment_return)}
              onChange={(e) => setTotals((p) => ({ ...p, investment_return: parseCurrencyInput(e.target.value) }))}
              className="mt-1 input-trust text-sm"
              placeholder="0"
            />
          </div>
        </div>

        {/* Reconciliation panel */}
        {quarterTotals.length > 0 && (
          <div className="card-trust corner-mark p-4 space-y-4">
            <h3 className="font-serif text-base text-navy">Reconciliation to Quarterly Records</h3>
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-navy/10">
                    <th className="text-left py-2 pr-4 font-medium text-navy">Category</th>
                    <th className="text-right py-2 px-2 font-medium text-navy">Q1</th>
                    <th className="text-right py-2 px-2 font-medium text-navy">Q2</th>
                    <th className="text-right py-2 px-2 font-medium text-navy">Q3</th>
                    <th className="text-right py-2 px-2 font-medium text-navy">Q4</th>
                    <th className="text-right py-2 px-2 font-medium text-navy">Sum of Quarters</th>
                    <th className="text-right py-2 px-2 font-medium text-navy">Annual Total</th>
                    <th className="text-right py-2 pl-2 font-medium text-navy">Variance</th>
                  </tr>
                </thead>
                <tbody>
                  <tr className="border-b border-navy/5">
                    <td className="py-2 pr-4 text-navy">Income</td>
                    <td className="text-right py-2 px-2 font-mono">{formatAmount(qIncome[1])}</td>
                    <td className="text-right py-2 px-2 font-mono">{formatAmount(qIncome[2])}</td>
                    <td className="text-right py-2 px-2 font-mono">{formatAmount(qIncome[3])}</td>
                    <td className="text-right py-2 px-2 font-mono">{formatAmount(qIncome[4])}</td>
                    <td className="text-right py-2 px-2 font-mono">{formatAmount(sumQIncome)}</td>
                    <td className="text-right py-2 px-2 font-mono">{formatAmount(annualIncome)}</td>
                    <td className={`text-right py-2 pl-2 font-mono ${varIncome !== 0 ? 'text-red-600' : 'text-green-600'}`}>{varIncome !== 0 ? formatAmount(varIncome) : '—'}</td>
                  </tr>
                  <tr className="border-b border-navy/5">
                    <td className="py-2 pr-4 text-navy">Expenses</td>
                    <td className="text-right py-2 px-2 font-mono">{formatAmount(qExpenses[1])}</td>
                    <td className="text-right py-2 px-2 font-mono">{formatAmount(qExpenses[2])}</td>
                    <td className="text-right py-2 px-2 font-mono">{formatAmount(qExpenses[3])}</td>
                    <td className="text-right py-2 px-2 font-mono">{formatAmount(qExpenses[4])}</td>
                    <td className="text-right py-2 px-2 font-mono">{formatAmount(sumQExpenses)}</td>
                    <td className="text-right py-2 px-2 font-mono">{formatAmount(annualExpenses)}</td>
                    <td className={`text-right py-2 pl-2 font-mono ${varExpenses !== 0 ? 'text-red-600' : 'text-green-600'}`}>{varExpenses !== 0 ? formatAmount(varExpenses) : '—'}</td>
                  </tr>
                  <tr>
                    <td className="py-2 pr-4 text-navy">Distributions</td>
                    <td className="text-right py-2 px-2 font-mono">{formatAmount(qDistributions[1])}</td>
                    <td className="text-right py-2 px-2 font-mono">{formatAmount(qDistributions[2])}</td>
                    <td className="text-right py-2 px-2 font-mono">{formatAmount(qDistributions[3])}</td>
                    <td className="text-right py-2 px-2 font-mono">{formatAmount(qDistributions[4])}</td>
                    <td className="text-right py-2 px-2 font-mono">{formatAmount(sumQDistributions)}</td>
                    <td className="text-right py-2 px-2 font-mono">{formatAmount(annualDistributions)}</td>
                    <td className={`text-right py-2 pl-2 font-mono ${varDistributions !== 0 ? 'text-red-600' : 'text-green-600'}`}>{varDistributions !== 0 ? formatAmount(varDistributions) : '—'}</td>
                  </tr>
                </tbody>
              </table>
            </div>

            {hasVariance && (
              <div className="flex items-start gap-3 rounded bg-amber-50 p-3">
                <Checkbox
                  checked={reconciliationAcknowledged}
                  onCheckedChange={(c) => setReconciliationAcknowledged(!!c)}
                  className="h-5 w-5 mt-0.5"
                  id="reconciliation-ack"
                />
                <Label htmlFor="reconciliation-ack" className="text-xs text-amber-800 cursor-pointer leading-relaxed">
                  The difference between the quarterly records and these totals is explained or corrected.
                </Label>
              </div>
            )}
          </div>
        )}
      </div>
    );
  };

  // -------------------------------------------------------------------------
  // Render: Attestation + gating
  // -------------------------------------------------------------------------
  const renderAttestation = () => {
    return (
      <div className="space-y-6">
        {!periodClosed && (
          <div className="rounded border border-amber-200 bg-amber-50 p-4 flex items-start gap-3">
            <AlertTriangle className="h-5 w-5 text-amber-600 flex-shrink-0 mt-0.5" />
            <div>
              <p className="text-sm font-semibold text-amber-800">DRAFT — PARTIAL YEAR</p>
              <p className="text-xs text-amber-700 mt-0.5">
                This fiscal year has not ended yet ({formatDateShort(fiscalPeriod.end)}). You can save a draft, but finalization is disabled until the year closes.
              </p>
            </div>
          </div>
        )}

        {periodClosed && (
          <div className="card-trust corner-mark p-4 space-y-3">
            <div className="flex items-start gap-3">
              <Checkbox
                checked={attestationChecked}
                onCheckedChange={(c) => setAttestationChecked(!!c)}
                className="h-5 w-5 mt-0.5"
                id="attestation"
              />
              <Label htmlFor="attestation" className="text-sm text-navy cursor-pointer leading-relaxed">
                I affirm this full-year accounting is complete as recorded in TrustOffice, that asset valuations reflect my best knowledge as of today, and that the reconciliation to the quarterly records shown above is accurate.
              </Label>
            </div>
            <p className="text-xs text-muted-foreground pl-8">
              Asset values are estimated fair market values: a good-faith estimate by the trustee, not a qualified appraisal.
            </p>
          </div>
        )}

        {/* Actions */}
        <div className="flex items-center gap-3 pt-2">
          <Button
            className="btn-primary"
            onClick={handleGenerate}
            disabled={generating || (!periodClosed ? false : !canFinalize)}
          >
            {generating ? 'Generating…' : (periodClosed ? 'Finalize Annual Record' : 'Save Draft')}
          </Button>
          {!periodClosed && (
            <span className="text-xs text-muted-foreground">
              Finalize after {formatDateShort(fiscalPeriod.end)}
            </span>
          )}
        </div>
      </div>
    );
  };

  // -------------------------------------------------------------------------
  // Render: Preview mode
  // -------------------------------------------------------------------------
  const renderPreview = () => (
    <div className="space-y-6">
      <div className="flex justify-between items-center">
        <h2 className="font-serif text-xl text-navy">Annual Record Preview</h2>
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
          Draft only — finalize after the fiscal year ends.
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
              Annual Review — Fiscal Year {year}
            </h1>
            <p className="text-muted-foreground text-sm">
              The annual review is the trustees&rsquo; once-a-year look back. It confirms the actions taken over the year, checks the trust&rsquo;s full asset picture, and records that review itself as an event in the trust&rsquo;s history. TrustOffice walks you through four steps: the Schedule A asset walk, the year&rsquo;s activity, the totals reconciled against your quarterly records, and your sign-off.
            </p>
          </div>

          {/* Timing guidance — the annual review needs a real asset list */}
          <div className="rounded border border-gold/30 bg-gold/5 p-4 mb-6">
            <p className="text-sm font-semibold text-navy">
              Run this once most of your assets are on Schedule A
            </p>
            <p className="text-sm text-muted-foreground mt-1">
              The annual review reads the trust&rsquo;s complete asset picture from Schedule A. An annual review of an empty asset list has nothing to walk through, so add your assets first and record the review after that.
            </p>
          </div>

          {renderResumePrompt()}
          {renderDuplicateWarning()}

          {loading && (
            <div className="flex items-center gap-2 text-sm text-muted-foreground py-10">
              <FileText className="h-4 w-4 animate-pulse" />
              Scanning trust records for fiscal year {year}…
            </div>
          )}

          {scanError && !loading && (
            <div className="rounded border border-red-200 bg-red-50 p-4 text-sm text-red-700">
              {scanError}
            </div>
          )}

          {!loading && !scanError && scanData && (
            <>
              {isQuiet ? renderQuietYear() : (
                previewMode ? renderPreview() : (
                  <div className="space-y-10">
                    {renderWalk()}
                    {renderActivityDigest()}
                    {renderTotals()}
                    {renderAttestation()}
                  </div>
                )
              )}
            </>
          )}
        </div>
      </main>
      <MobileBottomNav />
    </div>
  );
}
