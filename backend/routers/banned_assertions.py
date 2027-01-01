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

    # Prose bans that name no literal: enforced per template where the forbidden
    # sentence can be tied to a recorded fact (see spec_ban_rules).
    _enforce_spec_bans(result, template_type, td if isinstance(td, dict) else {})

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



# ── trustee_resignation: prose bans made executable ────────────────────────────
# Every entry in specs/trustee_resignation.json `banned_in_output` is prose, so
# none carried a quoted literal and NONE of the 24 bans was enforced (0 of 24).
# The bans read like guarantees; a reader counted 24 rules and reasonably
# concluded a fabricated departure record was blocked. It was not.
#
# Each rule is FACT-CONDITIONAL SUPPRESSION — the shape the vote rule has always
# had ("a vote may be stated only when a trustee recorded one"). A rule names a
# phrase the generator emits and the recorded fact that licenses it; the phrase
# is refused unless template_data carries that fact. The prose ban itself is
# never pattern-matched.
#
# This is defence-in-depth, not a rewrite. The generator already renders "has
# not been recorded" for every unrecorded status (c11ecbdb). These rules exist to
# catch a FUTURE regression — a restored default, a coerced empty value — and to
# refuse fabricated text reaching this layer from any other path. A rule that
# fires on the generator's own honest output is a wrong rule; the sweep in
# tests/test_trustee_resignation_bans_enforced.py proves none does, across every
# value the form can send.
#
# A rule refuses (raises) rather than deleting: each phrase it names is a finding
# about the trust's affairs, and deleting a finding would leave a signable record
# that no longer says what was decided. A refusal names the spec rule so the
# failure points at the cause.
_BANS_TABLE = "trustee_resignation_bans.json"


# Bans this template enforces in code rather than through a table row. The
# coverage test reads this, so a ban claimed covered here is exercised by a
# test that proves the code path fires.
#   5  a resolution line names a departing trustee who was not recorded
#   6  an effective date in the text other than the one recorded
#   8  a stated reason when departure_reason was not recorded
#   9  a removal basis when removal_basis was not recorded
#  10 a removal authority when removal_authority was not recorded
#  12 evidence of death / basis for incapacity when event_evidence was not recorded
CODE_ENFORCED_BANS = frozenset({5, 6, 8, 9, 10, 12})


def spec_ban_rules(template_type: str | None) -> list[tuple[str, int, str, object, str]]:
    """Compiled rules for a spec whose bans are prose. Empty when none exist.

    Read from disk, same search order as spec_bans_for (vendored copy first).
    Row shape: (needle, rule number, licence field, allowed values, why).
    """
    if not template_type:
        return []
    from pathlib import Path
    import json

    here = Path(__file__).resolve()
    for up in (1, 3, 4, 5):
        try:
            base = here.parents[up] / "specs" / f"{template_type}_bans.json"
        except IndexError:
            continue
        if base.is_file():
            try:
                rows = json.loads(base.read_text())
            except Exception:
                return []
            return [tuple(r) for r in rows if isinstance(r, list) and len(r) == 5]
    return []


def _licence_holds(td: dict, field: str, allowed) -> bool:
    """Does `template_data` carry the fact that licenses the phrase?"""
    if not field:
        return False  # never licensed
    if field == "successor_status" and not str(td.get("successor_status") or "").strip():
        # Legacy payloads carry `successor_appointed` + `successor_name` with no
        # status string. The generator already maps that boolean when it renders,
        # so the licence must read the same fact the same way — otherwise a
        # correctly-recorded appointment is refused as a fabrication. This is the
        # same legacy-shape bug fixed in generate_trustee_resignation_content;
        # the two paths must not disagree about what a record says.
        if td.get("successor_appointed"):
            implied = "appointed" if str(td.get("successor_name") or "").strip() else "identified"
            if isinstance(allowed, (list, tuple, set)) and implied in allowed:
                return True
    if field == "__resignation_accepted__":
        # The only honest acceptance is a resignation with a recorded decision
        # method ("record that the resignation of X is accepted").
        return (
            str(td.get("departure_type") or "").strip().lower() == "resignation"
            and bool(str(td.get("decision_method") or "").strip())
        )
    if field == "__ended_office__":
        return (
            str(td.get("departure_type") or "").strip().lower() == "death"
            or str(td.get("incapacity_nature") or "").strip().lower() == "permanent"
        )
    if field == "__continuing_recorded__":
        departing = str(td.get("departing_trustee_name") or "").strip().lower()
        return any(
            str(n).strip().lower() not in ("", departing)
            for n in (td.get("remaining_trustees") or [])
        )
    if field == "__no_continuing_recorded__":
        return not _licence_holds(td, "__continuing_recorded__", None)
    if allowed == "__nonempty__":
        got = td.get(field)
        if isinstance(got, (list, tuple)):
            return any(str(v).strip() for v in got)
        return bool(str(got or "").strip())
    got = td.get(field)
    if isinstance(got, str):
        return got.strip().lower() in allowed
    if isinstance(got, (list, tuple)):
        return any(str(v).strip().lower() in allowed for v in got)
    return False


