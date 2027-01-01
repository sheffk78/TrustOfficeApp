/**
 * Per-template data builders extracted from MinutesTemplateFormPage.
 *
 * Each builder receives a `ctx` object with the relevant state slices and
 * returns the template-specific data object. The dispatch map
 * `TEMPLATE_DATA_BUILDERS` maps templateType → builder function.
 *
 * `buildTemplateData(templateType, ctx)` is the single entry point used by
 * the page component, preserving the exact behaviour of the original
 * inline switch statement.
 */

/**
 * Parse a money or percentage answer from the form.
 *
 * A blank answer is an UNRECORDED fact, not zero. `parseFloat(x) || 0` used to turn
 * a blank into `0`, and the document then asserted "$0.00" or "0% beneficial
 * interest" that nobody entered (defect register H1 / H7). A blank now travels as
 * `null` so the backend treats it as missing and names it instead of inventing it.
 *
 * A genuine "0" typed by the trustee is preserved as 0 — only blank, whitespace and
 * non-numeric junk become null.
 */
const parseNumberOrBlank = (value) => {
  if (value === null || value === undefined) return null;
  const raw = typeof value === 'string' ? value.replace(/[$,\s]/g, '') : value;
  if (raw === '' || raw === null || raw === undefined) return null;
  const parsed = typeof raw === 'number' ? raw : parseFloat(raw);
  return Number.isFinite(parsed) ? parsed : null;
};

/**
 * Map the form's `meeting_type` to the backend's `decision_method` vocabulary.
 *
 * ONLY "unanimous_written_consent" carries through. A meeting FORMAT (in person,
 * video) does not establish who attended or how anyone voted, and the backend
 * renders the mapped `all_present` value as "Approved by all Trustees present" —
 * false the moment a trustee is absent. So the mapping stays narrow and every
 * other value returns '' (unrecorded), which the generator prints as a stated
 * absence instead of asserting a vote nobody recorded.
 */
const decisionMethodFromMeetingType = (meetingType) =>
  meetingType === 'unanimous_written_consent' ? 'unanimous_written_consent' : '';

const buildBaseData = (ctx) => {
  const { formData, trustEntity } = ctx;
  return {
    ...formData,
    // The shared form collects HOW the trustees acted as `meeting_type`
    // (MeetingInfoFields.js). The backend completeness gate asks for
    // `decision_method` — a spec field only the resignation and denial builders
    // set — so distribution_to_beneficiaries was refused 422 "How the decision
    // was made" and could not generate at all.
    //
    // The mapping is deliberately NARROW. A first attempt also mapped in_person
    // and video_conference to `all_present`, which renders "Approved by all
    // Trustees present" — but a meeting FORMAT does not establish who attended or
    // how anyone voted, so with an absent trustee that sentence is false (Sonnet
    // review 2026-12-30, defect M2). Only a recorded unanimous written consent
    // maps: that is the one case where the form's own selection states the method
    // outright.
    //
    // In person, video, and unrecorded are all left unset, so the backend prints
    // its stated absence rather than asserting a vote. An explicit
    // decision_method (resignation/denial) always wins.
    decision_method: formData.decision_method || decisionMethodFromMeetingType(formData.meeting_type),
    trustees_present: formData.trustees_present.filter((t) => t.trim()),
    article_ref_distribution: trustEntity?.article_ref_distribution || '',
    article_ref_compensation: trustEntity?.article_ref_compensation || '',
    article_ref_amendment: trustEntity?.article_ref_amendment || '',
    beneficiary_standard: trustEntity?.beneficiary_standard || '',
  };
};

const buildInitialTrusteeMeeting = (ctx) => {
  const base = buildBaseData(ctx);
  const { formData } = ctx;
  return {
    ...base,
    bank_name: formData.bank_name || '',
    account_number: formData.account_number || '',
    account_type: formData.account_type || 'checking',
    initial_deposit: formData.initial_deposit || '',
    meeting_location: formData.meeting_location || '',
    meeting_time: formData.meeting_time || '',
    principal_place: formData.principal_place || formData.meeting_location || '',
    fiscal_year_end: formData.fiscal_year_end || 'December 31',
    compensation_type: formData.compensation_type || 'none',
    compensation_amount: formData.compensation_amount || '',
    accept_trusteeship: formData.accept_trusteeship !== false,
    acknowledge_fiduciary_duties: formData.acknowledge_fiduciary_duties !== false,
    authorize_ein: formData.authorize_ein !== false,
    accept_initial_property: formData.accept_initial_property !== false,
    authorize_insurance: formData.authorize_insurance !== false,
    authorize_professional_services: formData.authorize_professional_services !== false,
    designate_record_keeper: formData.designate_record_keeper !== false,
    adopt_governance_standards: formData.adopt_governance_standards !== false,
    ratify_prior_actions: formData.ratify_prior_actions !== false,
  };
};

