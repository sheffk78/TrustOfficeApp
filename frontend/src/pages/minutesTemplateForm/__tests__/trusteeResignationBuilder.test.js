/**
 * trusteeResignationBuilder.test.js — the departure payload must carry only the
 * facts that apply to the selected event.
 *
 * Background (2026-12-28): the departure form had hidden fields that could hold a
 * stale value from a previously selected event, and the builder forwarded them
 * unconditionally. A removal could therefore carry a resignation "reason", or a
 * death record could carry an incapacity determination. Facts now travel only with
 * the event they belong to.
 */
import { buildTemplateData } from '../templateDataBuilders';

const baseCtx = (overrides) => ({
  formData: {
    trust_id: 't1',
    meeting_date: '2026-02-15',
    trustees_present: ['Alice Wong', 'Bob Smith'],
  },
  trustEntity: { name: 'The Wong Family Trust' },
  trusteeResignData: {
    departing_trustee_name: 'Alice Wong',
    departure_type: 'resignation',
    departure_reason: 'relocating',
    effective_date: 'March 1, 2026',
    remaining_trustees: ['Bob Smith'],
    successor_status: 'none',
    successor_appointed: false,
    successor_name: '',
    removal_basis: '',
    removal_authority: '',
    incapacity_nature: '',
    event_evidence: '',
    custody_status: 'unknown',
    accounting_status: 'outstanding',
    decision_method: 'written_consent',
    decision_date: '',
    ...overrides,
  },
});

const build = (overrides) => buildTemplateData('trustee_resignation', baseCtx(overrides));

describe('trustee_resignation payload', () => {
  it('carries the event facts for a resignation', () => {
    const data = build({});
    expect(data.departure_type).toBe('resignation');
    expect(data.departure_reason).toBe('relocating');
    expect(data.effective_date).toBe('March 1, 2026');
  });

  it('does not forward a resignation reason onto a removal', () => {
    const data = build({ departure_type: 'removal', removal_basis: 'failure to account' });
    expect(data.departure_type).toBe('removal');
    expect(data.removal_basis).toBe('failure to account');
    expect(data.departure_reason).toBe('');
  });

  it('does not forward a removal basis onto a death record', () => {
    const data = build({ departure_type: 'death', removal_basis: 'something stale' });
    expect(data.departure_type).toBe('death');
    expect(data.removal_basis).toBe('');
    expect(data.removal_authority).toBe('');
  });

  it('does not forward an incapacity determination onto a resignation', () => {
    const data = build({ departure_type: 'resignation', incapacity_nature: 'permanent' });
    expect(data.incapacity_nature).toBe('');
  });

  it('keeps event evidence only for death and incapacity', () => {
    expect(build({ departure_type: 'death', event_evidence: 'certificate on file' }).event_evidence)
      .toBe('certificate on file');
    expect(build({ departure_type: 'incapacity', event_evidence: 'two letters' }).event_evidence)
      .toBe('two letters');
    expect(build({ departure_type: 'removal', event_evidence: 'stale' }).event_evidence).toBe('');
    expect(build({ departure_type: 'resignation', event_evidence: 'stale' }).event_evidence).toBe('');
  });

  it('drops blank trustees from the continuing list', () => {
    const data = build({ remaining_trustees: ['Bob Smith', '   ', ''] });
    expect(data.remaining_trustees).toEqual(['Bob Smith']);
  });

  it('records a sole trustee departure as an empty continuing list', () => {
    const data = build({ remaining_trustees: [] });
    expect(data.remaining_trustees).toEqual([]);
  });

  it('omits the successor name unless a successor is recorded', () => {
    expect(build({ successor_status: 'none', successor_name: 'Stale Name' }).successor_name).toBe('');
  });

  it('keeps the successor name when one is identified', () => {
    const data = build({ successor_status: 'identified', successor_name: 'Carol Danvers' });
    expect(data.successor_name).toBe('Carol Danvers');
    expect(data.successor_appointed).toBe(false);
  });

  it('maps an accepted successor onto the legacy boolean for older readers', () => {
    const data = build({ successor_status: 'accepted', successor_name: 'Carol Danvers' });
    expect(data.successor_appointed).toBe(true);
  });
});
