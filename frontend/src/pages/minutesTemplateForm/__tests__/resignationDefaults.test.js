/**
 * resignationDefaults.test.js — an untouched departure form must not record facts.
 *
 * Defect (found 2027-01-01, same class as the appointment default fixed 2026-12-31):
 * the trustee-resignation form pre-selected the answers to four questions nobody was
 * asked, and each one rendered as a finding in a signed record:
 *
 *   departure_type:   'resignation' -> a death, a removal and an incapacity all
 *                                     rendered "Resolution: Resignation of Trustee".
 *                                     This is the worst of the four: it names the
 *                                     wrong event AND the wrong actor.
 *   successor_status: 'none'        -> "No successor Trustee has been appointed or
 *                                     identified on this record."
 *   custody_status:   'unknown'     -> "What Trust property ... has not been determined."
 *   accounting_status:'outstanding' -> "The accounting for that period is recorded as
 *                                     outstanding."
 *
 * Every sentence above is a finding. None was recorded. The 422 completeness gate
 * could not catch any of them, because a pre-selected value makes the field look
 * answered — which is exactly why a default here is worse than an empty field.
 *
 * Contract: the form starts empty on all four, the builder passes the blank through
 * as '' (never coerced to a "reasonable" default), and an explicit choice by the
 * member still travels intact.
 */
import { buildTemplateData } from '../templateDataBuilders';

const formData = {
  trust_id: 't1',
  meeting_date: '2027-01-05',
  trustees_present: ['Alice Wong', 'Bob Smith'],
};
const trustEntity = { name: 'The Wong Family Trust' };
const emptySlice = () => ({});

const build = (resignData) =>
  buildTemplateData('trustee_resignation', {
    formData,
    trustEntity,
    trusteeResignData: resignData,
  });

describe('an untouched trustee resignation records no event', () => {
  it('test_departure_type_has_no_default', () => {
    const data = build({});
    // '' or undefined both mean "not recorded"; what matters is that it is falsy
    // (so the backend names it as a missing fact) and never the answer.
    expect(data.departure_type).toBeFalsy();
    expect(data.departure_type).not.toBe('resignation');
  });

  it('test_departure_type_default_never_renders_as_resignation', () => {
    // The whole point: silence must not be readable as "the trustee resigned".
    const data = build({ departing_trustee_name: 'Dana Reis', effective_date: '2027-02-01' });
    expect(data.departure_type).not.toBe('resignation');
  });
});

describe('an untouched resignation records no successor finding', () => {
  it('test_successor_status_has_no_default', () => {
    const data = build({});
    expect(data.successor_status).toBeFalsy();
    expect(data.successor_status).not.toBe('none');
  });

  it('test_successor_appointed_false_is_not_a_none_finding', () => {
    // Legacy boolean alone must not be read as "no successor was identified".
    const data = build({ successor_appointed: false });
    expect(data.successor_status).not.toBe('none');
  });
});

describe('an untouched resignation records no custody or accounting finding', () => {
  it('test_custody_status_has_no_default', () => {
    const data = build({});
    expect(data.custody_status).toBeFalsy();
    expect(data.custody_status).not.toBe('unknown');
  });

  it('test_accounting_status_has_no_default', () => {
    const data = build({});
    expect(data.accounting_status).toBeFalsy();
    expect(data.accounting_status).not.toBe('outstanding');
  });
});

describe('a member who does answer is recorded exactly', () => {
  it('test_explicit_choices_survive_the_builder', () => {
    const data = build({
      departing_trustee_name: 'Dana Reis',
      departure_type: 'death',
      effective_date: '2027-02-01',
      successor_status: 'none',
      custody_status: 'transferred',
      accounting_status: 'outstanding',
    });
    expect(data.departure_type).toBe('death');
    expect(data.successor_status).toBe('none');
    expect(data.custody_status).toBe('transferred');
    expect(data.accounting_status).toBe('outstanding');
  });
});