const buildDistributionToBeneficiaries = (ctx) => {
  const base = buildBaseData(ctx);
  const { distributionData } = ctx;
  return {
    ...base,
    distribution_total: parseNumberOrBlank(distributionData.distribution_total),
    distribution_items: (distributionData.distribution_items || [])
      .filter((item) => item.beneficiary_name)
      .map((item) => ({
        beneficiary_name: item.beneficiary_name,
        amount: parseNumberOrBlank(item.amount),
        percentage: parseNumberOrBlank(item.percentage),
      })),
    distribution_date: distributionData.distribution_date,
    // Spec fields — carried through so the record can state funding, payee and
    // tax treatment. Absent values stay absent; the generator makes no claim
    // it was not given.
    distribution_characterization: distributionData.distribution_characterization || "",
    distribution_purpose: distributionData.distribution_purpose || "",
    funding_source: distributionData.funding_source || "",
    available_balance_at: distributionData.available_balance_at || "",
    post_distribution_solvent: distributionData.post_distribution_solvent === true,
    recipient_is_payee: distributionData.recipient_is_payee || "",
    payee_name: distributionData.payee_name || "",
    payee_authority: distributionData.payee_authority || "",
    tax_status: distributionData.tax_status || "",
    conflict_determination: distributionData.conflict_determination || "",
  };
};

const buildPropertyAcceptance = (ctx) => {
  const base = buildBaseData(ctx);
  const { propertyData } = ctx;
  // Support multi-item mode (propertyData.items) and legacy single-item mode
  const items = propertyData.items || [propertyData];
  return {
    ...base,
    // Keep legacy single-item fields for backward compat (first item)
    grantor_name: items[0]?.grantor_name,
    property_description: items[0]?.property_description,
    property_value: parseFloat(items[0]?.property_value) || null,
    property_identifier: items[0]?.property_identifier,
    property_location: items[0]?.property_location,
    conveyance_date: items[0]?.conveyance_date,
    appraiser_name: items[0]?.appraiser_name || null,
    add_to_schedule_a: items[0]?.add_to_schedule_a,
    schedule_a_category: items[0]?.schedule_a_category,
    // Multi-item array for new flow
    property_items: items.map(item => ({
      grantor_name: item.grantor_name || '',
      property_description: item.property_description || '',
      property_value: parseFloat(item.property_value) || null,
      property_identifier: item.property_identifier || '',
      property_location: item.property_location || '',
      conveyance_date: item.conveyance_date || '',
      appraiser_name: item.appraiser_name || null,
      add_to_schedule_a: item.add_to_schedule_a !== false,
      schedule_a_category: item.schedule_a_category || 'other_property',
    })),
  };
};

const buildDispositionOfAsset = (ctx) => {
  const base = buildBaseData(ctx);
  const { dispositionData } = ctx;
  return {
    ...base,
    disposition_asset_id: dispositionData.disposition_asset_id,
    disposition_asset_description: dispositionData.disposition_asset_description,
    disposition_reason: dispositionData.disposition_reason,
    disposition_date: dispositionData.disposition_date,
    disposition_value: parseFloat(dispositionData.disposition_value) || null,
    disposition_recipient: dispositionData.disposition_recipient,
    disposition_notes: dispositionData.disposition_notes,
    update_schedule_a: dispositionData.update_schedule_a,
  };
};

const buildTrusteeAppointment = (ctx) => {
  const base = buildBaseData(ctx);
  const { templateType, trusteeData } = ctx;
  return {
    ...base,
    appointment_type: templateType === 'appointment_successor_trustee' ? 'successor' : 'additional',
    new_trustee_name: trusteeData.new_trustee_name,
    new_trustee_gender: trusteeData.new_trustee_gender,
    departing_trustee_name: trusteeData.departing_trustee_name,
    departing_reason: trusteeData.departing_reason,
    signature_requirement: trusteeData.signature_requirement,
    signature_threshold: parseFloat(trusteeData.signature_threshold) || null,
    banking_powers_granted: trusteeData.banking_powers_granted,
    effective_date: trusteeData.effective_date,
  };
};

