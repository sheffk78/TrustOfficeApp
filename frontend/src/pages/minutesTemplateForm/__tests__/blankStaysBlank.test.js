/**
 * blankStaysBlank.test.js — a blank answer must never become a fabricated zero.
 *
 * Background (defect register 2026-12-29, H1 and H7): the form builders used
 * `parseFloat(x) || 0` for every money and percentage field. A trustee who left
 * "Amount Requested" blank produced a denial reading "requested a distribution in
 * the amount of $0.00" (H1), and a blank allocation percentage produced
 * "• Sarah Chen: $50,000.00 (0% beneficial interest)" (H7). Neither fact was ever
 * recorded; the builder invented it.
 *
 * The contract now: a blank, whitespace or non-numeric answer travels as `null` so
 * the backend treats the fact as missing and names it. A genuine zero the trustee
 * types is preserved as 0. No payload key is renamed or restructured.
 */
import { buildTemplateData } from '../templateDataBuilders';

const formData = {
  trust_id: 't1',
  meeting_date: '2026-02-20',
  trustees_present: ['Alice Wong', 'Bob Smith'],
};
const trustEntity = { name: 'The Wong Family Trust' };

// Minimal per-template state slices, all unrelated fields blank.
const blankSlices = () => ({
  formData,
  trustEntity,
  distributionData: {
    distribution_total: '',
    distribution_items: [],
    distribution_date: '',
  },
  benevolenceData: { supporting: [] },
  loanAuthData: {},
  insuranceData: {},
  annualReviewData: { key_accomplishments: [], upcoming_priorities: [], governance_items: [] },
  quarterlyReviewData: { discussion_items: [], action_items: [] },
  trusteeCompData: {},
  denialData: { denial_reasons: [] },
  hemsData: { supporting_documentation: [] },
  distributionNoticeData: {},
  beneficiaryLoanData: {},
  beneficiaryData: { beneficiaries: [] },
  terminationData: {},
});

const ctxWith = (slice, values) => {
  const ctx = blankSlices();
  ctx[slice] = { ...ctx[slice], ...values };
  return ctx;
};

// The blank representations a React text/number input can actually hold.
const BLANKS = ['', '   ', '$', null, undefined, 'abc'];

describe('a blank Amount Requested is not a fabricated $0.00 (defect H1)', () => {
  it('test_blank_request_amount_stays_blank', () => {
    const data = buildTemplateData('beneficiary_request_denial', ctxWith('denialData', { request_amount: '' }));
    expect(data.request_amount).toBeNull();
    expect(data.request_amount).not.toBe(0);
  });

  it.each(BLANKS)('test_blank_request_amount_stays_blank for %p', (blank) => {
    const data = buildTemplateData(
      'beneficiary_request_denial',
      ctxWith('denialData', { request_amount: blank }),
    );
    expect(data.request_amount).toBeNull();
  });

  it('test_request_amount_keeps_a_recorded_amount', () => {
    const data = buildTemplateData(
      'beneficiary_request_denial',
      ctxWith('denialData', { request_amount: '25000' }),
    );
    expect(data.request_amount).toBe(25000);
  });

  it('test_request_amount_parses_formatted_currency', () => {
    const data = buildTemplateData(
      'beneficiary_request_denial',
      ctxWith('denialData', { request_amount: '$25,000.00' }),
    );
    expect(data.request_amount).toBe(25000);
  });

  it('test_request_amount_keeps_a_genuine_zero', () => {
    const data = buildTemplateData(
      'beneficiary_request_denial',
      ctxWith('denialData', { request_amount: '0' }),
    );
    expect(data.request_amount).toBe(0);
  });

  it('test_blank_request_amount_does_not_change_the_payload_shape', () => {
    const data = buildTemplateData('beneficiary_request_denial', ctxWith('denialData', { request_amount: '' }));
    // Same keys, same string fields carried through; only the number is null.
    expect(Object.keys(data)).toEqual(expect.arrayContaining([
      'beneficiary_name', 'request_type', 'request_amount', 'request_date', 'denial_reasons',
    ]));
    expect(data.meeting_date).toBe('2026-02-20');
    expect(data.trustees_present).toEqual(['Alice Wong', 'Bob Smith']);
  });
});

