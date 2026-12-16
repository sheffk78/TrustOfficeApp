import { useState, useEffect, useCallback } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { useAuth } from '@/context/AuthContext';
import { Sidebar } from '@/components/Sidebar';
import { MobileBottomNav } from '@/components/MobileBottomNav';
import { Button } from '@/components/ui/button';
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog';
import { Textarea } from '@/components/ui/textarea';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { fetchWithAuth } from '@/utils/api';
import { toast } from 'sonner';
import { showError } from '../utils/errors';

const SAVE_ERROR_FALLBACK = 'Failed to save changes. Please try again. If the problem continues, contact support@trustoffice.app.';
const FINALIZE_ERROR_FALLBACK = 'Failed to finalize minutes. Please try again. If the problem continues, contact support@trustoffice.app.';

// These routes already return member-safe validation and configuration guidance.
// Do not replace actionable backend detail with a generic error, and never render
// structured validation objects or exception details as member-facing copy.
function safeMinutesErrorDetail(payload, fallback) {
  const detail = payload?.detail;
  if (typeof detail === 'string' && detail.trim() && !/^[a-z][a-z0-9_]*$/.test(detail.trim())) {
    return detail.trim();
  }
  if (detail?.code === 'schedule_a_reconciliation') {
    return 'The minutes could not be finalized because the trust assets and bank account could not be reconciled. No finalized record was confirmed. Review the bank and asset details, then try again.';
  }
  return fallback;
}

import PDFPreviewModal from '@/components/PDFPreviewModal';
import LegalTextRenderer from '@/components/LegalTextRenderer';
import { format, parseISO } from 'date-fns';
import { 
  ArrowLeft, 
  FileText, 
  Calendar, 
  Users, 
  Save,
  Eye,
  Pencil,
  Clock,
  UserCircle,
  AlertTriangle,
  ChevronDown,
  ChevronRight,
  Sparkles,
  FilePenLine,
  Trash2
} from 'lucide-react';

async function responsePayload(response) {
  return response.json().catch(() => ({}));
}

