"""Regression tests for wrong-article citation binding (2026-12-19).

Production defect: a passage could be cited against the WRONG article because
(a) only the first paragraph of a section kept its heading, and (b) binding used
substring containment, so the empty heading or a short ref like "article i"
matched "article ii"/"article iii"/"article ix".

Symptom: a quotation about lending in Article VII was displayed as Article I,
and CitationGuard passed it, because the quoted text genuinely exists in the
document — it was merely bound to the wrong provision. That is worse than a
missing citation because it looks verified.

These tests are deterministic and need no DB.
"""
import pytest

from document_qa import _chunk_raw_text, _norm_ref, _ref_covers


TRUST = """ARTICLE I
PURPOSE

This trust is established for family purposes.

ARTICLE II
DEFINITIONS

Beneficiary means any person named in Schedule A.

ARTICLE III
TRUSTEE POWERS

The Trustee may invest trust property in any lawful manner.

ARTICLE IX
TERMINATION

This trust terminates twenty-one years after the death of the last survivor.
"""


def test_every_paragraph_inherits_its_heading():
    """Regression: paragraphs after the first used to lose their heading."""
    chunks = _chunk_raw_text(TRUST)
    assert chunks, "expected chunks"
    for heading, text in chunks:
        assert heading != "", (
            f"passage lost its heading, which makes correct citation "
            f"impossible: {text[:60]!r}"
        )


def test_termination_chunk_keeps_article_ix_heading():
    chunks = _chunk_raw_text(TRUST)
    term = [t for h, t in chunks if "terminates twenty-one years" in t]
    assert term, "termination passage not found"
    heading = next(h for h, t in chunks if "terminates twenty-one years" in t)
    assert "IX" in heading.upper(), f"expected ARTICLE IX heading, got {heading!r}"


def test_norm_ref_empty_is_empty():
    assert _norm_ref("") == ""
    # Defensive: callers can pass None from partially-extracted documents.
    assert _norm_ref(None) == ""  # type: ignore[arg-type]


def test_ref_covers_rejects_roman_numeral_shortcuts():
    """The original bug: 'article i' must never match 'article ix'."""
    assert not _ref_covers("article i", "article ix")
    assert not _ref_covers("article i", "article ii")
    assert not _ref_covers("article i", "article iii")


def test_ref_covers_accepts_real_matches():
    assert _ref_covers("article ix", "article ix")
    assert _ref_covers("article iv section 4 1", "article iv")
    assert _ref_covers("article iv", "article iv section 4 1")


def test_ref_covers_rejects_empty_against_any_ref():
    """Regression: an empty heading used to substring-match everything."""
    assert not _ref_covers("", "article i")
    assert not _ref_covers("article i", "")


def test_norm_ref_handles_section_symbol_and_abbreviations():
    assert _norm_ref("§ 5.2") == "section 5.2"
    assert _norm_ref("Art. IV") == "article iv"
    assert _norm_ref("Sec. 4.1") == "section 4.1"
    assert _norm_ref("Article IV, Section 4.1") == "article iv section 4.1"


@pytest.mark.parametrize(
    "heading,ref,should_bind",
    [
        ("ARTICLE IX", "ARTICLE IX", True),
        ("ARTICLE IX", "ARTICLE I", False),
        ("ARTICLE II", "ARTICLE I", False),
        ("ARTICLE I", "ARTICLE II", False),
        ("ARTICLE IV, SECTION 4.1", "ARTICLE IV", True),
    ],
)
def test_binding_matrix(heading, ref, should_bind):
    assert _ref_covers(_norm_ref(heading), _norm_ref(ref)) is should_bind
