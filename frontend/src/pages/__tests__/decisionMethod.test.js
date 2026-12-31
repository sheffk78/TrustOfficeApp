/**
 * decision_method derivation — regression for defects M1/M2 (Sonnet review,
 * 2026-12-30).
 *
 * M1: the minutes form defaulted `meeting_type` to 'unanimous_written_consent',
 *     so a trustee who never touched the dropdown got a document asserting that
 *     every trustee signed a unanimous written consent. That default is now ''
 *     and these tests pin the consequence: no selection means no claim.
 *
 * M2: an earlier version of this derivation mapped in_person and
 *     video_conference to `all_present`, which the backend renders as "Approved
 *     by all Trustees present". A meeting FORMAT does not establish who attended
 *     or how anyone voted, so with an absent trustee that sentence is false. Only
 *     a unanimous written consent may become a decision method now.
 */
import { buildTemplateData } from '../minutesTemplateForm/templateDataBuilders';

const build = (formData) =>
  buildTemplateData('distribution_to_beneficiaries', {
    formData: {
      meeting_date: '2026-12-29',
      trustees_present: ['Jeffrey Kohler', 'Maren Kohler'],
      ...formData,
    },
    trustEntity: {},
    distributionData: {},
  });

describe('decision_method is a chosen fact, never an assumed one', () => {
  it('claims nothing when the form is at its default (no meeting type chosen)', () => {
    // The real form's initial state after the M1 fix.
    expect(build({ meeting_type: '' }).decision_method).toBe('');
  });

  it('carries a chosen unanimous written consent through', () => {
    expect(build({ meeting_type: 'unanimous_written_consent' }).decision_method).toBe(
      'unanimous_written_consent',
    );
  });

  it.each(['in_person', 'video_conference'])(
    'never turns the meeting format %s into a vote',
    (meeting_type) => {
      // These previously mapped to `all_present` -> "Approved by all Trustees
      // present", an unrecorded vote stated as fact.
      expect(build({ meeting_type }).decision_method).toBe('');
      expect(build({ meeting_type }).decision_method).not.toBe('all_present');
    },
  );

  it('does not pass an unrecognised value straight through to the gate', () => {
    // _fact_absent only rejects blank values, so an arbitrary string would have
    // satisfied the completeness gate. Unknown means unrecorded.
    expect(build({ meeting_type: 'by_telephone_poll' }).decision_method).toBe('');
  });

  it('lets an explicit decision_method win (resignation / denial)', () => {
    expect(build({ meeting_type: 'in_person', decision_method: 'majority' }).decision_method).toBe(
      'majority',
    );
  });
});
