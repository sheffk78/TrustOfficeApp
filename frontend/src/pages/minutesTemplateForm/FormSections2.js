/**
 * Template-specific form sections for MinutesTemplateFormPage (part 2).
 * Batch 1 + Batch 2 template form sections.
 *
 * Each component receives the relevant state slice + setter as props.
 */
import { Label } from '@/components/ui/label';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Plus, Trash2 } from 'lucide-react';
import { formatCurrency, parseCurrencyInput } from './constants';

/* ── Investment Policy ────────────────────────────────────── */
export const InvestmentPolicyFields = ({ data, setData }) => (
  <div className="card-trust corner-mark p-6">
    <h2 className="font-serif text-xl text-navy mb-4 pb-2 border-b border-navy/20">Investment Policy Details</h2>
    <div className="grid lg:grid-cols-1 xl:grid-cols-2 gap-4">
      <div>
        <Label className="label-trust">Policy Action</Label>
        <Select value={data.policy_type} onValueChange={(v) => setData({ ...data, policy_type: v })}>
          <SelectTrigger className="mt-1 h-10"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value="adopt">Adopt New Policy</SelectItem>
            <SelectItem value="amend">Amend Existing Policy</SelectItem>
            <SelectItem value="review">Review & Reaffirm</SelectItem>
          </SelectContent>
        </Select>
      </div>
      <div>
        <Label className="label-trust">Risk Tolerance</Label>
        <Select value={data.risk_tolerance} onValueChange={(v) => setData({ ...data, risk_tolerance: v })}>
          <SelectTrigger className="mt-1 h-10"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value="conservative">Conservative</SelectItem>
            <SelectItem value="moderate">Moderate</SelectItem>
            <SelectItem value="moderately_aggressive">Moderately Aggressive</SelectItem>
            <SelectItem value="aggressive">Aggressive</SelectItem>
          </SelectContent>
        </Select>
      </div>
      <div>
        <Label className="label-trust">Review Frequency</Label>
        <Select value={data.review_frequency} onValueChange={(v) => setData({ ...data, review_frequency: v })}>
          <SelectTrigger className="mt-1 h-10"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value="quarterly">Quarterly</SelectItem>
            <SelectItem value="semi-annually">Semi-Annually</SelectItem>
            <SelectItem value="annually">Annually</SelectItem>
          </SelectContent>
        </Select>
      </div>
    </div>
  </div>
);

/* ── Loan Authorization ────────────────────────────────────── */
export const LoanAuthFields = ({ data, setData }) => {
  const isMaking = data.loan_direction === 'making';
  return (
    <div className="card-trust corner-mark p-6">
      <h2 className="font-serif text-xl text-navy mb-4 pb-2 border-b border-navy/20">Loan Authorization Details</h2>
      <div className="grid lg:grid-cols-1 xl:grid-cols-2 gap-4">
        <div>
          <Label className="label-trust">Loan Direction</Label>
          <Select value={data.loan_direction || undefined} onValueChange={(v) => setData({ ...data, loan_direction: v })}>
            <SelectTrigger className="mt-1 h-10"><SelectValue placeholder="Select direction" /></SelectTrigger>
            <SelectContent>
              <SelectItem value="making">Trust Making Loan</SelectItem>
              <SelectItem value="receiving">Trust Receiving Loan</SelectItem>
            </SelectContent>
          </Select>
        </div>
        <div>
          <Label className="label-trust">{isMaking ? 'Borrower Name' : 'Lender Name'}</Label>
          <Input
            value={isMaking ? data.borrower_name : data.lender_name}
            onChange={(e) => setData({ ...data, [isMaking ? 'borrower_name' : 'lender_name']: e.target.value })}
            className="mt-1 input-trust"
            placeholder="Name"
          />
        </div>
        <div>
          <Label className="label-trust">Loan Amount ($)</Label>
          <Input type="text" inputMode="numeric" value={formatCurrency(data.loan_amount)} onChange={(e) => setData({ ...data, loan_amount: parseCurrencyInput(e.target.value) })} className="mt-1 input-trust" placeholder="$50,000" />
        </div>
        <div>
          <Label className="label-trust">Interest Rate</Label>
          <Input value={data.interest_rate} onChange={(e) => setData({ ...data, interest_rate: e.target.value })} className="mt-1 input-trust" placeholder="AFR or 5%" />
        </div>
        <div>
          <Label className="label-trust">Term (Months)</Label>
          <Input type="number" value={data.term_months} onChange={(e) => setData({ ...data, term_months: e.target.value })} className="mt-1 input-trust" placeholder="e.g., 24" />
        </div>
        <div>
          <Label className="label-trust">Purpose</Label>
          <Input value={data.loan_purpose} onChange={(e) => setData({ ...data, loan_purpose: e.target.value })} className="mt-1 input-trust" placeholder="Home purchase, business capital, etc." />
        </div>
        <div className="md:col-span-2">
          <Label className="label-trust">Collateral Description (if any)</Label>
          <Input value={data.collateral_description} onChange={(e) => setData({ ...data, collateral_description: e.target.value })} className="mt-1 input-trust" placeholder="Real property, securities, etc." />
        </div>
      </div>
    </div>
  );
};

