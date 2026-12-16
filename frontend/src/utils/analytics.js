/**
 * GA4 Analytics Utility for TrustOffice
 * Measurement ID: G-MT6FBPRE60
 *
 * This utility provides helper functions for sending events to Google Analytics 4.
 * The base GA4 script is loaded in public/index.html.
 *
 * Usage:
 *   import { trackEvent, trackSubscriptionEvent } from '@/utils/analytics';
 *   trackEvent('button_click', { button_name: 'save_minutes' });
 */

const GA4_MEASUREMENT_ID = 'G-MT6FBPRE60';

/**
 * Check if gtag is available
 */
export const isGtagAvailable = () => {
  return typeof window !== 'undefined' && typeof window.gtag === 'function';
};

/**
 * Send a custom event to GA4
 * @param {string} eventName - The name of the event
 * @param {Object} eventParams - Additional parameters for the event
 */
export const trackEvent = (eventName, eventParams = {}) => {
  if (isGtagAvailable()) {
    window.gtag('event', eventName, eventParams);
    if (process.env.NODE_ENV === 'development') {
    }
  } else {
    console.warn('GA4 gtag not available');
  }
};

/**
 * Track a page view manually (useful for dynamic content changes)
 * @param {string} pagePath - The page path
 * @param {string} pageTitle - The page title
 */
export const trackPageView = (pagePath, pageTitle) => {
  if (isGtagAvailable()) {
    window.gtag('config', GA4_MEASUREMENT_ID, {
      page_path: pagePath,
      page_title: pageTitle
    });
  }
};

/**
 * Set user properties for GA4
 * @param {Object} properties - User properties to set
 */
export const setUserProperties = (properties) => {
  if (isGtagAvailable()) {
    window.gtag('set', 'user_properties', properties);
  }
};

/**
 * Track user ID for cross-device tracking (use hashed/anonymized IDs)
 * @param {string} userId - The user ID
 */
export const setUserId = (userId) => {
  if (isGtagAvailable()) {
    window.gtag('config', GA4_MEASUREMENT_ID, {
      user_id: userId
    });
  }
};

// ============================================================
// SUBSCRIPTION FUNNEL EVENTS
// ============================================================

/**
 * 3-tier pricing lookup (Phase 3).
 * 2026-09-08 restructure: annual anchor (save 20% with annual).
 * Trustee: $99/mo, $948/yr (billed — $79/mo equivalent)
 * Estate:  $189/mo, $1,788/yr (billed — $149/mo equivalent)
 * Advisor: $499/mo, $4,788/yr (billed — $399/mo equivalent)
 * Legacy 'monthly'/'annual' plan types map to grandfathered Trustee rates.
 */
const TIER_PRICES = {
  trustee: { monthly: 99, annual: 948 },
  estate: { monthly: 189, annual: 1788 },
  advisor: { monthly: 499, annual: 4788 },
  wingpoint: { monthly: 99, annual: 948 },
  wingpoint_trustee: { monthly: 79, annual: 780 },
  // Grandfathered (pre-2026-09-08) Trustee rates.
  // These are the real amounts grandfathered subscribers are billed by
  // Stripe (backend PLAN_AMOUNTS: ("trustee","legacy-monthly")=79.00,
  // ("trustee","legacy-annual")=790.00) and they are what the backend
  // reports as `price_amount` for those subscribers. Keeping them here
  // makes GA4 revenue match what was actually charged.
  monthly: { monthly: 79, annual: 790 },
  annual: { monthly: 79, annual: 790 },
};

/**
 * Resolve the revenue value for a subscription event.
 * @param {string} planType - 'trustee' | 'estate' | 'advisor' | legacy 'monthly' | 'annual'
 * @param {string} [billingPeriod] - 'monthly' | 'annual'
 * @returns {number} Price in USD
 */
const getTierPrice = (planType, billingPeriod) => {
  // 2026-10-23: the old fallback was 79, which silently mis-valued every
  // event for a plan type we did not recognise. Fall back to the public
  // Trustee MONTHLY rate (99) only when nothing matches, and never below it.
  // Explicit WingPoint entries above keep its $79/$780 and $99/$948 values.
  const price = TIER_PRICES[planType]?.[billingPeriod || 'monthly'];
  return price ?? TIER_PRICES.trustee.monthly;
};

/**
 * Track when a user starts their trial
 * @param {Object} params - Event parameters
 * @param {string} params.plan_type - 'trial'
 * @param {string} params.origin - 'direct' | 'pricing_page' | 'register'
 * @param {number} params.trial_length_days - Number of trial days (default 14)
 */