_RECORDED_LABELS = (
    ", stating as the reason: ",
    ", on the basis of: ",
    " Evidence of death on record: ",
    " Basis for this record: ",
)
_AUTHORITY_SPAN = re.compile(r"was decided under .+?, on the basis of: ", re.I)
_LABEL_FACTS = (
    (", stating as the reason: ", 8, "departure_reason", "a reason for resigning"),
    (", on the basis of: ", 9, "removal_basis", "a basis for removal"),
    (" Evidence of death on record: ", 12, "event_evidence", "evidence of death"),
    (" Basis for this record: ", 12, "event_evidence", "a basis for the incapacity record"),
)


def _strip_recorded_text(line: str) -> str:
    """Remove a trustee's own recorded words so no rule can refuse them.

    The generator writes a recorded reason, basis, authority or evidence after a
    fixed label; that tail is the member's text, not the generator's assertion.
    The removal authority sits between "was decided under " and ", on the basis of:".

    Every span is removed, not just the first match. Stripping only the authority
    left the basis text behind ("... decidedmisconduct and breach of fiduciary
    duty; removal was valid and legally effective"), so the member's own words were
    still scanned and refused — enforcement then edited a record that was correct.
    """
    m = _AUTHORITY_SPAN.search(line)
    if m:
        # Preserve the label: replacing the span with bare "was decided" deleted the
        # ", on the basis of: " that the cut below depends on, leaving the basis
        # text orphaned and scannable. Keeping the label lets the loop remove it.
        line = line[: m.start()] + "was decided, on the basis of: " + line[m.end():]
    # A label may appear more than once (basis AND evidence); cut from the
    # earliest label to the end, since recorded free text always runs to the end
    # of its clause.
    for label in _RECORDED_LABELS:
        idx = line.find(label)
        if idx != -1:
            line = line[:idx]
            break
    return line


# The absence guard: precise, not a substring.
#
# Honest output DOES sometimes contain the needle — as the thing it denies:
#   "Whether that resignation was accepted is not recorded on this record."
# So a guard is required. But a bare `"not recorded" in line` check was a bypass:
# appending those words to any fabrication laundered it, measured:
#   "No successor Trustee has been appointed or identified."              -> REFUSED
#   "... identified on this record; this is not recorded anywhere else."  -> ALLOWED
#
# The distinction is grammatical, so the guard is too: an honest line makes the
# fact its SUBJECT of an open question ("Whether ...") and negates the recording.
# A fabrication asserts the fact affirmatively and appends noise. Requiring the
# line to OPEN with an interrogative frame is what separates the two — a
# fabrication cannot start with "Whether" and still claim the fact as true.
_ABSENCE_CLAUSE = re.compile(
    r"^[\s•\-\u2022*]*(whether\b|it\s+is\s+not\s+recorded\b|no\s+record\b)", re.I
)
_ABSENCE_NEGATION = re.compile(r"\b(not|never|no)\b.{0,40}\b(recorded|determined|confirmed|established)\b", re.I)
_NEGATION_IN_NEEDLE = re.compile(r"\b(not|never|no|without)\b", re.I)
_SENTENCE_SPLIT = re.compile(r"(?<=[.;])\s+")


def _states_absence(line: str, needle: str) -> bool:
    """Is the needle, in THIS line, the thing the record denies rather than asserts?

    Two conditions, each shutting a hole that was measured, not imagined:

    1. The needle itself must carry no negation. A needle like "has not yet been
       determined" or "is recorded as outstanding" IS a negative finding, so a
       line containing it is asserting it, not denying it. Without this, a
       fabricated "not yet determined" rescued itself.

    2. The needle must sit inside a clause that OPENS as an open question and
       negates the recording — "Whether that resignation was accepted is not
       recorded on this record." Anchoring per SENTENCE, not per line, because
       the generator puts this clause mid-sentence after a "NOW, THEREFORE, it
       is recorded that ..." recital.

    Without condition 2, appending "is not recorded" to any fabrication laundered
    it: "No successor Trustee has been appointed or identified; this is not
    recorded anywhere else" is not an open question — it asserts the fact first
    and then appends noise, which is what a fabrication does.
    """
    if _NEGATION_IN_NEEDLE.search(needle):
        return False
    for clause in _SENTENCE_SPLIT.split(line):
        if needle in clause.lower() and _ABSENCE_CLAUSE.match(clause) and _ABSENCE_NEGATION.search(clause):
            return True
    return False


