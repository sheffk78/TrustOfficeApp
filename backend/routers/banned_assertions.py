"""Banned-assertion enforcement — the spec's `banned_in_output` made executable.

Why this exists
---------------
The two authored specs already declare what the record must never assert:

    "Vote: Unanimous approval (hardcoded)"
    "Effective Date: Immediately upon adoption (hardcoded)"
    "A vote count or decision method that was not recorded."

Those rules were **declared and never enforced**. 29 of 40 generators hardcoded
`VOTE: Unanimous approval.`; the loan generator invented four findings the
trustees never recorded (legitimate purpose, fair terms, adequate security, no
impairment) and an unconditional vote. A trustee signs a record stating a vote
that never happened.

This module is the chokepoint. Every document that leaves the generator passes
`enforce_banned_assertions`, which compares the rendered text against the rules
that apply to that template type *and* against the universal rule set, then
removes the sentence that carries an unrecorded assertion.

What it will NOT do
-------------------
It never rewrites a sentence into a better-sounding one. It deletes, and if a
paragraph loses its last sentence the paragraph goes too. Silence in the record
is honest; a fluent replacement is fabrication with better grammar. Where the
assertion is load-bearing (a vote line inside a resolution), the line is
replaced by a stated absence, not by a different vote.

Usage
-----
    text = enforce_banned_assertions(text, template_type, template_data)
"""
from __future__ import annotations

import re

# ── Universal rules ──────────────────────────────────────────────────────────
# Apply to every generated record regardless of template type. Each entry is
# (compiled pattern, what to do). "drop_sentence" removes the sentence that
# matches. "state_absence" replaces the whole line with a stated absence,
# because a silent gap in a resolution reads as an omission rather than as a
# fact the trustee did not record.
_UNIVERSAL = [
    # A vote nobody recorded. The generator hardcoded this in 29 of 40 templates.
    (re.compile(r"^\s*VOTE:\s*Unanimous approval\.?\s*$", re.I), "state_no_vote"),
    (re.compile(r"^\s*Vote:\s*Unanimous approval\s*$", re.I), "state_no_vote"),
    # An effective date tied to an adoption that did not occur.
    (re.compile(r"^\s*Effective Date:\s*Immediately upon adoption\s*$", re.I), "drop_line"),
    # Assertions of a review process the trustee did not record performing.
    (
        re.compile(
            r"\b(carefully )?(reviewed and )?considered the (request|matter) and "
            r"(determined|concluded)\b",
            re.I,
        ),
        "drop_sentence",
    ),
    (
        re.compile(r"\bacted (at all times )?in good faith\b", re.I),
        "drop_sentence",
    ),
    (
        re.compile(r"\bnot influenced by (any )?improper (considerations?|motives?)\b", re.I),
        "drop_sentence",
    ),
    # Completion or receipt of a transfer that has not happened yet.
    (
        re.compile(r"\b(payment|funds|distribution) (was|were|has been|have been) "
                   r"(made|paid|transferred|received|delivered)\b", re.I),
        "drop_sentence",
    ),
    # Legal-sufficiency claims. The product is not a lawyer and must not say so.
    (
        re.compile(r"\bthis (record|document|resolution) (is|constitutes) "
                   r"(legal advice|legally sufficient|a legal opinion)\b", re.I),
        "drop_line",
    ),
    # Bracket placeholders that survived into a signable document.
    #
    # Two kinds of bracket exist in this codebase and they must not be conflated:
    #   [date not recorded]     — an honest stated absence (M6). The record says
    #                             the fact is missing. Keep it.
    #   [Borrower Name]         — a blank-fill slot. Rendered into a document a
    #                             trustee could sign, it asserts that a person
    #                             whose identity nobody entered is a party.
    # Only the second kind is a defect.
    (
        re.compile(
            r"\[(Borrower Name|Lender Name|Agent Name|Beneficiary Name|"
            r"Insurance Company|Trustee Name|Amount|Purpose|Date|"
            r"Trust Name|Assignor Name|Assignee Name|Recipient Name|"
            r"Trustee contact information|Trustee Address|Trustee Email|"
            # D10 — the formation-date sentinel was the one bracket the ban layer
            # did NOT refuse, so it printed inside the OPENING STATEMENT of every
            # meeting-type template while every other bracket was caught here.
            r"Date of Trust Formation|"
            r"State the [^\]]*|Title(?:/Subject)?)\]",
            re.I,
        ),
        "refuse",
    ),
]

# ── Load-bearing false findings ──────────────────────────────────────────────
# The loan generator asserted these four as findings of the board. They are
# conclusions, not recorded facts: the trustees never entered that the purpose
# was legitimate, the terms fair, the security adequate, or the trust
# unimpaired. Deleting them leaves the resolution stating only what was
# recorded — who is lending to whom, on what terms.
_INVENTED_FINDINGS = re.compile(
    r"^\s*[•\-]\s*(The loan serves a legitimate purpose|The terms are fair and "
    r"reasonable|Adequate security exists|The loan will not impair)\b.*$",
    re.I | re.M,
)

# A "WHEREAS, the Board has evaluated ... and determined that:" line whose only
# content was the bullet list above becomes a colon pointing at nothing.
_DANGLING_FINDINGS_LEAD = re.compile(
    r"^\s*WHEREAS,\s*the (Board of Trustees|Trustees) (has|have) evaluated "
    r"[^\n]*?determined that:\s*$",
    re.I | re.M,
)

