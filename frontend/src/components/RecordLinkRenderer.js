import React from 'react';
import { Link } from 'react-router-dom';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';

import { normalizeBrokenInlineCode } from '@/utils/normalizeBrokenInlineCode';

// Match internal routes: /path or /path/segment or /path?query
const PATH_RE = /(\/[a-zA-Z0-9_\-/?=&]+)/g;

const isEducationLink = (href) =>
  href && (href.startsWith('/course') || href.startsWith('/knowledge'));

const MarkdownLink = ({ href, children }) => {
  if (href && href.startsWith('/')) {
    if (isEducationLink(href)) {
      return <a href={href} target="_blank" rel="noopener noreferrer">{children}</a>;
    }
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
 * by temporarily replacing markdown links with placeholders before scanning.
 */
function segmentize(text) {
  if (!text) return [];

  // Protect markdown links [label](url) so their URLs aren't extracted as bare paths
  const mdLinks = [];
  const placeholderText = text.replace(/\[([^\]]+)\]\(([^)]+)\)/g, (match, label, url) => {
    mdLinks.push({ label, url });
    return `__MDLINK_${mdLinks.length - 1}__`;
  });

  const segments = [];
  let lastIndex = 0;
  let match;
  while ((match = PATH_RE.exec(placeholderText)) !== null) {
    const start = match.index;
    if (start > lastIndex) {
      segments.push({ type: 'text', value: placeholderText.slice(lastIndex, start) });
    }
    segments.push({ type: 'path', value: match[1] });
    lastIndex = PATH_RE.lastIndex;
  }
  if (lastIndex < placeholderText.length) {
    segments.push({ type: 'text', value: placeholderText.slice(lastIndex) });
  }

  // Restore markdown links in text segments
  const restoredSegments = [];
  for (const seg of segments) {
    if (seg.type === 'text') {
      let value = seg.value;
      for (let i = 0; i < mdLinks.length; i++) {
        value = value.replace(`__MDLINK_${i}__`, `[${mdLinks[i].label}](${mdLinks[i].url})`);
      }
      restoredSegments.push({ type: 'text', value });
    } else {
      restoredSegments.push(seg);
    }
  }

  return restoredSegments;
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

  const cleaned = normalizeBrokenInlineCode(content);
  const segments = segmentize(cleaned);

  return (
    <>
      {segments.map((seg, i) => {
        if (seg.type === 'path') {
          const isEdu = seg.value.startsWith('/course') || seg.value.startsWith('/knowledge');
          if (isEdu) {
            return (
              <a
                key={i}
                href={seg.value}
                target="_blank"
                rel="noopener noreferrer"
                className="text-gold hover:underline font-medium"
              >
                {seg.value}
              </a>
            );
          }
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