/* ── Insurance Authorization ───────────────────────────────── */
export const InsuranceFields = ({ data, setData }) => (
  <div className="card-trust corner-mark p-6">
    <h2 className="font-serif text-xl text-navy mb-4 pb-2 border-b border-navy/20">Insurance Authorization Details</h2>
    <div className="grid lg:grid-cols-1 xl:grid-cols-2 gap-4">
      <div>
        <Label className="label-trust">Insurance Type</Label>
        <Select value={data.insurance_type} onValueChange={(v) => setData({ ...data, insurance_type: v })}>
          <SelectTrigger className="mt-1 h-10"><SelectValue placeholder="Select type" /></SelectTrigger>
          <SelectContent>
            <SelectItem value="property">Property & Casualty</SelectItem>
            <SelectItem value="liability">Liability</SelectItem>
            <SelectItem value="life">Life Insurance</SelectItem>
            <SelectItem value="health">Health Insurance</SelectItem>
            <SelectItem value="umbrella">Umbrella/Excess</SelectItem>
            <SelectItem value="professional">Professional Liability</SelectItem>
          </SelectContent>
        </Select>
      </div>
      <div>
        <Label className="label-trust">Action</Label>
        <Select value={data.policy_action} onValueChange={(v) => setData({ ...data, policy_action: v })}>
          <SelectTrigger className="mt-1 h-10"><SelectValue placeholder="Select action" /></SelectTrigger>
          <SelectContent>
            <SelectItem value="obtain">Obtain New Policy</SelectItem>
            <SelectItem value="renew">Renew Existing</SelectItem>
            <SelectItem value="modify">Modify Coverage</SelectItem>
            <SelectItem value="cancel">Cancel Policy</SelectItem>
          </SelectContent>
        </Select>
      </div>
      <div>
        <Label className="label-trust">Insurance Company</Label>
        <Input value={data.insurer_name} onChange={(e) => setData({ ...data, insurer_name: e.target.value })} className="mt-1 input-trust" placeholder="Company name" />
      </div>
      <div>
        <Label className="label-trust">Coverage Amount ($)</Label>
        <Input type="text" inputMode="numeric" value={formatCurrency(data.coverage_amount)} onChange={(e) => setData({ ...data, coverage_amount: parseCurrencyInput(e.target.value) })} className="mt-1 input-trust" placeholder="$1,000,000" />
      </div>
      <div>
        <Label className="label-trust">Annual Premium ($)</Label>
        <Input type="text" inputMode="numeric" value={formatCurrency(data.premium_amount)} onChange={(e) => setData({ ...data, premium_amount: parseCurrencyInput(e.target.value) })} className="mt-1 input-trust" placeholder="$5,000" />
      </div>
      <div>
        <Label className="label-trust">Policy Number (if existing)</Label>
        <Input value={data.policy_number} onChange={(e) => setData({ ...data, policy_number: e.target.value })} className="mt-1 input-trust" placeholder="POL-123456" />
      </div>
      <div className="md:col-span-2">
        <Label className="label-trust">Coverage Description</Label>
        <Textarea value={data.coverage_description} onChange={(e) => setData({ ...data, coverage_description: e.target.value })} className="mt-1" rows={2} placeholder="Describe what is covered" />
      </div>
    </div>
  </div>
);

/* ── Annual Review ────────────────────────────────────────── */
export const AnnualReviewFields = ({ data, setData }) => (
  <div className="card-trust corner-mark p-6">
    <h2 className="font-serif text-xl text-navy mb-4 pb-2 border-b border-navy/20">Annual Review Details</h2>
    <div className="grid lg:grid-cols-1 xl:grid-cols-2 gap-4">
      <div>
        <Label className="label-trust">Fiscal Year</Label>
        <Input value={data.fiscal_year} onChange={(e) => setData({ ...data, fiscal_year: e.target.value })} className="mt-1 input-trust" placeholder="2025" />
      </div>
      <div>
        <Label className="label-trust">Investment Return</Label>
        <Input value={data.investment_return} onChange={(e) => setData({ ...data, investment_return: e.target.value })} className="mt-1 input-trust" placeholder="7.5%" />
      </div>
      <div>
        <Label className="label-trust">Total Assets (Year End) ($)</Label>
        <Input type="text" inputMode="numeric" value={formatCurrency(data.total_assets)} onChange={(e) => setData({ ...data, total_assets: parseCurrencyInput(e.target.value) })} className="mt-1 input-trust" placeholder="$1,000,000" />
      </div>
      <div>
        <Label className="label-trust">Total Income ($)</Label>
        <Input type="text" inputMode="numeric" value={formatCurrency(data.total_income)} onChange={(e) => setData({ ...data, total_income: parseCurrencyInput(e.target.value) })} className="mt-1 input-trust" placeholder="$50,000" />
      </div>
      <div>
        <Label className="label-trust">Total Expenses ($)</Label>
        <Input type="text" inputMode="numeric" value={formatCurrency(data.total_expenses)} onChange={(e) => setData({ ...data, total_expenses: parseCurrencyInput(e.target.value) })} className="mt-1 input-trust" placeholder="$10,000" />
      </div>
      <div>
        <Label className="label-trust">Total Distributions ($)</Label>
        <Input type="text" inputMode="numeric" value={formatCurrency(data.total_distributions)} onChange={(e) => setData({ ...data, total_distributions: parseCurrencyInput(e.target.value) })} className="mt-1 input-trust" placeholder="$30,000" />
      </div>
    </div>
  </div>
);

