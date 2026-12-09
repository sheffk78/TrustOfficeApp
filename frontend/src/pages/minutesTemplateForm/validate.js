/**
 * Pure validation helpers for minutes template forms.
 * Kept in one place so they are testable and reusable.
 */

/**
 * Validate Acceptance of Property (and related templates like bill_of_sale,
 * assignment_of_personal_property, general_assignment) property items.
 *
 * For every item where add_to_schedule_a !== false, property_description must
 * be non-blank and property_value must be numeric and > 0.
 *
 * @param {Array<{property_description?: string, property_value?: string|number, add_to_schedule_a?: boolean}>} items
 * @returns {{valid: boolean, message?: string, invalidIndices: number[]}}
 */
export function validateAcceptPropertyItems(items) {
  const invalidIndices = [];
  const missingDesc = [];
  const missingValue = [];
  const zeroValue = [];

  items.forEach((item, index) => {
    // Only validate items that will affect Schedule A or property acceptance content
    if (item.add_to_schedule_a === false) {
      return;
    }

    const desc = (item.property_description || '').trim();
    const rawValue = item.property_value;
    const numericValue = typeof rawValue === 'string'
      ? parseFloat(rawValue.replace(/[$,\s]/g, ''))
      : typeof rawValue === 'number'
        ? rawValue
        : NaN;

    const hasDesc = desc.length > 0;
    const hasValue = !isNaN(numericValue) && numericValue > 0;

    if (!hasDesc || !hasValue) {
      invalidIndices.push(index);
      if (!hasDesc) missingDesc.push(index + 1);
      if (isNaN(numericValue) || rawValue === '' || rawValue === undefined || rawValue === null) {
        missingValue.push(index + 1);
      } else if (numericValue <= 0) {
        zeroValue.push(index + 1);
      }
    }
  });

  if (invalidIndices.length === 0) {
    return { valid: true, invalidIndices: [] };
  }

  // Build a specific message naming the offending item numbers
  const parts = [];
  if (missingDesc.length > 0) {
    parts.push(`missing Property Description${missingDesc.length > 1 ? 's' : ''} for item${missingDesc.length > 1 ? 's' : ''} ${missingDesc.join(', ')}`);
  }
  if (missingValue.length > 0) {
    parts.push(`missing Approximate Value${missingValue.length > 1 ? 's' : ''} for item${missingValue.length > 1 ? 's' : ''} ${missingValue.join(', ')}`);
  }
  if (zeroValue.length > 0) {
    parts.push(`zero or non-positive Approximate Value${zeroValue.length > 1 ? 's' : ''} for item${zeroValue.length > 1 ? 's' : ''} ${zeroValue.join(', ')}`);
  }

  const message = `Item${invalidIndices.length > 1 ? 's' : ''} ${invalidIndices.map(i => i + 1).join(', ')} ${invalidIndices.length > 1 ? 'are' : 'is'} missing required fields (${parts.join('; ')}). These are required — incomplete property minutes are not allowed.`;

  return { valid: false, message, invalidIndices };
}