describe('a blank allocation percentage is not a fabricated 0% interest (defect H7)', () => {
  const item = (overrides) => ({
    beneficiary_name: 'Sarah Chen',
    amount: '50000',
    percentage: '',
    ...overrides,
  });

  it('test_blank_allocation_percentage_stays_blank', () => {
    const data = buildTemplateData(
      'distribution_to_beneficiaries',
      ctxWith('distributionData', { distribution_items: [item({})] }),
    );
    expect(data.distribution_items[0].percentage).toBeNull();
    expect(data.distribution_items[0].percentage).not.toBe(0);
  });

  it.each(BLANKS)('test_blank_allocation_percentage_stays_blank for %p', (blank) => {
    const data = buildTemplateData(
      'distribution_to_beneficiaries',
      ctxWith('distributionData', { distribution_items: [item({ percentage: blank })] }),
    );
    expect(data.distribution_items[0].percentage).toBeNull();
  });

  it('test_blank_allocation_percentage_leaves_a_zero_alone', () => {
    const data = buildTemplateData(
      'distribution_to_beneficiaries',
      ctxWith('distributionData', { distribution_items: [item({ percentage: '0' })] }),
    );
    expect(data.distribution_items[0].percentage).toBe(0);
  });

  it('test_blank_allocation_percentage_keeps_the_name_and_amount', () => {
    const data = buildTemplateData(
      'distribution_to_beneficiaries',
      ctxWith('distributionData', { distribution_items: [item({ percentage: '  ' })] }),
    );
    expect(data.distribution_items[0].beneficiary_name).toBe('Sarah Chen');
    expect(data.distribution_items[0].amount).toBe(50000);
    // One item in, one item out: the blank percentage does not drop the row.
    expect(data.distribution_items).toHaveLength(1);
  });

  it('test_blank_allocation_amount_stays_blank', () => {
    const data = buildTemplateData(
      'distribution_to_beneficiaries',
      ctxWith('distributionData', { distribution_items: [item({ amount: '' })] }),
    );
    expect(data.distribution_items[0].amount).toBeNull();
  });

  it('test_blank_designation_percentage_stays_blank', () => {
    const data = buildTemplateData(
      'designation_of_beneficiaries',
      ctxWith('beneficiaryData', {
        beneficiaries: [{ name: 'Sarah Chen', units: '100', percentage: '', relationship: 'daughter' }],
      }),
    );
    expect(data.beneficiaries[0].percentage).toBeNull();
    expect(data.beneficiaries[0].units).toBe(100);
  });
});

