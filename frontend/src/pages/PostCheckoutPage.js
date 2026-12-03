import { useEffect, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useAuth } from '@/context/AuthContext';
import { Button } from '@/components/ui/button';

const API_URL = process.env.REACT_APP_BACKEND_URL || 'https://api.trustoffice.app';

// Post-checkout welcome (checkout-first model). After Stripe payment the
// webhook provisions the account WITHOUT a password. Historically the buyer
// was told to "check your email" (or do the forgot-password dance) — that's
// the hoop Jeff banned on 2026-12-02. Now: if the buyer arrives with the
// Stripe checkout session_id (success_url template {CHECKOUT_SESSION_ID}),
// they set their password RIGHT HERE (session verified against Stripe —
// no email round-trip), get auto-logged-in, and land on the dashboard.
export default function PostCheckoutPage() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const { user } = useAuth();
  const [checking, setChecking] = useState(true);
  const [sessionValid, setSessionValid] = useState(false);

  const welcome = searchParams.get('welcome') === 'true';
  const sessionId = searchParams.get('session_id');

  // ── Inline password setup (no email hoop) ──
  const emailParam = (searchParams.get('email') || '').trim();
  const [email, setEmail] = useState(emailParam);
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [pwError, setPwError] = useState('');
  const [pwBusy, setPwBusy] = useState(false);
  const [pwDone, setPwDone] = useState(false);

  useEffect(() => {
    // Give AuthContext a moment to restore any session, then decide routing.
    const t = setTimeout(() => {
      setSessionValid(Boolean(user));
      setChecking(false);
    }, 1500);
    return () => clearTimeout(t);
  }, [user]);

  const handleContinue = () => {
    if (sessionValid || pwDone) {
      navigate('/dashboard', { replace: true });
      return;
    }
    // 2026-12-02 (B2 + LANE4-F02): guests (no password yet) MUST NOT be
    // dumped on cold /login — that stranded a paying member (Gavic).
    // Priority order: (1) a stashed WingPoint connect context wins —
    // return to /connect/wingpoint so the post-purchase callback completes;
    // (2) otherwise land back on pricing with WingPoint smart-routing
    // params so they re-enter the subscribe flow signed-in later.
    try {
      const wpConnectAfter = sessionStorage.getItem('wp_connect_after');
      const wpConnectParams = sessionStorage.getItem('wp_connect_params');
      if (wpConnectAfter === '1' && wpConnectParams) {
        navigate(`/connect/wingpoint?${wpConnectParams}&from_checkout=1`, { replace: true });
        return;
      }
    } catch (e) { /* sessionStorage unavailable — fall through */ }
    const intent = sessionId ? `?wp=1&checkout_return=1&session_id=${encodeURIComponent(sessionId)}` : '';
    navigate(`/pricing${intent}`, { replace: true });
  };

  const passwordReady = sessionId && email.includes('@') && password.length >= 8 && password === confirm;

  const handleSetPassword = async (e) => {
    e.preventDefault();
    e.stopPropagation();
    setPwError('');
    if (!sessionId) return;
    if (!email.includes('@')) { setPwError('Enter the email you paid with.'); return; }
    if (password.length < 8) { setPwError('Password must be at least 8 characters.'); return; }
    if (password !== confirm) { setPwError('Passwords do not match.'); return; }
    setPwBusy(true);
    try {
      const res = await fetch(`${API_URL}/api/subscription/guest/set-password`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({ session_id: sessionId, email, new_password: password }),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok && data.ok) {
        setPwDone(true);
        setPassword(''); setConfirm('');
        // 2026-12-02 (no-hoops + WP journey): if a WingPoint connect flow was
        // stashed, return to it — the buyer is now logged in and the connect
        // flow completes the trust link + WP callback. Otherwise dashboard.
        setTimeout(() => {
          try {
            const after = sessionStorage.getItem('wp_connect_after');
            const params = sessionStorage.getItem('wp_connect_params');
            if (after === '1' && params) {
              navigate(`/connect/wingpoint?${params}&from_password_set=1`, { replace: true });
              return;
            }
          } catch (e) { /* fall through */ }
          navigate('/dashboard', { replace: true });
        }, 900);
      } else if (res.status === 409 && /already set/i.test(data.detail || '')) {
        // Password already set → go log in with it.
        navigate(`/login?wp=1&action=subscribe&email=${encodeURIComponent(email)}`, { replace: true });
      } else {
        setPwError(data.detail || 'Could not set your password. Please try again.');
      }
    } catch (err) {
      setPwError(err.message || 'Network error — please try again.');
    } finally {
      setPwBusy(false);
    }
  };

  return (
    <div className="min-h-screen flex items-center justify-center bg-navy/5 p-4" data-testid="post-checkout-page">
      <div className="bg-white shadow-lg max-w-md w-full p-8 text-center">
        <div className="text-4xl mb-4" aria-hidden="true">{pwDone ? '🔐' : '✓'}</div>
        <h1 className="text-2xl font-semibold text-navy">
          {pwDone ? 'You\u2019re all set!' : (welcome || sessionId ? 'Welcome to TrustOffice' : 'You\u2019re all set')}
        </h1>

        {pwDone ? (
          <p className="text-sm text-muted-foreground mt-3" data-testid="post-checkout-message">
            Your password is set and you're signed in. Taking you to your dashboard…
          </p>
        ) : sessionId && !checking && !sessionValid ? (
          <>
            <p className="text-sm text-muted-foreground mt-3" data-testid="post-checkout-message">
              Your subscription is active. Pick a password for your account — no
              email link needed.
            </p>
            <form onSubmit={handleSetPassword} className="mt-5 space-y-3 text-left" data-testid="post-checkout-password-form">
              <div>
                <label htmlFor="pc-email" className="text-xs font-medium text-navy block mb-1">Email you paid with</label>
                <input
                  id="pc-email" type="email" required value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  className="w-full border border-slate-300 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-navy/40"
                  placeholder="you@example.com"
                />
              </div>
              <div>
                <label htmlFor="pc-password" className="text-xs font-medium text-navy block mb-1">Create password</label>
                <input
                  id="pc-password" type="password" required value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  className="w-full border border-slate-300 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-navy/40"
                  placeholder="At least 8 characters"
                />
              </div>
              <div>
                <label htmlFor="pc-confirm" className="text-xs font-medium text-navy block mb-1">Confirm password</label>
                <input
                  id="pc-confirm" type="password" required value={confirm}
                  onChange={(e) => setConfirm(e.target.value)}
                  className="w-full border border-slate-300 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-navy/40"
                  placeholder="Repeat password"
                />
              </div>
              {pwError && (
                <p className="text-xs text-red-600 bg-red-50 border border-red-200 rounded-lg px-3 py-2" data-testid="post-checkout-password-error" role="alert">
                  {pwError}
                </p>
              )}
              <Button
                type="submit" disabled={pwBusy || !passwordReady}
                className="w-full bg-navy hover:bg-navy/90 text-white"
                data-testid="post-checkout-set-password"
              >
                {pwBusy ? 'Setting up…' : 'Set password & continue'}
              </Button>
            </form>
            <p className="text-xs text-muted-foreground mt-3">
              Paid through Stripe — we verify your purchase automatically.
            </p>
          </>
        ) : (
          <>
            <p className="text-sm text-muted-foreground mt-3" data-testid="post-checkout-message">
              Your subscription is active and your account has been created. Check your
              email for your set-password link (check spam too).
            </p>
            <div className="mt-6 space-y-3">
              <Button
                onClick={handleContinue}
                className="w-full bg-navy hover:bg-navy/90 text-white"
                data-testid="post-checkout-continue"
              >
                {sessionValid ? 'Go to your dashboard' : 'Set up your TrustOffice account'}
              </Button>
              <p className="text-xs text-muted-foreground">
                No email link? Use "Forgot password" on the login page with the email
                you paid with — we'll send you a new one.
              </p>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
