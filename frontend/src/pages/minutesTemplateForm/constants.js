/**
 * Config arrays and constants extracted from MinutesTemplateFormPage.
 * Kept in one place so the main page component and form-section sub-components
 * can import them without circular dependencies.
 */

/** Format a number as currency for display (e.g., 500000 → "$500,000") */
export const formatCurrency = (value) => {
  if (!value && value !== 0) return '';
  const num = typeof value === 'string' ? parseFloat(value) : value;
  if (isNaN(num)) return value;
  return '$' + num.toLocaleString('en-US');
};

/** Parse a formatted currency string back to a number string (e.g., "$500,000" → "500000") */
export const parseCurrencyInput = (value) => {
  return value.replace(/[$,\s]/g, '');
};

// Template naming now lives in ./templateNaming.js so the picker, the template
// list and this form page cannot drift apart again. Re-exported here to keep
// existing imports working.
export { TEMPLATE_FORM_TITLES as TEMPLATE_TITLES } from './templateNaming';

export const ASSET_CATEGORIES = [
  { value: 'real_property', label: 'Real Property' },
  { value: 'personal_property', label: 'Personal Property' },
  { value: 'financial_accounts', label: 'Financial Accounts' },
  { value: 'business_interests', label: 'Business Interests' },
  { value: 'digital_assets', label: 'Digital Assets' },
  { value: 'intellectual_property', label: 'Intellectual Property' },
  { value: 'notes_receivable', label: 'Notes Receivable' },
  { value: 'other_property', label: 'Other Property' },
];

export const CATEGORY_DESCRIPTIONS = {
  real_property: 'Land, houses, raw land — deeded property',
  personal_property: 'Vehicles, jewelry, furniture, collections',
  financial_accounts: 'Bank, brokerage, retirement, crypto accounts',
  business_interests: 'LLC memberships, stock, partnership shares',
  digital_assets: 'Crypto wallets, domains, digital accounts',
  intellectual_property: 'Patents, copyrights, trademarks, royalties',
  notes_receivable: 'Promissory notes and loans owed to the trust',
  other_property: "Anything that doesn't fit above",
};

/** Resolutions included in the initial trustee meeting template. */
export const INITIAL_MEETING_RESOLUTIONS = [
  { key: 'accept_trusteeship', label: 'Adoption of Trust & Accept Trusteeship', desc: 'Acknowledge the Declaration of Trust and accept your role as Trustee' },
  { key: 'acknowledge_fiduciary_duties', label: 'Fiduciary Duties Acknowledgment', desc: 'Formally acknowledge duties of Loyalty, Prudence, Impartiality, Obedience, Recordkeeping, and Confidentiality' },
  { key: 'authorize_ein', label: 'EIN Confirmation / Authorization', desc: 'Confirm your EIN or authorize obtaining one' },
  { key: 'accept_initial_property', label: 'Accept Initial Trust Property', desc: 'Acknowledge authority to accept the initial corpus from the Settlor' },
  { key: 'authorize_insurance', label: 'Insurance Authorization', desc: 'Authorize trustee liability and property insurance' },
  { key: 'authorize_professional_services', label: 'Professional Services Authorization', desc: 'Authorize retaining attorneys, accountants, and tax advisors' },
  { key: 'designate_record_keeper', label: 'Designate Record Keeper', desc: 'Assign responsibility for maintaining trust records' },
  { key: 'adopt_governance_standards', label: 'Governance Standards', desc: 'Adopt regular meetings, minutes requirements, resolution standards, annual review' },
  { key: 'ratify_prior_actions', label: 'Ratification of Prior Actions', desc: 'Ratify all actions taken during trust formation' },
];

/** Shared input className for currency inputs — keeps the JSX sections DRY. */
export const currencyInputClass = 'mt-1 input-trust';