describe('every money field keeps a blank as blank', () => {
  it('test_blank_distribution_total_stays_blank', () => {
    const data = buildTemplateData(
      'distribution_to_beneficiaries',
      ctxWith('distributionData', { distribution_total: '' }),
    );
    expect(data.distribution_total).toBeNull();
  });

  it('test_blank_benevolence_amount_stays_blank', () => {
    const data = buildTemplateData('benevolence_approval', ctxWith('benevolenceData', { amount: '' }));
    expect(data.amount).toBeNull();
  });

  it.each(BLANKS)('test_blank_benevolence_type_is_not_an_individual for %p', (blank) => {
    // The form defaulted beneficiary_type to 'individual' and the purpose to
    // 'assistance': two facts nobody recorded, carried straight into a signed
    // resolution.
    const data = buildTemplateData('benevolence_approval', ctxWith('benevolenceData', {
      beneficiary_type: blank,
      benevolence_purpose: blank,
    }));
    expect(['individual', 'family', 'organization']).not.toContain(data.beneficiary_type);
    expect(['medical', 'housing', 'education', 'food_necessities', 'utilities',
      'transportation', 'emergency', 'spiritual', 'assistance'])
      .not.toContain(data.benevolence_purpose);
  });

  it('test_a_recorded_benevolence_type_and_purpose_survive', () => {
    const data = buildTemplateData('benevolence_approval', ctxWith('benevolenceData', {
      beneficiary_type: 'family',
      benevolence_purpose: 'medical',
    }));
    expect(data.beneficiary_type).toBe('family');
    expect(data.benevolence_purpose).toBe('medical');
  });

  it('test_blank_loan_amount_stays_blank', () => {
    const data = buildTemplateData('loan_authorization', ctxWith('loanAuthData', { loan_amount: '' }));
    expect(data.loan_amount).toBeNull();
  });

  it('test_blank_beneficiary_loan_amount_stays_blank', () => {
    const data = buildTemplateData('beneficiary_loan', ctxWith('beneficiaryLoanData', { loan_amount: '' }));
    expect(data.loan_amount).toBeNull();
  });

  it('test_blank_insurance_amounts_stay_blank', () => {
    const data = buildTemplateData(
      'insurance_authorization',
      ctxWith('insuranceData', { coverage_amount: '', premium_amount: '' }),
    );
    expect(data.coverage_amount).toBeNull();
    expect(data.premium_amount).toBeNull();
  });

  // The insurance authorization dropdowns used to START pre-selected:
  // insurance_type='property', policy_action='obtain'. A trustee who touched
  // neither signed a record authorizing the purchase of a property policy they
  // never chose. The page initialises both empty now; these pin the payload.
  it('test_insurance_action_and_type_are_never_defaulted', () => {
    const data = buildTemplateData(
      'insurance_authorization',
      ctxWith('insuranceData', { insurance_type: '', policy_action: '' }),
    );
    expect(data.insurance_type).toBe('');
    expect(data.policy_action).toBe('');
    expect(data.insurance_type).not.toBe('property');
    expect(data.policy_action).not.toBe('obtain');
  });

  it('test_insurance_recorded_choices_survive_the_builder', () => {
    const data = buildTemplateData(
      'insurance_authorization',
      ctxWith('insuranceData', { insurance_type: 'umbrella', policy_action: 'cancel' }),
    );
    expect(data.insurance_type).toBe('umbrella');
    expect(data.policy_action).toBe('cancel');
  });

  it('test_blank_annual_review_totals_stay_blank', () => {
    const data = buildTemplateData(
      'annual_review',
      ctxWith('annualReviewData', {
        total_assets: '', total_income: '', total_expenses: '', total_distributions: '',
      }),
    );
    expect(data.total_assets).toBeNull();
    expect(data.total_income).toBeNull();
    expect(data.total_expenses).toBeNull();
    expect(data.total_distributions).toBeNull();
  });

  it('test_blank_quarterly_review_balances_stay_blank', () => {
    const data = buildTemplateData(
      'quarterly_review',
      ctxWith('quarterlyReviewData', {
        beginning_balance: '', ending_balance: '', income_received: '',
        expenses_paid: '', distributions_made: '',
      }),
    );
    expect(data.beginning_balance).toBeNull();
    expect(data.ending_balance).toBeNull();
    expect(data.income_received).toBeNull();
    expect(data.expenses_paid).toBeNull();
    expect(data.distributions_made).toBeNull();
  });

  it('test_blank_trustee_compensation_amount_stays_blank', () => {
    const data = buildTemplateData(
      'trustee_compensation',
      ctxWith('trusteeCompData', { compensation_amount: '' }),
    );
    expect(data.compensation_amount).toBeNull();
  });

  it('test_blank_hems_distribution_amount_stays_blank', () => {
    const data = buildTemplateData('hems_distribution', ctxWith('hemsData', { distribution_amount: '' }));
    expect(data.distribution_amount).toBeNull();
  });

  it('test_blank_distribution_notice_amount_stays_blank', () => {
    // The rule is "a blank stays blank — never 0, never a default". The amount is
    // no longer coerced to a number (2026-12-30): parseNumberOrBlank turned
    // "$500 per month" and "one-half of the January dividend" into null, so a
    // recorded instalment reached the generator as a missing fact. It is now
    // passed through as text, which means a blank arrives as '' rather than null.
    // Both are absent to the backend; neither is a fabricated value.
    const data = buildTemplateData(
      'beneficiary_distribution_notice',
      ctxWith('distributionNoticeData', { distribution_amount: '' }),
    );
    expect(data.distribution_amount === null || data.distribution_amount === '').toBe(true);
    expect(data.distribution_amount).not.toBe(0);
  });

  it('test_recorded_distribution_notice_amount_is_not_coerced', () => {
    const data = buildTemplateData(
      'beneficiary_distribution_notice',
      ctxWith('distributionNoticeData', { distribution_amount: '$500 per month' }),
    );
    expect(data.distribution_amount).toBe('$500 per month');
  });
});

