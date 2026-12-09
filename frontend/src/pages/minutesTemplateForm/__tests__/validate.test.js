/**
 * validate.test.js — tests for minutes template form validation helpers.
 */
import { validateAcceptPropertyItems } from '../validate';

describe('validateAcceptPropertyItems', () => {
  it('passes for a single valid item with description and value', () => {
    const items = [{
      property_description: 'Single-family residence at 123 Main St',
      property_value: '250000',
      add_to_schedule_a: true,
    }];
    const result = validateAcceptPropertyItems(items);
    expect(result.valid).toBe(true);
    expect(result.invalidIndices).toHaveLength(0);
  });

  it('passes for multiple valid items', () => {
    const items = [
      { property_description: 'Item one', property_value: '100000', add_to_schedule_a: true },
      { property_description: 'Item two', property_value: 50000, add_to_schedule_a: true },
    ];
    const result = validateAcceptPropertyItems(items);
    expect(result.valid).toBe(true);
  });

  it('fails for missing description on item 2 (1-indexed in message)', () => {
    const items = [
      { property_description: 'Item one', property_value: '100000', add_to_schedule_a: true },
      { property_description: '', property_value: '50000', add_to_schedule_a: true },
    ];
    const result = validateAcceptPropertyItems(items);
    expect(result.valid).toBe(false);
    expect(result.invalidIndices).toEqual([1]);
    expect(result.message).toContain('Item 2');
    expect(result.message).toContain('missing Property Description');
    expect(result.message).toContain('incomplete property minutes are not allowed');
  });

  it('fails for zero value', () => {
    const items = [
      { property_description: 'Land parcel', property_value: '0', add_to_schedule_a: true },
    ];
    const result = validateAcceptPropertyItems(items);
    expect(result.valid).toBe(false);
    expect(result.invalidIndices).toEqual([0]);
    expect(result.message).toContain('zero or non-positive Approximate Value');
  });

  it('skips validation for items with add_to_schedule_a=false', () => {
    const items = [
      { property_description: '', property_value: '', add_to_schedule_a: false },
      { property_description: 'Valid item', property_value: '100000', add_to_schedule_a: true },
    ];
    const result = validateAcceptPropertyItems(items);
    expect(result.valid).toBe(true);
  });

  it('fails for both description and value missing on the same item', () => {
    const items = [
      { property_description: '', property_value: '', add_to_schedule_a: true },
    ];
    const result = validateAcceptPropertyItems(items);
    expect(result.valid).toBe(false);
    expect(result.message).toContain('missing Property Description');
    expect(result.message).toContain('missing Approximate Value');
  });

  it('handles currency-formatted string values', () => {
    const items = [
      { property_description: 'House', property_value: '$250,000', add_to_schedule_a: true },
    ];
    const result = validateAcceptPropertyItems(items);
    expect(result.valid).toBe(true);
  });

  it('handles numeric value type directly', () => {
    const items = [
      { property_description: 'Car', property_value: 15000, add_to_schedule_a: true },
    ];
    const result = validateAcceptPropertyItems(items);
    expect(result.valid).toBe(true);
  });
});
