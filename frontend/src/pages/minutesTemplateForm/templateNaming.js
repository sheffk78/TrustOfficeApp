/**
 * Single source of truth for how minutes templates are named in the UI.
 *
 * There used to be three maps across three files — CreateMinutesPage's picker
 * subtitles, MinutesTemplatesPage's list, and the form page's TEMPLATE_TITLES
 * header. They drifted: 18 of 37 shared keys disagreed, and two keys existed in
 * only one map. The same template could be called three different names
 * depending on where you looked, and the Trustee Departure template kept
 * advertising itself as a resignation-only template in two places we never
 * edited.
 *
 * Both values live here now:
 *   pickerSubtitle — the line under the card in the picker, and list rows.
 *                    Must fit a two-line clamp, so it stays short.
 *   formTitle      — the heading once the form is open, where there is room
 *                    to be precise.
 *
 * These are not derived from the backend registry on purpose: the registry
 * `display_name` is the card title, while these describe the instrument the
 * template produces. Keep them consistent with routers/template_registry.py.
 */

/** Short subtitle shown under a template card in the picker. */
export const TEMPLATE_PICKER_SUBTITLES = {
  initial_trustee_meeting: 'Initial Trustee Resolution & Minutes',
  general_meeting: 'General Meeting & Resolutions',
  acceptance_of_property: 'Accept Property into Trust',
  quarterly_review: 'Quarterly Review Resolution',
  annual_review: 'Annual Review Resolution',

  appointment_additional_trustee: 'Resolution to Appoint Trustee',
  appointment_successor_trustee: 'Resolution to Appoint Successor',
  trustee_resignation: 'Resolution — Trustee Leaving Office',
  trustee_compensation: 'Resolution to Approve Compensation',

  change_of_situs: 'Resolution to Change Situs',
  designation_of_beneficiaries: 'Resolution to Designate Beneficiaries',
  bank_account_authorization: 'Resolution to Open Bank Account',
  investment_policy: 'Resolution to Approve Investment Policy',

  loan_authorization: 'Resolution to Authorize Loan',
  insurance_authorization: 'Resolution to Authorize Insurance',

  benevolence_approval: 'Resolution to Approve Assistance',
  hems_distribution: 'Resolution for HEMS Distribution',
  beneficiary_distribution_notice: 'Resolution for Distribution Notice',
  beneficiary_loan: 'Resolution to Authorize Beneficiary Loan',
  beneficiary_request_denial: 'Resolution to Deny Request',
  beneficiary_periodic_notice: 'Resolution for Periodic Notice',
  evaluate_distribution: 'Resolution to Evaluate Distribution',
  distribution_to_beneficiaries: 'Resolution to Distribute',

  disposition_of_asset: 'Resolution to Dispose of Trust Asset',
  real_estate_purchase: 'Resolution to Purchase Real Estate',
  real_estate_lease: 'Resolution to Lease Real Estate',
  business_interest_acquisition: 'Resolution to Acquire Business Interest',
  bill_of_sale: 'Resolution & Bill of Sale',
  assignment_of_personal_property: 'Resolution to Assign Property',
  general_assignment: 'Resolution for General Assignment',

  trust_amendment: 'Resolution to Amend Trust',
  power_of_attorney: 'Resolution to Authorize POA',
  trust_termination: 'Resolution to Terminate Trust',
  conflict_of_interest: 'Resolution to Disclose Conflict',
  fiscal_year_election: 'Resolution for Fiscal Year Election',
  tax_filing_authorization: 'Resolution to Authorize Tax Filing',
  emergency_ratification: 'Resolution to Ratify Emergency Action',
  spending_authorization: 'Resolution to Authorize Spending',
  trustee_direction: 'Resolution — Trustee Direction on Crypto Custody',
};

/**
 * Heading shown at the top of the form once a template is open.
 * Longer than the picker subtitle because there is room for precision.
 */
export const TEMPLATE_FORM_TITLES = {
  initial_trustee_meeting: 'Initial Trustee Resolution',
  general_meeting: 'General Meeting Resolution',
  acceptance_of_property: 'Resolution to Accept Property into Trust',
  quarterly_review: 'Quarterly Review Resolution',
  annual_review: 'Annual Review Resolution',

  appointment_additional_trustee: 'Resolution to Appoint Additional Trustee',
  appointment_successor_trustee: 'Resolution to Appoint Successor Trustee',
  trustee_resignation: 'Resolution — Trustee Leaving Office',
  trustee_compensation: 'Resolution to Approve Trustee Compensation',

  change_of_situs: 'Resolution to Change Trust Situs',
  designation_of_beneficiaries: 'Resolution to Designate Beneficiaries',
  bank_account_authorization: 'Resolution to Open Bank Account',
  investment_policy: 'Resolution to Approve Investment Policy',

  loan_authorization: 'Resolution to Authorize Loan',
  insurance_authorization: 'Resolution to Authorize Insurance',

  benevolence_approval: 'Resolution to Approve Benevolence Assistance',
  hems_distribution: 'Resolution for HEMS Distribution',
  beneficiary_distribution_notice: 'Resolution for Beneficiary Distribution Notice',
  beneficiary_loan: 'Resolution to Authorize Loan to Beneficiary',
  beneficiary_request_denial: 'Resolution to Deny Beneficiary Request',
  beneficiary_periodic_notice: 'Resolution for Beneficiary Periodic Notice',
  evaluate_distribution: 'Resolution to Evaluate Distribution Request',
  distribution_to_beneficiaries: 'Resolution to Distribute to Beneficiaries',

  disposition_of_asset: 'Resolution to Dispose / Sell Asset',
  real_estate_purchase: 'Resolution to Purchase Real Estate',
  real_estate_lease: 'Resolution to Lease Real Estate',
  business_interest_acquisition: 'Resolution to Acquire Business Interest',
  bill_of_sale: 'Resolution & Bill of Sale',
  assignment_of_personal_property: 'Resolution to Assign Personal Property',
  general_assignment: 'Resolution for General Assignment',

  trust_amendment: 'Resolution to Amend Trust',
  power_of_attorney: 'Resolution to Authorize Power of Attorney',
  trust_termination: 'Resolution to Terminate/Dissolve Trust',
  conflict_of_interest: 'Resolution to Disclose Conflict of Interest',
  fiscal_year_election: 'Resolution for Fiscal Year Election',
  tax_filing_authorization: 'Resolution to Authorize Tax Filing',
  emergency_ratification: 'Resolution to Ratify Emergency Action',
  spending_authorization: 'Resolution to Authorize Spending',
  trustee_direction: 'Resolution — Trustee Direction on Crypto Custody',
};

/** Picker subtitle with a safe fallback to the registry description. */
export const pickerSubtitle = (type, description) =>
  TEMPLATE_PICKER_SUBTITLES[type] || description || '';

/** Form heading with a safe fallback. */
export const formTitle = (type) => TEMPLATE_FORM_TITLES[type] || 'Create Minutes';