const buildDesignationOfBeneficiaries = (ctx) => {
  const base = buildBaseData(ctx);
  const { beneficiaryData } = ctx;
  return {
    ...base,
    designation_type: beneficiaryData.designation_type,
    total_units: parseInt(beneficiaryData.total_units) || 100,
    beneficiaries: beneficiaryData.beneficiaries
      .filter((b) => b.name)
      .map((b) => ({
        name: b.name,
        units: parseInt(b.units) || 0,
        percentage: parseNumberOrBlank(b.percentage),
        relationship: b.relationship,
      })),
  };
};

const buildBankAccountAuthorization = (ctx) => {
  const base = buildBaseData(ctx);
  const { bankData, formData } = ctx;
  return {
    ...base,
    bank_name: bankData.bank_name,
    account_number: formData.account_number || bankData.account_number || '',
    account_type: bankData.account_type,
    purpose: bankData.purpose,
    authorized_signers: bankData.authorized_signers.filter((s) => s.trim()),
    signature_requirement: bankData.signature_requirement,
    signature_threshold: parseFloat(bankData.signature_threshold) || null,
    initial_deposit: parseFloat(bankData.initial_deposit) || null,
  };
};

const buildChangeOfSitus = (ctx) => {
  const base = buildBaseData(ctx);
  const { situsData } = ctx;
  return {
    ...base,
    current_situs: situsData.current_situs,
    new_situs: situsData.new_situs,
    effective_date: situsData.effective_date,
    reasons: situsData.reasons.filter((r) => r.trim()),
  };
};

const buildBenevolenceApproval = (ctx) => {
  const base = buildBaseData(ctx);
  const { benevolenceData } = ctx;
  return {
    ...base,
    beneficiary_name: benevolenceData.beneficiary_name,
    beneficiary_type: benevolenceData.beneficiary_type,
    benevolence_purpose: benevolenceData.benevolence_purpose,
    purpose_description: benevolenceData.purpose_description,
    amount: parseNumberOrBlank(benevolenceData.amount),
    disbursement_date: benevolenceData.disbursement_date,
    add_to_benevolence_log: benevolenceData.add_to_benevolence_log,
  };
};

const buildInvestmentPolicy = (ctx) => {
  const base = buildBaseData(ctx);
  const { investmentPolicyData } = ctx;
  return {
    ...base,
    policy_type: investmentPolicyData.policy_type,
    risk_tolerance: investmentPolicyData.risk_tolerance,
    asset_allocation: investmentPolicyData.asset_allocation,
    investment_restrictions: investmentPolicyData.investment_restrictions.filter((r) => r.trim()),
    review_frequency: investmentPolicyData.review_frequency,
  };
};

const buildLoanAuthorization = (ctx) => {
  const base = buildBaseData(ctx);
  const { loanAuthData } = ctx;
  return {
    ...base,
    loan_direction: loanAuthData.loan_direction,
    borrower_name: loanAuthData.borrower_name,
    lender_name: loanAuthData.lender_name,
    loan_amount: parseNumberOrBlank(loanAuthData.loan_amount),
    interest_rate: loanAuthData.interest_rate,
    // Blank stays blank. `parseInt(x) || 60` invented a five-year term for any
    // unparseable or empty entry - the fabrication the spec now bans.
    term_months: loanAuthData.term_months,
    loan_purpose: loanAuthData.loan_purpose,
    collateral_description: loanAuthData.collateral_description,
  };
};

const buildInsuranceAuthorization = (ctx) => {
  const base = buildBaseData(ctx);
  const { insuranceData } = ctx;
  return {
    ...base,
    insurance_type: insuranceData.insurance_type,
    policy_action: insuranceData.policy_action,
    insurer_name: insuranceData.insurer_name,
    coverage_amount: parseNumberOrBlank(insuranceData.coverage_amount),
    premium_amount: parseNumberOrBlank(insuranceData.premium_amount),
    coverage_description: insuranceData.coverage_description,
    policy_number: insuranceData.policy_number,
  };
};

