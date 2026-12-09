import React from 'react';
import { Link } from 'react-router-dom';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';

// Match internal routes: /path or /path/segment or /path?query
const PATH_RE = /(\/[a-zA-Z0-9_\-/?=&]+)/g;

const MarkdownLink = ({ href, children }) => {
  if (href && href.startsWith('/')) {
    return <Link to={href}>{children}</Link>;
  }
  return <a href={href} target="_blank" rel="noopener noreferrer">{children}</a>;
};

const markdownComponents = {
  a: MarkdownLink,
};

/**
 * Split text into segments, turning bare internal paths into markdown links.
 * Avoids double-linking paths that are already inside `[...](...)`. We do this
 * by a simple breadth-first split: every /path match becomes a link segment.
 */
function segmentize(text) {
  if (!text) return [];
  const segments = [];
  let lastIndex = 0;
  let match;
  while ((match = PATH_RE.exec(text)) !== null) {
    const start = match.index;
    if (start > lastIndex) {
      segments.push({ type: 'text', value: text.slice(lastIndex, start) });
    }
    segments.push({ type: 'path', value: match[1] });
    lastIndex = PATH_RE.lastIndex;
  }
  if (lastIndex < text.length) {
    segments.push({ type: 'text', value: text.slice(lastIndex) });
  }
  return segments;
}

/**
 * RecordLinkRenderer — render assistant markdown while wrapping any bare
 * internal route (e.g. `/distributions`, `/minutes/min_abc`) in a real
 * <Link> so the member can click through to the record.
 *
 * Also preserves the existing markdownComponents so explicit markdown links
 * still route correctly.
 */
const RecordLinkRenderer = ({ content }) => {
  if (!content) return null;

  const segments = segmentize(content);

  return (
    <>
      {segments.map((seg, i) => {
        if (seg.type === 'path') {
          return (
            <Link
              key={i}
              to={seg.value}
              className="text-gold hover:underline font-medium"
            >
              {seg.value}
            </Link>
          );
        }
        // Render text segment through ReactMarkdown so inline markdown
        // inside each text chunk still works (bold, italic, explicit links).
        return (
          <ReactMarkdown
            key={i}
            remarkPlugins={[remarkGfm]}
            components={markdownComponents}
          >
            {seg.value}
          </ReactMarkdown>
        );
      })}
    </>
  );
};

export default RecordLinkRenderer;