describe('a blank term, prong or schedule is not a fabricated default (2026-12-29 specs)', () => {
  // The three templates that had no spec also had defaults that recorded facts
  // nobody chose: `term_months: '60'` prefilled in the form and `|| 60` in the
  // builder, `hems_category: 'support'` and `repayment_terms: 'monthly
  // installments'` pre-selected. Each became a term in a signed record.
  const isBlank = (v) => v === null || v === undefined || v === '';

  it('test_blank_loan_term_is_not_60_months', () => {
    const data = buildTemplateData('loan_authorization', ctxWith('loanAuthData', { term_months: '' }));
    expect(isBlank(data.term_months)).toBe(true);
    expect(String(data.term_months)).not.toBe('60');
  });

  it.each(BLANKS)('test_blank_loan_term_stays_blank for %p', (blank) => {
    const data = buildTemplateData('loan_authorization', ctxWith('loanAuthData', { term_months: blank }));
    expect(isBlank(data.term_months) || String(data.term_months) === String(blank)).toBe(true);
    expect(String(data.term_months)).not.toBe('60');
  });

  it('test_a_recorded_loan_term_survives', () => {
    const data = buildTemplateData('loan_authorization', ctxWith('loanAuthData', { term_months: '24' }));
    expect(String(data.term_months)).toBe('24');
  });

  it('test_blank_beneficiary_loan_term_is_not_60_months', () => {
    const data = buildTemplateData('beneficiary_loan', ctxWith('beneficiaryLoanData', { term_months: '' }));
    expect(isBlank(data.term_months)).toBe(true);
    expect(String(data.term_months)).not.toBe('60');
  });

  it('test_blank_hems_prong_is_not_support', () => {
    const data = buildTemplateData('hems_distribution', ctxWith('hemsData', { hems_category: '' }));
    expect(isBlank(data.hems_category)).toBe(true);
    expect(data.hems_category).not.toBe('support');
  });

  it('test_a_recorded_hems_prong_survives', () => {
    const data = buildTemplateData('hems_distribution', ctxWith('hemsData', { hems_category: 'education' }));
    expect(data.hems_category).toBe('education');
  });

  it('test_blank_repayment_terms_are_not_monthly_installments', () => {
    const data = buildTemplateData('beneficiary_loan', ctxWith('beneficiaryLoanData', { repayment_terms: '' }));
    expect(isBlank(data.repayment_terms)).toBe(true);
    expect(data.repayment_terms).not.toBe('monthly installments');
  });

  it('test_blank_loan_direction_is_not_making', () => {
    const data = buildTemplateData('loan_authorization', ctxWith('loanAuthData', { loan_direction: '' }));
    expect(isBlank(data.loan_direction)).toBe(true);
    expect(data.loan_direction).not.toBe('making');
  });

  it('test_blank_recurrence_is_not_a_recorded_no', () => {
    // null means "not said"; false means the trustee recorded a one-time
    // distribution. Collapsing the first into the second invents an answer.
    const data = buildTemplateData('hems_distribution', ctxWith('hemsData', { recurring: null }));
    expect(data.recurring).not.toBe(false);
  });

  it('test_a_recorded_one_time_answer_survives_as_false', () => {
    const data = buildTemplateData('hems_distribution', ctxWith('hemsData', { recurring: false }));
    expect(data.recurring).toBe(false);
  });

  it.each(BLANKS)('test_blank_evaluation_prong_is_not_a_prong for %p', (blank) => {
    // The evaluation form pre-selected 'education': the prong is the standard
    // the request is measured against, so pre-choosing it decided the question
    // before the trustee read the request.
    const data = buildTemplateData('evaluate_distribution', ctxWith('evalData', { hems_category: blank }));
    expect(['education', 'support', 'health', 'maintenance']).not.toContain(data.hems_category);
  });

  it('test_a_recorded_evaluation_prong_survives', () => {
    const data = buildTemplateData('evaluate_distribution', ctxWith('evalData', { hems_category: 'health' }));
    expect(data.hems_category).toBe('health');
  });
});