export const trackTrialStarted = (params = {}) => {
  trackEvent('subscription_trial_started', {
    event_category: 'subscription',
    plan_type: 'trial',
    origin: params.origin || 'direct',
    trial_length_days: params.trial_length_days || 14,
    ...params
  });
};

/**
 * Track when a trial user converts to a paid subscription
 * @param {Object} params - Event parameters
 * @param {string} params.plan_type - 'trustee' | 'estate' | 'advisor'
 * @param {string} params.billing_period - 'monthly' | 'annual'
 * @param {string} params.origin - Where the conversion originated
 * @param {number} params.trial_length_days - Original trial length
 * @param {number} params.days_until_trial_end - Days remaining when converted
 */
export const trackTrialConverted = (params = {}) => {
  trackEvent('subscription_trial_converted', {
    event_category: 'subscription',
    plan_type: params.plan_type || 'trustee',
    billing_period: params.billing_period || 'monthly',
    origin: params.origin || 'billing_page',
    trial_length_days: params.trial_length_days || 14,
    days_until_trial_end: params.days_until_trial_end,
    value: getTierPrice(params.plan_type, params.billing_period),
    currency: 'USD',
    ...params
  });
};

/**
 * Track when a subscription is canceled
 * @param {Object} params - Event parameters
 * @param {string} params.plan_type - 'trustee' | 'estate' | 'advisor'
 * @param {string} params.billing_period - 'monthly' | 'annual'
 * @param {string} params.cancellation_reason - Optional reason
 */
export const trackSubscriptionCanceled = (params = {}) => {
  trackEvent('subscription_canceled', {
    event_category: 'subscription',
    plan_type: params.plan_type || 'trustee',
    billing_period: params.billing_period || 'monthly',
    value: getTierPrice(params.plan_type, params.billing_period),
    currency: 'USD',
    cancellation_reason: params.cancellation_reason || 'user_initiated',
    ...params
  });
};

/**
 * Track when a subscription goes past due (payment failed)
 * @param {Object} params - Event parameters
 * @param {string} params.plan_type - 'trustee' | 'estate' | 'advisor'
 * @param {string} params.billing_period - 'monthly' | 'annual'
 */
export const trackSubscriptionPastDue = (params = {}) => {
  trackEvent('subscription_past_due', {
    event_category: 'subscription',
    plan_type: params.plan_type || 'trustee',
    billing_period: params.billing_period || 'monthly',
    value: getTierPrice(params.plan_type, params.billing_period),
    currency: 'USD',
    ...params
  });
};

/**
 * Track checkout initiated
 * @param {Object} params - Event parameters
 * @param {string} params.plan_type - 'trustee' | 'estate' | 'advisor'
 * @param {string} params.billing_period - 'monthly' | 'annual'
 * @param {string} params.origin - Where checkout was initiated
 */
export const trackCheckoutInitiated = (params = {}) => {
  trackEvent('checkout_initiated', {
    event_category: 'subscription',
    plan_type: params.plan_type || 'trustee',
    billing_period: params.billing_period || 'monthly',
    origin: params.origin || 'billing_page',
    value: getTierPrice(params.plan_type, params.billing_period),
    currency: 'USD',
    ...params
  });

  // Meta Pixel — InitiateCheckout standard event
  if (typeof window !== 'undefined' && typeof window.fbq === 'function') {
    window.fbq('track', 'InitiateCheckout', {
      content_name: `trustoffice_${params.plan_type || 'trustee'}`,
      value: getTierPrice(params.plan_type, params.billing_period),
      currency: 'USD',
    });
  }
};

/**
 * Track upgrade prompt shown (for conversion optimization)
 * @param {Object} params - Event parameters
 */
export const trackUpgradePromptShown = (params = {}) => {
  trackEvent('upgrade_prompt_shown', {
    event_category: 'subscription',
    prompt_location: params.location || 'unknown',
    prompt_type: params.type || 'modal',
    ...params
  });
};

/**
 * Track upgrade prompt clicked
 * @param {Object} params - Event parameters
 */
export const trackUpgradePromptClicked = (params = {}) => {
  trackEvent('upgrade_prompt_clicked', {
    event_category: 'subscription',
    prompt_location: params.location || 'unknown',
    prompt_type: params.type || 'modal',
    ...params
  });
};

/**
 * Track when a feature is blocked due to read-only/expired subscription
 * @param {Object} params - Event parameters
 * @param {string} params.feature_name - Name of the blocked feature
 * @param {string} params.location - Where the block occurred
 */
