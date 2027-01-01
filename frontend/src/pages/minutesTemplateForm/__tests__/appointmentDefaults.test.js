/**
 * appointmentDefaults.test.js — an unanswered question is not an answer.
 *
 * Defect closed 2027-01-01 (minutes templates lane). The trustee appointment form
 * pre-selected two answers nobody chose:
 *   departing_reason: 'resigned'  — so an appointment following a death, a removal
 *                                   or an incapacity was recorded as the departing
 *                                   trustee's own voluntary resignation.
 *   signature_requirement: 'any_one' — the generator then wrote "Any one Trustee may
 *                                   sign individually for all transactions without
 *                                   limit", granting unlimited sole signature
 *                                   authority to the new trustee by default.
 *
 * The defaults are now empty. This test pins that the empty values travel through
 * the builder as empty rather than being replaced by a fabricated answer, and that
 * a recorded value is passed through untouched.
 */
import { buildTemplateData } from '../templateDataBuilders';

const formData = {
  trust_id: 't1',
  meeting_date: '2027-01-01',
  trustees_present: ['Alice Wong', 'Bob Smith'],
};
const trustEntity = { name: 'The Wong Family Trust' };

const slices = (trusteeData) => ({
  formData,
  trustEntity,
  trusteeData,
});

describe('appointment_successor_trustee — no fabricated defaults', () => {
  it('does not invent a departure reason when none was selected', () => {
    const out = buildTemplateData(
      'appointment_successor_trustee',
      slices({
        new_trustee_name: 'Priya Raman',
        departing_trustee_name: 'Dana Reis',
        departing_reason: '',
        signature_requirement: '',
        effective_date: '2027-02-01',
      })
    );
    expect(out.departing_reason).not.toBe('resigned');
    expect(out.departing_reason || '').toBe('');
  });

  it('does not invent a signature requirement when none was selected', () => {
    const out = buildTemplateData(
      'appointment_successor_trustee',
      slices({
        new_trustee_name: 'Priya Raman',
        departing_trustee_name: 'Dana Reis',
        departing_reason: 'died',
        signature_requirement: '',
        effective_date: '2027-02-01',
      })
    );
    expect(out.signature_requirement).not.toBe('any_one');
    expect(out.signature_requirement || '').toBe('');
  });

  it('passes a recorded departure reason through unchanged', () => {
    const out = buildTemplateData(
      'appointment_successor_trustee',
      slices({
        new_trustee_name: 'Priya Raman',
        departing_trustee_name: 'Dana Reis',
        departing_reason: 'died',
        signature_requirement: 'any_two',
        effective_date: '2027-02-01',
      })
    );
    expect(out.departing_reason).toBe('died');
    expect(out.signature_requirement).toBe('any_two');
  });
});
