"""Lease minutes must not state terms the trustee never agreed to.

Live walkthrough 2027-01-02 (minutes_03ac08fcebcc). The member said: lease 128
Maple Street to John Doe at $2,300/month. The rendered document said:

    Term: [X] years
    Monthly Rent: 2300
    • Security Deposit: equivalent to one month's rent
    • Permitted Use: residential occupancy

and then, further down the same page:

    WHAT THIS DRAFT STILL NEEDS
      • Lease Term  • Security Deposit  • Permitted Use

The document authorizes the Trustees to EXECUTE A LEASE, so each of those lines
is a term of that lease. "equivalent to one month's rent" and "residential
occupancy" were not display fallbacks — they were contractual terms this product
invented on the Trustees' authority, in a file the Trustees signed, while
simultaneously admitting the facts were unsupplied. Invented terms in a lease
are the kind of defect that costs real money later.

Also: "[X] years" is a fill-in-the-blank that made it into a signable record,
and "2300" is a raw float where the document says dollars.
"""
from routers.minutes import generate_real_estate_lease_content

# The exact payload from the failing production record.
FAILING = {
    "property_address": "128 Maple Street",
    "tenant_name": "John Doe",
    "monthly_rent": 2300,
}


def test_unstated_terms_are_never_filled_with_defaults():
    body = generate_real_estate_lease_content(dict(FAILING))
    for invented in (
        "equivalent to one month's rent",
        "residential occupancy",
    ):
        assert invented not in body.lower(), (
            f"{invented!r} is a lease term no trustee agreed to. It must never be "
            "supplied by a default in a document that authorizes signing."
        )


def test_unstated_terms_are_stated_as_not_recorded():
    body = generate_real_estate_lease_content(dict(FAILING))
    assert "Term: not recorded" in body
    assert "Security Deposit: not recorded" in body
    assert "Permitted Use: not recorded" in body


def test_no_bracket_placeholder_reaches_the_document():
    body = generate_real_estate_lease_content(dict(FAILING))
    for marker in ("[X]", "[Property Address]", "[Tenant Name]", "[Amount]"):
        assert marker not in body


def test_rent_renders_as_currency():
    body = generate_real_estate_lease_content(dict(FAILING))
    assert "$2,300.00" in body
    assert "Monthly Rent: 2300" not in body


def test_supplied_terms_are_rendered_verbatim():
    body = generate_real_estate_lease_content(
        {
            **FAILING,
            "lease_term": "2 years",
            "security_deposit": 2300,
            "permitted_use": "professional office",
        }
    )
    assert "Term: 2 years" in body
    assert "$2,300.00" in body  # deposit and rent both formatted
    assert "Permitted Use: professional office" in body
    assert "not recorded" not in body.split("LEASE TERMS:")[1].split("═══")[0]


def test_genuine_zero_rent_is_distinguished_from_absent():
    """A real $0 rent (family arrangement) must not read as 'not recorded'."""
    body = generate_real_estate_lease_content({**FAILING, "monthly_rent": 0})
    assert "$0.00" in body
    assert "not recorded (monthly rent)" not in body
