import { pickWpRef, isValidConnectContext, readConnectContext } from '@/utils/wingpointConnect';

// Only WingPoint purchase context crosses auth routes. Never copy passwords,
// OAuth codes, tokens, or arbitrary redirect targets into these links.
export const WINGPOINT_PURCHASE_KEYS = [
  'wp', 'action', 'plan', 'billing', 'coupon', 'email', 'wp_ref',
  'trust_name', 'redirect_url', 'app_id',
];

export function wingPointPurchaseParams(searchParams) {
  const params = new URLSearchParams();
  for (const key of WINGPOINT_PURCHASE_KEYS) {
    const value = searchParams.get(key);
    if (value !== null && value !== '') params.set(key, value);
  }
  const wpRef = pickWpRef([searchParams.get('wp_ref'), searchParams.get('ref')]);
  if (wpRef) {
    params.set('wp_ref', wpRef);
    params.set('wp', '1');
  }
  return params;
}

export function hasCompleteConnectContext(searchParams) {
  return isValidConnectContext(readConnectContext(searchParams));
}

export function hasWingPointPurchaseIntent(searchParams) {
  const params = searchParams instanceof URLSearchParams ? searchParams : new URLSearchParams(searchParams);
  return params.get('wp') === '1'
    && params.get('action') === 'subscribe'
    && (params.get('plan') === 'wingpoint' || params.get('plan') === 'trustee');
}

export function wingPointRoute(path, searchParams) {
  const params = wingPointPurchaseParams(searchParams);
  return `${path}${params.toString() ? `?${params.toString()}` : ''}`;
}

export function wingPointPricingRoute(searchParams) {
  return wingPointRoute('/pricing', searchParams);
}

export function wingPointAuthRoute(searchParams) {
  if (hasCompleteConnectContext(searchParams)) {
    return wingPointRoute('/connect/wingpoint', searchParams);
  }
  return wingPointRoute('/login', searchParams);
}

export function readWingPointPurchaseResume() {
  try {
    const stored = sessionStorage.getItem('wp_purchase_resume') || '';
    return stored.startsWith('?') ? stored.slice(1) : stored;
  } catch (e) {
    return '';
  }
}

export function stashWingPointPurchaseResume(searchParams) {
  if (!hasWingPointPurchaseIntent(searchParams)) return;
  const query = wingPointPurchaseParams(searchParams).toString();
  try {
    sessionStorage.setItem('wp_purchase_resume', query);
  } catch (e) { /* URL/back navigation remains available when storage is blocked */ }
}

export function clearWingPointPurchaseResume() {
  try { sessionStorage.removeItem('wp_purchase_resume'); } catch (e) { /* storage blocked */ }
}

export function mergeWingPointPurchaseResume(searchParams) {
  if (hasWingPointPurchaseIntent(searchParams)) return wingPointPurchaseParams(searchParams);
  const stored = new URLSearchParams(readWingPointPurchaseResume());
  return hasWingPointPurchaseIntent(stored) ? wingPointPurchaseParams(stored) : new URLSearchParams();
}

export function googleOAuthStartUrl(apiUrl, searchParams) {
  const redirect = hasWingPointPurchaseIntent(searchParams)
    ? wingPointPricingRoute(searchParams)
    : '/dashboard';
  return `${apiUrl}/api/auth/google/login?redirect=${encodeURIComponent(redirect)}`;
}