export default function MinutesDetailPage() {
  const { minutesId } = useParams();
  const navigate = useNavigate();
  const { selectedTrust } = useAuth();
  
  const [minutes, setMinutes] = useState(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [finalizing, setFinalizing] = useState(false);
  const [showFinalizeConfirm, setShowFinalizeConfirm] = useState(false);
  const [showDeleteConfirm, setShowDeleteConfirm] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [isEditing, setIsEditing] = useState(false);
  
  // Editable fields
  const [editedText, setEditedText] = useState('');
  const [editedParticipants, setEditedParticipants] = useState('');
  const [editedOtherAttendees, setEditedOtherAttendees] = useState('');
  
  // PDF Preview
  const [pdfPreview, setPdfPreview] = useState({ show: false, loading: false, data: null, filename: '' });

  // Collapsible sections state
  const [collapsedSections, setCollapsedSections] = useState({});

  const toggleSection = (index) => {
    setCollapsedSections(prev => ({ ...prev, [index]: !prev[index] }));
  };

  const loadMinutes = useCallback(async () => {
    if (!minutesId) return;
    setLoading(true);
    try {
      const response = await fetchWithAuth(`/minutes/${minutesId}`);
      if (response.ok) {
        const data = await responsePayload(response);
        setMinutes(data);
        // Older detail responses may omit decisions_text while exposing the full
        // document in the template snapshot. Prefer the persisted full document;
        // never initialize the editor from a truncated summary/list field.
        const templateData = data.template_data || {};
        const fullDocument = data.generated_document
          || templateData.generated_document
          || templateData.decisions_text
          || data.decisions_text
          || '';
        const participantNames = Array.isArray(templateData.trustees_present)
          ? templateData.trustees_present.map((name) => String(name).trim()).filter(Boolean).join(', ')
          : '';
        setEditedText(fullDocument);
        setEditedParticipants(participantNames || templateData.participants_text || data.participants_text || '');
        setEditedOtherAttendees(templateData.other_attendees_text ?? data.other_attendees_text ?? '');
      } else {
        toast.error('Failed to load minutes. Please try again. If the problem continues, contact support@trustoffice.app.');
        navigate('/minutes');
      }
    } catch (error) {
      console.error('Failed to load minutes:', error);
      showError(toast, error, { operation: 'load', page: 'MinutesDetail' });
    } finally {
      setLoading(false);
    }
  }, [minutesId, navigate]);

  useEffect(() => {
    loadMinutes();
  }, [loadMinutes]);

  const handleSave = async () => {
    if (!isDraft) return; // Defense-in-depth: backend also blocks this
    setSaving(true);
    try {
      const isTemplate = !!(minutes.template_type || minutes.template_data);
      const url = isTemplate ? `/minutes-templates/${minutesId}` : `/minutes/${minutesId}`;
      const trusteesPresent = editedParticipants.split(',').map((name) => name.trim()).filter(Boolean);
      const templateData = {
        ...(minutes.template_data || {}),
        // Keep both representations synchronized: this is the full editable
        // document, not a summary, and must remain compatible with PDF consumers.
        generated_document: editedText,
        decisions_text: editedText,
        participants_text: editedParticipants,
        trustees_present: trusteesPresent,
        other_attendees_text: editedOtherAttendees
      };
      const body = isTemplate
        ? JSON.stringify({
            generated_document: editedText,
            template_data: templateData
          })
        : JSON.stringify({
            generated_document: editedText,
            decisions_text: editedText,
            participants_text: editedParticipants,
            trustees_present: trusteesPresent,
            other_attendees_text: editedOtherAttendees
          });

      const response = await fetchWithAuth(url, {
        method: 'PUT',
        body
      });
      
      if (response.ok) {
        toast.success('Minutes updated successfully');
        setIsEditing(false);
        loadMinutes();
      } else {
        const errorBody = await responsePayload(response);
        toast.error(safeMinutesErrorDetail(errorBody, SAVE_ERROR_FALLBACK));
      }
    } catch (error) {
      showError(toast, error, { operation: 'save', page: 'MinutesDetail' });
    } finally {
      setSaving(false);
    }
  };

  const handleViewPDF = async () => {
    setPdfPreview({ show: true, loading: true, data: null, filename: '' });
    try {
      const response = await fetchWithAuth(`/minutes/${minutesId}/pdf`);
      if (response.ok) {
        const data = await response.json();
        setPdfPreview({ show: true, loading: false, data: data.pdf_base64, filename: data.filename });
      } else {
        showError(toast, new Error('Failed to generate PDF'), { operation: 'generate', page: 'MinutesDetail' });
        setPdfPreview({ show: false, loading: false, data: null, filename: '' });
      }
    } catch (error) {
      showError(toast, error, { operation: 'generate', page: 'MinutesDetail' });
      setPdfPreview({ show: false, loading: false, data: null, filename: '' });
    }
  };

  const handleFinalize = async () => {
    setFinalizing(true);
    try {
      // Template records must cross the same guarded reconciliation boundary as
      // preview finalization. The legacy /minutes/{id} path can swallow Schedule A
      // failures, so using it would create a false success state.
      const isTemplate = !!(minutes.template_type || minutes.template_data);
      const response = await fetchWithAuth(isTemplate ? `/minutes-templates/${minutesId}` : `/minutes/${minutesId}`, {
        method: 'PUT',
        body: JSON.stringify({ status: isTemplate ? 'final' : 'finalized' })
      });
      if (response.ok) {
        const data = await responsePayload(response);
        setShowFinalizeConfirm(false);
        loadMinutes();
        if (data.bank_account_created) {
          toast.success('Minutes finalized. A bank account has been added to your trust — view it in the Banking section.', {
            duration: 8000,
            action: { label: 'View Banking', onClick: () => navigate('/structures') },
          });
        } else if (data.draft_asset_created) {
          toast.success('Minutes finalized. A draft Trust Asset was created from the bank account info — review and confirm it on the Trust Assets page.', {
            duration: 8000,
            action: { label: 'View Assets', onClick: () => navigate('/schedule-a') },
          });
        } else {
          toast.success('Minutes finalized successfully. A permanent record has been created.');
        }
      } else {
        const errorBody = await responsePayload(response);
        toast.error(safeMinutesErrorDetail(errorBody, FINALIZE_ERROR_FALLBACK));
      }
    } catch (error) {
      showError(toast, error, { operation: 'finalize', page: 'MinutesDetail' });
    } finally {
      setFinalizing(false);
    }
  };

  const handleDelete = async () => {
    setDeleting(true);
    try {
      const response = await fetchWithAuth(`/minutes/${minutesId}`, {
        method: 'DELETE',
      });
      if (response.ok) {
        toast.success('Minutes deleted.');
        navigate('/minutes');
      } else {
        const errBody = await response.json().catch(() => ({}));
        toast.error(errBody.detail || 'Failed to delete minutes.');
      }
    } catch (error) {
      showError(toast, error, { operation: 'delete', page: 'MinutesDetail' });
    } finally {
      setDeleting(false);
    }
  };

  const formatDate = (dateStr) => {
    if (!dateStr) return '—';
    try {
      return format(parseISO(dateStr), 'MMMM d, yyyy');
    } catch {
      return dateStr;
    }
  };

  const formatDateTime = (dateStr) => {
    if (!dateStr) return '—';
    try {
      return format(parseISO(dateStr), 'MMM d, yyyy h:mm a');
    } catch {
      return dateStr;
    }
  };

  // Helper: format template_type for display
  const formatTemplateType = (templateType) => {
    if (!templateType) return null;
    return templateType.replace(/_/g, ' ').replace(/\b\w/g, l => l.toUpperCase());
  };

  if (loading) {
    return (
      <div className="min-h-screen bg-background">
        <Sidebar />
        <main className="lg:pl-64 pt-16 lg:pt-0">
          <div className="p-8 flex items-center justify-center">
            <div className="w-8 h-8 border-2 border-navy dark:border-gold border-t-transparent animate-spin"></div>
          </div>
        </main>
      </div>
    );
  }

  if (!minutes) {
    return (
      <div className="min-h-screen bg-background">
        <Sidebar />
        <main className="lg:pl-64 pt-16 lg:pt-0">
          <div className="p-8">
            <div className="card-trust p-8 text-center">
              <p className="text-muted-foreground">Minutes not found</p>
              <Button onClick={() => navigate('/minutes')} className="mt-4">
                <ArrowLeft className="w-4 h-4 mr-2" /> Back to Minutes
              </Button>
            </div>
          </div>
        </main>
      </div>
    );
  }

  const hasSections = Array.isArray(minutes.sections) && minutes.sections.length > 0;
  const isRetroactive = minutes.is_retroactive === true;
  const isAiGenerated = minutes.source === 'ai_generated';
  const isDraft = minutes.status === 'draft';
  // Template minutes finalize to status 'final' (minutes_records uses
  // 'finalized') — both are protected by the API's 403, so neither shows
  // a delete button.
  const canDelete = minutes.status !== 'finalized' && minutes.status !== 'final';

  return (
    <div className="min-h-screen bg-background">
      <Sidebar />
      <main className="lg:pl-64 pt-16 lg:pt-0">
        <div className="p-4 lg:p-8 max-w-5xl">

          {/* Retroactive Banner */}
          {isRetroactive && (
            <div className="mb-6 p-4 bg-warning/5 dark:bg-warning/10 border border-warning/20 dark:border-warning/30 rounded flex items-start gap-3">
              <AlertTriangle className="w-5 h-5 text-warning dark:text-warning mt-0.5 shrink-0" />
              <div className="text-sm text-warning dark:text-warning">
                <p className="font-semibold">Retroactive Minutes</p>
                <p className="mt-1">
                  Created {formatDateTime(minutes.created_at)} for meeting on {formatDate(minutes.meeting_date)}.
                  {minutes.retroactive_reason && (
                    <span className="block mt-1 italic">Reason: {minutes.retroactive_reason}</span>
                  )}
                </p>
              </div>
            </div>
          )}

          {/* Header */}
          <div className="flex items-center gap-4 mb-6">
            <Button variant="ghost" onClick={() => navigate('/minutes')} className="p-2">
              <ArrowLeft className="w-5 h-5" />
            </Button>
            <div className="flex-1 min-w-0">
              <div className="flex items-center gap-2 flex-wrap">
                <h1 className="font-serif text-2xl lg:text-3xl text-navy dark:text-gold">
                  {minutes.minutes_type?.replace(/_/g, ' ').replace(/\b\w/g, l => l.toUpperCase())} Minutes
                </h1>
                {/* Template Type Badge */}
                {minutes.template_type && (
                  <span className="inline-flex items-center gap-1 px-2.5 py-0.5 bg-navy/10 dark:bg-gold/10 text-navy dark:text-gold text-xs font-mono rounded-full border border-navy/20 dark:border-gold/20">
                    <FilePenLine className="w-3 h-3" />
                    {formatTemplateType(minutes.template_type)}
                  </span>
                )}
                {/* AI Generated Badge */}
                {isAiGenerated && (
                  <span className="inline-flex items-center gap-1 px-2.5 py-0.5 bg-gold/10 text-gold text-xs font-mono rounded-full border border-gold/20">
                    <Sparkles className="w-3 h-3" />
                    AI Generated
                  </span>
                )}
                {/* Draft Badge */}
                {isDraft && (
                  <span className="inline-flex items-center gap-1 px-2.5 py-0.5 bg-warning/10 text-warning text-xs font-mono rounded-full border border-warning/20 font-semibold uppercase tracking-wider">
                    Draft
                  </span>
                )}
                {/* Finalized Badge */}
                {!isDraft && (
                  <span className="inline-flex items-center gap-1 px-2.5 py-0.5 bg-success/10 text-success text-xs font-mono rounded-full border border-success/20 font-semibold uppercase tracking-wider">
                    Finalized
                  </span>
                )}
              </div>
              <p className="font-mono text-xs uppercase tracking-widest text-muted-foreground mt-1">
                {selectedTrust?.name} • {isRetroactive ? `Meeting: ${formatDate(minutes.meeting_date)}` : formatDate(minutes.meeting_date)}
              </p>
            </div>
            <div className="flex gap-2 flex-wrap">
              {!isEditing ? (
                <>
                  {isDraft && (
                    <Button variant="outline" onClick={() => setIsEditing(true)} data-testid="edit-minutes-btn">
                      <Pencil className="w-4 h-4 mr-2" />
                      Edit Draft
                    </Button>
                  )}
                  <Button variant="outline" onClick={handleViewPDF} data-testid="view-pdf-btn">
                    <Eye className="w-4 h-4 mr-2" />
                    View PDF
                  </Button>
                  {isDraft && (
                    <Button className="btn-primary" onClick={() => setShowFinalizeConfirm(true)} disabled={finalizing} data-testid="finalize-minutes-btn">
                      <FileText className="w-4 h-4 mr-2" />
                      {finalizing ? 'Finalizing...' : 'Finalize Minutes'}
                    </Button>
                  )}
                  {canDelete && (
                    <Button variant="ghost" onClick={() => setShowDeleteConfirm(true)} disabled={deleting} className="text-error hover:bg-error/10" data-testid="delete-minutes-btn">
                      <Trash2 className="w-4 h-4 mr-2" />
                      {isDraft ? 'Delete Draft' : 'Delete'}
                    </Button>
                  )}
                </>
              ) : (
                <>
                  <Button variant="outline" onClick={() => { setIsEditing(false); setEditedText(minutes.decisions_text || ''); }}>
                    Cancel
                  </Button>
                  <Button className="btn-primary" onClick={handleSave} disabled={saving} data-testid="save-minutes-btn">
                    <Save className="w-4 h-4 mr-2" />
                    {saving ? 'Saving...' : 'Save Changes'}
                  </Button>
                </>
              )}
            </div>
          </div>

          {/* Draft Status Banner */}
          {isDraft && !isEditing && (
            <div className="mb-6 p-4 bg-warning/5 dark:bg-warning/10 border border-warning/20 dark:border-warning/30 rounded flex items-start gap-3">
              <AlertTriangle className="w-5 h-5 text-warning dark:text-warning mt-0.5 shrink-0" />
              <div className="text-sm text-warning dark:text-warning">
                <p className="font-semibold">These minutes are in draft status</p>
                <p className="mt-1">Review the content below and click <span className="font-bold">Finalize Minutes</span> when ready to create a permanent record. After finalizing, you can download a professional PDF.</p>
              </div>
            </div>
          )}

          {/* Meeting Info Card */}
          <div className="card-trust p-6 mb-6">
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-6">
              <div className="flex items-start gap-3">
                <Calendar className="w-5 h-5 text-navy dark:text-gold mt-0.5" />
                <div>
                  <p className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">Meeting Date</p>
                  <p className="font-medium">{formatDate(minutes.meeting_date)}</p>
                </div>
              </div>
              
              <div className="flex items-start gap-3">
                <FileText className="w-5 h-5 text-navy dark:text-gold mt-0.5" />
                <div>
                  <p className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">Type</p>
                  <p className="font-medium capitalize">{minutes.minutes_type?.replace(/_/g, ' ')}</p>
                </div>
              </div>
              
              <div className="flex items-start gap-3">
                <Clock className="w-5 h-5 text-navy dark:text-gold mt-0.5" />
                <div>
                  <p className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">
                    {isRetroactive ? 'Date Created' : 'Created'}
                  </p>
                  <p className="font-medium">{formatDateTime(minutes.created_at)}</p>
                  {isRetroactive && (
                    <p className="text-xs text-warning dark:text-warning mt-0.5">
                      After meeting date
                    </p>
                  )}
                </div>
              </div>
              
              {/* Show meeting date distinctly for retroactive records */}
              {isRetroactive && (
                <div className="flex items-start gap-3">
                  <Calendar className="w-5 h-5 text-warning mt-0.5" />
                  <div>
                    <p className="font-mono text-[10px] uppercase tracking-widest text-warning dark:text-warning">Meeting Date</p>
                    <p className="font-medium">{formatDate(minutes.meeting_date)}</p>
                    <p className="text-xs text-warning dark:text-warning mt-0.5">
                      Before creation date
                    </p>
                  </div>
                </div>
              )}
            </div>
          </div>

          {/* Participants Section */}
          <div className="card-trust p-6 mb-6">
            <div className="flex items-center gap-2 mb-4">
              <Users className="w-4 h-4 text-navy dark:text-gold" />
              <h2 className="font-mono text-xs uppercase tracking-widest text-muted-foreground">Participants</h2>
            </div>
            
            {isEditing ? (
              <div className="space-y-4">
                <div>
                  <Label className="label-trust">Trustees Present</Label>
                  <Input
                    value={editedParticipants}
                    onChange={(e) => setEditedParticipants(e.target.value)}
                    placeholder="John Smith, Jane Doe"
                    className="mt-1 input-trust"
                  />
                  <p className="text-xs text-muted-foreground mt-1">Comma-separated list of trustees</p>
                </div>
                <div>
                  <Label className="label-trust">Other Attendees</Label>
                  <Input
                    value={editedOtherAttendees}
                    onChange={(e) => setEditedOtherAttendees(e.target.value)}
                    placeholder="Bob Wilson (Attorney), Mary Smith (CPA)"
                    className="mt-1 input-trust"
                  />
                  <p className="text-xs text-muted-foreground mt-1">Comma-separated list of other attendees (guests, advisors, etc.)</p>
                </div>
              </div>
            ) : (
              <div className="space-y-4">
                {/* Trustees */}
                <div>
                  <p className="text-xs font-mono uppercase tracking-widest text-navy/50 dark:text-white/50 mb-2">Trustees Present</p>
                  <div className="flex flex-wrap gap-2">
                    {minutes.participants_text?.split(',').filter(p => p.trim()).map((p, i) => (
                      <div key={i} className="flex items-center gap-2 px-3 py-1.5 bg-navy/5 dark:bg-gold/5 border border-navy/10 dark:border-gold/10">
                        <UserCircle className="w-4 h-4 text-navy dark:text-gold" />
                        <span className="text-sm">{p.trim()}</span>
                      </div>
                    ))}
                    {!minutes.participants_text && (
                      <p className="text-sm text-muted-foreground italic">No participants listed</p>
                    )}
                  </div>
                </div>
                
                {/* Other Attendees */}
                {minutes.other_attendees_text && (
                  <div>
                    <p className="text-xs font-mono uppercase tracking-widest text-navy/50 dark:text-white/50 mb-2">Also Present</p>
                    <div className="flex flex-wrap gap-2">
                      {minutes.other_attendees_text.split(',').filter(p => p.trim()).map((p, i) => (
                        <div key={i} className="flex items-center gap-2 px-3 py-1.5 bg-muted/50 border border-border">
                          <UserCircle className="w-4 h-4 text-muted-foreground" />
                          <span className="text-sm">{p.trim()}</span>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>

          {/* Sections Display (collapsible) */}
          {hasSections && !isEditing && (
            <div className="mb-6">
              <div className="flex items-center gap-2 mb-4">
                <FileText className="w-4 h-4 text-navy dark:text-gold" />
                <h2 className="font-mono text-xs uppercase tracking-widest text-muted-foreground">Sections</h2>
              </div>
              <div className="space-y-3">
                {minutes.sections.map((section, index) => {
                  const isCollapsed = collapsedSections[index] !== false; // default expanded
                  const sectionTitle = section.title || section.template_type
                    ? formatTemplateType(section.template_type || section.title)
                    : `Section ${index + 1}`;
                  return (
                    <div key={index} className="card-trust overflow-hidden">
                      <button
                        onClick={() => toggleSection(index)}
                        className="w-full flex items-center gap-3 p-4 hover:bg-navy/5 dark:hover:bg-gold/5 transition-colors text-left"
                      >
                        {isCollapsed ? (
                          <ChevronRight className="w-4 h-4 text-navy dark:text-gold shrink-0" />
                        ) : (
                          <ChevronDown className="w-4 h-4 text-navy dark:text-gold shrink-0" />
                        )}
                        <span className="font-semibold text-sm text-navy dark:text-gold flex-1">
                          {sectionTitle}
                        </span>
                        {section.template_type && (
                          <span className="text-[10px] font-mono uppercase tracking-widest text-muted-foreground bg-muted px-2 py-0.5 rounded">
                            {formatTemplateType(section.template_type)}
                          </span>
                        )}
                      </button>
                      {!isCollapsed && (
                        <div className="px-4 pb-4 pt-0">
                          <pre className="whitespace-pre-wrap text-sm bg-muted/30 p-4 border border-border rounded overflow-auto max-h-[400px]">
                            {section.content || 'No content for this section.'}
                          </pre>
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          {/* Minutes Content */}
          <div className="card-trust p-6">
            <div className="flex items-center gap-2 mb-4">
              <FileText className="w-4 h-4 text-navy dark:text-gold" />
              <h2 className="font-mono text-xs uppercase tracking-widest text-muted-foreground">
                {hasSections ? 'Full Minutes Content' : 'Minutes Content'}
              </h2>
            </div>
            
            {isEditing ? (
              <Textarea
                value={editedText}
                onChange={(e) => setEditedText(e.target.value)}
                className="min-h-[500px] text-sm"
                placeholder="Meeting minutes content..."
                data-testid="minutes-content-textarea"
              />
            ) : (
              <div className="prose prose-sm dark:prose-invert max-w-none">
                <LegalTextRenderer text={minutes.generated_document || minutes.template_data?.generated_document || minutes.decisions_text} />
              </div>
            )}
          </div>
        </div>
      </main>
      <MobileBottomNav />

      {/* PDF Preview Modal */}
      <PDFPreviewModal
        open={pdfPreview.show}
        onOpenChange={(open) => {
          if (!open) setPdfPreview({ show: false, data: null, loading: false, filename: '' });
        }}
        pdfBase64={pdfPreview.data}
        filename={pdfPreview.filename}
      />

      {/* Finalize Confirmation Dialog */}
      <AlertDialog open={showFinalizeConfirm} onOpenChange={(nextOpen) => { if (!finalizing) setShowFinalizeConfirm(nextOpen); }}>
        <AlertDialogContent className="border-navy/20 bg-background">
          <AlertDialogHeader>
            <AlertDialogTitle className="font-serif text-navy">Finalize These Minutes?</AlertDialogTitle>
            <AlertDialogDescription>
              Finalizing creates a permanent, unalterable record. To make changes after finalizing, you'll need to unfinalize with a documented reason. After finalizing, you can download a professional PDF of the minutes.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={finalizing}>Cancel</AlertDialogCancel>
            <AlertDialogAction className="bg-navy text-white hover:bg-navy-hover" onClick={(event) => { event.preventDefault(); handleFinalize(); }} disabled={finalizing} data-testid="confirm-finalize-btn">
              {finalizing ? 'Finalizing...' : 'Yes, Finalize'}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      {/* Delete Confirmation Dialog */}
      <AlertDialog open={showDeleteConfirm} onOpenChange={(nextOpen) => { if (!deleting) setShowDeleteConfirm(nextOpen); }}>
        <AlertDialogContent className="border-navy/20 bg-background">
          <AlertDialogHeader>
            <AlertDialogTitle className="font-serif text-navy">Delete This Draft?</AlertDialogTitle>
            <AlertDialogDescription>
              This will permanently delete the draft minutes. This cannot be undone. Finalized minutes cannot be deleted.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={deleting}>Cancel</AlertDialogCancel>
            <AlertDialogAction className="bg-error text-white hover:bg-error/90" onClick={(event) => { event.preventDefault(); handleDelete(); }} disabled={deleting} data-testid="confirm-delete-btn">
              {deleting ? 'Deleting...' : 'Yes, Delete'}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}