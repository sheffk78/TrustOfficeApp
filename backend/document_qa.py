"""Document Q&A retrieval for the Trust Assistant.

Deterministic keyword+section matching over trust_document_analysis.raw_text
and extracted_fields. No vector DB — the repo has none. Returns citation-
annotated passages that CitationGuard can verify against article_references.
"""
import re
from typing import Optional

from database import db

MAX_RAW_TEXT_CHARS = 200_000
MAX_PASSAGE_LEN = 800
TOP_K = 5


# Stopwords — low-signal words that inflate every passage's score.
_STOPWORDS = frozenset("""
a an and are as at be been being but by can could did do does doing for from
had has have having how i if in into is it its may me might mine my of on or
our ours out over own same shall she should so some such than that the their
theirs them then there these they this those to too under until up us was we
were what when where which while who whom why will with would you your yours
am im dont doesnt didnt isnt arent wasnt werent cant couldnt shouldnt wouldnt
""".split())


def _tokens(text: str) -> set[str]:
    words = re.findall(r"[a-z][a-z0-9']{2,}", (text or "").lower())
    return {w for w in words if w not in _STOPWORDS}


def _chunk_raw_text(raw_text: str) -> list[tuple[str, str]]:
    """Split raw_text into (section_header, passage) chunks.

    Splits on Article/Section headings, paragraph breaks, or 800-char windows.
    Returns a list of (section_label, passage_text) tuples.
    """
    if not raw_text:
        return []
    # Heading regex: Article IV, Section 4.1, § 5.2, etc.
    heading_re = re.compile(
        r"(?m)^\s*(?:Article|Art\.?|Section|Sec\.?|§)\s*[IVX\d]+[.,]?(?:\s*(?:Section|Sec\.?|§)\s*[\d\.\w]+)?\s*$",
        re.IGNORECASE,
    )

    # Split on headings first
    headings = list(heading_re.finditer(raw_text))
    if not headings:
        # No headings — split into paragraph chunks
        paragraphs = [p.strip() for p in raw_text.split("\n\n") if p.strip()]
        out = []
        for p in paragraphs:
            if len(p) > MAX_PASSAGE_LEN:
                for i in range(0, len(p), MAX_PASSAGE_LEN):
                    chunk = p[i:i + MAX_PASSAGE_LEN].strip()
                    if chunk:
                        out.append(("", chunk))
            else:
                out.append(("", p))
        return out

    out = []
    # Pre-heading text
    pre = raw_text[:headings[0].start()].strip()
    if pre:
        out.append(("", pre[:MAX_PASSAGE_LEN]))

    for i, m in enumerate(headings):
        end = headings[i + 1].start() if i + 1 < len(headings) else len(raw_text)
        section = raw_text[m.end():end].strip()
        heading = m.group(0).strip()
        # Further split long sections by paragraph
        paragraphs = [p.strip() for p in section.split("\n\n") if p.strip()]
        for j, p in enumerate(paragraphs):
            if len(p) > MAX_PASSAGE_LEN:
                for k in range(0, len(p), MAX_PASSAGE_LEN):
                    chunk = p[k:k + MAX_PASSAGE_LEN].strip()
                    if chunk:
                        out.append((heading, chunk))
            else:
                # Every paragraph inherits its section heading. A blank heading
                # cannot be bound to an article later, which is what produced
                # wrong-article citations (a heading-less passage matched the
                # first available reference).
                out.append((heading, p))
    return out


def _score_passage(query_tokens: set[str], heading: str, text: str) -> float:
    """Score a passage against query tokens. Heading matches weigh more."""
    text_tokens = _tokens(text)
    heading_tokens = _tokens(heading)
    body_hits = query_tokens & text_tokens
    heading_hits = query_tokens & heading_tokens
    if not body_hits and not heading_hits:
        return 0.0
    # heading hits get 3x weight; body hits get 1x
    return 3.0 * len(heading_hits) + 1.0 * len(body_hits)


def _norm_ref(ref: str) -> str:
    """Normalize a section/article reference for exact comparison.

    Returns (label, number) rendered as a single canonical token, e.g.
    "Article IV, Section 4.1" -> "article iv section 4.1". Callers MUST compare
    with equality, never substring containment: normalized refs are short and
    substring matching produces false bindings ("article i" is a substring of
    "article ii", "article iii", and "article ix").
    """
    s = (ref or "").lower()
    s = s.replace("§", " section ").replace(",", " ")
    s = re.sub(r"\bart\.?\b", "article", s)
    s = re.sub(r"\bsec\.?\b", "section", s)
    # Collapse anything that is not alphanumeric or roman-numeral text into a
    # single space, then drop stray punctuation ("4.1" keeps its dot).
    s = re.sub(r"[^\w\.\s]", " ", s)
    s = re.sub(r"\s+\.", " ", s)
    s = re.sub(r"\.(?=\s|$)", "", s)
    return re.sub(r"\s+", " ", s).strip()


