import {
  normalizeTaConfig,
  fetchTaMaintenance,
  isTaMaintenanceActive,
  resetTaMaintenanceState,
  TA_FALLBACK_MESSAGE,
} from '@/utils/taMaintenance';

// Contract under test: GET /api/config/public ->
// { "trust_assistant": { "maintenance": bool, "message": string } }
// Fallback policy: fetch failure / absent flag => maintenance FALSE
// (current behavior preserved until the backend lane ships).

describe('normalizeTaConfig', () => {
  it('keeps maintenance OFF when the flag is absent', () => {
    expect(normalizeTaConfig({})).toEqual({ maintenance: false, message: '' });
    expect(normalizeTaConfig(null)).toEqual({ maintenance: false, message: '' });
    expect(normalizeTaConfig({ trust_assistant: {} })).toEqual({ maintenance: false, message: '' });
  });

  it('keeps maintenance OFF unless the flag is strictly true', () => {
    expect(normalizeTaConfig({ trust_assistant: { maintenance: false } }).maintenance).toBe(false);
    expect(normalizeTaConfig({ trust_assistant: { maintenance: 'true' } }).maintenance).toBe(false);
    expect(normalizeTaConfig({ trust_assistant: { maintenance: 1 } }).maintenance).toBe(false);
  });

  it('turns maintenance ON with the server message', () => {
    expect(normalizeTaConfig({ trust_assistant: { maintenance: true, message: 'Back soon.' } }))
      .toEqual({ maintenance: true, message: 'Back soon.' });
  });

  it('drops empty/whitespace messages so the fallback copy can apply', () => {
    expect(normalizeTaConfig({ trust_assistant: { maintenance: true, message: '   ' } }).message).toBe('');
    expect(normalizeTaConfig({ trust_assistant: { maintenance: true, message: 42 } }).message).toBe('');
  });
});

describe('fetchTaMaintenance', () => {
  beforeEach(() => {
    resetTaMaintenanceState();
    global.fetch = jest.fn();
  });

  afterEach(() => {
    resetTaMaintenanceState();
    delete global.fetch;
  });

  it('publishes maintenance=true from the endpoint payload', async () => {
    global.fetch.mockResolvedValue({
      ok: true,
      json: () => Promise.resolve({ trust_assistant: { maintenance: true, message: 'Tuning the assistant.' } }),
    });
    const cfg = await fetchTaMaintenance();
    expect(global.fetch).toHaveBeenCalledWith(expect.stringContaining('/config/public'));
    expect(cfg).toEqual({ maintenance: true, message: 'Tuning the assistant.', resolved: true });
    expect(isTaMaintenanceActive()).toBe(true);
  });

  it('falls back to maintenance=false when the fetch rejects (endpoint not shipped yet)', async () => {
    global.fetch.mockRejectedValue(new Error('network down'));
    const cfg = await fetchTaMaintenance();
    expect(cfg.maintenance).toBe(false);
    expect(cfg.resolved).toBe(true);
    expect(isTaMaintenanceActive()).toBe(false);
  });

  it('falls back to maintenance=false on non-2xx responses', async () => {
    global.fetch.mockResolvedValue({ ok: false, status: 404 });
    const cfg = await fetchTaMaintenance();
    expect(cfg.maintenance).toBe(false);
    expect(isTaMaintenanceActive()).toBe(false);
  });

  it('leaves maintenance OFF when the endpoint omits the trust_assistant flag', async () => {
    global.fetch.mockResolvedValue({
      ok: true,
      json: () => Promise.resolve({ some_other_flag: true }),
    });
    const cfg = await fetchTaMaintenance();
    expect(cfg.maintenance).toBe(false);
  });

  it('exposes the owner-approved fallback copy', () => {
    expect(TA_FALLBACK_MESSAGE).toBe(
      "Trust Assistant is under maintenance \u2014 we're making it smarter and safer. Back shortly."
    );
  });
});
