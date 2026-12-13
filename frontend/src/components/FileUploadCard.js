import React, { useState, useRef, useCallback } from 'react';
import { Upload, File as FileIcon, X, Check, FolderOpen, AlertCircle } from 'lucide-react';
import { uploadWithProgress } from '@/utils/uploadWithProgress';
import { validateVaultFile } from '@/utils/uploadValidation';
import { fetchWithAuth } from '@/utils/api';

const VAULT_CATEGORIES = [
  { value: 'trust_instrument', label: 'Trust Instrument / Governing Document' },
  { value: 'amendment', label: 'Trust Amendment / Restatement' },
  { value: 'schedule_a', label: 'Schedule A (Assets)' },
  { value: 'minutes', label: 'Minutes of Meetings' },
  { value: 'tax_return', label: 'Tax Return (Form 1041)' },
  { value: 'k1', label: 'Schedule K-1' },
  { value: 'ein_letter', label: 'EIN Confirmation Letter (CP575)' },
  { value: 'financial_statement', label: 'Financial Statement / Accounting' },
  { value: 'appraisal', label: 'Asset Appraisal / Valuation' },
  { value: 'notice', label: 'Beneficiary Notice / Communication' },
  { value: 'insurance', label: 'Insurance Policy / Rider' },
  { value: 'deed', label: 'Deed / Property Document' },
  { value: 'asset_transfer', label: 'Asset Transfer / Assignment' },
  { value: 'bank_statement', label: 'Bank / Investment Statement' },
  { value: 'legal_opinion', label: 'Legal Opinion / Attorney Letter' },
  { value: 'court_order', label: 'Court Order / Judgment' },
  { value: 'other', label: 'Other' },
];

const formatFileSize = (bytes) => {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
};

