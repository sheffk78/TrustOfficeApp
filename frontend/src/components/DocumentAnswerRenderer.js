import React from 'react';
import { Link } from 'react-router-dom';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { AlertCircle } from 'lucide-react';
import { cn } from '@/lib/utils';

/**
 * Determine if a bold-text line should become a section chip.
 * We look for common trust-document structural keywords.
 */
function isSectionReference(text) {
  if (!text || typeof text !== 'string') return false;
  return /\b(?:article|section|paragraph|clause|exhibit|appendix|schedule)\b/i.test(text);
}

/**
 * SectionChip — a small badge for a document section.
 * Clickable when an anchor link is available; plain label otherwise.
 */
function SectionChip({ heading, anchor }) {
  const chip = (
    <span
      className={cn(
        'inline-flex items-center gap-1 border border-gold/40 bg-gold/5 text-gold',
        'px-2 py-0.5 text-xs font-mono uppercase tracking-wider mr-1 mb-1'
      )}
      data-testid="section-chip"
    >
      {heading}
    </span>
  );

  if (anchor && typeof anchor === 'string' && anchor.startsWith('/')) {
    return (
      <Link to={anchor} className="inline-flex">
        {chip}
      </Link>
    );
  }
  return chip;
}

/**
 * Custom ReactMarkdown components for document-Q&A content.
 */
const MarkdownComponents = {
  a: ({ href, children }) => {
    if (href && href.startsWith('/')) {
      if (href.startsWith('/course') || href.startsWith('/knowledge')) {
        return (
          <a href={href} target="_blank" rel="noopener noreferrer" className="text-gold hover:underline font-medium">
            {children}
          </a>
        );
      }
      return <Link to={href} className="text-gold hover:underline font-medium">{children}</Link>;
    }
    return (
      <a href={href} target="_blank" rel="noopener noreferrer" className="text-gold hover:underline font-medium">
        {children}
      </a>
    );
  },
  strong: ({ children }) => {
    const text = React.Children.toArray(children)
      .map((c) => (typeof c === 'string' ? c : ''))
      .join('');
    if (isSectionReference(text)) {
      return <SectionChip heading={text} />;
    }
    return <strong>{children}</strong>;
  },
  blockquote: ({ children }) => (
    <blockquote className="border-l-2 border-gold/40 pl-3 my-2 text-sm italic text-foreground/80">
      {children}
    </blockquote>
  ),
  em: ({ children }) => {
    const text = React.Children.toArray(children)
      .map((c) => (typeof c === 'string' ? c : ''))
      .join('');
    if (/source:/i.test(text)) {
      return (
        <span className="text-[10px] text-muted-foreground font-mono block mt-1">{text}</span>
      );
    }
    return <em>{children}</em>;
  },
};

/**
 * Determine document-grounded state.
 * If the backend sends an explicit boolean, trust it.
 * Otherwise, fall back to heuristics on the citation_note text.
 */
export function determineGrounding(citationNote, documentGrounded) {
  if (typeof documentGrounded === 'boolean') {
    return documentGrounded;
  }
  if (!citationNote) return undefined;
  const lower = citationNote.toLowerCase();
  if (lower.includes('answer drawn from trust document')) return true;
  if (lower.includes('no trust_document_analysis record found')) return false;
  if (lower.includes('no matching passage found')) return false;
  return undefined;
}

/**
 * DocumentAnswerRenderer — renders Wave 2 document-Q&A assistant answers.
 *
 * Props:
 *   content           — the assistant markdown answer
 *   citationNote      — what the AI is basing this on
 *   unknownNote       — what the AI doesn't know
 *   documentGrounded  — explicit boolean from the backend (optional)
 *   sectionCitations  — structured citation array [{heading, text, article_ref, anchor}]
 */
export default function DocumentAnswerRenderer({
  content,
  citationNote,
  unknownNote,
  documentGrounded,
  sectionCitations,
}) {
  const grounded = determineGrounding(citationNote, documentGrounded);

  return (
    <div className="space-y-2">
      {/* Honest grounding indicator */}
      {grounded === false && (
        <div className="inline-flex items-center gap-1.5 mb-1" data-testid="general-info-label">
          <AlertCircle className="w-3.5 h-3.5 text-muted-foreground" />
          <span className="badge-trust border-muted-foreground text-muted-foreground">
            General information
          </span>
          <span className="text-[10px] text-muted-foreground">
            Not based on your uploaded trust document
          </span>
        </div>
      )}

      {/* Structured section chips from backend */}
      {Array.isArray(sectionCitations) && sectionCitations.length > 0 && (
        <div className="flex flex-wrap gap-1 mb-1" data-testid="section-citations">
          {sectionCitations.map((c, i) => (
            <SectionChip
              key={i}
              heading={c.heading || c.article_ref || 'Section'}
              anchor={c.anchor}
            />
          ))}
        </div>
      )}

      <div className="markdown-body">
        <ReactMarkdown remarkPlugins={[remarkGfm]} components={MarkdownComponents}>
          {content}
        </ReactMarkdown>
      </div>

      {unknownNote && (
        <p className="text-[10px] text-muted-foreground mt-2 italic">Unknown: {unknownNote}</p>
      )}
    </div>
  );
}