_ABSENT_VOTE = "VOTE: Not recorded. This record does not state a vote count or decision method."


class BannedAssertion(RuntimeError):
    """A document still carries a bracket placeholder after enforcement."""

    def __init__(self, placeholder: str, message: str | None = None):
        self.placeholder = placeholder
        # `message=""` must not silently fall through to the placeholder text:
        # an explicit empty message means the caller has nothing to add, and the
        # old `message or ...` produced "still contains the placeholder ''" —
        # an error naming an empty placeholder, which explains nothing.
        super().__init__(
            message
            if message is not None
            else (
                f"The generated record still contains the placeholder {placeholder!r}. "
                "Record the missing fact before generating — a placeholder cannot be "
                "signed as the act of the trustees."
            )
        )


def _drop_sentence(paragraph: str, match: re.Match) -> str:
    """Remove the sentence containing `match` from `paragraph`."""
    start = match.start()
    end = match.end()
    # Walk back to the previous sentence boundary.
    left = max(paragraph.rfind(". ", 0, start), paragraph.rfind(".\n", 0, start))
    left = 0 if left == -1 else left + 2
    # Walk forward to the next sentence boundary.
    right_candidates = [i for i in (paragraph.find(". ", end), paragraph.find(".\n", end)) if i != -1]
    if right_candidates:
        right = min(right_candidates) + 1
    else:
        right = len(paragraph)
    out = (paragraph[:left] + paragraph[right:]).strip()
    return out


def enforce_banned_assertions(
    text: str,
    template_type: str | None = None,
    template_data: dict | None = None,
    *,
    extra_banned: list[str] | None = None,
) -> str:
    """Remove every assertion the record must not make.

    `extra_banned` takes the spec's `banned_in_output` prose entries — free-text
    rules a human wrote. A prose rule cannot be pattern-matched safely, so any
    entry that embeds a literal assertion in quotes is enforced literally, and
    the rest are the responsibility of the generator. Callers pass them so an
    authored ban is never silently unenforced.
    """
    if not text:
        return text

    td = template_data if isinstance(template_data, dict) else {}

    # A vote may be stated only when the trustee recorded one.
    recorded_vote = td.get("vote") or td.get("decision_method")
    vote_recorded = not (
        recorded_vote is None
        or (isinstance(recorded_vote, str) and not recorded_vote.strip())
    )

    text = _INVENTED_FINDINGS.sub("", text)
    text = _DANGLING_FINDINGS_LEAD.sub("", text)

    lines = text.splitlines()
    out_lines: list[str] = []
    for line in lines:
        replaced = False
        for pattern, action in _UNIVERSAL:
            m = pattern.search(line)
            if not m:
                continue
            if action == "refuse":
                raise BannedAssertion(m.group(0))
            if action == "state_no_vote":
                if vote_recorded:
                    continue  # a recorded vote is allowed in place of the default
                out_lines.append(_ABSENT_VOTE)
                replaced = True
                break
            if action == "drop_line":
                replaced = True
                break
            if action == "drop_sentence":
                line = _drop_sentence(line, m)
                if not line:
                    replaced = True
                break
        if not replaced:
            out_lines.append(line)

    # Literal assertions quoted inside spec prose are enforced verbatim.
    # D10/TestSpecBansEnforced: a spec rule that says No line may contain: "X"
    # states a prohibition. Deleting the offending LINE silently dropped whatever
    # else it carried, and the rule never fired for a phrase embedded mid-line —
    # which is how every operative clause is written. A prohibition is a refusal:
    # say the line cannot be produced and name why.
    result = "\n".join(out_lines)
    for rule in extra_banned or []:
        for quoted in re.findall(r'"([^"]{6,})"', rule):
            if re.search(re.escape(quoted), result, flags=re.I):
                raise BannedAssertion(
                    quoted,
                    f"The generated record contains {quoted!r}, which the template's "
                    "specification forbids: " + " ".join(rule.split()),
                )

    # Collapse blank runs left behind by removals so the record does not read
    # as though something was struck out.
    result = re.sub(r"\n{3,}", "\n\n", result)

    # Any placeholder that survived is a hard stop — never a signable document.
    for pattern, action in _UNIVERSAL:
        if action != "refuse":
            continue
        m = pattern.search(result)
        if m:
            raise BannedAssertion(m.group(0))

    return result


def spec_bans_for(template_type: str | None) -> list[str]:
    """The authored `banned_in_output` prose for a template, if a spec exists.

    Read from disk rather than duplicated in code: the spec is the source of
    truth and the drift test already asserts registry/spec agreement.
    """
    if not template_type:
        return []
    from pathlib import Path
    import json

    here = Path(__file__).resolve()
    # backend/routers/ -> backend/ -> TrustOfficeApp/ -> projects/ -> TrustOffice/
    #
    # parents[1] (backend/specs) is the vendored copy the Docker image carries:
    # the container has /app == backend/, so the authored-tree paths above it do
    # not exist there. Before this was in the list, every lookup fell through to
    # `return []` in production and the whole ban layer silently did nothing —
    # including for the two specs that had already shipped. Try the vendored
    # copy first, then the authored tree (dev), so both agree.
    for up in (1, 3, 4, 5):
        try:
            base = here.parents[up] / "specs" / f"{template_type}.json"
        except IndexError:
            continue
        if base.is_file():
            try:
                data = json.loads(base.read_text())
            except Exception:
                return []
            bans = data.get("banned_in_output")
            return [b for b in bans if isinstance(b, str)] if isinstance(bans, list) else []
    return []