/* ── Quarterly Review ─────────────────────────────────────── */
export const QuarterlyReviewFields = ({ data, setData }) => (
  <div className="card-trust corner-mark p-6">
    <h2 className="font-serif text-xl text-navy mb-4 pb-2 border-b border-navy/20">Quarterly Review Details</h2>
    <div className="grid md:grid-cols-3 gap-4">
      <div>
        <Label className="label-trust">Quarter</Label>
        <Select value={data.quarter} onValueChange={(v) => setData({ ...data, quarter: v })}>
          <SelectTrigger className="mt-1 h-10"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value="Q1">Q1 (Jan-Mar)</SelectItem>
            <SelectItem value="Q2">Q2 (Apr-Jun)</SelectItem>
            <SelectItem value="Q3">Q3 (Jul-Sep)</SelectItem>
            <SelectItem value="Q4">Q4 (Oct-Dec)</SelectItem>
          </SelectContent>
        </Select>
      </div>
      <div>
        <Label className="label-trust">Year</Label>
        <Input value={data.year} onChange={(e) => setData({ ...data, year: e.target.value })} className="mt-1 input-trust" placeholder="2026" />
      </div>
    </div>
    <div className="grid lg:grid-cols-1 xl:grid-cols-2 gap-4 mt-4">
      <div>
        <Label className="label-trust">Beginning Balance ($)</Label>
        <Input type="text" inputMode="numeric" value={formatCurrency(data.beginning_balance)} onChange={(e) => setData({ ...data, beginning_balance: parseCurrencyInput(e.target.value) })} className="mt-1 input-trust" placeholder="$500,000" />
      </div>
      <div>
        <Label className="label-trust">Ending Balance ($)</Label>
        <Input type="text" inputMode="numeric" value={formatCurrency(data.ending_balance)} onChange={(e) => setData({ ...data, ending_balance: parseCurrencyInput(e.target.value) })} className="mt-1 input-trust" placeholder="$510,000" />
      </div>
      <div>
        <Label className="label-trust">Income Received ($)</Label>
        <Input type="text" inputMode="numeric" value={formatCurrency(data.income_received)} onChange={(e) => setData({ ...data, income_received: parseCurrencyInput(e.target.value) })} className="mt-1 input-trust" placeholder="$15,000" />
      </div>
      <div>
        <Label className="label-trust">Distributions Made ($)</Label>
        <Input type="text" inputMode="numeric" value={formatCurrency(data.distributions_made)} onChange={(e) => setData({ ...data, distributions_made: parseCurrencyInput(e.target.value) })} className="mt-1 input-trust" placeholder="$5,000" />
      </div>
    </div>
  </div>
);

/* ── Trustee Compensation ──────────────────────────────────── */
export const TrusteeCompensationFields = ({ data, setData }) => {
  const showName = !data.all_trustees;
  return (
    <div className="card-trust corner-mark p-6">
      <h2 className="font-serif text-xl text-navy mb-4 pb-2 border-b border-navy/20">Trustee Compensation Details</h2>
      <div className="grid lg:grid-cols-1 xl:grid-cols-2 gap-4">
        <div className="md:col-span-2 flex items-center gap-3">
          <Checkbox checked={data.all_trustees} onCheckedChange={(c) => setData({ ...data, all_trustees: c })} id="all-trustees" />
          <Label htmlFor="all-trustees" className="cursor-pointer">Apply to all trustees</Label>
        </div>
        {showName && (
          <div>
            <Label className="label-trust">Trustee Name</Label>
            <Input value={data.trustee_name} onChange={(e) => setData({ ...data, trustee_name: e.target.value })} className="mt-1 input-trust" placeholder="John Smith" />
          </div>
        )}
        <div>
          <Label className="label-trust">Compensation Type</Label>
          <Select value={data.compensation_type} onValueChange={(v) => setData({ ...data, compensation_type: v })}>
            <SelectTrigger className="mt-1 h-10"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="annual">Annual Fee</SelectItem>
              <SelectItem value="hourly">Hourly Rate</SelectItem>
              <SelectItem value="per_meeting">Per Meeting</SelectItem>
              <SelectItem value="percentage">% of Assets</SelectItem>
            </SelectContent>
          </Select>
        </div>
        <div>
          <Label className="label-trust">Amount ($)</Label>
          <Input type="text" inputMode="numeric" value={formatCurrency(data.compensation_amount)} onChange={(e) => setData({ ...data, compensation_amount: parseCurrencyInput(e.target.value) })} className="mt-1 input-trust" placeholder="$5,000" />
        </div>
        <div>
          <Label className="label-trust">Effective Date</Label>
          <Input value={data.effective_date} onChange={(e) => setData({ ...data, effective_date: e.target.value })} className="mt-1 input-trust" placeholder="January 1, 2026" />
        </div>
        <div className="md:col-span-2">
          <Label className="label-trust">Compensation Basis/Justification</Label>
          <Textarea value={data.compensation_basis} onChange={(e) => setData({ ...data, compensation_basis: e.target.value })} className="mt-1" rows={2} placeholder="Based on comparable trustee fees in the region..." />
        </div>
      </div>
    </div>
  );
};

