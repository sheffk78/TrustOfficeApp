"""
Purpose classification resolution.

Users do not speak in enum values. They say "housing assistance", "college tuition",
"medical", "my daughter's rent". The database only accepts four values
(``PurposeClassification``), so *something* has to translate — and until this module
existed, both translation sites did it with::

    try:
        purpose_enum = PurposeClassification(purpose)
    except ValueError:
        purpose_enum = PurposeClassification.other

That ``except`` was the bug. Every phrase a human would actually type fell through it and
was persisted as ``other``, silently. Verified live: "Pay $1,200 to Mary for housing
assistance" stored ``purpose_classification: "other"``.

Resolution order here is strict and transparent:

    1. exact enum value                  -> use it
    2. known synonym / phrase            -> mapped enum value
    3. unrecognised                      -> raise, so the caller asks the user

There is deliberately no ``other`` fallback. ``other`` is a value the user may *choose*, not
somewhere we silently put them.
"""

from models import PurposeClassification

# Phrases a trustee or beneficiary actually types, mapped to the stored enum.
# Keys are normalised by _norm() before lookup: lowercase, punctuation folded to
# single spaces. Add freely; resolution is order-independent.
_PURPOSE_SYNONYMS: dict[str, PurposeClassification] = {
    # --- distribution: support paid out under the distribution standard -------------
    "distribution": PurposeClassification.distribution,
    "housing": PurposeClassification.distribution,
    "housing assistance": PurposeClassification.distribution,
    "rent": PurposeClassification.distribution,
    "mortgage": PurposeClassification.distribution,
    "utilities": PurposeClassification.distribution,
    "food": PurposeClassification.distribution,
    "groceries": PurposeClassification.distribution,
    "education": PurposeClassification.distribution,
    "tuition": PurposeClassification.distribution,
    "college tuition": PurposeClassification.distribution,
    "school": PurposeClassification.distribution,
    "medical": PurposeClassification.distribution,
    "medical expenses": PurposeClassification.distribution,
    "healthcare": PurposeClassification.distribution,
    "health": PurposeClassification.distribution,
    "hems": PurposeClassification.distribution,
    "hems support": PurposeClassification.distribution,
    "hems_support": PurposeClassification.distribution,
    "support": PurposeClassification.distribution,
    "maintenance": PurposeClassification.distribution,
    "support maintenance": PurposeClassification.distribution,
    "child support": PurposeClassification.distribution,
    "general support": PurposeClassification.distribution,
    "education expenses": PurposeClassification.distribution,
    "education_expenses": PurposeClassification.distribution,
    "educational expenses": PurposeClassification.distribution,
    "medical expenses": PurposeClassification.distribution,
    "emergency": PurposeClassification.distribution,
    "emergency assistance": PurposeClassification.distribution,
    "discretionary": PurposeClassification.distribution,
    "gift": PurposeClassification.distribution,
    "car repair": PurposeClassification.distribution,
    "transportation": PurposeClassification.distribution,
    # --- compensation: payment to a trustee for services ---------------------------
    "compensation": PurposeClassification.compensation,
    "trustee fee": PurposeClassification.compensation,
    "trustee compensation": PurposeClassification.compensation,
    "trustee fees": PurposeClassification.compensation,
    "professional fee": PurposeClassification.compensation,
    "professional fees": PurposeClassification.compensation,
    "accounting": PurposeClassification.compensation,
    "legal fees": PurposeClassification.compensation,
    "advisor fee": PurposeClassification.compensation,
    # --- expense: cost of administering the trust ----------------------------------
    "expense": PurposeClassification.expense,
    "trust expense": PurposeClassification.expense,
    "administration": PurposeClassification.expense,
    "administrative": PurposeClassification.expense,
    "insurance": PurposeClassification.expense,
    "property tax": PurposeClassification.expense,
    "taxes": PurposeClassification.expense,
    "tax": PurposeClassification.expense,
    "property maintenance": PurposeClassification.expense,
    "maintenance cost": PurposeClassification.expense,
    "filing fee": PurposeClassification.expense,
    "bank fee": PurposeClassification.expense,
    "bank fees": PurposeClassification.expense,
    "technology": PurposeClassification.expense,
    "software": PurposeClassification.expense,
    "travel": PurposeClassification.expense,
    "marketing": PurposeClassification.expense,
    "investment management": PurposeClassification.expense,
    # --- other: explicitly chosen, never defaulted to -------------------------------
    "other": PurposeClassification.other,
    "misc": PurposeClassification.other,
    "miscellaneous": PurposeClassification.other,
    "charitable": PurposeClassification.other,
    "charity": PurposeClassification.other,
    "charitable benevolence": PurposeClassification.other,
    "benevolence": PurposeClassification.other,
}


class PurposeResolutionError(ValueError):
    """Raised when a purpose cannot be mapped to a stored value.

    Callers must surface this to the user as a question. Do not catch and default.
    """

    def __init__(self, raw: str):
        self.raw = raw
        options = ", ".join(p.value for p in PurposeClassification)
        super().__init__(
            f"I couldn't tell which purpose \u201c{raw}\u201d should be recorded as. "
            f"The trust records one of: {options}. Which fits best?"
        )


def _norm(value: str) -> str:
    """Lowercase, fold punctuation/underscores to single spaces."""
    out = []
    for ch in value.lower():
        out.append(ch if ch.isalnum() or ch.isspace() else " ")
    return " ".join("".join(out).split())


def resolve_purpose(raw: object) -> PurposeClassification:
    """Map a user-facing purpose phrase to a ``PurposeClassification``.

    Raises ``PurposeResolutionError`` rather than defaulting to ``other``.
    ``None``/empty is resolved to ``other`` only because the field is optional
    on some call paths and the record is still correct without it.
    """
    if isinstance(raw, PurposeClassification):
        return raw

    if raw is None:
        return PurposeClassification.other

    text = str(raw).strip()
    if not text:
        return PurposeClassification.other

    # 1. exact enum member name or value
    try:
        return PurposeClassification(text)
    except ValueError:
        pass
    try:
        return PurposeClassification[text.lower()]
    except KeyError:
        pass

    # 2. known synonym
    key = _norm(text)
    if key in _PURPOSE_SYNONYMS:
        return _PURPOSE_SYNONYMS[key]

    # 2b. substring containment — "housing assistance for my daughter" still resolves.
    #     Longest match wins so "property maintenance" beats "maintenance".
    candidates = [k for k in _PURPOSE_SYNONYMS if k in key]
    if candidates:
        return _PURPOSE_SYNONYMS[max(candidates, key=len)]

    # 3. no guess. ask.
    raise PurposeResolutionError(text)