describe('a blank trust termination field never becomes an invented fact', () => {
  // The generator supplied all four of these when the field was blank:
  //   reason              -> "the Trust has accomplished its purposes"
  //   distribution_plan   -> "pro rata to beneficiaries according to their interests"
  //   final_accounting    -> "within 60 days"
  //   obligations         -> "None known at this time"
  // The distribution plan is the clause that moves the trust's remaining
  // property, and the obligations default was an affirmative claim that no
  // debts exist. Every one of them must now travel as an empty string.
  const terminationCtx = (values) => ctxWith('terminationData', values);

  it.each([
    'termination_reason',
    'distribution_plan',
    'outstanding_obligations',
    'final_accounting_date',
  ])('test_%s_blank_stays_blank', (field) => {
    const data = buildTemplateData('trust_termination', terminationCtx({ [field]: '' }));
    expect(data[field]).toBe('');
  });

  it.each([
    'termination_reason',
    'distribution_plan',
    'outstanding_obligations',
    'final_accounting_date',
  ])('test_%s_undefined_stays_blank', (field) => {
    // An untouched field is undefined, never a string.
    const data = buildTemplateData('trust_termination', terminationCtx({ [field]: undefined }));
    expect(data[field]).toBe('');
    expect(data[field]).not.toBeUndefined();
  });

  it('test_no_default_text_is_supplied_by_the_builder', () => {
    const data = buildTemplateData('trust_termination', terminationCtx({}));
    const serialized = JSON.stringify(data).toLowerCase();
    expect(serialized).not.toContain('accomplished its purposes');
    expect(serialized).not.toContain('pro rata');
    expect(serialized).not.toContain('none known');
    expect(serialized).not.toContain('within 60 days');
  });

  it('test_recorded_termination_facts_travel_verbatim', () => {
    const values = {
      termination_date: '2026-03-01',
      termination_reason: 'All purposes accomplished.',
      distribution_plan: 'Residue to Ann Kohler outright.',
      outstanding_obligations: 'No debts known.',
      final_accounting_date: 'June 30, 2026',
    };
    const data = buildTemplateData('trust_termination', terminationCtx(values));
    expect(data.termination_reason).toBe(values.termination_reason);
    expect(data.distribution_plan).toBe(values.distribution_plan);
    expect(data.outstanding_obligations).toBe(values.outstanding_obligations);
    expect(data.final_accounting_date).toBe(values.final_accounting_date);
    expect(data.termination_date).toBe(values.termination_date);
  });

  it('test_trustee_roster_still_travels', () => {
    const data = buildTemplateData('trust_termination', terminationCtx({}));
    expect(data.trustees_present).toEqual(['Alice Wong', 'Bob Smith']);
    expect(data.meeting_date).toBe('2026-02-20');
  });
});