/* ── Trustee Resignation ──────────────────────────────────── */
export const TrusteeResignationFields = ({ data, setData, trusteesPresent }) => {
  const validTrustees = trusteesPresent.filter((t) => t.trim());
  const continuing = validTrustees.filter((t) => t !== data.departing_trustee_name);
  // No default event. Falling back to 'resignation' here made an unanswered
  // question display as an answered one — the select showed "Resignation" and the
  // conditional fields below it (resignation reason) appeared, inviting a fill that
  // turned a death into a resignation. Empty keeps every event-specific branch shut
  // until the member says which event occurred.
  const departureType = data.departure_type || '';
  const set = (patch) => setData({ ...data, ...patch });

  const departOptions = [
    { value: 'resignation', label: 'Resignation — the trustee steps down' },
    { value: 'removal', label: 'Removal — the trustee is removed by the others' },
    { value: 'death', label: 'Death — the trustee has died' },
    { value: 'incapacity', label: 'Incapacity — the trustee can no longer serve' },
  ];

  return (
    <div className="card-trust corner-mark p-6">
      <h2 className="font-serif text-xl text-navy mb-4 pb-2 border-b border-navy/20">Trustee Departure Details</h2>

      <div className="grid lg:grid-cols-1 xl:grid-cols-2 gap-4">
        <div>
          <Label className="label-trust">Departing Trustee Name</Label>
          <Select
            value={data.departing_trustee_name}
            onValueChange={(value) => {
              const next = { ...data, departing_trustee_name: value };
              // Keep the continuing list consistent when the departing trustee changes.
              next.remaining_trustees = validTrustees.filter((t) => t !== value);
              setData(next);
            }}
          >
            <SelectTrigger className="mt-1 input-trust" data-testid="resign-departing-trustee-select">
              <SelectValue placeholder="Select departing trustee..." />
            </SelectTrigger>
            <SelectContent>
              {validTrustees.length > 0 ? (
                validTrustees.map((trustee) => (
                  <SelectItem key={trustee} value={trustee}>{trustee}</SelectItem>
                ))
              ) : (
                <SelectItem value="__none__" disabled>No trustees available</SelectItem>
              )}
            </SelectContent>
          </Select>
        </div>

        <div>
          <Label className="label-trust">What Happened</Label>
          <Select
            value={departureType}
            onValueChange={(v) => {
              const next = { ...data, departure_type: v };
              // Clear facts that only belong to the previous event.
              if (v !== 'removal') { next.removal_basis = ''; next.removal_authority = ''; }
              if (v !== 'incapacity') { next.incapacity_nature = ''; }
              if (v !== 'resignation') { next.departure_reason = ''; }
              setData(next);
            }}
          >
            <SelectTrigger className="mt-1 h-10" data-testid="resign-departure-type">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {departOptions.map((o) => (
                <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>

        <div>
          <Label className="label-trust">
            {departureType === 'death' ? 'Date of Death' : 'Effective Date'}
          </Label>
          <Input
            value={data.effective_date}
            onChange={(e) => set({ effective_date: e.target.value })}
            className="mt-1 input-trust"
            placeholder="March 1, 2026"
            data-testid="resign-effective-date"
          />
          <p className="text-xs text-navy/60 mt-1">
            The date the trustee stopped — or will stop — acting.
          </p>
        </div>

        {departureType === 'resignation' && (
          <div>
            <Label className="label-trust">Reason Given (optional)</Label>
            <Input
              value={data.departure_reason}
              onChange={(e) => set({ departure_reason: e.target.value })}
              className="mt-1 input-trust"
              placeholder="Personal reasons, relocation, etc."
            />
            <p className="text-xs text-navy/60 mt-1">
              Recorded as what the trustee said, not as a finding.
            </p>
          </div>
        )}

        {departureType === 'removal' && (
          <>
            <div className="xl:col-span-2">
              <Label className="label-trust">Basis for Removal</Label>
              <Textarea
                value={data.removal_basis || ''}
                onChange={(e) => set({ removal_basis: e.target.value })}
                className="mt-1 input-trust"
                rows={2}
                placeholder="e.g. Failure to provide an accounting for 2025"
                data-testid="resign-removal-basis"
              />
              <p className="text-xs text-navy/60 mt-1">
                Required. A removal record with no stated basis cannot be written.
              </p>
            </div>
            <div className="xl:col-span-2">
              <Label className="label-trust">Authority Relied On (optional)</Label>
              <Input
                value={data.removal_authority || ''}
                onChange={(e) => set({ removal_authority: e.target.value })}
                className="mt-1 input-trust"
                placeholder="e.g. Article 7.3 of the trust instrument, or state statute"
              />
            </div>
          </>
        )}

        {departureType === 'incapacity' && (
          <>
            <div>
              <Label className="label-trust">How Long Is It Expected to Last?</Label>
              <Select
                value={data.incapacity_nature || 'undetermined'}
                onValueChange={(v) => set({ incapacity_nature: v })}
              >
                <SelectTrigger className="mt-1 h-10" data-testid="resign-incapacity-nature">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="temporary">Temporary — authority is suspended, office not vacant</SelectItem>
                  <SelectItem value="permanent">Permanent — the office has ended</SelectItem>
                  <SelectItem value="undetermined">Not determined yet</SelectItem>
                </SelectContent>
              </Select>
              <p className="text-xs text-navy/60 mt-1">
                A temporary incapacity suspends authority; it does not end the office.
              </p>
            </div>
            <div>
              <Label className="label-trust">Basis for the Determination (optional)</Label>
              <Input
                value={data.event_evidence || ''}
                onChange={(e) => set({ event_evidence: e.target.value })}
                className="mt-1 input-trust"
                placeholder="e.g. Two physicians' letters dated Feb 20, 2026"
              />
            </div>
          </>
        )}

        {departureType === 'death' && (
          <div className="xl:col-span-2">
            <Label className="label-trust">Evidence on Record (optional)</Label>
            <Input
              value={data.event_evidence || ''}
              onChange={(e) => set({ event_evidence: e.target.value })}
              className="mt-1 input-trust"
              placeholder="e.g. Certified death certificate on file"
            />
          </div>
        )}

        <div className="xl:col-span-2">
          <Label className="label-trust">Successor Trustee</Label>
          <Select
            value={data.successor_status || ''}
            onValueChange={(v) => setData({ ...data, successor_status: v, successor_appointed: v === 'appointed' || v === 'accepted' })}
          >
            <SelectTrigger className="mt-1 h-10" data-testid="resign-successor-status">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="none">No successor — none appointed or identified yet</SelectItem>
              <SelectItem value="identified">Identified — named, but not yet appointed</SelectItem>
              <SelectItem value="appointed">Appointed — decision made, acceptance not yet recorded</SelectItem>
              <SelectItem value="accepted">Appointed and accepted</SelectItem>
            </SelectContent>
          </Select>
        </div>

        {['identified', 'appointed', 'accepted'].includes(data.successor_status) && (
          <div className="xl:col-span-2">
            <Label className="label-trust">Successor Name</Label>
            <Input
              value={data.successor_name || ''}
              onChange={(e) => set({ successor_name: e.target.value })}
              className="mt-1 input-trust"
              placeholder="Jane Doe"
              data-testid="resign-successor-name"
            />
            <p className="text-xs text-navy/60 mt-1">
              Required whenever a successor is recorded. The record will not claim the
              successor accepted unless you say so.
            </p>
          </div>
        )}

        <div className="xl:col-span-2">
          <Label className="label-trust">Trust Property and Records</Label>
          <Select
            value={data.custody_status || ''}
            onValueChange={(v) => set({ custody_status: v })}
          >
            <SelectTrigger className="mt-1 h-10" data-testid="resign-custody-status">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="transferred">Handed over to the continuing trustee</SelectItem>
              <SelectItem value="partial">Some items still with the departing trustee</SelectItem>
              <SelectItem value="none_held">The departing trustee held none</SelectItem>
              <SelectItem value="unknown">Not determined yet</SelectItem>
            </SelectContent>
          </Select>
        </div>

        <div className="xl:col-span-2">
          <Label className="label-trust">Accounting for Their Period of Service</Label>
          <Select
            value={data.accounting_status || ''}
            onValueChange={(v) => set({ accounting_status: v })}
          >
            <SelectTrigger className="mt-1 h-10" data-testid="resign-accounting-status">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="complete_accepted">Provided and accepted</SelectItem>
              <SelectItem value="complete_not_accepted">Provided, not yet accepted</SelectItem>
              <SelectItem value="outstanding">Still outstanding</SelectItem>
            </SelectContent>
          </Select>
          <p className="text-xs text-navy/60 mt-1">
            Leaving office does not settle this. The record will show it as unfinished
            business if it is still outstanding.
          </p>
        </div>

        <div className="xl:col-span-2">
          <Label className="label-trust">How Was This Decided?</Label>
          <Select
            value={data.decision_method || ''}
            onValueChange={(v) => set({ decision_method: v })}
          >
            <SelectTrigger className="mt-1 h-10" data-testid="resign-decision-method">
              <SelectValue placeholder="Select how it was decided" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="written_consent">Unanimous written consent</SelectItem>
              <SelectItem value="meeting">At a meeting of the trustees</SelectItem>
              <SelectItem value="sole_trustee">By the sole remaining trustee</SelectItem>
              <SelectItem value="external_determination">Determined outside the trustees (e.g. death, incapacity)</SelectItem>
            </SelectContent>
          </Select>
          <p className="text-xs text-navy/60 mt-1">
            The record states only the method you choose. An unanswered question is not
            the same as a unanimous decision.
          </p>
        </div>

        <div>
          <Label className="label-trust">Date Decided (optional)</Label>
          <Input
            value={data.decision_date || ''}
            onChange={(e) => set({ decision_date: e.target.value })}
            className="mt-1 input-trust"
            placeholder="February 15, 2026"
          />
        </div>

        <div className="xl:col-span-2">
          <Label className="label-trust">Trustees Continuing to Serve</Label>
          {continuing.length > 0 ? (
            <p className="text-sm text-navy/80 mt-2">
              {continuing.join(', ')} — recorded automatically as continuing.
            </p>
          ) : (
            <p className="text-sm text-navy/80 mt-2">
              No other trustee is on record. This will be recorded as a vacancy.
            </p>
          )}
        </div>
      </div>
    </div>
  );
};

export const DenialFields = ({ data, setData, onAddItem, onRemoveItem, onItemChange }) => {
  const updateReason = (idx, value) => {
    const newReasons = [...data.denial_reasons];
    newReasons[idx] = value;
    setData({ ...data, denial_reasons: newReasons });
  };
  const addReason = () => setData({ ...data, denial_reasons: [...data.denial_reasons, ''] });
  const removeReason = (idx) => setData({ ...data, denial_reasons: data.denial_reasons.filter((_, i) => i !== idx) });

  // A denial is the record most likely to be read adversarially. Show the
  // trustee — before they generate — exactly which facts are still missing,
  // rather than letting the API reject them unexplained.
  const missing = [];
  if (!data.beneficiary_name.trim()) missing.push('who made the request');
  if (!data.request_as_stated.trim()) missing.push('the request in their own words');
  if (!data.trust_provision_applied.trim()) missing.push('the trust provision applied');
  if (!data.information_reviewed.trim()) missing.push('what information was relied on');
  if (!data.denial_reasons.some((r) => r.trim())) missing.push('the grounds for denial');
  if (!data.decision_date) missing.push('the decision date');
  if (!data.notice_status) missing.push('notice status');

  return (
    <div className="space-y-6">
      <div className="card-trust corner-mark p-6">
        <h2 className="font-serif text-xl text-navy mb-4 pb-2 border-b border-navy/20">The Request</h2>
        <div className="grid lg:grid-cols-1 xl:grid-cols-2 gap-4">
          <div>
            <Label className="label-trust">Who Made The Request</Label>
            <Input value={data.beneficiary_name} onChange={(e) => setData({ ...data, beneficiary_name: e.target.value })} className="mt-1 input-trust" placeholder="John Smith Jr." />
          </div>
          <div>
            <Label className="label-trust">Request Type</Label>
            <Select value={data.request_type} onValueChange={(v) => setData({ ...data, request_type: v })}>
              <SelectTrigger className="mt-1 h-10"><SelectValue placeholder="Select" /></SelectTrigger>
              <SelectContent>
                <SelectItem value="distribution">Distribution Request</SelectItem>
                <SelectItem value="loan">Loan Request</SelectItem>
                <SelectItem value="early_distribution">Early Distribution</SelectItem>
                <SelectItem value="special_request">Special Request</SelectItem>
                <SelectItem value="other">Other</SelectItem>
              </SelectContent>
            </Select>
          </div>
          <div>
            <Label className="label-trust">Amount Requested ($)</Label>
            <Input type="text" inputMode="numeric" value={formatCurrency(data.request_amount)} onChange={(e) => setData({ ...data, request_amount: parseCurrencyInput(e.target.value) })} className="mt-1 input-trust" placeholder="$25,000" />
          </div>
          <div>
            <Label className="label-trust">Date The Request Was Received</Label>
            <Input type="date" value={data.request_date} onChange={(e) => setData({ ...data, request_date: e.target.value })} className="mt-1 input-trust" />
          </div>
        </div>
        <div className="mt-4">
          <Label className="label-trust">What They Asked For, In Their Own Words</Label>
          <Textarea
            value={data.request_as_stated}
            onChange={(e) => setData({ ...data, request_as_stated: e.target.value })}
            className="mt-1"
            rows={4}
            placeholder={'Quote the beneficiary. e.g., "I need $40,000 to cover the spring semester at BYU plus rent through May."'}
          />
          <p className="text-xs text-muted-foreground mt-1">
            Quote them. A paraphrase is how a denial ends up answering something they never asked.
          </p>
        </div>
      </div>

      <div className="card-trust corner-mark p-6">
        <h2 className="font-serif text-xl text-navy mb-4 pb-2 border-b border-navy/20">What The Decision Rests On</h2>
        <div>
          <Label className="label-trust">The Trust Provision Applied, And How It Applies</Label>
          <Textarea
            value={data.trust_provision_applied}
            onChange={(e) => setData({ ...data, trust_provision_applied: e.target.value })}
            className="mt-1"
            rows={4}
            placeholder={'e.g., "Article 5.2 limits distributions to health, education, maintenance and support. The request is for a vehicle purchase, which is not within those categories."'}
          />
          <p className="text-xs text-muted-foreground mt-1">
            Name the section and say why it governs this request. A denial that names no standard is an assertion of authority with nothing behind it.
          </p>
        </div>
        <div className="mt-4">
          <Label className="label-trust">What Information Was Relied On</Label>
          <Textarea
            value={data.information_reviewed}
            onChange={(e) => setData({ ...data, information_reviewed: e.target.value })}
            className="mt-1"
            rows={3}
            placeholder={"e.g., \"The beneficiary's written request dated Feb 15, the trust account statement through Feb 28, and the trustee's correspondence with the beneficiary of Feb 20.\""}
          />
          <p className="text-xs text-muted-foreground mt-1">
            This replaces a claim that the trustees "carefully reviewed" the request with what they actually reviewed.
          </p>
        </div>
        <div className="grid lg:grid-cols-1 xl:grid-cols-2 gap-4 mt-4">
          <div>
            <Label className="label-trust">Was The Beneficiary Given A Chance To Supply More Information</Label>
            <Select value={data.opportunity_to_supplement} onValueChange={(v) => setData({ ...data, opportunity_to_supplement: v })}>
              <SelectTrigger className="mt-1 h-10"><SelectValue placeholder="Select" /></SelectTrigger>
              <SelectContent>
                <SelectItem value="yes — the beneficiary was asked and given an opportunity to respond">Yes — asked and given an opportunity</SelectItem>
                <SelectItem value="no — the record does not show the beneficiary was asked">No — not shown to have been asked</SelectItem>
              </SelectContent>
            </Select>
          </div>
          <div>
            <Label className="label-trust">What Was Asked For, And What Came Back</Label>
            <Input value={data.supplement_note} onChange={(e) => setData({ ...data, supplement_note: e.target.value })} className="mt-1 input-trust" placeholder="e.g., Asked for tuition invoice Feb 20; none provided" />
          </div>
        </div>
      </div>

      <div className="card-trust corner-mark p-6">
        <div className="flex items-center justify-between mb-2 pb-2 border-b border-navy/20">
          <h2 className="font-serif text-xl text-navy">Grounds For Denial</h2>
          <Button type="button" variant="ghost" size="sm" onClick={addReason}>
            <Plus className="w-4 h-4 mr-1" /> Add Ground
          </Button>
        </div>
        <p className="text-xs text-muted-foreground mb-3">
          In your own words. The record will not generate without grounds, and will never invent one.
        </p>
        <div className="space-y-2">
          {data.denial_reasons.map((reason, idx) => (
            <div key={idx} className="flex gap-2">
              <Input value={reason} onChange={(e) => updateReason(idx, e.target.value)} className="input-trust" placeholder="Ground for denial" />
              {data.denial_reasons.length > 1 && (
                <Button type="button" variant="ghost" size="icon" onClick={() => removeReason(idx)}>
                  <Trash2 className="w-4 h-4 text-red-500" />
                </Button>
              )}
            </div>
          ))}
        </div>
        <div className="mt-4">
          <Label className="label-trust">What Exactly Is Being Denied</Label>
          <Select value={data.scope_of_denial} onValueChange={(v) => setData({ ...data, scope_of_denial: v })}>
            <SelectTrigger className="mt-1 h-10"><SelectValue placeholder="Select" /></SelectTrigger>
            <SelectContent>
              <SelectItem value="entire_request">The entire request</SelectItem>
              <SelectItem value="amount_only">The amount only — the underlying need is not determined</SelectItem>
              <SelectItem value="part_with_alternative">Part of it — an alternative is offered below</SelectItem>
            </SelectContent>
          </Select>
          <p className="text-xs text-muted-foreground mt-1">
            Unstated, the record reads as a refusal of everything asked.
          </p>
        </div>
        <div className="mt-4">
          <Label className="label-trust">Any Alternative Offered (optional)</Label>
          <Textarea value={data.alternative_offered} onChange={(e) => setData({ ...data, alternative_offered: e.target.value })} className="mt-1" rows={2} placeholder="e.g., A $15,000 distribution toward tuition only, on receipt of an invoice" />
        </div>
      </div>

      <div className="card-trust corner-mark p-6">
        <h2 className="font-serif text-xl text-navy mb-4 pb-2 border-b border-navy/20">Decision &amp; Notice</h2>
        <div className="grid lg:grid-cols-1 xl:grid-cols-2 gap-4">
          <div>
            <Label className="label-trust">Date Of The Decision</Label>
            <Input type="date" value={data.decision_date} onChange={(e) => setData({ ...data, decision_date: e.target.value })} className="mt-1 input-trust" />
          </div>
          <div>
            <Label className="label-trust">How The Decision Was Made</Label>
            <Select value={data.decision_method} onValueChange={(v) => setData({ ...data, decision_method: v })}>
              <SelectTrigger className="mt-1 h-10"><SelectValue placeholder="Select" /></SelectTrigger>
              <SelectContent>
                <SelectItem value="unanimous_written_consent">Unanimous written consent</SelectItem>
                <SelectItem value="majority_vote_at_meeting">Majority vote at a meeting</SelectItem>
                <SelectItem value="unanimous_vote_at_meeting">Unanimous vote at a meeting</SelectItem>
                <SelectItem value="sole_trustee">Sole trustee</SelectItem>
              </SelectContent>
            </Select>
            <p className="text-xs text-muted-foreground mt-1">Left blank, the record says nothing about how it was decided.</p>
          </div>
        </div>
        <div className="mt-4">
          <Label className="label-trust">Notice To The Beneficiary</Label>
          <Select value={data.notice_status} onValueChange={(v) => setData({ ...data, notice_status: v })}>
            <SelectTrigger className="mt-1 h-10"><SelectValue placeholder="Select" /></SelectTrigger>
            <SelectContent>
              <SelectItem value="notice given — date recorded in the record">Notice given</SelectItem>
              <SelectItem value="notice prepared, not yet given">Prepared, not yet given</SelectItem>
              <SelectItem value="not yet prepared">Not yet prepared</SelectItem>
            </SelectContent>
          </Select>
        </div>
      </div>

      {missing.length > 0 && (
        <div className="rounded p-3 text-sm bg-amber-50 text-amber-900">
          This record cannot be generated yet. Still needed: {missing.join('; ')}.
        </div>
      )}
    </div>
  );
};

/* ── HEMS Distribution ─────────────────────────────────────── */
export const HemsFields = ({ data, setData }) => (
  <div className="card-trust corner-mark p-6">
    <h2 className="font-serif text-xl text-navy mb-4 pb-2 border-b border-navy/20">HEMS Distribution Details</h2>
    <div className="grid lg:grid-cols-1 xl:grid-cols-2 gap-4">
      <div>
        <Label className="label-trust">Beneficiary Name</Label>
        <Input value={data.beneficiary_name} onChange={(e) => setData({ ...data, beneficiary_name: e.target.value })} className="mt-1 input-trust" placeholder="John Smith Jr." />
      </div>
      <div>
        <Label className="label-trust">HEMS Category</Label>
        <Select value={data.hems_category || undefined} onValueChange={(v) => setData({ ...data, hems_category: v })}>
          <SelectTrigger className="mt-1 h-10"><SelectValue placeholder="Select the prong that applies" /></SelectTrigger>
          <SelectContent>
            <SelectItem value="health">Health (Medical)</SelectItem>
            <SelectItem value="education">Education</SelectItem>
            <SelectItem value="maintenance">Maintenance</SelectItem>
            <SelectItem value="support">Support</SelectItem>
          </SelectContent>
        </Select>
      </div>
      <div>
        <Label className="label-trust">Distribution Amount ($)</Label>
        <Input type="text" inputMode="numeric" value={formatCurrency(data.distribution_amount)} onChange={(e) => setData({ ...data, distribution_amount: parseCurrencyInput(e.target.value) })} className="mt-1 input-trust" placeholder="$10,000" />
      </div>
      <div>
        <Label className="label-trust">Recurring Distribution</Label>
        <Select
          value={data.recurring === true ? 'yes' : data.recurring === false ? 'no' : undefined}
          onValueChange={(v) => setData({ ...data, recurring: v === 'yes' })}
        >
          <SelectTrigger className="mt-1 h-10"><SelectValue placeholder="Select one" /></SelectTrigger>
          <SelectContent>
            <SelectItem value="yes">Yes, this distribution repeats</SelectItem>
            <SelectItem value="no">No, one-time distribution</SelectItem>
          </SelectContent>
        </Select>
      </div>
      {data.recurring && (
        <div>
          <Label className="label-trust">Frequency</Label>
          <Select value={data.recurring_frequency || undefined} onValueChange={(v) => setData({ ...data, recurring_frequency: v })}>
            <SelectTrigger className="mt-1 h-10"><SelectValue placeholder="Select frequency" /></SelectTrigger>
            <SelectContent>
              <SelectItem value="monthly">Monthly</SelectItem>
              <SelectItem value="quarterly">Quarterly</SelectItem>
              <SelectItem value="semi-annually">Semi-Annually</SelectItem>
              <SelectItem value="annually">Annually</SelectItem>
            </SelectContent>
          </Select>
        </div>
      )}
      <div className="md:col-span-2">
        <Label className="label-trust">Specific Purpose</Label>
        <Textarea value={data.specific_purpose} onChange={(e) => setData({ ...data, specific_purpose: e.target.value })} className="mt-1" rows={2} placeholder="Describe the specific HEMS need" />
      </div>
    </div>
  </div>
);

/* ── Beneficiary Distribution Notice ──────────────────────── */
export const DistributionNoticeFields = ({ data, setData }) => (
  <div className="card-trust corner-mark p-6">
    <h2 className="font-serif text-xl text-navy mb-4 pb-2 border-b border-navy/20">Distribution Notice Details</h2>
    <div className="grid lg:grid-cols-1 xl:grid-cols-2 gap-4">
      <div>
        <Label className="label-trust">Beneficiary Name</Label>
        <Input value={data.beneficiary_name} onChange={(e) => setData({ ...data, beneficiary_name: e.target.value })} className="mt-1 input-trust" placeholder="John Smith Jr." />
      </div>
      <div>
        <Label className="label-trust">Distribution Amount ($)</Label>
        <Input type="text" inputMode="numeric" value={formatCurrency(data.distribution_amount)} onChange={(e) => setData({ ...data, distribution_amount: parseCurrencyInput(e.target.value) })} className="mt-1 input-trust" placeholder="$15,000" />
      </div>
      <div>
        <Label className="label-trust">Distribution Date</Label>
        <Input value={data.distribution_date} onChange={(e) => setData({ ...data, distribution_date: e.target.value })} className="mt-1 input-trust" placeholder="February 15, 2026" />
      </div>
      <div>
        <Label className="label-trust">Trustee Name</Label>
        <Input value={data.trustee_name} onChange={(e) => setData({ ...data, trustee_name: e.target.value })} className="mt-1 input-trust" placeholder="Your name" />
      </div>
      <div className="md:col-span-2">
        <Label className="label-trust">Distribution Purpose</Label>
        <Textarea value={data.distribution_purpose} onChange={(e) => setData({ ...data, distribution_purpose: e.target.value })} className="mt-1" rows={2} placeholder="Education expenses for fall semester tuition" />
      </div>
    </div>
  </div>
);

/* ── Beneficiary Loan ─────────────────────────────────────── */
export const BeneficiaryLoanFields = ({ data, setData }) => (
  <div className="card-trust corner-mark p-6">
    <h2 className="font-serif text-xl text-navy mb-4 pb-2 border-b border-navy/20">Beneficiary Loan Details</h2>
    <div className="grid lg:grid-cols-1 xl:grid-cols-2 gap-4">
      <div>
        <Label className="label-trust">Beneficiary Name</Label>
        <Input value={data.beneficiary_name} onChange={(e) => setData({ ...data, beneficiary_name: e.target.value })} className="mt-1 input-trust" placeholder="John Smith Jr." />
      </div>
      <div>
        <Label className="label-trust">Loan Amount ($)</Label>
        <Input type="text" inputMode="numeric" value={formatCurrency(data.loan_amount)} onChange={(e) => setData({ ...data, loan_amount: parseCurrencyInput(e.target.value) })} className="mt-1 input-trust" placeholder="$50,000" />
      </div>
      <div>
        <Label className="label-trust">Interest Rate</Label>
        <Input value={data.interest_rate} onChange={(e) => setData({ ...data, interest_rate: e.target.value })} className="mt-1 input-trust" placeholder="AFR or 5%" />
      </div>
      <div>
        <Label className="label-trust">Term (Months)</Label>
        <Input type="number" value={data.term_months} onChange={(e) => setData({ ...data, term_months: e.target.value })} className="mt-1 input-trust" placeholder="e.g., 24" />
      </div>
      <div>
        <Label className="label-trust">Repayment Terms</Label>
        <Select value={data.repayment_terms || undefined} onValueChange={(v) => setData({ ...data, repayment_terms: v })}>
          <SelectTrigger className="mt-1 h-10"><SelectValue placeholder="Select a schedule" /></SelectTrigger>
          <SelectContent>
            <SelectItem value="monthly installments">Monthly Installments</SelectItem>
            <SelectItem value="quarterly installments">Quarterly Installments</SelectItem>
            <SelectItem value="annual installments">Annual Installments</SelectItem>
            <SelectItem value="balloon payment">Balloon at Maturity</SelectItem>
            <SelectItem value="interest only">Interest Only</SelectItem>
          </SelectContent>
        </Select>
      </div>
      <div>
        <Label className="label-trust">Purpose</Label>
        <Input value={data.loan_purpose} onChange={(e) => setData({ ...data, loan_purpose: e.target.value })} className="mt-1 input-trust" placeholder="Home purchase, education, etc." />
      </div>
      <div className="md:col-span-2">
        <Label className="label-trust">Collateral (if any)</Label>
        <Input value={data.collateral_description} onChange={(e) => setData({ ...data, collateral_description: e.target.value })} className="mt-1 input-trust" placeholder="Real property, vehicle, etc." />
      </div>
    </div>
  </div>
);

/* ── Trustee Direction — Crypto Custody ─────────────────── */
export const TrusteeDirectionFields = ({ data, setData }) => (
  <div className="card-trust corner-mark p-6">
    <h2 className="font-serif text-xl text-navy mb-4 pb-2 border-b border-navy/20">Crypto Custody Direction</h2>
    <p className="text-sm text-muted-foreground mb-4">
      Document the trustees' direction regarding custody and storage of digital assets. This records the approved arrangement without storing sensitive credentials.
    </p>
    <div className="grid lg:grid-cols-1 xl:grid-cols-2 gap-4">
      <div>
        <Label className="label-trust">Custodian / Exchange Name</Label>
        <Input value={data.custodian_name || ''} onChange={(e) => setData({ ...data, custodian_name: e.target.value })} className="mt-1 input-trust" placeholder="e.g., Coinbase, Fidelity Digital Assets" />
      </div>
      <div>
        <Label className="label-trust">Account or Wallet Identifier</Label>
        <Input value={data.account_or_wallet_id || ''} onChange={(e) => setData({ ...data, account_or_wallet_id: e.target.value })} className="mt-1 input-trust" placeholder="e.g., ending in ...4a2f" />
        <p className="text-xs text-error mt-1">Never paste private keys or seed phrases</p>
      </div>
      <div>
        <Label className="label-trust">Storage Location</Label>
        <Input value={data.storage_location || ''} onChange={(e) => setData({ ...data, storage_location: e.target.value })} className="mt-1 input-trust" placeholder="e.g., cold wallet, exchange custody" />
      </div>
      <div>
        <Label className="label-trust">Link to Custody Documentation</Label>
        <Input value={data.custody_docs_link || ''} onChange={(e) => setData({ ...data, custody_docs_link: e.target.value })} className="mt-1 input-trust" placeholder="https://..." />
      </div>
    </div>
  </div>
);
