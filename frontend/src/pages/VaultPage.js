import { useState, useEffect, useRef, useCallback } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useAuth } from '@/context/AuthContext';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { fetchWithAuth } from '@/utils/api';
import { toast } from 'sonner';
import { FolderOpen, Plus, Search } from 'lucide-react';
import PageHeader from '@/components/PageHeader';
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent,
  AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from '@/components/ui/alert-dialog';

import {
  CATEGORY_ICONS,
  DOC_CATEGORIES,
} from '@/components/vault/vaultConstants';
import { useVaultUpload } from '@/components/vault/useVaultUpload';
import VaultAddForm from '@/components/vault/VaultAddForm';
import VaultCategorySection from '@/components/vault/VaultCategorySection';
import CriticalDocumentsAlert from '@/components/vault/CriticalDocumentsAlert';
import CloudBackupSection from '@/components/vault/CloudBackupSection';
import DissolvedTrustBanner, { isTrustDissolved } from '@/components/trust/DissolvedTrustBanner';
import { deleteDocument, downloadDocument, register2faStepUpRunner } from '@/components/vault/vaultOperations';
import use2faStepUp from '@/hooks/use2faStepUp';

// Schedule A category labels (mirrors ScheduleAPage / schedule_a router).
// Used ONLY for read-only display in the Vault's Schedule A section.
const SCHEDULE_A_CATEGORY_LABELS = {
  real_property: 'Real Property',
  personal_property: 'Personal Property',
  financial_accounts: 'Financial Accounts',
  business_interests: 'Business Interests',
  digital_assets: 'Digital Assets',
  intellectual_property: 'Intellectual Property',
  notes_receivable: 'Notes Receivable',
  other_property: 'Other Property',
};

