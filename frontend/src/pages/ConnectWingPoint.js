import { useState, useEffect, useCallback, useRef } from 'react';
import { useSearchParams, Link, useNavigate } from 'react-router-dom';
import { useAuth } from '@/context/AuthContext';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import Spinner from '@/components/Spinner';
import { toast } from 'sonner';
import { showError, reportErrorToBackend } from '@/utils/errors';
import { is2faChallenge, login2fa, get2faRateLimitMessage, get2faAttemptsRemaining } from '@/utils/twoFactor';
import { use2faLockout, formatLockout } from '@/hooks/use2faLockout';
import { wingPointPricingRoute, wingPointPurchaseParams, stashWingPointPurchaseResume, wingPointRoute, hasWingPointPurchaseIntent, clearWingPointPurchaseResume } from '@/utils/wingpointPurchase';
import {
  CONNECT_STATES,
  CONNECT_STEPS,
  readConnectContext,
  isValidConnectContext,
  resolveConnectState,
  stepForState,
  prefilledEmail,
  buildResolveBody,
  stashConnectResumeParams,
  validateConnectPassword,
  isValidConnectCode,
  copyForState,
} from '@/utils/wingpointConnect';
import { Mail, Lock, Eye, EyeOff, AlertCircle, X, ShieldCheck, Shield, ArrowLeft, KeyRound } from 'lucide-react';

const API_URL = process.env.REACT_APP_BACKEND_URL || 'https://api.trustoffice.app';

// Use XMLHttpRequest for maximum mobile compatibility (matches LoginPage pattern)
const xhrPost = (url, data, headers = {}) => {
  return new Promise((resolve, reject) => {
    let attempts = 0;

    const send = () => {
      let failureHandled = false;
      // Status 0 / onerror = network-level failure (connection drop,
      // transient DNS/CORS hiccup, ad-blocker). Often transient — retry once.
      // Browsers fire BOTH onerror and a final readystatechange(status 0)
      // for one failure, so only handle the first signal.
      const retryOrFail = (detail) => {
        if (failureHandled) return;
        failureHandled = true;
        if (attempts < 1) {
          attempts += 1;
          setTimeout(send, 1500);
        } else {
          reject(new Error(detail || 'Network error - please check your connection and try again'));
        }
      };

      const xhr = new XMLHttpRequest();
      xhr.open('POST', url, true);
      xhr.setRequestHeader('Content-Type', 'application/json');
      xhr.setRequestHeader('Accept', 'application/json');
      xhr.withCredentials = true; // send cookies (session_token fallback)
      Object.entries(headers).forEach(([k, v]) => xhr.setRequestHeader(k, v));
      xhr.onreadystatechange = function() {
        if (xhr.readyState === 4) {
          try {
            const response = xhr.responseText ? JSON.parse(xhr.responseText) : {};
            if (xhr.status >= 200 && xhr.status < 300) {
              resolve(response);
            } else if (xhr.status === 0) {
              retryOrFail(response.detail);
            } else {
              const err = new Error(response.detail || `Request failed with status ${xhr.status}`);
              // Carry the parsed body so callers can detect structured
              // challenges (e.g. 2fa_required) on non-2xx responses.
              err.payload = xhr.responseText;
              reject(err);
            }
          } catch (e) {
            reject(new Error('Invalid server response'));
          }
        }
      };

      xhr.onerror = function() {
        retryOrFail();
      };

      xhr.send(JSON.stringify(data));
    };

    send();
  });
};

function selectedPurchaseParams(searchParams) {
  const params = wingPointPurchaseParams(searchParams);
  if (!params.get('plan')) params.set('plan', 'wingpoint_trustee');
  if (!params.get('billing')) params.set('billing', 'monthly');
  params.set('wp', '1');
  params.set('action', 'subscribe');
  stashWingPointPurchaseResume(params);
  return params;
}

const getAuthHeaders = () => {
  const token = localStorage.getItem('auth_token');
  return token ? { Authorization: `Bearer ${token}` } : {};
};

const hasStoredToken = () => localStorage.getItem('auth_token') !== null;