const FileUploadCard = ({ trustId, onUploadComplete, onCancel }) => {
  const [selectedFile, setSelectedFile] = useState(null);
  const [uploading, setUploading] = useState(false);
  const [uploadResult, setUploadResult] = useState(null); // { success, docId, error }
  const [progressPct, setProgressPct] = useState(0);
  const [dragOver, setDragOver] = useState(false);

  // Review / override state
  const [reviewData, setReviewData] = useState(null);
  const [showPicker, setShowPicker] = useState(false);
  const [pickerTitle, setPickerTitle] = useState('');
  const [pickerCategory, setPickerCategory] = useState('other');
  const [pickerDescription, setPickerDescription] = useState('');

  const fileInputRef = useRef(null);

  const getCategoryLabel = (cat) => VAULT_CATEGORIES.find(c => c.value === cat)?.label || cat;

  const handleFileSelect = useCallback((file) => {
    if (!file) return;
    const validationError = validateVaultFile(file);
    if (validationError) {
      setUploadResult({ success: false, error: validationError });
      return;
    }
    setSelectedFile(file);
    setUploadResult(null);
    setReviewData(null);
    setShowPicker(false);

    const nameWithoutExt = file.name.replace(/\.[^/.]+$/, '').replace(/[_-]/g, ' ').replace(/\b\w/g, c => c.toUpperCase());
    setPickerTitle(nameWithoutExt);
    setPickerCategory('other');
    setPickerDescription('');

    performUpload(file, nameWithoutExt);
  }, []);

  const handleFileInputChange = (e) => {
    const file = e.target.files?.[0];
    if (file) handleFileSelect(file);
  };

  const handleDrop = useCallback((e) => {
    e.preventDefault();
    e.stopPropagation();
    setDragOver(false);
    let file = e.dataTransfer.files?.[0];
    if (!file && e.dataTransfer.items && e.dataTransfer.items.length > 0) {
      const item = e.dataTransfer.items[0];
      if (item.kind === 'file') file = item.getAsFile();
    }
    if (file) handleFileSelect(file);
  }, [handleFileSelect]);

  const handleDragOver = useCallback((e) => {
    e.preventDefault();
    e.stopPropagation();
    setDragOver(true);
  }, []);

  const handleDragLeave = useCallback((e) => {
    e.preventDefault();
    e.stopPropagation();
    if (!e.currentTarget.contains(e.relatedTarget)) {
      setDragOver(false);
    }
  }, []);

  const performUpload = async (file, title) => {
    setUploading(true);
    setUploadResult(null);
    setProgressPct(0);

    try {
      const formData = new FormData();
      formData.append('file', file);
      formData.append('title', title.trim());
      formData.append('category', 'other'); // signal BE to auto-classify
      formData.append('tags', '');
      formData.append('needs_renewal', 'false');

      const token = localStorage.getItem('auth_token');
      const backendUrl = (process.env.REACT_APP_BACKEND_URL || 'https://api.trustoffice.app') + '/api';

      const res = await uploadWithProgress({
        url: `${backendUrl}/trusts/${trustId}/vault/upload`,
        token,
        formData,
        onProgress: ({ percent }) => {
          setProgressPct(Math.min(percent, 95));
        },
      });

      if (!res.ok) {
        throw new Error(res.data.detail || `Upload failed (${res.status})`);
      }

      const data = res.data || {};
      const docCategory = data.doc_category;
      const docClassifiedVia = data.doc_classified_via;
      const docConfidence = data.doc_classification_confidence;
      const docNeedsReview = data.doc_needs_review;
      const docReason = data.doc_classification_reason;
      const docId = data.doc_id;

      const aiCategory = docCategory || 'other';
      setReviewData({
        docId,
        docCategory,
        docClassifiedVia,
        docConfidence,
        docNeedsReview,
        docReason,
      });
      setPickerTitle(title.trim());
      setPickerCategory(aiCategory);
      setPickerDescription('');

      const isLowConfidence = docConfidence == null || docConfidence < 0.6;
      if (!docCategory || docNeedsReview || isLowConfidence) {
        setShowPicker(true);
      } else {
        setShowPicker(false);
      }
    } catch (err) {
      const errorMsg = err.name === 'AbortError'
        ? 'Upload timed out after 8 minutes — the file may be too large for your connection speed. Please try again, use a faster connection, or use "Link External" to store a link instead.'
        : err.message || 'Upload failed';
      setUploadResult({ success: false, error: errorMsg });
      if (onUploadComplete) {
        onUploadComplete({ success: false, error: errorMsg });
      }
    } finally {
      setUploading(false);
      setProgressPct(0);
    }
  };

  const finalizeSuccess = (docId, title, category, fileName) => {
    setUploadResult({ success: true, docId, title, category });
    if (onUploadComplete) {
      onUploadComplete({ success: true, docId, title, category, fileName });
    }
  };

  const handleSavePicker = async () => {
    if (!reviewData?.docId) return;
    try {
      const res = await fetchWithAuth(`/vault/documents/${reviewData.docId}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          title: pickerTitle.trim(),
          category: pickerCategory,
          description: pickerDescription.trim() || undefined,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || 'Failed to update document');

      setShowPicker(false);
      finalizeSuccess(reviewData.docId, pickerTitle.trim(), pickerCategory, selectedFile?.name);
    } catch (err) {
      setUploadResult({ success: false, error: err.message || 'Save failed' });
    }
  };

  const handleChangeClick = () => {
    if (!reviewData) return;
    setShowPicker(true);
  };

  const handleLooksGood = () => {
    if (!reviewData) return;
    const category = reviewData.docCategory || 'other';
    setShowPicker(false);
    finalizeSuccess(reviewData.docId, pickerTitle, category, selectedFile?.name);
  };

  const handleReset = () => {
    setSelectedFile(null);
    setUploadResult(null);
    setReviewData(null);
    setShowPicker(false);
    if (fileInputRef.current) fileInputRef.current.value = '';
  };

  const isComplete = uploadResult?.success;
  const isError = uploadResult && !uploadResult.success;

  // Determine chip label text
  const chipLabel = reviewData?.docCategory
    ? getCategoryLabel(reviewData.docCategory)
    : (reviewData?.docReason || 'Classified');

  return (
    <div className="file-upload-card card-trust">
      {/* Header */}
      <div className="flex items-center gap-2 mb-3">
        <span className="inline-flex items-center gap-1.5 px-2 py-0.5 text-[10px] font-mono uppercase tracking-wider border bg-navy/10 text-navy">
          <FolderOpen className="w-3 h-3" />
          Upload to Vault
        </span>
        <button
          onClick={onCancel}
          className="ml-auto p-1 text-muted-foreground hover:text-rust transition-colors"
          title="Close"
        >
          <X className="w-4 h-4" />
        </button>
      </div>

      {isComplete ? (
        /* Success state — compact neutral chip */
        <div className="py-2">
          <div className="flex items-center gap-2 mb-2">
            <FileIcon className="w-4 h-4 text-muted-foreground flex-shrink-0" />
            <span className="text-sm text-foreground">{uploadResult.title}</span>
            <span className="font-mono text-[10px] text-muted-foreground">{getCategoryLabel(uploadResult.category)}</span>
          </div>
          <div className="flex items-center gap-3">
            <button
              onClick={handleChangeClick}
              className="text-[10px] font-mono uppercase tracking-wider text-navy hover:text-navy/70 transition-colors"
            >
              Change
            </button>
            <button
              onClick={handleReset}
              className="text-[10px] font-mono uppercase tracking-wider text-muted-foreground hover:text-navy/70 transition-colors"
            >
              Upload Another
            </button>
          </div>
        </div>
      ) : (
        <>
          {/* File drop zone / selection — only when no file is actively uploading/reviewing */}
          {!selectedFile && !uploading && !reviewData && (
            <div
              onDrop={handleDrop}
              onDragOver={handleDragOver}
              onDragLeave={handleDragLeave}
              className={`file-drop-zone ${dragOver ? 'file-drop-zone-active' : ''}`}
            >
              <input
                ref={fileInputRef}
                type="file"
                onChange={handleFileInputChange}
                accept=".pdf,.doc,.docx,.xls,.xlsx,.txt,.jpg,.jpeg,.png,.gif,.webp,.tiff"
                className="hidden"
              />
              <div className="flex flex-col items-center gap-2 py-4 cursor-pointer" onClick={() => fileInputRef.current?.click()}>
                <Upload className="w-6 h-6 text-muted-foreground/50" />
                <p className="text-sm font-medium text-foreground">
                  {dragOver ? 'Drop file here' : 'Click to upload or drag and drop'}
                </p>
                <p className="font-mono text-[10px] text-muted-foreground/60">
                  PDF, images, Word, Excel, text — up to 100MB (large PDFs auto-compressed)
                </p>
              </div>
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  fileInputRef.current?.click();
                }}
                className="mt-2 inline-flex items-center gap-1.5 px-3 py-1.5 text-[10px] font-mono uppercase tracking-wider bg-navy/10 text-navy border border-navy/20 hover:bg-navy/20 transition-colors"
              >
                <FolderOpen className="w-3.5 h-3.5" />
                Browse Files
              </button>
            </div>
          )}

          {/* Selected file preview + uploading / review states */}
          {(selectedFile || uploading || reviewData) && (
            <div className="file-selected-preview">
              <div className="flex items-center gap-2 p-3 border border-navy/10 bg-navy/5">
                <FileIcon className="w-5 h-5 text-navy flex-shrink-0" />
                <div className="flex-1 min-w-0">
                  <p className="text-sm font-medium text-foreground truncate">{selectedFile?.name || 'Uploading…'}</p>
                  {selectedFile && (
                    <p className="font-mono text-[10px] text-muted-foreground">{formatFileSize(selectedFile.size)}</p>
                  )}
                </div>
                {!uploading && (
                  <button
                    onClick={handleReset}
                    className="p-1 text-muted-foreground hover:text-rust transition-colors"
                    title="Remove file"
                  >
                    <X className="w-4 h-4" />
                  </button>
                )}
              </div>

              {/* Uploading state — progress bar */}
              {uploading && (
                <div className="pt-3 mt-3 border-t border-navy/10" aria-live="polite">
                  <div className="flex items-center justify-between mb-1">
                    <span className="text-xs text-muted-foreground">
                      {progressPct >= 95
                        ? 'Almost done — processing document…'
                        : `Uploading ${progressPct}%`}
                    </span>
                    <span className="text-[10px] text-muted-foreground/70">
                      {progressPct >= 95
                        ? 'Compressing and securing your document — no need to do anything'
                        : 'Large files may take a few minutes'}
                    </span>
                  </div>
                  <div
                    className="h-1.5 w-full rounded-full bg-muted overflow-hidden"
                    role="progressbar"
                    aria-label="Upload progress"
                    aria-valuemin={0}
                    aria-valuemax={100}
                    aria-valuenow={progressPct}
                  >
                    <div
                      className="h-full bg-gold transition-all duration-300"
                      style={{ width: `${progressPct}%` }}
                    />
                  </div>
                </div>
              )}

              {/* Review: compact picker (low confidence / needs review / missing category) */}
              {!uploading && showPicker && reviewData && (
                <div className="mt-3 space-y-3 p-3 border border-warning/20 bg-warning/5 rounded">
                  <div className="flex items-center gap-2">
                    <AlertCircle className="w-4 h-4 text-warning flex-shrink-0" />
                    <p className="text-sm font-medium text-foreground">
                      {reviewData.docNeedsReview
                        ? 'This document needs a quick review'
                        : 'Confidence is a bit low — please confirm the details'}
                    </p>
                  </div>

                  {/* Title */}
                  <div>
                    <label className="block text-[10px] font-mono uppercase tracking-wider text-muted-foreground mb-1">
                      Title
                    </label>
                    <input
                      type="text"
                      value={pickerTitle}
                      onChange={(e) => setPickerTitle(e.target.value)}
                      placeholder="Document title"
                      className="input-trust w-full text-sm"
                    />
                  </div>

                  {/* Category */}
                  <div>
                    <label className="block text-[10px] font-mono uppercase tracking-wider text-muted-foreground mb-1">
                      Category
                    </label>
                    <select
                      value={pickerCategory}
                      onChange={(e) => setPickerCategory(e.target.value)}
                      className="input-trust w-full text-sm"
                    >
                      {VAULT_CATEGORIES.map(cat => (
                        <option key={cat.value} value={cat.value}>{cat.label}</option>
                      ))}
                    </select>
                  </div>

                  {/* Description */}
                  <div>
                    <label className="block text-[10px] font-mono uppercase tracking-wider text-muted-foreground mb-1">
                      Description <span className="text-muted-foreground/40">(optional)</span>
                    </label>
                    <input
                      type="text"
                      value={pickerDescription}
                      onChange={(e) => setPickerDescription(e.target.value)}
                      placeholder="Brief description of the document"
                      className="input-trust w-full text-sm"
                    />
                  </div>

                  <div className="flex items-center gap-2 pt-1">
                    <button
                      onClick={handleSavePicker}
                      disabled={!pickerTitle.trim()}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 text-[10px] font-mono uppercase tracking-wider bg-gold/10 text-gold border border-gold/30 hover:bg-gold hover:text-navy transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
                    >
                      <Check className="w-3.5 h-3.5" />
                      Save
                    </button>
                    <button
                      onClick={handleReset}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 text-[10px] font-mono uppercase tracking-wider bg-navy/5 text-navy border border-navy/20 hover:bg-navy/10 transition-colors"
                    >
                      <X className="w-3.5 h-3.5" />
                      Cancel
                    </button>
                  </div>
                </div>
              )}

              {/* Review: compact confirm chip (high confidence) */}
              {!uploading && !showPicker && reviewData && (
                <div className="mt-3 space-y-3">
                  <div className="flex flex-col sm:flex-row sm:items-center gap-2">
                    <div className="inline-flex items-center gap-2 px-3 py-1.5 bg-success/10 border border-success/20 rounded">
                      <Check className="w-3.5 h-3.5 text-success" />
                      <span className="text-sm font-medium text-success">
                        Filed under {chipLabel}
                      </span>
                    </div>
                    <div className="flex items-center gap-2">
                      <button
                        onClick={handleChangeClick}
                        className="text-[10px] font-mono uppercase tracking-wider text-navy hover:text-navy/70 transition-colors underline underline-offset-2"
                      >
                        Change
                      </button>
                      {reviewData.docClassifiedVia && (
                        <span className="text-[10px] text-muted-foreground/60">
                          via {reviewData.docClassifiedVia}
                        </span>
                      )}
                      {reviewData.docConfidence != null && (
                        <span className="text-[10px] text-muted-foreground/60">
                          ({Math.round(reviewData.docConfidence * 100)}%)
                        </span>
                      )}
                    </div>
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      onClick={handleLooksGood}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 text-[10px] font-mono uppercase tracking-wider bg-gold/10 text-gold border border-gold/30 hover:bg-gold hover:text-navy transition-colors"
                    >
                      <Check className="w-3.5 h-3.5" />
                      Looks Good
                    </button>
                    <button
                      onClick={handleReset}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 text-[10px] font-mono uppercase tracking-wider bg-navy/5 text-navy border border-navy/20 hover:bg-navy/10 transition-colors"
                    >
                      <X className="w-3.5 h-3.5" />
                      Cancel
                    </button>
                  </div>
                </div>
              )}
            </div>
          )}

          {/* Error feedback */}
          {isError && (
            <div className="mt-3 p-2 border border-rust/20 bg-rust/5 flex items-start gap-2">
              <X className="w-3.5 h-3.5 text-rust flex-shrink-0 mt-0.5" />
              <p className="text-xs text-rust">{uploadResult.error}</p>
            </div>
          )}
        </>
      )}
    </div>
  );
};

export default FileUploadCard;