export const trackFeatureBlocked = (params = {}) => {
  trackEvent('feature_blocked', {
    event_category: 'subscription',
    feature_name: params.feature_name || 'unknown',
    location: params.location || 'unknown',
    subscription_status: params.subscription_status || 'expired',
    ...params
  });
};

/**
 * Track when trial banner is viewed
 * @param {Object} params - Event parameters
 * @param {number} params.days_remaining - Days left in trial
 */
export const trackTrialBannerViewed = (params = {}) => {
  trackEvent('trial_banner_viewed', {
    event_category: 'subscription',
    days_remaining: params.days_remaining,
    location: params.location || 'dashboard',
    ...params
  });
};

/**
 * Track when user clicks upgrade from trial banner
 * @param {Object} params - Event parameters
 */
export const trackTrialBannerClicked = (params = {}) => {
  trackEvent('trial_banner_clicked', {
    event_category: 'subscription',
    days_remaining: params.days_remaining,
    location: params.location || 'dashboard',
    ...params
  });
};

/**
 * Track when upgrade modal is shown
 * @param {Object} params - Event parameters
 */
export const trackUpgradeModalShown = (params = {}) => {
  trackEvent('upgrade_modal_shown', {
    event_category: 'subscription',
    trigger: params.trigger || 'blocked_action',
    feature_attempted: params.feature_attempted || 'unknown',
    ...params
  });
};

/**
 * Track when user clicks upgrade from modal
 * @param {Object} params - Event parameters
 */
export const trackUpgradeModalClicked = (params = {}) => {
  trackEvent('upgrade_modal_clicked', {
    event_category: 'subscription',
    trigger: params.trigger || 'blocked_action',
    feature_attempted: params.feature_attempted || 'unknown',
    ...params
  });
};

/**
 * Track when a user activates their subscription (first dashboard visit after purchase)
 * Idempotent — uses localStorage keyed by userId to ensure it fires only once per user.
 *
 * @param {Object} params - Event parameters
 * @param {string} params.user_id - Unique user identifier
 * @param {string} params.plan_type - 'trustee' | 'estate' | 'advisor' | 'wingpoint'
 * @param {string} params.billing_period - 'monthly' | 'annual'
 * @param {string} [params.source] - Where activation originated (e.g. 'direct', 'stripe_webhook')
 */
export const trackActivationComplete = (params = {}) => {
  const userId = params.user_id;
  if (!userId) {
    console.warn('[Analytics] trackActivationComplete requires a user_id');
    return;
  }

  // Idempotency guard: only fire once per user (keyed by userId + plan_type)
  const activationKey = `activation_complete_${userId}_${params.plan_type || 'unknown'}`;
  if (typeof window !== 'undefined' && localStorage.getItem(activationKey)) {
    return;
  }

  trackEvent('activation_complete', {
    event_category: 'subscription',
    plan_type: params.plan_type || 'unknown',
    billing_period: params.billing_period || 'unknown',
    source: params.source || undefined,
    transaction_id: params.transaction_id || null,
    value: getTierPrice(params.plan_type, params.billing_period),
    currency: 'USD',
    ...params
  });

  if (typeof window !== 'undefined') {
    localStorage.setItem(activationKey, 'true');
  }
};

/**
 * Track a successfully persisted lead capture with attribution metadata.
 * Fires GA4 custom event and Meta Pixel Lead standard event.
 *
 * @param {Object} params - Event parameters
 * @param {string} params.source - Lead source (e.g. 'trustee-101-landing-page', 'facebook-lead-ad')
 * @param {string} [params.plan_type] - Plan type if known (e.g. 'trustee', 'estate', 'advisor')
 * @param {string} [params.utm_source] - UTM source parameter
 * @param {string} [params.utm_campaign] - UTM campaign parameter
 * @param {string} [params.utm_medium] - UTM medium parameter
 * @param {string} [params.referrer] - Document referrer
 */
export const trackLeadCapture = (params = {}) => {
  trackEvent('lead_captured', {
    event_category: 'lead',
    source: params.source || 'unknown',
    plan_type: params.plan_type || null,
    utm_source: params.utm_source || null,
    utm_medium: params.utm_medium || null,
    utm_campaign: params.utm_campaign || null,
    referrer: params.referrer || null,
    ...params,
  });

  // Meta Pixel — Lead standard event
  if (typeof window !== 'undefined' && typeof window.fbq === 'function') {
    window.fbq('track', 'Lead', {
      content_name: params.source || 'unknown',
    });
  }
};

