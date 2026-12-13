/**
 * Normalize broken inline-code spans before markdown parsing.
 * Single-backtick spans that contain at least one newline are replaced with plain text
 * joined by single spaces (whitespace collapsed). Fenced code blocks and
 * single-line inline code are left untouched.
 */
export function normalizeBrokenInlineCode(text) {
  if (!text) return text;
  // Match inline-code spans that contain at least one newline.
  // Uses a regex built from a string to avoid literal newlines in pattern source.
  const pattern = new RegExp('(?<!`)`([^`]*\\n[^`]*)`(?!`)', 'g');
  return text.replace(pattern, (match, inner) => {
    // Collapse whitespace and join with single spaces.
    const cleaned = inner.replace(/\s+/g, ' ').trim();
    return cleaned;
  });
}