const buildAnnualReview = (ctx) => {
  const base = buildBaseData(ctx);
  const { annualReviewData } = ctx;
  return {
    ...base,
    fiscal_year: annualReviewData.fiscal_year,
    total_assets: parseNumberOrBlank(annualReviewData.total_assets),
    total_income: parseNumberOrBlank(annualReviewData.total_income),
    total_expenses: parseNumberOrBlank(annualReviewData.total_expenses),
    total_distributions: parseNumberOrBlank(annualReviewData.total_distributions),
    investment_return: annualReviewData.investment_return,
    key_accomplishments: annualReviewData.key_accomplishments.filter((a) => a.trim()),
    upcoming_priorities: annualReviewData.upcoming_priorities.filter((p) => p.trim()),
    governance_items: annualReviewData.governance_items.filter((g) => g.trim()),
  };
};

const buildQuarterlyReview = (ctx) => {
  const base = buildBaseData(ctx);
  const { quarterlyReviewData } = ctx;
  return {
    ...base,
    quarter: quarterlyReviewData.quarter,
    year: quarterlyReviewData.year,
    beginning_balance: parseNumberOrBlank(quarterlyReviewData.beginning_balance),
    ending_balance: parseNumberOrBlank(quarterlyReviewData.ending_balance),
    income_received: parseNumberOrBlank(quarterlyReviewData.income_received),
    expenses_paid: parseNumberOrBlank(quarterlyReviewData.expenses_paid),
    distributions_made: parseNumberOrBlank(quarterlyReviewData.distributions_made),
    discussion_items: quarterlyReviewData.discussion_items.filter((d) => d.trim()),
    action_items: quarterlyReviewData.action_items.filter((a) => a.trim()),
  };
};

const buildTrusteeCompensation = (ctx) => {
  const base = buildBaseData(ctx);
  const { trusteeCompData } = ctx;
  return {
    ...base,
    trustee_name: trusteeCompData.trustee_name,
    compensation_type: trusteeCompData.compensation_type,
    compensation_amount: parseNumberOrBlank(trusteeCompData.compensation_amount),
    effective_date: trusteeCompData.effective_date,
    compensation_basis: trusteeCompData.compensation_basis,
    duties_description: trusteeCompData.duties_description,
    all_trustees: trusteeCompData.all_trustees,
  };
};

const buildTrusteeResignation = (ctx) => {
  const base = buildBaseData(ctx);
  const { trusteeResignData } = ctx;
  const departureType = trusteeResignData.departure_type;
  // Only send facts that apply to the selected event, so a hidden field can never
  // carry a stale value into the record.
  const typeScoped = {
    departure_reason: departureType === 'resignation' ? trusteeResignData.departure_reason : '',
    removal_basis: departureType === 'removal' ? trusteeResignData.removal_basis : '',
    removal_authority: departureType === 'removal' ? trusteeResignData.removal_authority : '',
    incapacity_nature: departureType === 'incapacity' ? trusteeResignData.incapacity_nature : '',
    event_evidence:
      departureType === 'death' || departureType === 'incapacity'
        ? trusteeResignData.event_evidence
        : '',
  };
  // No default. 'none' asserted that no successor had been appointed or identified
  // on a record where nobody had said either way; the generator then printed "No
  // successor Trustee has been appointed or identified on this record."
  const successorStatus = trusteeResignData.successor_status || '';
  return {
    ...base,
    departing_trustee_name: trusteeResignData.departing_trustee_name,
    departure_type: departureType,
    effective_date: trusteeResignData.effective_date,
    ...typeScoped,
    remaining_trustees: (trusteeResignData.remaining_trustees || []).filter((t) => t.trim()),
    successor_status: successorStatus,
    // Legacy boolean kept for compatibility with older readers of the payload.
    successor_appointed: successorStatus === 'appointed' || successorStatus === 'accepted',
    successor_name: successorStatus === 'none' ? '' : trusteeResignData.successor_name,
    custody_status: trusteeResignData.custody_status,
    accounting_status: trusteeResignData.accounting_status,
    decision_method: trusteeResignData.decision_method,
    decision_date: trusteeResignData.decision_date,
  };
};

