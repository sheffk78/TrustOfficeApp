/**
 * Tests for minutesTemplateForm constants.
 * Asserts CATEGORY_DESCRIPTIONS has an entry for every ASSET_CATEGORIES value.
 */

import { ASSET_CATEGORIES, CATEGORY_DESCRIPTIONS } from './constants';

describe('ASSET_CATEGORIES', () => {
  test('CATEGORY_DESCRIPTIONS has an entry for every ASSET_CATEGORIES value', () => {
    ASSET_CATEGORIES.forEach((cat) => {
      expect(CATEGORY_DESCRIPTIONS).toHaveProperty(cat.value);
    });
  });

  test('all CATEGORY_DESCRIPTIONS values are non-empty strings', () => {
    Object.entries(CATEGORY_DESCRIPTIONS).forEach(([key, desc]) => {
      expect(typeof desc).toBe('string');
      expect(desc.trim().length).toBeGreaterThan(0);
    });
  });
});
