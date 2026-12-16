import { TIERS, WINGPOINT_TRUSTEE_TIER, WINGPOINT_TIER, planDisplayName, tierPriceFor } from './pricingConfig';

test('WingPoint Trustee pricing stays distinct from public Trustee', () => {
  expect(WINGPOINT_TRUSTEE_TIER).toMatchObject({ id: 'wingpoint_trustee', name: 'Trustee', monthly: 79, annual: 780, maxTrusts: 1 });
  expect(TIERS.find((tier) => tier.id === 'trustee')).toMatchObject({ monthly: 99, annual: 948, maxTrusts: 1 });
  expect(TIERS.some((tier) => tier.id === 'wingpoint_trustee')).toBe(false);
  expect(WINGPOINT_TIER).toMatchObject({ monthly: 99, annual: 948, maxTrusts: Infinity });
});

test('WingPoint plan display and price resolve after subscription activation', () => {
  expect(planDisplayName('wingpoint_trustee')).toBe('Trustee');
  expect(planDisplayName('trustee')).toBe('Trustee Plan');
  expect(tierPriceFor('wingpoint_trustee', 'monthly')).toBe(79);
  expect(tierPriceFor('wingpoint_trustee', 'annual')).toBe(780);
  expect(tierPriceFor('wingpoint', 'annual')).toBe(948);
});