const buildBeneficiaryRequestDenial = (ctx) => {
  const base = buildBaseData(ctx);
  const { denialData } = ctx;
  const reasons = (denialData.denial_reasons || []).filter((r) => r.trim());
  return {
    ...base,
    beneficiary_name: denialData.beneficiary_name,
    request_type: denialData.request_type,
    request_amount: parseNumberOrBlank(denialData.request_amount),
    request_date: denialData.request_date,
    // Spec fields — carried through as given. Empty stays empty: the generator
    // renders a visible stop rather than substituting a plausible default, and
    // a denial must never assert a fact the trustee did not supply.
    request_as_stated: denialData.request_as_stated || "",
    trust_provision_applied: denialData.trust_provision_applied || "",
    information_reviewed: denialData.information_reviewed || "",
    opportunity_to_supplement: denialData.opportunity_to_supplement || "",
    supplement_note: denialData.supplement_note || "",
    denial_reasons: reasons,
    scope_of_denial: denialData.scope_of_denial || "",
    alternative_offered: denialData.alternative_offered || "",
    decision_date: denialData.decision_date || "",
    decision_method: denialData.decision_method || "",
    notice_status: denialData.notice_status || "",
  };
};

const buildHemsDistribution = (ctx) => {
  const base = buildBaseData(ctx);
  const { hemsData } = ctx;
  return {
    ...base,
    beneficiary_name: hemsData.beneficiary_name,
    hems_category: hemsData.hems_category,
    distribution_amount: parseNumberOrBlank(hemsData.distribution_amount),
    specific_purpose: hemsData.specific_purpose,
    supporting_documentation: hemsData.supporting_documentation.filter((d) => d.trim()),
    recurring: hemsData.recurring,
    recurring_frequency: hemsData.recurring_frequency,
  };
};

const buildBeneficiaryDistributionNotice = (ctx) => {
  const base = buildBaseData(ctx);
  const { distributionNoticeData } = ctx;
  return {
    ...base,
    beneficiary_name: distributionNoticeData.beneficiary_name,
    // The amount is TEXT end to end. parseNumberOrBlank turned "$500 per month"
    // and "one-half of the January dividend" into null, so a recorded instalment
    // or formula reached the generator as a missing fact and the notice said the
    // amount was not recorded. The backend reproduces it character for character.
    distribution_amount: distributionNoticeData.distribution_amount,
    distribution_purpose: distributionNoticeData.distribution_purpose,
    distribution_date: distributionNoticeData.distribution_date,
    trustee_name: distributionNoticeData.trustee_name,
  };
};

// Periodic beneficiary notice: a letter (not a resolution). State/window
// context is filled server-side from the trust's state profile; the form
// supplies the trustee name(s) and the notice date.
const buildBeneficiaryPeriodicNotice = (ctx) => {
  const base = buildBaseData(ctx);
  const { formData } = ctx;
  return {
    ...base,
    notice_date: formData?.meeting_date || new Date().toISOString().slice(0, 10),
    trustee_name: (formData?.trustees_present || []).filter((t) => t.trim()).join(', ')
      || base.trustee_name || '',
    trustee_contact: base.trustee_contact || '',
    additional_context: base.additional_context || '',
  };
};

const buildBeneficiaryLoan = (ctx) => {
  const base = buildBaseData(ctx);
  const { beneficiaryLoanData } = ctx;
  return {
    ...base,
    beneficiary_name: beneficiaryLoanData.beneficiary_name,
    loan_amount: parseNumberOrBlank(beneficiaryLoanData.loan_amount),
    interest_rate: beneficiaryLoanData.interest_rate,
    term_months: beneficiaryLoanData.term_months,
    loan_purpose: beneficiaryLoanData.loan_purpose,
    collateral_description: beneficiaryLoanData.collateral_description,
    repayment_terms: beneficiaryLoanData.repayment_terms,
  };
};

const buildTrustAmendment = (ctx) => {
  const base = buildBaseData(ctx);
  const { amendmentData } = ctx;
  return {
    ...base,
    amendment_type: amendmentData.amendment_type,
    article_section: amendmentData.article_section,
    current_provision: amendmentData.current_provision,
    amended_provision: amendmentData.amended_provision,
    effective_date: amendmentData.effective_date,
    reason: amendmentData.reason,
  };
};

const buildPowerOfAttorney = (ctx) => {
  const base = buildBaseData(ctx);
  const { poaData } = ctx;
  return {
    ...base,
    agent_name: poaData.agent_name,
    scope: poaData.scope,
    powers_granted: poaData.powers_granted.filter((p) => p.trim()),
    expiration: poaData.expiration,
    purpose: poaData.purpose,
  };
};

