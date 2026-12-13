import { normalizeBrokenInlineCode } from '../normalizeBrokenInlineCode';

describe('normalizeBrokenInlineCode', () => {
  it('joins multi-line inline code into plain text', () => {
    const input = 'Here is `what is the asset\n(description / type)` for you';
    expect(normalizeBrokenInlineCode(input)).toBe(
      'Here is what is the asset (description / type) for you'
    );
  });

  it('preserves fenced code blocks', () => {
    const input = '```js\nconst x = 1;\n```';
    expect(normalizeBrokenInlineCode(input)).toBe(input);
  });

  it('preserves single-line inline code', () => {
    const input = 'Use the `/schedule-a` route';
    expect(normalizeBrokenInlineCode(input)).toBe(input);
  });

  it('collapses extra whitespace in broken spans', () => {
    const input = 'Note: `foo   \n  bar` end';
    expect(normalizeBrokenInlineCode(input)).toBe('Note: foo bar end');
  });
});
