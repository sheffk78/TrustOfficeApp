import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import DocumentAnswerRenderer, { determineGrounding } from '@/components/DocumentAnswerRenderer';

jest.mock('react-markdown', () => {
  return function MarkdownStub({ children }) {
    return <div data-testid="md-stub">{children}</div>;
  };
});

jest.mock('remark-gfm', () => ({}));

const Wrapper = ({ children }) => <MemoryRouter>{children}</MemoryRouter>;

describe('DocumentAnswerRenderer', () => {
  it('shows section chips from structured citations', () => {
    render(
      <Wrapper>
        <DocumentAnswerRenderer
          content="test"
          citationNote="Answer drawn from trust document"
          sectionCitations={[
            { heading: 'Article IV, Section 4.1', article_ref: 'article iv section 41' },
            { heading: 'Article V', anchor: '/documents#article-v' },
          ]}
        />
      </Wrapper>
    );
    const chips = screen.getAllByTestId('section-chip');
    expect(chips.length).toBe(2);
    expect(chips[0]).toHaveTextContent('Article IV, Section 4.1');
    expect(chips[1]).toHaveTextContent('Article V');
    // Second chip should be a Link because it has an anchor
    const link = chips[1].closest('a');
    expect(link).toHaveAttribute('href', '/documents#article-v');
  });

  it('renders plain label chips when no anchor exists', () => {
    render(
      <Wrapper>
        <DocumentAnswerRenderer
          content="test"
          citationNote="Answer drawn from trust document"
          sectionCitations={[{ heading: 'Section 3.2' }]}
        />
      </Wrapper>
    );
    const chip = screen.getByTestId('section-chip');
    expect(chip).toHaveTextContent('Section 3.2');
    expect(chip.closest('a')).toBeNull();
  });

  it('shows General information label when not document-grounded', () => {
    render(
      <Wrapper>
        <DocumentAnswerRenderer
          content="I don't have a trust document on file."
          citationNote="No trust_document_analysis record found."
        />
      </Wrapper>
    );
    expect(screen.getByTestId('general-info-label')).toBeInTheDocument();
    expect(screen.getByText('General information')).toBeInTheDocument();
  });

  it('hides General information label when document-grounded', () => {
    render(
      <Wrapper>
        <DocumentAnswerRenderer
          content="test"
          citationNote="Answer drawn from trust document raw_text passages"
          documentGrounded
        />
      </Wrapper>
    );
    expect(screen.queryByTestId('general-info-label')).not.toBeInTheDocument();
  });

  it('shows unknown note when provided', () => {
    render(
      <Wrapper>
        <DocumentAnswerRenderer
          content="test"
          citationNote="..."
          unknownNote="Unable to locate passage"
        />
      </Wrapper>
    );
    expect(screen.getByText(/Unable to locate passage/i)).toBeInTheDocument();
  });

  it('renders nothing for empty content', () => {
    const { container } = render(
      <Wrapper>
        <DocumentAnswerRenderer content="" />
      </Wrapper>
    );
    expect(container).toBeInTheDocument();
  });
});

describe('determineGrounding helper', () => {
  it('prefers explicit boolean', () => {
    expect(determineGrounding('foo', true)).toBe(true);
    expect(determineGrounding('foo', false)).toBe(false);
  });

  it('detects grounded from citation note', () => {
    expect(determineGrounding('Answer drawn from trust document', undefined)).toBe(true);
  });

  it('detects not-grounded from missing analysis', () => {
    expect(determineGrounding('No trust_document_analysis record found', undefined)).toBe(false);
  });

  it('detects not-grounded from no matching passage', () => {
    expect(determineGrounding('Trust document analysis on file; no matching passage found', undefined)).toBe(false);
  });

  it('returns undefined when inconclusive', () => {
    expect(determineGrounding('some generic note', undefined)).toBeUndefined();
  });
});