const buildTrustTermination = (ctx) => {
  const base = buildBaseData(ctx);
  const { terminationData } = ctx;
  // Every fact travels as a string. A blank stays blank (never a default): the
  // old generator supplied a reason, a distribution scheme, an accounting
  // deadline and a "None known at this time" obligations statement whenever one
  // of these arrived empty, and the distribution plan is the clause that moves
  // the trust's remaining property.
  const text = (v) => (typeof v === 'string' ? v : v == null ? '' : String(v));
  return {
    ...base,
    termination_reason: text(terminationData.termination_reason),
    termination_date: text(terminationData.termination_date),
    distribution_plan: text(terminationData.distribution_plan),
    final_accounting_date: text(terminationData.final_accounting_date),
    outstanding_obligations: text(terminationData.outstanding_obligations),
  };
};

const buildRealEstatePurchase = (ctx) => {
  const base = buildBaseData(ctx);
  const { realEstatePurchaseData } = ctx;
  return {
    ...base,
    property_address: realEstatePurchaseData.property_address,
    property_type: realEstatePurchaseData.property_type,
    purchase_price: realEstatePurchaseData.purchase_price,
    financing: realEstatePurchaseData.financing,
    purpose: realEstatePurchaseData.purpose,
    inspection_period: realEstatePurchaseData.inspection_period,
  };
};

const buildBusinessInterestAcquisition = (ctx) => {
  const base = buildBaseData(ctx);
  const { businessInterestData } = ctx;
  return {
    ...base,
    entity_name: businessInterestData.entity_name,
    entity_type: businessInterestData.entity_type,
    ownership_percentage: businessInterestData.ownership_percentage,
    purchase_price: businessInterestData.purchase_price,
    purpose: businessInterestData.purpose,
    due_diligence: businessInterestData.due_diligence,
  };
};

const buildRealEstateLease = (ctx) => {
  const base = buildBaseData(ctx);
  const { realEstateLeaseData } = ctx;
  return {
    ...base,
    property_address: realEstateLeaseData.property_address,
    tenant_name: realEstateLeaseData.tenant_name,
    lease_term: realEstateLeaseData.lease_term,
    monthly_rent: realEstateLeaseData.monthly_rent,
    security_deposit: realEstateLeaseData.security_deposit,
    permitted_use: realEstateLeaseData.permitted_use,
  };
};

const buildFiscalYearElection = (ctx) => {
  const base = buildBaseData(ctx);
  const { fiscalYearData } = ctx;
  return {
    ...base,
    fiscal_year_end: fiscalYearData.fiscal_year_end,
    election_type: fiscalYearData.election_type,
    effective_year: fiscalYearData.effective_year,
    reason: fiscalYearData.reason,
  };
};

const buildTaxFilingAuthorization = (ctx) => {
  const base = buildBaseData(ctx);
  const { taxFilingData } = ctx;
  return {
    ...base,
    tax_year: taxFilingData.tax_year,
    preparer_name: taxFilingData.preparer_name,
    returns_to_file: taxFilingData.returns_to_file.filter((r) => r.trim()),
    filing_deadline: taxFilingData.filing_deadline,
    extension_authorized: taxFilingData.extension_authorized,
  };
};

const buildEmergencyRatification = (ctx) => {
  const base = buildBaseData(ctx);
  const { emergencyData } = ctx;
  return {
    ...base,
    action_date: emergencyData.action_date,
    emergency_type: emergencyData.emergency_type,
    actions_taken: emergencyData.actions_taken.filter((a) => a.trim()),
    trustee_acting: emergencyData.trustee_acting,
    cost_incurred: emergencyData.cost_incurred,
    outcome: emergencyData.outcome,
  };
};

const buildConflictOfInterest = (ctx) => {
  const base = buildBaseData(ctx);
  const { conflictData } = ctx;
  return {
    ...base,
    trustee_name: conflictData.trustee_name,
    conflict_type: conflictData.conflict_type,
    description: conflictData.description,
    related_transaction: conflictData.related_transaction,
    disclosure_date: conflictData.disclosure_date,
    waiver_granted: conflictData.waiver_granted,
    conditions: conflictData.conditions,
  };
};

const buildSpendingAuthorization = (ctx) => {
  const base = buildBaseData(ctx);
  const { spendingAuthData } = ctx;
  return {
    ...base,
    expenditure_amount: spendingAuthData.expenditure_amount,
    expenditure_date: spendingAuthData.expenditure_date,
    expenditure_purpose: spendingAuthData.expenditure_purpose,
    expenditure_vendor: spendingAuthData.expenditure_vendor,
    expenditure_source_account: spendingAuthData.expenditure_source_account,
  };
};