export default function ConnectWingPoint() {
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const { user, setUser, loadTrusts, loadSubscriptionState, loading } = useAuth();

  // Connect context from WingPoint (redirect_url, wp_ref, trust_name, email).
  const context = readConnectContext(searchParams);
  const { wpRef, trustName, redirectUrl } = context;
  const googleAccountNotFound = searchParams.get('error') === 'google_account_not_found';
  const selectedTrustee = searchParams.get('plan') === 'wingpoint_trustee';

  // Local state
  const [step, setStep] = useState(CONNECT_STEPS.CHECKING); // 'checking' | 'login' | 'signup' | 'activate' | 'confirm' | 'redirecting'
  const [connectState, setConnectState] = useState(CONNECT_STATES.NEW);
  const [email, setEmail] = useState('');
  const [emailOverridden, setEmailOverridden] = useState(false);
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [name, setName] = useState('');
  const [loginError, setLoginError] = useState('');
  const [loginLoading, setLoginLoading] = useState(false);
  const [confirmLoading, setConfirmLoading] = useState(false);
  const [confirmError, setConfirmError] = useState('');

  // Account-claim state (never-activated branch).
  const [claimCode, setClaimCode] = useState('');
  const [claimCodeSent, setClaimCodeSent] = useState(false);
  const [claimLoading, setClaimLoading] = useState(false);
  const [claimError, setClaimError] = useState('');

  // 2FA (TOTP) challenge state — mirrors LoginPage's login flow so users with
  // two-factor enabled can complete their sign-in on the connect page.
  const [challengeToken, setChallengeToken] = useState('');
  const [twoFAStage, setTwoFAStage] = useState(false);
  const [twoFACode, setTwoFACode] = useState('');
  const [twoFAError, setTwoFAError] = useState('');
  const [twoFAAttemptsLeft, setTwoFAAttemptsLeft] = useState(null);
  const lockout = use2faLockout();

  // Validate we have a redirect_url — without it the flow is meaningless
  const hasRedirectUrl = !!redirectUrl;
  // A usable WingPoint connect context (wp_ref + app_id + WingPoint redirect).
  const hasValidContext = isValidConnectContext(context);
  // Guards the one-time branch resolution on entry.
  const autoResolvedRef = useRef(false);

  // ── Resolve the connect branch (three branches, keyed on the member's
  // WingPoint-known email + the state of their TrustOffice account) ────────
  const resolveBranch = useCallback(async () => {
    if (!hasValidContext) {
      // No usable WP context — fall back to the plain login screen.
      setStep(CONNECT_STEPS.LOGIN);
      return;
    }
    const prefilled = prefilledEmail(context, emailOverridden);
    if (!prefilled && searchParams.get('action') !== 'subscribe') {
      // Without a WingPoint-known email, the visitor supplies one before the
      // backend resolves new vs returning vs unactivated account state.
      setStep(CONNECT_STEPS.LOGIN);
      return;
    }
    // Always resolve, including subscribe visits. A prefill must not turn a
    // returning member into a duplicate-account signup. `new` lands on the
    // real account-creation form; other states use sign-in or account claim.
    try {
      const data = await xhrPost(
        `${API_URL}/api/wingpoint-connect/resolve`,
        buildResolveBody(context, prefilled),
      );
      const state = resolveConnectState(data);
      setConnectState(state);
      setStep(stepForState(state));
    } catch (error) {
      // Resolution is best-effort — on failure show the login screen rather
      // than dead-ending the member (this is the pre-v2 behavior).
      console.warn('WingPoint connect resolve failed:', error?.message);
      setStep(CONNECT_STEPS.LOGIN);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [context.wpRef, context.appId, context.redirectUrl, context.email, emailOverridden, hasValidContext]);

  // Determine step based on auth state once loading completes
  useEffect(() => {
    // readConnectContext drops the Stripe marker when it reconstructs the
    // scoped WP query, so inspect the actual URL rather than that parsed copy.
    const currentParams = new URLSearchParams(window.location.search);
    if (currentParams.get('from_checkout') === '1') {
      clearWingPointPurchaseResume();
    }
  }, [searchParams]);

  useEffect(() => {
    if (loading) return; // still checking auth

    // If we have a stored token AND a user object from context, go to confirm
    if (hasStoredToken() && user) {
      // 2026-12-30 (John Matthews): a logged-in member carrying WingPoint
      // purchase intent was pushed to /pricing even when they ALREADY held a
      // live paid subscription. Result: a paying customer was shown a payment
      // page for a plan he owned instead of having his trust attached. Intent
      // only justifies a checkout when there is nothing active to attach to.
      // With an active subscription the correct action is CONFIRM (attach).
      const hasActivePaidSubscription = Boolean(
        user?.subscription?.is_active
        || user?.subscription?.status === 'active',
      );
      if (
        hasWingPointPurchaseIntent(searchParams)
        && !searchParams.get('from_checkout')
        && !hasActivePaidSubscription
      ) {
        navigate(wingPointPricingRoute(selectedPurchaseParams(searchParams)), { replace: true });
        return;
      }
      setStep(CONNECT_STEPS.CONFIRM);
    } else if (hasStoredToken() && !user) {
      // Token exists but user didn't load — token may be invalid/expired.
      // Treat as not logged in so they can log in fresh.
      setStep(CONNECT_STEPS.LOGIN);
    } else if (!autoResolvedRef.current) {
      // Resolve the branch exactly once on entry. Later changes to the
      // context (e.g. "Use a different email") must NOT re-trigger this —
      // re-resolution happens explicitly via handleEmailBlur().
      autoResolvedRef.current = true;
      resolveBranch();
    }
  }, [loading, user, resolveBranch, navigate, searchParams]);

  // Stash the connect params so the pricing page can send the member back to
  // the WingPoint connect callback after Stripe checkout. The pricing page
  // reads these from sessionStorage to build its post-payment success URL.
  useEffect(() => {
    if (!hasRedirectUrl) return;
    if (hasRedirectUrl) {
      stashConnectResumeParams(searchParams.toString());
      stashWingPointPurchaseResume(searchParams);
    }
  }, [hasRedirectUrl, searchParams]);

  // Prefill the email field once we know the WingPoint-known address.
  useEffect(() => {
    if (emailOverridden) return;
    const prefilled = prefilledEmail(context, false);
    if (prefilled && !email) setEmail(prefilled);
  }, [context.email, emailOverridden, email]);

  // ── "Use a different email" escape hatch (both prefilled screens) ────────
  // The member stays on whichever screen they were on — only the prefill is
  // cleared and the field becomes editable.
  const handleUseDifferentEmail = () => {
    setEmailOverridden(true);
    setEmail('');
    setClaimCodeSent(false);
    setClaimCode('');
    setClaimError('');
    setLoginError('');
  };

  // Re-resolve the branch when the member types their own email.
  const handleEmailBlur = () => {
    if (!email.trim()) return;
    if (!emailOverridden && email.trim() === (context.email || '').trim()) return;
    resolveBranch();
  };

  // ── Account claim: request the emailed verification code ────────────────
  const handleRequestClaimCode = async () => {
    if (claimLoading) return;
    if (!email.trim()) {
      setClaimError('Please enter your email address.');
      return;
    }
    setClaimLoading(true);
    setClaimError('');
    try {
      await xhrPost(
        `${API_URL}/api/wingpoint-connect/claim/request-code`,
        buildResolveBody(context, email),
      );
      setClaimCodeSent(true);
      toast.success('Check your email for your verification code');
    } catch (error) {
      const msg = error.message || 'Could not send the verification code.';
      setClaimError(msg);
      toast.error(msg);
    } finally {
      setClaimLoading(false);
    }
  };

  // ── Account claim: verify the code + set the password on the EXISTING
  // account (never creates a second account) ──────────────────────────────
  const handleClaimVerify = async (e) => {
    e.preventDefault();
    e.stopPropagation();
    if (claimLoading) return;

    setClaimError('');

    if (!email.trim()) {
      setClaimError('Please enter your email address.');
      return;
    }
    if (!isValidConnectCode(claimCode)) {
      setClaimError('Enter the 6-digit code from your email.');
      return;
    }
    const pwError = validateConnectPassword(password);
    if (pwError) {
      setClaimError(pwError);
      return;
    }

    setClaimLoading(true);
    try {
      const data = await xhrPost(
        `${API_URL}/api/wingpoint-connect/claim/verify`,
        {
          ...buildResolveBody(context, email),
          code: claimCode.trim(),
          new_password: password,
        },
      );

      if (data.token) {
        localStorage.setItem('auth_token', data.token);
      }
      if (data.user) {
        setUser(data.user);
      }

      await Promise.all([
        loadTrusts(),
        loadSubscriptionState(data.user?.email || data.user?.name),
      ]);

      toast.success('Your account is ready');
      if (hasWingPointPurchaseIntent(searchParams)) {
        navigate(wingPointPricingRoute(selectedPurchaseParams(searchParams)), { replace: true });
        return;
      }
      setStep(CONNECT_STEPS.CONFIRM);
    } catch (error) {
      const msg = error.message || 'Could not activate your account.';
      setClaimError(msg);
      toast.error(msg);
    } finally {
      setClaimLoading(false);
    }
  };

  // ── Signup (no-account branch): create the account, then go to payment ──
  const handleSignup = async (e) => {
    e.preventDefault();
    e.stopPropagation();
    if (loginLoading) return;

    setLoginError('');

    if (!email.trim()) {
      setLoginError('Please enter your email address.');
      return;
    }
    const pwError = validateConnectPassword(password);
    if (pwError) {
      setLoginError(pwError);
      return;
    }

    setLoginLoading(true);
    try {
      const data = await xhrPost(
        `${API_URL}/api/wingpoint-connect/signup`,
        {
          ...buildResolveBody(context, email),
          name: name.trim(),
          password,
        },
      );

      if (data.token) {
        localStorage.setItem('auth_token', data.token);
      }
      if (data.user) {
        setUser(data.user);
      }

      await Promise.all([
        loadTrusts(),
        loadSubscriptionState(data.user?.email || data.user?.name),
      ]);

      toast.success('Account created');

      // Straight to payment with the chosen plan, carrying the WP context so
      // the trust stays attached and the connect completes afterwards.
      const params = selectedPurchaseParams(searchParams);
      params.set('email', email.trim());
      const handoff = params.toString();
      // Keep the post-checkout return path pointing at this connect context.
      stashConnectResumeParams(handoff);
      stashWingPointPurchaseResume(params);
      navigate(wingPointPricingRoute(params), { replace: true });
    } catch (error) {
      const rawMsg = error.message || 'Could not create your account.';
      let friendlyMsg = rawMsg;
      if (rawMsg.includes('409')) {
        friendlyMsg = 'An account already exists for this email. Please sign in instead.';
      } else if (rawMsg.includes('Network error')) {
        friendlyMsg = 'Unable to connect to the server. Please check your internet connection and try again.';
      }
      setLoginError(friendlyMsg);
      toast.error(friendlyMsg);
    } finally {
      setLoginLoading(false);
    }
  };

  // ── Login handler (inline login — doesn't navigate away) ──────────────────
  const handleLogin = async (e) => {
    e.preventDefault();
    e.stopPropagation();

    if (loginLoading) return;

    setLoginError('');

    if (!email.trim()) {
      setLoginError('Please enter your email address.');
      return;
    }
    if (!password) {
      setLoginError('Please enter your password.');
      return;
    }

    setLoginLoading(true);

    try {
      const data = await xhrPost(`${API_URL}/api/auth/login`, {
        email: email.trim().toLowerCase(),
        password: password,
      });

      // Structured 2FA challenge: the API returns 403 + a challenge token
      // instead of a session when the account has TOTP enabled. Stage into
      // the code-entry view instead of showing a generic error.
      if (is2faChallenge(data) && data.challenge_token) {
        setChallengeToken(data.challenge_token);
        setTwoFAStage(true);
        setLoginError('');
        return;
      }

      if (data.token) {
        localStorage.setItem('auth_token', data.token);
      }
      if (data.user) {
        setUser(data.user);
      }

      // Load trusts + subscription so the rest of the app is consistent
      await Promise.all([
        loadTrusts(),
        loadSubscriptionState(data.user?.email || data.user?.name),
      ]);

      toast.success('Welcome back');
      // Subscribe context must reach checkout, not stop at the generic connect
      // confirmation screen. This also applies after the 2FA branch below.
      if (searchParams.get('action') === 'subscribe') {
        const params = selectedPurchaseParams(searchParams);
        stashWingPointPurchaseResume(params);
        navigate(wingPointPricingRoute(params));
        return;
      }
      setStep(CONNECT_STEPS.CONFIRM);
    } catch (error) {
      const rawMsg = error.message || 'Login failed';

      // 2FA challenge: the backend returns 401 with a JSON body
      // {detail:'2fa_required', challenge_token}. xhrPost rejects with the
      // detail string, so sniff the message; if this account has 2FA enabled
      // the password was correct and we move to the code-entry step.
      if (rawMsg.includes('2fa_required')) {
        try {
          const parsed = JSON.parse(error.payload || 'null');
          if (is2faChallenge(parsed)) {
            setChallengeToken(parsed.challenge_token);
            setTwoFAStage(true);
            setLoginError('');
            return;
          }
        } catch (parseErr) {
          // fall through to the generic error path
        }
      }

      let friendlyMsg = rawMsg;
      if (rawMsg.includes('Network error')) {
        friendlyMsg = 'Unable to connect to the server. Please check your internet connection and try again.';
      } else if (rawMsg.includes('Invalid server response')) {
        friendlyMsg = 'The server returned an unexpected response. Please try again or contact support if the problem persists.';
      } else if (rawMsg.includes('401') || rawMsg.toLowerCase().includes('invalid credentials')) {
        friendlyMsg = 'Incorrect email or password. Please verify your credentials and try again.';
      } else if (rawMsg.includes('403') || rawMsg.toLowerCase().includes('not verified')) {
        friendlyMsg = 'Your email address has not been verified. Please check your inbox for a verification email.';
      }
      setLoginError(friendlyMsg);
      toast.error(friendlyMsg);
      if (!rawMsg.includes('401') && !rawMsg.toLowerCase().includes('invalid credentials')) {
        reportErrorToBackend(error, { operation: 'wingpoint_connect_login', page: 'ConnectWingPoint' });
      }
    } finally {
      setLoginLoading(false);
    }
  };

  // ── 2FA second step: exchange the challenge token + code (or recovery
  // code) for a session, then proceed exactly as a normal login would.
  // Mirrors LoginPage.handleTwoFactorSubmit.
  const handleTwoFASubmit = async (e) => {
    e.preventDefault();
    if (loginLoading || lockout.active) return;
    const trimmed = twoFACode.trim();
    if (!trimmed) {
      setTwoFAError('Enter the 6-digit code from your authenticator app.');
      return;
    }
    setLoginLoading(true);
    setTwoFAError('');
    setTwoFAAttemptsLeft(null);

    try {
      const data = await login2fa(challengeToken, trimmed);
      setTwoFACode('');
      lockout.clear();
      setTwoFAAttemptsLeft(null);

      if (data.token) {
        localStorage.setItem('auth_token', data.token);
      }
      if (data.user) {
        setUser(data.user);
      }

      await Promise.all([
        loadTrusts(),
        loadSubscriptionState(data.user?.email || data.user?.name),
      ]);

      toast.success('Welcome back');
      // Subscribe context must reach checkout, not stop at the generic connect
      // confirmation screen. This also applies after the 2FA branch below.
      if (searchParams.get('action') === 'subscribe') {
        const params = selectedPurchaseParams(searchParams);
        stashWingPointPurchaseResume(params);
        navigate(wingPointPricingRoute(params));
        return;
      }
      setStep(CONNECT_STEPS.CONFIRM);
    } catch (error) {
      const rawMsg = error.message || 'Verification failed';
      const rateMsg = get2faRateLimitMessage(error);
      const attemptsLeft = get2faAttemptsRemaining(error);
      let friendlyMsg = rawMsg;
      if (rateMsg) {
        // Backend rate-limit: show its message verbatim and start the countdown.
        const retryAfter = Number(error?.body?.retry_after || error?.payload?.retry_after || 0);
        lockout.trigger(retryAfter);
        friendlyMsg = rateMsg;
      } else if (rawMsg.includes('Network error')) {
        friendlyMsg = 'Unable to connect to the server. Please check your internet connection and try again.';
      } else if (rawMsg.includes('401') || rawMsg.toLowerCase().includes('invalid') || rawMsg.toLowerCase().includes('expired')) {
        friendlyMsg = 'That code was not valid or has expired. Please check your authenticator app and try again.';
      }
      setTwoFAError(friendlyMsg);
      setTwoFAAttemptsLeft(attemptsLeft);
    } finally {
      setLoginLoading(false);
    }
  };

  // ── Confirm connection handler ────────────────────────────────────────────
  const handleConfirm = async () => {
    if (confirmLoading) return;
    if (!user) {
      setConfirmError('Your session has expired. Please log in again.');
      setStep(CONNECT_STEPS.LOGIN);
      return;
    }
    // Never append a token/identity to an unvalidated callback; require an
    // HTTPS WingPoint host before confirming the account relationship.
    if (!hasValidContext) {
      setConfirmError('This connection link is invalid or no longer trusted. Return to WingPoint and start the connection again.');
      return;
    }
    if (!hasRedirectUrl) {
      setConfirmError('Missing redirect URL from WingPoint. Please restart the connection flow from WingPoint.');
      return;
    }

      setConfirmLoading(true);
    setConfirmError('');

    try {
      const data = await xhrPost(
        `${API_URL}/api/auth/connect/wingpoint/confirm`,
        { wp_ref: wpRef || null, trust_name: trustName || null },
        getAuthHeaders(),
      );

      // "already_exists" means the trust is already linked to this WingPoint
      // account — treat it as SUCCESS, not an error. Proceed with the redirect
      // exactly as if the confirm succeeded. The redirect still needs the
      // user id (and connect token, if the API provides one on re-link).
      if (data?.status === 'already_exists') {
        // Non-fatal informational log; flow continues below unchanged.
        console.info('WingPoint trust already linked — proceeding with redirect.');
      }

      // Refresh the trust list so it's current when the user returns to TrustOffice
      // (fire-and-forget; don't block the redirect on it)
      try {
        await loadTrusts();
      } catch (e) {
        // Non-fatal — the redirect should still proceed.
        console.warn('loadTrusts failed after WingPoint confirm:', e);
      }

      // Build the redirect URL with user_id + connect_token
      const callback = new URL(redirectUrl);
      if (data.trustoffice_user_id) {
        callback.searchParams.set('trustoffice_user_id', data.trustoffice_user_id);
      }
      if (data.connect_token) {
        callback.searchParams.set('connect_token', data.connect_token);
      }

      setStep(CONNECT_STEPS.REDIRECTING);
      // Small delay so the user sees the redirecting state
      setTimeout(() => {
        window.location.href = callback.toString();
      }, 400);
    } catch (error) {
      const rawMsg = error.message || 'Failed to confirm connection';
      let friendlyMsg = rawMsg;
      if (rawMsg.includes('401') || rawMsg.toLowerCase().includes('not authenticated')) {
        friendlyMsg = 'Your session has expired. Please log in again to confirm the connection.';
        // Send them back to the login step
        localStorage.removeItem('auth_token');
        setUser(null);
        setStep(CONNECT_STEPS.LOGIN);
      } else if (rawMsg.includes('Network error')) {
        friendlyMsg = 'Unable to reach TrustOffice. Please check your connection and try again.';
      }
      setConfirmError(friendlyMsg);
      toast.error(friendlyMsg);
      reportErrorToBackend(error, { operation: 'wingpoint_connect_confirm', page: 'ConnectWingPoint' });
    } finally {
      setConfirmLoading(false);
    }
  };

  // ── Loading state ──────────────────────────────────────────────────────────
  if (step === CONNECT_STEPS.CHECKING || loading) {
    return (
      <div className="min-h-screen bg-subtle-bg flex items-center justify-center">
        <div className="text-center">
          <Spinner size={32} className="mx-auto mb-4" />
          <p className="font-mono text-xs uppercase tracking-widest text-muted-foreground">Loading</p>
        </div>
      </div>
    );
  }

  // ── Missing redirect_url — show error ─────────────────────────────────────
  if (!hasRedirectUrl && step !== CONNECT_STEPS.LOGIN) {
    return (
      <div className="min-h-screen bg-subtle-bg flex items-center justify-center p-6">
        <div className="w-full max-w-md card-trust corner-mark relative text-center">
          <AlertCircle className="w-10 h-10 text-error mx-auto mb-4" />
          <h1 className="font-serif text-2xl text-navy mb-2">Connection Error</h1>
          <p className="text-sm text-muted-foreground mb-6">
            This link is missing the required redirect information from WingPoint.
            Please go back to WingPoint and try connecting again.
          </p>
          <a
            href="https://app.wingpointtrusts.com"
            className="text-sm text-navy hover:text-navy/70 underline"
          >
            Return to WingPoint
          </a>
        </div>
      </div>
    );
  }

  // ── Redirecting state ──────────────────────────────────────────────────────
  if (step === CONNECT_STEPS.REDIRECTING) {
    return (
      <div className="min-h-screen bg-subtle-bg flex items-center justify-center">
        <div className="text-center">
          <Spinner size={32} className="mx-auto mb-4" />
          <p className="font-mono text-xs uppercase tracking-widest text-muted-foreground">
            Connecting to WingPoint…
          </p>
        </div>
      </div>
    );
  }

  // ── Signup step (no account) ──────────────────────────────────────────────
  if (step === CONNECT_STEPS.SIGNUP) {
    const copy = copyForState(CONNECT_STATES.NEW);
    return (
      <div className="min-h-screen flex" data-testid="connect-wp-signup">
        <div className="hidden lg:flex lg:w-1/2 login-texture relative">
          <div className="absolute inset-0 login-overlay flex flex-col justify-center items-center p-12">
            <img
              src="/assets/trustoffice-logo-vertical.svg?v=3"
              alt="TrustOffice"
              className="w-48 mb-8"
            />
            <p className="text-white/80 font-mono text-xs uppercase tracking-widest text-center max-w-md">
              Trust Governance Workspace
            </p>
          </div>
        </div>

        <div className="flex-1 flex items-center justify-center p-8 bg-subtle-bg">
          <div className="w-full max-w-md">
            <div className="lg:hidden mb-12 text-center">
              <img
                src="/assets/trustoffice-logo.svg?v=3"
                alt="TrustOffice"
                className="h-10 mx-auto"
              />
            </div>

            <div className="mb-6 bg-gold/10 border border-gold/30 p-4 text-navy">
              {googleAccountNotFound && (
                <p className="text-sm mb-2" role="status" data-testid="connect-wp-google-account-note">
                  No TrustOffice account is linked to that Google identity. Continue below with the
                  email supplied by WingPoint to create your account or recover an existing one.
                </p>
              )}
              <p className="text-sm">
                <strong>Your trust is ready.</strong> Create your TrustOffice
                account to start managing it{hasWingPointPurchaseIntent(searchParams)
                  ? ` and continue with your ${selectedTrustee ? 'one-trust' : 'unlimited-trust'} selection.` : '.'}
              </p>
            </div>

            <div className="card-trust corner-mark relative">
              <h1 className="font-serif text-3xl text-navy mb-2">{copy.heading}</h1>
              <p className="font-mono text-xs uppercase tracking-widest text-muted-foreground mb-8">
                {copy.subheading}
              </p>

              <form onSubmit={handleSignup}>
                <div className="space-y-4">
                  {loginError && (
                    <div className="p-3 bg-error/10 border border-error/20 flex items-start gap-2" data-testid="connect-wp-signup-error">
                      <AlertCircle className="w-4 h-4 text-error flex-shrink-0 mt-0.5" />
                      <div className="flex-1">
                        <p className="text-sm font-medium text-error">Could not create your account</p>
                        <p className="text-xs text-error/80 mt-0.5">{loginError}</p>
                      </div>
                    </div>
                  )}

                  <div>
                    <Label className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">
                      Create a Password
                    </Label>
                    <div className="relative mt-1">
                      <Lock className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-muted-foreground" />
                      <Input
                        type={showPassword ? 'text' : 'password'}
                        value={password}
                        onChange={(e) => { setPassword(e.target.value); if (loginError) setLoginError(''); }}
                        className="pl-10 pr-10 input-trust"
                        placeholder="At least 8 characters"
                        aria-label="Password"
                        required
                        data-testid="connect-wp-signup-password"
                      />
                      <Button
                        type="button"
                        variant="ghost"
                        onClick={() => setShowPassword(!showPassword)}
                        className="absolute right-3 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-navy"
                        aria-label={showPassword ? "Hide password" : "Show password"}
                      >
                        {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                      </Button>
                    </div>
                  </div>

                  <div>
                    <Label className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">
                      Email Address
                    </Label>
                    <div className="relative mt-1">
                      <Mail className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-muted-foreground" />
                      <Input
                        type="email"
                        value={email}
                        onChange={(e) => { setEmail(e.target.value); if (loginError) setLoginError(''); }}
                        onBlur={handleEmailBlur}
                        className="pl-10 input-trust"
                        placeholder="your@email.com"
                        aria-label="Email address"
                        required
                        readOnly={!emailOverridden}
                        data-testid="connect-wp-signup-email"
                      />
                    </div>
                    {!emailOverridden && (
                      <button
                        type="button"
                        onClick={handleUseDifferentEmail}
                        className="text-xs text-navy hover:text-navy/70 underline mt-1"
                        data-testid="connect-wp-use-different-email"
                      >
                        Use a different email
                      </button>
                    )}
                  </div>

                  <div>
                    <Label className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">
                      Full Name
                    </Label>
                    <Input
                      type="text"
                      value={name}
                      onChange={(e) => setName(e.target.value)}
                      className="input-trust mt-1"
                      placeholder="Your full name"
                      aria-label="Full name"
                      data-testid="connect-wp-signup-name"
                    />
                  </div>

                  <Button
                    type="submit"
                    disabled={loginLoading}
                    className="w-full h-12 uppercase tracking-wider text-xs"
                    data-testid="connect-wp-signup-submit"
                  >
                    {loginLoading ? 'Creating account…' : copy.submitLabel}
                  </Button>
                </div>
              </form>

              <p className="text-center text-xs text-muted-foreground mt-6">
                Already have an account?{' '}
                <button
                  type="button"
                  onClick={() => setStep(CONNECT_STEPS.LOGIN)}
                  className="text-navy hover:text-navy/70 underline"
                  data-testid="connect-wp-switch-to-login"
                >
                  Sign in
                </button>
              </p>
            </div>
          </div>
        </div>
      </div>
    );
  }

  // ── Activation step (account exists, never activated) ────────────────────
  if (step === CONNECT_STEPS.ACTIVATE) {
    const copy = copyForState(CONNECT_STATES.NEEDS_ACTIVATION);
    return (
      <div className="min-h-screen flex" data-testid="connect-wp-activate">
        <div className="hidden lg:flex lg:w-1/2 login-texture relative">
          <div className="absolute inset-0 login-overlay flex flex-col justify-center items-center p-12">
            <img
              src="/assets/trustoffice-logo-vertical.svg?v=3"
              alt="TrustOffice"
              className="w-48 mb-8"
            />
            <p className="text-white/80 font-mono text-xs uppercase tracking-widest text-center max-w-md">
              Trust Governance Workspace
            </p>
          </div>
        </div>

        <div className="flex-1 flex items-center justify-center p-8 bg-subtle-bg">
          <div className="w-full max-w-md">
            <div className="lg:hidden mb-12 text-center">
              <img
                src="/assets/trustoffice-logo.svg?v=3"
                alt="TrustOffice"
                className="h-10 mx-auto"
              />
            </div>

            <div className="mb-6 bg-gold/10 border border-gold/30 p-4 text-navy">
              <p className="text-sm">
                <strong>Your trust is already in TrustOffice.</strong> Set a
                password to activate your account — you will not create a second one.
              </p>
            </div>

            <div className="card-trust corner-mark relative">
              <div className="flex items-center gap-3 mb-4">
                <div className="w-10 h-10 bg-gold/10 border border-gold/30 flex items-center justify-center">
                  <KeyRound className="w-5 h-5 text-gold" />
                </div>
                <h1 className="font-serif text-2xl text-navy">{copy.heading}</h1>
              </div>
              <p className="font-mono text-xs uppercase tracking-widest text-muted-foreground mb-8">
                {copy.subheading}
              </p>

              <form onSubmit={handleClaimVerify}>
                <div className="space-y-4">
                  {claimError && (
                    <div className="p-3 bg-error/10 border border-error/20 flex items-start gap-2" data-testid="connect-wp-claim-error">
                      <AlertCircle className="w-4 h-4 text-error flex-shrink-0 mt-0.5" />
                      <div className="flex-1">
                        <p className="text-sm font-medium text-error">Could not activate your account</p>
                        <p className="text-xs text-error/80 mt-0.5">{claimError}</p>
                      </div>
                    </div>
                  )}

                  <div>
                    <Label className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">
                      Email Address
                    </Label>
                    <div className="relative mt-1">
                      <Mail className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-muted-foreground" />
                      <Input
                        type="email"
                        value={email}
                        onChange={(e) => { setEmail(e.target.value); if (claimError) setClaimError(''); }}
                        onBlur={handleEmailBlur}
                        className="pl-10 input-trust"
                        placeholder="your@email.com"
                        aria-label="Email address"
                        required
                        readOnly={!emailOverridden}
                        data-testid="connect-wp-claim-email"
                      />
                    </div>
                    {!emailOverridden && (
                      <button
                        type="button"
                        onClick={handleUseDifferentEmail}
                        className="text-xs text-navy hover:text-navy/70 underline mt-1"
                        data-testid="connect-wp-use-different-email"
                      >
                        Use a different email
                      </button>
                    )}
                  </div>

                  {!claimCodeSent ? (
                    <Button
                      type="button"
                      onClick={handleRequestClaimCode}
                      disabled={claimLoading}
                      className="w-full h-12 uppercase tracking-wider text-xs"
                      data-testid="connect-wp-request-code"
                    >
                      {claimLoading ? 'Sending…' : 'Email me a verification code'}
                    </Button>
                  ) : (
                    <>
                      <div>
                        <Label className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">
                          Verification Code
                        </Label>
                        <Input
                          inputMode="numeric"
                          autoComplete="one-time-code"
                          value={claimCode}
                          onChange={(e) => { setClaimCode(e.target.value); if (claimError) setClaimError(''); }}
                          className="input-trust mt-1 tracking-widest text-center text-lg font-mono"
                          placeholder="123456"
                          maxLength={6}
                          aria-label="6-digit verification code"
                          required
                          data-testid="connect-wp-claim-code"
                        />
                        <p className="text-xs text-muted-foreground mt-1">
                          We emailed a 6-digit code. It expires in 20 minutes.
                        </p>
                      </div>

                      <div>
                        <Label className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">
                          Create a Password
                        </Label>
                        <div className="relative mt-1">
                          <Lock className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-muted-foreground" />
                          <Input
                            type={showPassword ? 'text' : 'password'}
                            value={password}
                            onChange={(e) => { setPassword(e.target.value); if (claimError) setClaimError(''); }}
                            className="pl-10 pr-10 input-trust"
                            placeholder="At least 8 characters"
                            aria-label="Password"
                            required
                            data-testid="connect-wp-claim-password"
                          />
                          <Button
                            type="button"
                            variant="ghost"
                            onClick={() => setShowPassword(!showPassword)}
                            className="absolute right-3 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-navy"
                            aria-label={showPassword ? "Hide password" : "Show password"}
                          >
                            {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                          </Button>
                        </div>
                      </div>

                      <Button
                        type="submit"
                        disabled={claimLoading}
                        className="w-full h-12 uppercase tracking-wider text-xs"
                        data-testid="connect-wp-claim-submit"
                      >
                        {claimLoading ? 'Activating…' : copy.submitLabel}
                      </Button>

                      <button
                        type="button"
                        onClick={handleRequestClaimCode}
                        disabled={claimLoading}
                        className="w-full text-xs text-navy hover:text-navy/70 underline"
                        data-testid="connect-wp-resend-code"
                      >
                        Send a new code
                      </button>
                    </>
                  )}
                </div>
              </form>

              <p className="text-center text-xs text-muted-foreground mt-6">
                Already set a password?{' '}
                <button
                  type="button"
                  onClick={() => setStep(CONNECT_STEPS.LOGIN)}
                  className="text-navy hover:text-navy/70 underline"
                  data-testid="connect-wp-switch-to-login"
                >
                  Sign in
                </button>
              </p>
            </div>
          </div>
        </div>
      </div>
    );
  }

  // ── Login step ─────────────────────────────────────────────────────────────
  if (step === CONNECT_STEPS.LOGIN) {
    return (
      <div className="min-h-screen flex" data-testid="connect-wp-login">
        {/* Left side - Texture with overlay (matches LoginPage) */}
        <div className="hidden lg:flex lg:w-1/2 login-texture relative">
          <div className="absolute inset-0 login-overlay flex flex-col justify-center items-center p-12">
            <img
              src="/assets/trustoffice-logo-vertical.svg?v=3"
              alt="TrustOffice"
              className="w-48 mb-8"
            />
            <p className="text-white/80 font-mono text-xs uppercase tracking-widest text-center max-w-md">
              Trust Governance Workspace
            </p>
          </div>
        </div>

        {/* Right side - Login form */}
        <div className="flex-1 flex items-center justify-center p-8 bg-subtle-bg">
          <div className="w-full max-w-md">
            {/* Mobile logo */}
            <div className="lg:hidden mb-12 text-center">
              <img
                src="/assets/trustoffice-logo.svg?v=3"
                alt="TrustOffice"
                className="h-10 mx-auto"
              />
            </div>

            {/* WingPoint connect banner */}
            <div className="mb-6 bg-gold/10 border border-gold/30 p-4 text-navy">
              <p className="text-sm">
                {googleAccountNotFound && (
                  <span className="block mb-2" role="status" data-testid="connect-wp-google-account-note">
                    That Google identity is not linked to a TrustOffice account. Use the
                    WingPoint-supplied email below to sign in or recover your account.
                  </span>
                )}
                <strong>{hasWingPointPurchaseIntent(searchParams) ? 'Continue your TrustOffice purchase.' : 'Connect to WingPoint.'}</strong> Log in to your TrustOffice
                account to {hasWingPointPurchaseIntent(searchParams) ? 'return to your selected plan' : 'confirm the connection'}.
              </p>
            </div>

            <div className="card-trust corner-mark relative">
              {twoFAStage ? (
                <>
                  <h1 className="font-serif text-3xl text-navy mb-2">Two-Factor Verification</h1>
                  <p className="font-mono text-xs uppercase tracking-widest text-muted-foreground mb-8">
                    Protecting your TrustOffice account
                  </p>

                  <form onSubmit={handleTwoFASubmit} data-testid="connect-wp-2fa-step">
                    <div className="space-y-4">
                      {twoFAError && (
                        <div className="p-3 bg-error/10 border border-error/20 flex items-start gap-2" data-testid="connect-wp-2fa-error">
                          <AlertCircle className="w-4 h-4 text-error flex-shrink-0 mt-0.5" />
                          <div className="flex-1">
                            <p className="text-sm font-medium text-error">Verification failed</p>
                            <p className="text-xs text-error/80 mt-0.5">{twoFAError}</p>
                          </div>
                        </div>
                      )}
                      {lockout.active && (
                        <div className="p-3 bg-navy/5 border border-navy/20 flex items-center gap-2" role="status">
                          <AlertCircle className="w-4 h-4 text-navy flex-shrink-0" />
                          <p className="text-sm text-navy">
                            You can try again in <span className="font-mono">{formatLockout(lockout.secondsLeft)}</span>
                          </p>
                        </div>
                      )}
                      <div className="flex items-start gap-3 p-3 bg-navy/5">
                        <Shield className="w-4 h-4 text-navy mt-0.5 flex-shrink-0" />
                        <p className="text-sm text-navy">
                          Open your authenticator app and enter the 6-digit code it shows
                          <span className="block text-xs text-muted-foreground mt-0.5">
                            or use a recovery code if you lost your device.
                          </span>
                        </p>
                      </div>
                      <div>
                        <Label className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">
                          Authentication Code
                        </Label>
                        <Input
                          inputMode="numeric"
                          autoComplete="one-time-code"
                          autoFocus
                          placeholder="123456"
                          maxLength={40}
                          value={twoFACode}
                          onChange={(e) => { setTwoFACode(e.target.value); if (twoFAError) setTwoFAError(''); }}
                          className="input-trust mt-1 tracking-widest text-center text-lg font-mono"
                          aria-label="6-digit authentication code or recovery code"
                          data-testid="connect-wp-2fa-code-input"
                          disabled={lockout.active}
                        />
                      </div>
                      {twoFAAttemptsLeft != null && (
                        <p className="text-xs text-muted-foreground">
                          <span className="font-mono">{twoFAAttemptsLeft}</span> attempts left before a short cooldown
                        </p>
                      )}
                      <Button
                        type="submit"
                        disabled={loginLoading || lockout.active}
                        className="w-full h-12 uppercase tracking-wider text-xs"
                      >
                        {loginLoading ? 'Verifying…' : 'Verify Code'}
                      </Button>
                    </div>
                  </form>
                </>
              ) : (
                <>
              <h1 className="font-serif text-3xl text-navy mb-2">Sign In</h1>
              <p className="font-mono text-xs uppercase tracking-widest text-muted-foreground mb-8">
                {hasWingPointPurchaseIntent(searchParams) ? 'Sign in to continue to secure checkout' : 'Log in to connect your WingPoint account'}
              </p>

              <form onSubmit={handleLogin}>
                <div className="space-y-4">
                  {/* Error state */}
                  {loginError && (
                    <div className="p-3 bg-error/10 border border-error/20 flex items-start gap-2">
                      <AlertCircle className="w-4 h-4 text-error flex-shrink-0 mt-0.5" />
                      <div className="flex-1">
                        <p className="text-sm font-medium text-error">Sign-in failed</p>
                        <p className="text-xs text-error/80 mt-0.5">{loginError}</p>
                      </div>
                      <Button
                        type="button"
                        variant="ghost"
                        onClick={() => setLoginError('')}
                        className="text-error/60 hover:text-error flex-shrink-0"
                        aria-label="Dismiss error"
                      >
                        <X className="w-4 h-4" />
                      </Button>
                    </div>
                  )}

                  <div>
                    <div className="flex items-center justify-between">
                      <Label className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">
                        Email Address
                      </Label>
                      {context.email && !emailOverridden && (
                        <button
                          type="button"
                          onClick={handleUseDifferentEmail}
                          className="text-xs text-navy hover:text-navy/70 underline"
                          data-testid="connect-wp-use-different-email"
                        >
                          Use a different email
                        </button>
                      )}
                    </div>
                    <div className="relative mt-1">
                      <Mail className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-muted-foreground" />
                      <Input
                        type="email"
                        value={email}
                        onChange={(e) => { setEmail(e.target.value); if (loginError) setLoginError(''); }}
                        className={`pl-10 input-trust ${loginError ? 'border-error/40' : ''}`}
                        placeholder="your@email.com"
                        aria-label="Email address"
                        required
                        readOnly={!emailOverridden}
                        onBlur={handleEmailBlur}
                        data-testid="connect-wp-login-email"
                      />
                    </div>
                  </div>

                  <div>
                    <div className="flex items-center justify-between">
                      <Label className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">
                        Password
                      </Label>
                      <Link
                        to={wingPointRoute('/forgot-password', searchParams)}
                        className="text-xs text-navy hover:text-navy/70"
                      >
                        Forgot password?
                      </Link>
                    </div>
                    <div className="relative mt-1">
                      <Lock className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-muted-foreground" />
                      <Input
                        type={showPassword ? 'text' : 'password'}
                        value={password}
                        onChange={(e) => { setPassword(e.target.value); if (loginError) setLoginError(''); }}
                        className={`pl-10 pr-10 input-trust ${loginError ? 'border-error/40' : ''}`}
                        placeholder="Enter password"
                        aria-label="Password"
                        required
                      />
                      <Button
                        type="button"
                        variant="ghost"
                        onClick={() => setShowPassword(!showPassword)}
                        className="absolute right-3 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-navy"
                      aria-label={showPassword ? "Hide password" : "Show password"}
                        >
                        {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                      </Button>
                    </div>
                  </div>

                  <Button
                    type="submit"
                    disabled={loginLoading}
                    className="w-full h-12 uppercase tracking-wider text-xs"
                  >
                    {loginLoading ? 'Signing in…' : (hasWingPointPurchaseIntent(searchParams) ? 'Sign In & Continue to Checkout' : 'Sign In & Connect')}
                  </Button>

                  {/* Google login */}
                  <Button
                    type="button"
                    onClick={() => {
                      // Preserve the connect flow params through Google OAuth
                      stashWingPointPurchaseResume(searchParams);
                      const connectPath = wingPointRoute('/connect/wingpoint', wingPointPurchaseParams(searchParams));
                      window.location.href = `${API_URL}/api/auth/google/login?redirect=${encodeURIComponent(connectPath)}`;
                    }}
                    className="w-full bg-white border border-navy/20 text-navy hover:bg-navy hover:text-white font-sans uppercase tracking-wider text-xs h-12"
                  >
                    <svg className="w-5 h-5 mr-3" viewBox="0 0 24 24">
                      <path fill="currentColor" d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92c-.26 1.37-1.04 2.53-2.21 3.31v2.77h3.57c2.08-1.92 3.28-4.74 3.28-8.09z" />
                      <path fill="currentColor" d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84C3.99 20.53 7.7 23 12 23z" />
                      <path fill="currentColor" d="M5.84 14.09c-.22-.66-.35-1.36-.35-2.09s.13-1.43.35-2.09V7.07H2.18C1.43 8.55 1 10.22 1 12s.43 3.45 1.18 4.93l2.85-2.22.81-.62z" />
                      <path fill="currentColor" d="M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1 7.7 1 3.99 3.47 2.18 7.07l3.66 2.84c.87-2.6 3.3-4.53 6.16-4.53z" />
                    </svg>
                    Continue with Google
                  </Button>
                </div>
              </form>

              <p className="text-center text-xs text-muted-foreground mt-6">
                Need an account?{' '}
                <button
                  type="button"
                  onClick={() => {
                    setConnectState(CONNECT_STATES.NEW);
                    setStep(CONNECT_STEPS.SIGNUP);
                  }}
                  className="text-navy hover:text-navy/70 underline underline-offset-2"
                  data-testid="connect-wp-signup-link"
                >
                  Sign up
                </button>
              </p>
                </>
              )}
            </div>
          </div>
        </div>
      </div>
    );
  }

  // ── Confirm step (logged in) ────────────────────────────────────────────────
  return (
    <div className="min-h-screen bg-subtle-bg flex items-center justify-center p-6" data-testid="connect-wp-confirm">
      <div className="w-full max-w-md">
        {/* Mobile logo */}
        <div className="lg:hidden mb-8 text-center">
          <img
            src="/assets/trustoffice-logo.svg?v=3"
            alt="TrustOffice"
            className="h-10 mx-auto"
          />
        </div>

        <div className="card-trust corner-mark relative">
          {/* Header */}
          <div className="flex items-center gap-3 mb-6">
            <div className="w-12 h-12 bg-gold/10 border border-gold/30 flex items-center justify-center">
              <ShieldCheck className="w-6 h-6 text-gold" />
            </div>
            <div>
              <h1 className="font-serif text-2xl text-navy">Connect to WingPoint</h1>
              <p className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">
                Confirm account connection
              </p>
            </div>
          </div>

          {/* Connection details card */}
          <div className="bg-subtle-bg/50 border border-navy/10 p-4 mb-6 space-y-3">
            <div>
              <p className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground mb-1">
                Your TrustOffice Account
              </p>
              <p className="text-sm text-navy font-medium">{user?.email}</p>
            </div>
            <div className="h-px bg-navy/10" />
            <div>
              <p className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground mb-1">
                Connecting To
              </p>
              <p className="text-sm text-navy font-medium">
                WingPoint{trustName ? ` — ${trustName}` : ''}
              </p>
            </div>
            {wpRef && (
              <>
                <div className="h-px bg-navy/10" />
                <div>
                  <p className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground mb-1">
                    Reference
                  </p>
                  <p className="text-xs text-muted-foreground font-mono break-all">{wpRef}</p>
                </div>
              </>
            )}
          </div>

          {/* Explanation */}
          <p className="text-sm text-muted-foreground mb-6">
            Clicking <strong>Confirm Connection</strong> will share your TrustOffice
            user ID with WingPoint so they can link your accounts. No password or
            sensitive data is shared.
          </p>

          {/* Error state */}
          {confirmError && (
            <div className="p-3 bg-error/10 border border-error/20 flex items-start gap-2 mb-4">
              <AlertCircle className="w-4 h-4 text-error flex-shrink-0 mt-0.5" />
              <div className="flex-1">
                <p className="text-sm font-medium text-error">Connection failed</p>
                <p className="text-xs text-error/80 mt-0.5">{confirmError}</p>
              </div>
              <Button
                type="button"
                variant="ghost"
                onClick={() => setConfirmError('')}
                className="text-error/60 hover:text-error flex-shrink-0"
                aria-label="Dismiss error"
              >
                <X className="w-4 h-4" />
              </Button>
            </div>
          )}

          {/* Actions */}
          <Button
            onClick={handleConfirm}
            disabled={confirmLoading}
            className="w-full h-12 uppercase tracking-wider text-xs"
            data-testid="confirm-connection-btn"
          >
            {confirmLoading ? 'Confirming…' : 'Confirm Connection'}
          </Button>

          <a
            href="https://app.wingpointtrusts.com"
            className="flex items-center justify-center gap-1 text-xs text-muted-foreground hover:text-navy mt-4 transition-colors"
          >
            <ArrowLeft className="w-3 h-3" />
            Cancel and return to WingPoint
          </a>
        </div>

        <p className="text-center text-xs text-muted-foreground mt-4">
          Logged in as {user?.email}. Not you?{' '}
          <Button
            onClick={() => {
              localStorage.removeItem('auth_token');
              setUser(null);
              setStep(CONNECT_STEPS.LOGIN);
            }}
            className="text-navy hover:text-navy/70 underline"
          >
            Log out
          </Button>
        </p>
      </div>
    </div>
  );
}