_DATE_IN_TEXT = re.compile(r"\b(\d{4}-\d{2}-\d{2}|[A-Z][a-z]+ \d{1,2}, \d{4})\b")


def _enforce_spec_bans(text: str, template_type: str | None, td: dict) -> None:
    """Refuse a sentence whose licensing fact was not recorded. No-op otherwise."""
    if not text:
        return
    rules = spec_ban_rules(template_type)
    if not rules:
        return
    # Rule 5 / 6 / 16 (name slots): the title and the date must be the recorded ones.
    departing = str(td.get("departing_trustee_name") or "").strip()
    for line in text.splitlines():
        if line.startswith("Resolution: ") and " \u2014 " in line:
            if departing and not line.endswith(" \u2014 " + departing) and line.count(" \u2014 ") == 1:
                raise BannedAssertion(
                    line,
                    "The resolution names a departing trustee other than the one recorded "
                    "in template_data. Specification forbids it (banned_in_output #5: "
                    "A departing trustee's name that was not recorded).",
                )
        if not departing and line.startswith("Resolution: "):
            raise BannedAssertion(
                line,
                "The resolution names a departing trustee, but no departing trustee was "
                "recorded in template_data. Specification forbids it (banned_in_output #5).",
            )
    recorded_date = str(td.get("effective_date") or "").strip()
    meeting_date = str(td.get("meeting_date") or "").strip()
    # Strip each line's recorded free text first. A date inside the trustee's own
    # reason ("... the deadline of 2026-03-01 was missed") is the member's fact, not
    # the generator announcing an effective date; refusing it made enforcement
    # edit a record nobody asked it to touch.
    for line in text.splitlines():
        for found in _DATE_IN_TEXT.findall(_strip_recorded_text(line)):
            if recorded_date and found not in (recorded_date, meeting_date):
                raise BannedAssertion(
                    found,
                    f"The record carries the date {found!r}, but the effective date recorded in "
                    f"template_data is {recorded_date!r}. Specification forbids it (banned_in_output "
                    "#6: an effective date that was not recorded, or one defaulted to today's date).",
                )
    # A recorded-text label whose field is empty: the text asserts a recorded
    # fact (a reason, a basis, an authority, evidence) that nobody recorded.
    # These labels are stripped before the table rules run, so they are checked
    # here, on the raw line.
    for label, rule_no, field, kind in _LABEL_FACTS:
        if label not in text:
            continue
        if _licence_holds(td, field, "__nonempty__"):
            continue
        raise BannedAssertion(
            label.strip(),
            f"The generated record states {kind} that was not recorded: no "
            f"{field} was given in template_data. Specification forbids it "
            f"(banned_in_output #{rule_no}; specs/{template_type}.json).",
        )
    if "was decided under" in text.lower() and not _licence_holds(
        td, "removal_authority", "__nonempty__"
    ) and not _licence_holds(td, "authority_reference", "__nonempty__"):
        raise BannedAssertion(
            "was decided under",
            "The removal recital names an authority, but no removal_authority was "
            "recorded in template_data. Specification forbids it (banned_in_output "
            "#10; specs/trustee_resignation.json).",
        )
    for needle, rule_no, field, allowed, why in rules:
        for line in text.splitlines():
            checked = _strip_recorded_text(line).lower()
            if needle not in checked:
                continue
            if _licence_holds(td, field, allowed):
                continue
            # An honest line denies the fact; only a fabrication asserts it.
            if _states_absence(_strip_recorded_text(line), needle):
                continue
            raise BannedAssertion(
                needle,
                f"The generated record states {needle!r}. {why[0].upper() + why[1:]}. "
                + (
                    f"Specification forbids it (banned_in_output #{rule_no}; "
                    f"specs/{template_type}.json)."
                    if rule_no
                    else f"An unrecorded status must be stated as not recorded, never as a "
                    f"finding; the spec's generation_guidance forbids this "
                    f"(specs/{template_type}.json)."
                ),
            )