const buildGeneralMeeting = (ctx) => {
  const base = buildBaseData(ctx);
  const { resolutions } = ctx;
  return {
    ...base,
    resolutions: resolutions
      .filter((r) => r.title)
      .map((r) => ({
        title: r.title,
        whereas_clauses: r.whereas_clauses.filter((c) => c.trim()),
        resolved_clauses: r.resolved_clauses.filter((c) => c.trim()),
        vote: r.vote,
        effective_date: r.effective_date,
      })),
  };
};

const buildTrusteeDirection = (ctx) => {
  const base = buildBaseData(ctx);
  const { trusteeDirectionData } = ctx;
  return {
    ...base,
    custodian_name: trusteeDirectionData?.custodian_name || '',
    account_or_wallet_id: trusteeDirectionData?.account_or_wallet_id || '',
    storage_location: trusteeDirectionData?.storage_location || '',
    custody_docs_link: trusteeDirectionData?.custody_docs_link || '',
  };
};

/**
 * Dispatch map: templateType → builder function.
 * Template types that share a builder are grouped via arrays of keys.
 */
/**
 * Dispatch map: templateType → builder function.
 * Template types that share a builder are grouped via arrays of keys.
 */
const TEMPLATE_DATA_BUILDERS = {
  initial_trustee_meeting: buildInitialTrusteeMeeting,
  distribution_to_beneficiaries: buildDistributionToBeneficiaries,
  acceptance_of_property: buildPropertyAcceptance,
  bill_of_sale: buildPropertyAcceptance,
  assignment_of_personal_property: buildPropertyAcceptance,
  general_assignment: buildPropertyAcceptance,
  disposition_of_asset: buildDispositionOfAsset,
  appointment_additional_trustee: buildTrusteeAppointment,
  appointment_successor_trustee: buildTrusteeAppointment,
  designation_of_beneficiaries: buildDesignationOfBeneficiaries,
  bank_account_authorization: buildBankAccountAuthorization,
  change_of_situs: buildChangeOfSitus,
  benevolence_approval: buildBenevolenceApproval,
  investment_policy: buildInvestmentPolicy,
  loan_authorization: buildLoanAuthorization,
  insurance_authorization: buildInsuranceAuthorization,
  annual_review: buildAnnualReview,
  quarterly_review: buildQuarterlyReview,
  trustee_compensation: buildTrusteeCompensation,
  trustee_resignation: buildTrusteeResignation,
  beneficiary_request_denial: buildBeneficiaryRequestDenial,
  hems_distribution: buildHemsDistribution,
  beneficiary_distribution_notice: buildBeneficiaryDistributionNotice,
  beneficiary_periodic_notice: buildBeneficiaryPeriodicNotice,
  beneficiary_loan: buildBeneficiaryLoan,
  trust_amendment: buildTrustAmendment,
  power_of_attorney: buildPowerOfAttorney,
  trust_termination: buildTrustTermination,
  real_estate_purchase: buildRealEstatePurchase,
  business_interest_acquisition: buildBusinessInterestAcquisition,
  real_estate_lease: buildRealEstateLease,
  fiscal_year_election: buildFiscalYearElection,
  tax_filing_authorization: buildTaxFilingAuthorization,
  emergency_ratification: buildEmergencyRatification,
  conflict_of_interest: buildConflictOfInterest,
  general_meeting: buildGeneralMeeting,
  spending_authorization: buildSpendingAuthorization,
  evaluate_distribution: (ctx) => {
    const base = buildBaseData(ctx);
    const { evalData } = ctx;
    return {
      ...base,
      beneficiary_name: evalData?.beneficiary_name || '',
      requested_amount: evalData?.requested_amount || '',
      request_purpose: evalData?.request_purpose || '',
      hems_category: evalData?.hems_category || '',
      beneficiary_financial_situation: evalData?.beneficiary_financial_situation || '',
      beneficiary_other_resources: evalData?.beneficiary_other_resources || '',
      past_distributions_note: evalData?.past_distributions_note || '',
    };
  },
  trustee_direction: buildTrusteeDirection,
};

/**
 * Build the template-specific data payload for the given template type.
 * Falls back to the general_meeting builder for unknown types.
 */
export const buildTemplateData = (templateType, ctx) => {
  const builder = TEMPLATE_DATA_BUILDERS[templateType] || buildGeneralMeeting;
  return builder({ ...ctx, templateType });
};