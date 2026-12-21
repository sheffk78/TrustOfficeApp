import { wingPointPurchaseParams } from '@/utils/wingpointPurchase';

/**
 * Recover the WingPoint member offer after an authenticated account connection.
 * The saved wp_ref is account provenance, not proof of payment or eligibility
 * for free access. Checkout still verifies membership server-side.
 */
export function wingPointMemberPricingRoute(user) {
  const wpRef = user?.wp_ref;
  if (!wpRef) return '/pricing';
  const params = wingPointPurchaseParams(new URLSearchParams({
    wp: '1',
    action: 'subscribe',
    plan: 'wingpoint_trustee',
    billing: 'annual',
    wp_ref: wpRef,
  }));
  return `/pricing?${params.toString()}`;
}