def _ref_covers(heading_norm: str, ref_norm: str) -> bool:
    """True when two normalized references denote the same provision.

    Equality, containment only on whole token boundaries, and prefix only when
    the prefix ends on a token boundary (so "article iv" covers
    "article iv section 4 1" but "article i" never covers "article ix").
    """
    if not heading_norm or not ref_norm:
        return False
    if heading_norm == ref_norm:
        return True
    if f" {ref_norm} " in f" {heading_norm} ":
        return True
    if f" {heading_norm} " in f" {ref_norm} ":
        return True
    return False


def _extract_article_refs(extracted_fields: dict) -> dict[str, str]:
    """Gather all article_reference values from extracted_fields.

    Returns {normalized_ref: original_ref} so callers can display the
    original citation text that CitationGuard can verify.
    """
    refs: dict[str, str] = {}

    def _walk(obj):
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k == "article_reference" and isinstance(v, str) and v.strip():
                    original = v.strip()
                    refs[_norm_ref(original)] = original
                else:
                    _walk(v)
        elif isinstance(obj, list):
            for item in obj:
                _walk(item)

    _walk(extracted_fields)
    return refs


async def retrieve_document_passages(
    trust_id: str,
    user_id: str,
    query: str,
    top_k: int = TOP_K,
) -> Optional[dict]:
    """Retrieve relevant passages from the trust document for a query.

    Returns a dict:
      {
        "passages": [{"heading": str, "text": str, "score": float, "article_ref": str|null}],
        "article_refs": set[str],   # all known refs from extracted_fields
        "has_analysis": bool,
      }
    or None if no analysis exists.
    """
    analysis = await db.trust_document_analysis.find_one(
        {"trust_id": trust_id, "user_id": user_id, "status": "complete"},
        {"_id": 0, "extracted_fields": 1, "raw_text": 1},
        sort=[("created_at", -1)],
    )
    if not analysis:
        return None

    raw_text = (analysis.get("raw_text") or "")[:MAX_RAW_TEXT_CHARS]
    extracted_fields = analysis.get("extracted_fields") or {}
    article_refs = _extract_article_refs(extracted_fields)

    query_tokens = _tokens(query)
    if not query_tokens:
        return {"passages": [], "article_refs": article_refs, "has_analysis": True}

    chunks = _chunk_raw_text(raw_text)
    scored = []
    for heading, text in chunks:
        score = _score_passage(query_tokens, heading, text)
        if score > 0:
            # Bind the passage to an article reference by exact provision
            # identity. Never substring-match: short refs like "article i"
            # are substrings of "article ii"/"article ix" and silently
            # mis-attribute the quotation to the wrong article.
            attached_ref = None
            heading_norm = _norm_ref(heading)
            if heading_norm:
                for norm_key in sorted(article_refs):
                    if _ref_covers(heading_norm, norm_key):
                        attached_ref = article_refs[norm_key]
                        break
            scored.append((score, heading, text, attached_ref))

    scored.sort(key=lambda x: x[0], reverse=True)
    passages = []
    seen_texts = set()
    for score, heading, text, attached_ref in scored:
        if len(passages) >= top_k:
            break
        # Deduplicate near-identical text
        if text.lower() in seen_texts:
            continue
        seen_texts.add(text.lower())
        passages.append({
            "heading": heading,
            "text": text,
            "score": score,
            "article_ref": attached_ref,
        })

    return {
        "passages": passages,
        "article_refs": article_refs,
        "has_analysis": True,
    }


def build_document_qa_answer(
    query: str,
    retrieval: dict,
    *,
    include_general_note: bool = True,
) -> tuple[str, str, Optional[str]]:
    """Build a deterministic markdown answer from retrieved passages.

    Returns (answer_text, citation_note, unknown_note).
    """
    passages = retrieval.get("passages", [])
    if not passages:
        return (
            "I checked your trust instrument, but I couldn't find a passage that directly addresses that question. "
            "Could you rephrase or tell me which article or section you had in mind?",
            "Trust document analysis on file; no matching passage found.",
            "The specific topic may not be present in the extracted text, or the question uses different wording than the document.",
        )

    # If no passage body text shares tokens with the query, the match is weak —
    # soften the framing so we don't imply the passage directly answers the question.
    query_tokens = _tokens(query)
    best_body_score = max(
        (len(_tokens(p.get("text", "")) & query_tokens) for p in passages),
        default=0,
    )
    weak_match = best_body_score == 0

    if weak_match:
        lines = ["Related passage from your document:"]
    else:
        lines = ["According to your trust instrument:"]
    for p in passages:
        text = p.get("text", "").strip()
        ref = p.get("article_ref")
        heading = p.get("heading")
        if ref:
            lines.append(f"\n> **{ref}**")
            lines.append(f"> {text}")
        else:
            if heading:
                lines.append(f"\n— {heading}")
            lines.append(f"> {text}")

    if include_general_note:
        lines.append(
            "\n—\n*General information: this answer is based on the specific language in your uploaded trust document. "
            "For matters not explicitly covered by the instrument, consult your estate attorney.*"
        )

    answer = "\n".join(lines)
    citation_note = (
        "Answer drawn from trust document raw_text passages matched by keyword; "
        f"{len(passages)} passage(s) retrieved."
    )
    unknown_note = None
    return answer, citation_note, unknown_note