// Legacy subscription event tracker (backward compatible)
export const trackSubscriptionEvent = (eventType, params = {}) => {
  const validEvents = [
    'subscription_started',
    'subscription_upgraded',
    'subscription_downgraded',
    'subscription_canceled',
    'subscription_reactivated',
    'trial_started',
    'trial_ended'
  ];

  if (!validEvents.includes(eventType)) {
    console.warn(`Invalid subscription event type: ${eventType}`);
    return;
  }

  trackEvent(eventType, {
    event_category: 'subscription',
    ...params
  });
};

// ============================================================
// GOOGLE ADS CONVERSION TRACKING
// ============================================================

/**
 * Track a Google Ads conversion event.
 * Fires both the GA4 purchase event and the Google Ads conversion.
 *
 * @param {Object} params
 * @param {string} params.conversion_id - Google Ads conversion ID (e.g. 'AW-955235972')
 * @param {string} params.conversion_label - Google Ads conversion label
 * @param {number} params.value - Revenue value in USD
 * @param {string} params.currency - Currency code (default 'USD')
 * @param {string} params.transaction_id - Unique transaction ID for dedup
 */
export const trackGoogleAdsConversion = (params = {}) => {
  if (isGtagAvailable()) {
    // Google Ads conversion
    if (params.conversion_id && params.conversion_label) {
      window.gtag('event', 'conversion', {
        send_to: `${params.conversion_id}/${params.conversion_label}`,
        value: params.value,
        currency: params.currency || 'USD',
        transaction_id: params.transaction_id,
      });
    }
    // GA4 purchase event
    window.gtag('event', 'purchase', {
      transaction_id: params.transaction_id,
      value: params.value,
      currency: params.currency || 'USD',
      items: [{
        item_id: params.plan_type || 'trustee',
        item_name: `TrustOffice ${params.plan_type || 'Trustee'}`,
        item_category: 'subscription',
        price: params.value,
        quantity: 1,
      }],
    });
  } else {
    console.warn('[Analytics] gtag not available for conversion tracking');
  }
};

/**
 * Track signup completion — fires GA4 sign_up, Google Ads conversion,
 * and Meta Pixel CompleteRegistration.
 */
export const trackSignupConversion = () => {
  if (isGtagAvailable()) {
    // GA4 sign_up event
    window.gtag('event', 'sign_up', {
      method: 'email',
    });
  }
  // Meta Pixel — CompleteRegistration standard event
  if (typeof window !== 'undefined' && typeof window.fbq === 'function') {
    window.fbq('track', 'CompleteRegistration', {
      content_name: 'trustoffice_signup',
    });
  }
};

/**
 * Track checkout completion (purchase) — fires both GA4 purchase
 * and Google Ads conversion.
 *
 * @param {Object} params
 * @param {string} params.plan_type - 'trustee' | 'estate' | 'advisor'
 * @param {string} params.billing_period - 'monthly' | 'annual'
 * @param {string} [params.transaction_id] - Stripe checkout session ID
 */
export const trackPurchaseConversion = (params = {}) => {
  const value = getTierPrice(params.plan_type, params.billing_period);
  trackGoogleAdsConversion({
    conversion_id: 'AW-955235972',
    conversion_label: params.conversion_label || 'purchase',
    value,
    currency: 'USD',
    transaction_id: params.transaction_id || `checkout_${Date.now()}`,
    plan_type: params.plan_type,
  });

  // Meta Pixel — Subscribe standard event
  if (typeof window !== 'undefined' && typeof window.fbq === 'function') {
    window.fbq('track', 'Subscribe', {
      content_name: `trustoffice_${params.plan_type || 'trustee'}`,
      value,
      currency: 'USD',
    });
  }
};

export default {
  trackEvent,
  trackPageView,
  setUserProperties,
  setUserId,
  trackSubscriptionEvent,
  trackTrialStarted,
  trackTrialConverted,
  trackSubscriptionCanceled,
  trackSubscriptionPastDue,
  trackCheckoutInitiated,
  trackUpgradePromptShown,
  trackUpgradePromptClicked,
  trackFeatureBlocked,
  trackTrialBannerViewed,
  trackTrialBannerClicked,
  trackUpgradeModalShown,
  trackUpgradeModalClicked,
  trackActivationComplete,
  trackGoogleAdsConversion,
  trackSignupConversion,
  trackPurchaseConversion,
  trackLeadCapture,
  isGtagAvailable
};