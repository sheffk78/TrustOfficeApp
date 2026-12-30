import { useState, useRef, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAuth } from '@/context/AuthContext';
import { useAnalysisPolling } from '@/hooks/useAnalysisPolling';
import { toast } from 'sonner';
import { showError } from '@/utils/errors';
import { validateOnboardingTrustForm } from '@/utils/formGuards';
import { xhrRequest } from './xhrRequest';
import { validateDocFile } from './docValidation';
import { uploadWithProgress } from '@/utils/uploadWithProgress';
import {
  API_URL,
  INITIAL_TRUST_DATA,
  PREMIUM_FEATURE_ERROR_CODE,
} from './onboardingConstants';

/**
 * Custom hook that manages the multi-step onboarding wizard:
 *  - step navigation (1→2→3→4)
 *  - trust creation (via doc upload or manual skip)
 *  - trust detail confirmation
 *  - demo data seeding
 *  - analysis polling coordination
 */
export function useOnboardingWizard() {
  const navigate = useNavigate();
  const { user, trusts, loadTrusts, setSelectedTrust, switchActiveTrust, subscription } = useAuth();
  const [step, setStep] = useState(1);
  const [loading, setLoading] = useState(false);
  const [checkingTrusts, setCheckingTrusts] = useState(true);
  const [createdTrustId, setCreatedTrustId] = useState('');
  const [createdTrustName, setCreatedTrustName] = useState('');
  const [trustDoc, setTrustDoc] = useState(null);
  const [uploadingDoc, setUploadingDoc] = useState(false);
  const [uploadProgress, setUploadProgress] = useState('');
  const [docUploaded, setDocUploaded] = useState(false);
  const [skipDocument, setSkipDocument] = useState(false);
  const initialTrustCheckDone = useRef(false);
  const fileInputRef = useRef(null);

  const [trustData, setTrustData] = useState(INITIAL_TRUST_DATA);
  const [trusteeNames, setTrusteeNames] = useState(['']);

  const getToken = () => localStorage.getItem('auth_token');
  const isSubscriptionExpired = subscription && !subscription.is_active;

  const { extractedFields, error: analysisError, start: startPolling, stop: stopPolling, reset: resetPolling } = useAnalysisPolling(createdTrustId, {
    onComplete: () => setStep(3),
    onError: (errMsg) => console.error('Analysis failed:', errMsg),
  });

  const goToStep = useCallback((s) => setStep(s), []);

  const resetAnalysisState = useCallback(() => {
    stopPolling();
    resetPolling();
    setTrustDoc(null);
    setDocUploaded(false);
  }, [stopPolling, resetPolling]);

  /**
   * Return the trust this onboarding run should build on.
   *
   * POSTs a minimal shell only when the account has none. A trustee account is
   * capped at one trust, so an unconditional POST returns 402 for anyone who
   * already has one — which happens on a revisit to /onboarding, a double
   * click, or a retry of a step whose upload already succeeded. Adopting the
   * existing trust makes those cases idempotent instead of a plan upsell.
   *
   * Returns `{ trust, created }`. Callers MUST only roll back when `created`
   * is true — rolling back an adopted trust would delete the user's real one.
   */
  const createMinimalTrust = useCallback(async () => {
    const existing = trusts && trusts.length > 0 ? trusts[0] : null;
    if (existing?.trust_id) {
      setCreatedTrustId(existing.trust_id);
      // P2a: canonical switch — adopt the existing trust into BOTH states.
      if (switchActiveTrust) switchActiveTrust(existing); else setSelectedTrust(existing);
      return { trust: existing, created: false };
    }
    const payload = {
      name: 'My Trust',
      trust_type: 'revocable_living',
      jurisdiction: '',
      trustees: user?.name ? [user.name] : [],
    };
    const newTrust = await xhrRequest('POST', `${API_URL}/api/trusts`, payload, getToken());
    setCreatedTrustId(newTrust.trust_id);
    // P2a ordered post-creation entry: (1) newTrust.trust_id received,
    // (2)+(3) canonical switch (both states + both storage keys, one call)
    // BEFORE the collection refresh, (4) loadTrusts() refreshes the
    // collection so trust-scoped effects refetch for the NEW trust.
    // Previously this wrote only selectedTrust, leaving activeTrustId on
    // whatever trust (if any) was active before.
    if (switchActiveTrust) switchActiveTrust(newTrust); else setSelectedTrust(newTrust);
    await loadTrusts();
    return { trust: newTrust, created: true };
  }, [trusts, user, setSelectedTrust, switchActiveTrust, loadTrusts]);

  /**
   * True when the backend refused because the account already has the maximum
   * one trust. That is a routing mistake, not a billing problem: the user
   * already owns what we were about to create, so they belong on the dashboard
   * and must never see an upgrade prompt for it.
   */
  const isTrustLimitError = (error) =>
    error?.status === PREMIUM_FEATURE_ERROR_CODE && /multiple trusts/i.test(error?.message || '');

  /**
   * Remove the placeholder trust created by createMinimalTrust when a downstream
   * step fails (e.g., document upload or analysis). Prevents orphaned "My Trust"
   * shells from cluttering the user's account and avoids confusing UI state.
   */
  const rollbackMinimalTrust = useCallback(async (trustId) => {
    if (!trustId) return;
    try {
      await xhrRequest('DELETE', `${API_URL}/api/trusts/${trustId}`, null, getToken());
    } catch (err) {
      // Best-effort cleanup; don't block error handling if delete fails.
      console.warn('Failed to rollback placeholder trust:', err);
    }
  }, [getToken]);

  /**
   * Shared handler for a failed trust-creation step. Sends users who already
   * own a trust to their dashboard instead of showing a plan upsell, and rolls
   * back a placeholder shell only when THIS run created it — an adopted real
   * trust must never be deleted.
   */
  const recoverFromTrustError = useCallback(async (error, { created, wasCreated, operation }) => {
    if (isTrustLimitError(error)) {
      toast.info('You already have a trust. Taking you to your dashboard.');
      await loadTrusts();
      navigate('/dashboard', { replace: true });
      return;
    }
    showError(toast, error, { operation, page: 'Onboarding' });
    if (wasCreated && created?.trust_id) await rollbackMinimalTrust(created.trust_id);
  }, [loadTrusts, navigate, rollbackMinimalTrust]);

  /** Upload the selected trust document to the newly created trust's vault. */
  const uploadTrustDocument = useCallback(async (trustId, file) => {
    setUploadProgress('Uploading document 0%');
    const formData = new FormData();
    formData.append('file', file);
    formData.append('title', 'Declaration of Trust');
    formData.append('category', 'trust_instrument');

    const token = localStorage.getItem('auth_token');

    const res = await uploadWithProgress({
      url: `${API_URL}/api/trusts/${trustId}/vault/upload`,
      token,
      formData,
      onProgress: ({ percent }) => {
        setUploadProgress(percent < 100 ? `Uploading document ${percent}%` : 'Almost done — processing document…');
      },
    });

    if (!res.ok) {
      throw new Error(res.data.detail || `Upload failed (${res.status})`);
    }
    return res;
  }, []);

  /** Full document-first flow: create trust → upload doc → start analysis polling. */
  const handleDocUpload = useCallback(async () => {
    if (!trustDoc) return;
    setUploadingDoc(true);
    setUploadProgress('Creating trust...');
    stopPolling();
    resetPolling();

    let created = null;
    let wasCreated = false;
    try {
      const result = await createMinimalTrust();
      created = result.trust;
      wasCreated = result.created;
      await uploadTrustDocument(created.trust_id, trustDoc);
      setDocUploaded(true);
      toast.success('Trust document uploaded! We are analyzing it now.');
      setStep(2);
      startPolling();
    } catch (error) {
      console.error('Doc upload error:', error);
      setUploadProgress('');
      await recoverFromTrustError(error, { created, wasCreated, operation: 'upload_trust_doc' });
    } finally {
      setUploadingDoc(false);
    }
  }, [trustDoc, createMinimalTrust, uploadTrustDocument, stopPolling, resetPolling, startPolling, recoverFromTrustError]);

  /** Skip the document and go straight to manual entry. */
  const handleSkipDoc = useCallback(async () => {
    setLoading(true);
    let result = null;
    try {
      result = await createMinimalTrust();
      setSkipDocument(true);
      setStep(3);
    } catch (error) {
      console.error('Skip doc trust creation error:', error);
      await recoverFromTrustError(error, { created: result?.trust, wasCreated: result?.created, operation: 'create_trust' });
    } finally {
      setLoading(false);
    }
  }, [createMinimalTrust, recoverFromTrustError]);

  /** Confirm the trust details from step 3 (OnboardingConfirmStep). */
  const handleConfirmDetails = useCallback(async () => {
    if (!trustData.name.trim()) {
      toast.error('Please enter your trust name before continuing.');
      return;
    }
    if (!trustData.jurisdiction) {
      toast.error('Please select your state so we can set up the correct compliance rules for your trust.');
      return;
    }
    if (!createdTrustId) {
      toast.error('Something went wrong. Please go back and try again.');
      setStep(1);
      return;
    }

    // Pre-submit guards (TICKET-20261001-CLIENT-GUARDS): EIN format + tax
    // month/day bounds mirror the backend validators — stop bad values at the
    // form instead of a 422. Contact-email fields aren't on this step.
    const guardError = validateOnboardingTrustForm(trustData);
    if (guardError) {
      toast.error(guardError);
      return;
    }

    const month = Number(trustData.tax_year_end_month);
    const day = Number(trustData.tax_year_end_day);
    const computedFiscalYear = (month !== 12 || day !== 31);

    setLoading(true);
    try {
      const filteredTrusteeNames = trusteeNames.filter(n => n.trim());
      const payload = {
        name: trustData.name,
        trust_type: trustData.trust_type,
        jurisdiction: trustData.jurisdiction,
        role: trustData.role,
        review_cadence: trustData.review_cadence,
        description: trustData.description || '',
        ein: trustData.ein || '',
        start_date: trustData.start_date || '',
        tax_year_end_month: month,
        tax_year_end_day: day,
        is_fiscal_year: computedFiscalYear,
        grantor_name: trustData.grantor_name || '',
        successor_trustee_name: trustData.successor_trustee_name || '',
        secondary_successor_trustee_name: trustData.secondary_successor_trustee_name || '',
        trustees: filteredTrusteeNames,
      };

      await xhrRequest('PUT', `${API_URL}/api/trusts/${createdTrustId}`, payload, getToken());
      await loadTrusts();
      setCreatedTrustName(trustData.name);
      setStep(4);
    } catch (error) {
      console.error('Confirm details error:', error);
      showError(toast, error, { operation: 'update_trust', page: 'Onboarding' });
    } finally {
      setLoading(false);
    }
  }, [trustData, createdTrustId, trusteeNames, loadTrusts]);

  /** Seed demo data for exploration. */
  const handleSeedDemo = useCallback(async () => {
    setLoading(true);
    try {
      const result = await xhrRequest('POST', `${API_URL}/api/demo/seed`, null, getToken());
      if (result?.seeded) {
        await loadTrusts();
        toast.success('Demo data loaded!');
        setStep(4);
      } else {
        toast.info(result?.message || 'Demo data already exists');
        navigate('/dashboard');
      }
    } catch (error) {
      console.error('Seed demo error:', error);
      showError(toast, error, { operation: 'seed_demo_data', page: 'Onboarding' });
    } finally {
      setLoading(false);
    }
  }, [loadTrusts, navigate]);

  /** File selection from input change. */
  const handleDocSelect = useCallback((e) => {
    const file = e.target.files[0];
    if (!file) return;
    if (!validateDocFile(file)) return;
    setTrustDoc(file);
    setDocUploaded(false);
  }, []);

  /** File drop handler for drag-and-drop zone. */
  const handleDrop = useCallback((e) => {
    e.preventDefault();
    e.stopPropagation();
    const file = e.dataTransfer.files[0];
    if (!file) return;
    if (!validateDocFile(file)) return;
    setTrustDoc(file);
    setDocUploaded(false);
  }, []);

  const handleDragOver = useCallback((e) => {
    e.preventDefault();
    e.stopPropagation();
  }, []);

  const handleDragLeave = useCallback((e) => {
    e.preventDefault();
    e.stopPropagation();
  }, []);

  return {
    // context
    user, trusts, subscription, isSubscriptionExpired,
    loadTrusts, navigate,
    // step state
    step, setStep, goToStep,
    loading, setLoading,
    checkingTrusts, setCheckingTrusts,
    createdTrustId, createdTrustName,
    skipDocument, setSkipDocument,
    initialTrustCheckDone,
    // doc state
    trustDoc, setTrustDoc,
    uploadingDoc, uploadProgress,
    docUploaded, setDocUploaded,
    fileInputRef,
    // trust form state
    trustData, setTrustData,
    trusteeNames, setTrusteeNames,
    // analysis
    extractedFields, analysisError,
    startPolling, stopPolling, resetPolling, resetAnalysisState,
    // handlers
    handleDocUpload, handleSkipDoc, handleConfirmDetails, handleSeedDemo,
    handleDocSelect, handleDrop, handleDragOver, handleDragLeave,
  };
}
