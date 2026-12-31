/**
 * decision_method derivation.
 *
 * The shared minutes form collects HOW the trustees acted as `meeting_type`
 * (MeetingInfoFields.js). The backend completeness gate asks for
 * `decision_method` — a spec field that only the resignation and denial builders
 * ever set. Every other template was therefore refused 422 "How the decision was
 * made" and could not generate through the UI at all; reproduced 2026-12-30 on
 * distribution_to_beneficiaries.
 *
 * buildBaseData now derives one from the other. These tests pin the mapping and,
 * just as importantly, pin that an unrecorded meeting type stays empty rather
 * than becoming an assumed vote.
 */
import { buildTemplateData } from '../minutesTemplateForm/templateDataBuilders';

const ctxWith = (meeting_type, extra = {}) => ({
  formData: {
    meeting_type,
    meeting_date: '2026-12-29',
    trustees_present: ['Jeffrey Kohler', 'Maren Kohler'],
    ...extra,
  },
  trustEntity: {},
  distributionData: {},
});

describe('decision_method from meeting_type', () => {
  const decisionFor = (meeting_type, extra) =>
    buildTemplateData('distribution_to_beneficiaries', ctxWith(meeting_type, extra))
      .decision_method;

  it('maps unanimous written consent to the value the vote formatter knows', () => {
    expect(decisionFor('unanimous_written_consent')).toBe('unanimous_written_consent');
  });

  it.each(['in_person', 'video_conference'])('treats %s as all trustees present', (m) => {
    expect(decisionFor(m)).toBe('all_present');
  });

  it('leaves an unchosen meeting type empty instead of inventing a vote', () => {
    expect(decisionFor(undefined)).toBe('');
    expect(decisionFor('')).toBe('');
  });

  it('passes an unrecognised value through rather than coercing it', () => {
    expect(decisionFor('by_telephone_poll')).toBe('by_telephone_poll');
  });

  it('lets an explicit decision_method win over the meeting type', () => {
    // Resignation and denial collect this field directly.
    expect(decisionFor('in_person', { decision_method: 'majority' })).toBe('majority');
  });
});