export default function VaultPage() {
  const { selectedTrust } = useAuth();
  const [searchParams] = useSearchParams();
  const focusBackup = searchParams.get('focus') === 'backup';
  const backupCardRef = useRef(null);
  // Jeff (2026-10-28): clicking "Add Document" opens the upload form far below
  // the header button — on short screens it lands out of view. Scroll it into
  // view when it opens so the user can see the upload section immediately.
  const addFormRef = useRef(null);
  const [backupHighlight, setBackupHighlight] = useState(false);
  const [documents, setDocuments] = useState([]);
  const [byCategory, setByCategory] = useState({});
  const [summary, setSummary] = useState(null);
  const [loading, setLoading] = useState(true);
  const [search, setSearch] = useState('');
  const [activeCategory, setActiveCategory] = useState('');
  const [copiedLinkId, setCopiedLinkId] = useState(null);
  const [criticalDismissed, setCriticalDismissed] = useState(false);
  const [pendingDeleteId, setPendingDeleteId] = useState(null);
  const [scheduleA, setScheduleA] = useState([]);
  const [scheduleALoading, setScheduleALoading] = useState(false);
  const copyTimeoutRef = useRef(null);

  // 2FA step-up: vault downloads are a protected action. When the backend
  // answers 403 2fa_stepup_required, the modal collects a fresh code and the
  // original download is replayed with the X-2FA-Code header.
  const { stepUpOpen: listStepUpOpen, runWithStepUp, handleStepUpSubmit, closeStepUp, TwoFactorStepUpModal } = use2faStepUp();
  useEffect(() => {
    register2faStepUpRunner(runWithStepUp);
    return () => register2faStepUpRunner(null);
  }, [runWithStepUp]);

  // Shared modal open state: the list-download path (use2faStepUp) and the
  // preview-download path (below) both render the same single modal.
  const [previewStepUp, setPreviewStepUp] = useState(null);
  const stepUpOpen = listStepUpOpen || Boolean(previewStepUp);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const params = new URLSearchParams();
      if (activeCategory) params.append('category', activeCategory);
      if (search) params.append('search', search);

      const [docRes, sumRes] = await Promise.all([
        fetchWithAuth(`/trusts/${selectedTrust.trust_id}/vault/documents?${params.toString()}`),
        fetchWithAuth(`/trusts/${selectedTrust.trust_id}/vault/summary`),
      ]);

      if (docRes.ok) {
        const dData = await docRes.json();
        setDocuments(dData.documents || []);
        setByCategory(dData.by_category || {});
      } else {
        setDocuments([]);
        setByCategory({});
      }

      if (sumRes.ok) {
        const sData = await sumRes.json();
        setSummary(sData);
      }
    } catch (e) {
      console.error('Failed to reload vault data:', e);
    } finally {
      setLoading(false);
    }
  }, [selectedTrust, activeCategory, search]);

  useEffect(() => {
    if (selectedTrust) {
      setCriticalDismissed(false);
      loadData();
    }
  }, [selectedTrust, activeCategory]); // eslint-disable-line react-hooks/exhaustive-deps

  // Schedule A (read-only surfacing, Day-0 audit): members look in the Vault
  // for "where is my Schedule A?" — surface the trust's assets here and link
  // to the ledger. This never moves or modifies any data.
  useEffect(() => {
    if (!selectedTrust) return;
    let cancelled = false;
    const loadScheduleA = async () => {
      setScheduleALoading(true);
      try {
        const res = await fetchWithAuth(`/schedule-a?trust_id=${selectedTrust.trust_id}&status=active&limit=50`);
        const data = res && res.ok ? await res.json() : null;
        if (!cancelled) setScheduleA((data && (data.items || data)) || []);
      } catch {
        if (!cancelled) setScheduleA([]);
      } finally {
        if (!cancelled) setScheduleALoading(false);
      }
    };
    loadScheduleA();
    return () => { cancelled = true; };
  }, [selectedTrust]);

  const upload = useVaultUpload(selectedTrust, loadData);

  // Honor ?focus=backup: scroll to + visually highlight the cloud-backup card.
  useEffect(() => {
    if (!focusBackup) return;
    // Wait for data + the backup card to render.
    const t = setTimeout(() => {
      const el = backupCardRef.current;
      if (el) {
        el.scrollIntoView({ behavior: 'smooth', block: 'center' });
        setBackupHighlight(true);
        const clear = setTimeout(() => setBackupHighlight(false), 2400);
        return () => clearTimeout(clear);
      }
    }, 300);
    return () => clearTimeout(t);
  }, [focusBackup, loading]); // eslint-disable-line react-hooks/exhaustive-deps

  // Jeff (2026-10-28): scroll the Add Document form into view whenever it
  // opens (from the header button or the empty-vault CTA) — the form renders
  // below the backup card + search row and would otherwise be off-screen.
  useEffect(() => {
    if (!upload.showAdd) return;
    // Wait a frame so the form is mounted before scrolling to it.
    const t = setTimeout(() => {
      addFormRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }, 150);
    return () => clearTimeout(t);
  }, [upload.showAdd]);

  /** Copy a doc's external storage URL to the clipboard. */
  const handleCopyLink = useCallback((doc) => {
    if (copyTimeoutRef.current) clearTimeout(copyTimeoutRef.current);
    navigator.clipboard.writeText(doc.storage_url).then(() => {
      setCopiedLinkId(doc.doc_id);
      toast.success('Link copied to clipboard');
      copyTimeoutRef.current = setTimeout(() => setCopiedLinkId(null), 2000);
    }).catch(() => {
      toast.error('Could not copy link to clipboard. Please try copying it manually.');
    });
  }, []);

  // Delete confirm: the Trash button on a document card parks the id here,
  // the AlertDialog below fires deleteDocument on confirm (UI standard —
  // no unconfirmed destructive actions).
  const handleDelete = useCallback((id) => setPendingDeleteId(id), []);
  const confirmDelete = useCallback(() => {
    const id = pendingDeleteId;
    setPendingDeleteId(null);
    if (id) deleteDocument(id, loadData);
  }, [pendingDeleteId, loadData]);
  const handleDownload = useCallback((docId, fileName) => downloadDocument(docId, fileName), []);

  // 2FA step-up from the preview modal: park the original (download) request
  // in state, open the step-up modal, replay it with the X-2FA-Code header on
  // submit, and trigger the browser save with the resulting blob.
  const handlePreviewStepUp = useCallback((requestFn) => {
    setPreviewStepUp(() => requestFn);
  }, []);
  const handlePreviewStepUpSubmit = useCallback(async (code) => {
    const requestFn = previewStepUp;
    setPreviewStepUp(null);
    const response = await requestFn({ 'X-2FA-Code': code });
    if (!response.ok) throw new Error('That code was not valid. Please try again.');
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'document';
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
  }, [previewStepUp]);

  if (!selectedTrust) {
    return (
      <div className="card-trust corner-mark p-12 flex flex-col items-center justify-center">
        <FolderOpen className="w-12 h-12 text-muted-foreground/40 mb-3" />
        <h2 className="text-xl font-semibold text-navy mb-1">Select a trust</h2>
        <p className="text-sm text-muted-foreground">Choose a trust to view document vault.</p>
        <TwoFactorStepUpModal
          open={stepUpOpen}
          onSubmit={handleStepUpSubmit}
          onCancel={closeStepUp}
        />
      </div>
    );
  }
  const categories = summary?.categories || DOC_CATEGORIES;
  const hasDocuments = Object.keys(byCategory).length > 0;
  const dissolved = isTrustDissolved(selectedTrust);

  return (
    <>
      <PageHeader
        title="Trust Document Vault"
        subtitle="Store, organize, and access trust documents — upload files, manage categories, and share with beneficiaries"
        help={{
          items: [
            { text: 'Store, organize, and access all trust documents in one place' },
            { text: 'Upload files, manage categories, and control access' },
            { text: 'Share documents with beneficiaries and advisors securely' },
          ],
          taPrompt: 'Help me understand the Document Vault and how to upload files',
        }}
        actions={
          <Button
            className="btn-primary"
            disabled={dissolved}
            title={dissolved ? 'This trust is dissolved and read-only' : undefined}
            onClick={() => { upload.setShowAdd(!upload.showAdd); upload.setAddMode('upload'); }}
          >
            <Plus className="w-4 h-4 mr-2" />
            Add Document
          </Button>
        }
      />

          <DissolvedTrustBanner trust={selectedTrust} />

          {/* Missing Critical Alert */}
          <CriticalDocumentsAlert
            missingCritical={!criticalDismissed ? summary?.missing_critical : null}
            onDismiss={() => setCriticalDismissed(true)}
          />

          {/* Schedule A — trust assets (read-only; the ledger lives on /schedule-a) */}
          <div className="card-trust corner-mark p-5 mb-6" data-testid="vault-schedule-a">
            <div className="flex items-center justify-between mb-3 gap-3">
              <div className="flex items-center gap-2 min-w-0">
                <FolderOpen className="w-4 h-4 text-navy flex-shrink-0" />
                <h2 className="text-base font-semibold text-navy truncate">Schedule A — Trust Assets</h2>
              </div>
              <Link
                to="/schedule-a"
                data-testid="vault-schedule-a-manage"
                className="font-mono text-[10px] uppercase tracking-widest text-navy/70 hover:text-navy flex-shrink-0"
              >
                Manage on Schedule A
              </Link>
            </div>
            {scheduleALoading ? (
              <p className="text-sm text-muted-foreground">Loading assets…</p>
            ) : scheduleA.length === 0 ? (
              <p className="text-sm text-muted-foreground">
                No Schedule A assets on file yet.{' '}
                <Link to="/schedule-a" className="underline hover:text-navy">Add assets on the Schedule A page</Link>.
              </p>
            ) : (
              <ul className="divide-y divide-border">
                {scheduleA.map((item) => (
                  <li key={item.item_id} className="py-2 flex items-center justify-between gap-3">
                    <div className="min-w-0">
                      <Link
                        to="/schedule-a"
                        data-testid={`vault-schedule-a-item-${item.item_id}`}
                        className="text-sm font-medium text-navy hover:underline truncate block"
                      >
                        {item.description || 'Untitled asset'}
                      </Link>
                      <p className="text-xs text-muted-foreground">
                        {SCHEDULE_A_CATEGORY_LABELS[item.category] || item.category}
                        {item.approximate_value != null ? ` · $${Number(item.approximate_value).toLocaleString()}` : ''}
                        {item.status ? ` · ${item.status}` : ''}
                      </p>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>

          {/* Cloud Backup */}
          <div
            ref={backupCardRef}
            className={backupHighlight ? 'ring-2 ring-gold ring-offset-2 ring-offset-subtle-bg transition-all border border-navy/20' : ''}
            data-testid="cloud-backup-focus-target"
          >
            <CloudBackupSection selectedTrust={selectedTrust} />
          </div>

          {/* Search + Category Filter */}
          <div className="flex gap-2 mb-6">
            <div className="relative flex-1">
              <Search className="absolute left-3 top-2.5 w-4 h-4 text-muted-foreground" />
              <Input
                placeholder="Search documents..."
                value={search}
                onChange={e => { setSearch(e.target.value); if (!e.target.value) loadData(); }}
                onKeyDown={e => e.key === 'Enter' && loadData()}
                className="pl-9"
              />
            </div>
            <select
              value={activeCategory}
              onChange={e => { setActiveCategory(e.target.value); }}
              className="input-trust text-sm"
            >
              <option value="">All Categories</option>
              {Object.entries(categories).map(([k, v]) => (
                <option key={k} value={k}>{v}</option>
              ))}
            </select>
          </div>

          {/* Add Form */}
          {upload.showAdd && (
            <div ref={addFormRef} data-testid="vault-add-form-scroll-target">
            <VaultAddForm
              addMode={upload.addMode}
              setAddMode={upload.setAddMode}
              form={upload.form}
              setForm={upload.setForm}
              uploadFile={upload.uploadFile}
              handleFileSelect={upload.handleFileSelect}
              clearUploadFile={upload.clearUploadFile}
              handleUpload={upload.handleUpload}
              addDocument={upload.addDocument}
              uploading={upload.uploading}
              uploadProgress={upload.uploadProgress}
              uploadError={upload.uploadError}
              resetForm={upload.resetForm}
              fileInputRef={upload.fileInputRef}
              categories={categories}
              uploadResult={upload.uploadResult}
              confirmAutoCategory={upload.confirmAutoCategory}
              overrideCategory={upload.overrideCategory}
              dismissUploadResult={upload.dismissUploadResult}
              openCategoryPicker={upload.openCategoryPicker}
              setCategoryManuallyChanged={upload.setCategoryManuallyChanged}
            />
            </div>
          )}

          {/* Document Grid by Category */}
          {loading ? (
            <div className="space-y-3">
              {[1, 2, 3].map(i => <div key={i} className="h-20 card-trust corner-mark animate-pulse" />)}
            </div>
          ) : !hasDocuments ? (
            <div className="card-trust corner-mark p-12 flex flex-col items-center justify-center">
              <FolderOpen className="w-12 h-12 text-muted-foreground/30 mb-3" />
              <h2 className="text-lg font-semibold text-navy mb-1">Vault is empty</h2>
              <p className="text-sm text-muted-foreground mb-4">Upload your trust documents or link to files stored externally.</p>
              <Button className="btn-primary" onClick={() => { upload.setShowAdd(true); upload.setAddMode('upload'); }}>Upload First Document</Button>
            </div>
          ) : (
            <div className="space-y-8">
              {Object.entries(byCategory).map(([cat, data]) => (
                <VaultCategorySection
                  key={cat}
                  categoryKey={cat}
                  categoryData={data}
                  selectedTrustId={selectedTrust?.trust_id}
                  copiedLinkId={copiedLinkId}
                  onCopyLink={handleCopyLink}
                  onDelete={handleDelete}
                  onDownload={handleDownload}
                  onStepUpRequired={handlePreviewStepUp}
                  categoryIcons={CATEGORY_ICONS}
                />
              ))}
            </div>
          )}
      {/* Delete confirmation (AlertDialog per standard — no unconfirmed delete) */}
      <AlertDialog open={!!pendingDeleteId} onOpenChange={(open) => !open && setPendingDeleteId(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete Document</AlertDialogTitle>
            <AlertDialogDescription>
              Permanently delete this document from the vault? This cannot be undone.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel data-testid="delete-vault-doc-cancel">Cancel</AlertDialogCancel>
            <AlertDialogAction
              data-testid="delete-vault-doc-confirm"
              className="bg-error text-error-foreground hover:bg-error/90"
              onClick={(e) => {
                e.preventDefault();
                confirmDelete();
              }}
            >
              Delete
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      {/* 2FA step-up modal: appears only when the backend demands a fresh
          code for a protected download (2fa_stepup_required). Handles both
          the list-download path (use2faStepUp) and the preview-download
          replay path (handlePreviewStepUpSubmit). */}
      <TwoFactorStepUpModal
        open={stepUpOpen}
        onSubmit={previewStepUp ? handlePreviewStepUpSubmit : handleStepUpSubmit}
        onCancel={() => { setPreviewStepUp(null); closeStepUp(); }}
      />
    </>
  );
}
