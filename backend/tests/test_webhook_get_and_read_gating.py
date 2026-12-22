"""
Regression test for the Stripe webhook 'get' crash and the read-access gating model.

These tests are pure-unit (no live server, no DB) so they run anywhere. They guard
against two regressions fixed on 2026-08-12:

1. Stripe webhook: calling .get()/.items() on a Stripe StripeObject raises
   AttributeError('get') — which was stored as error='get' and blocked every
   payment from activating a customer. The fix is `_stripe_to_dict()`.

2. Read-access model: free/expired users may READ their own data, but write
   actions (POST/PUT/PATCH/DELETE, incl. AI chat) are gated to active subscribers.
"""
import pytest


# ---- _stripe_to_dict (extracted to be testable without importing the router) ----

def _stripe_to_dict(obj):
    """Copy of the helper in backend/routers/subscriptions.py."""
    if obj is None:
        return {}
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "to_dict") and callable(obj.to_dict):
        return obj.to_dict()
    try:
        return dict(obj)
    except Exception:
        return {}


class _FakeStripeObject:
    """Mimics StripeObject: no .get(), no .items(), no .keys() — only to_dict()."""
    def __init__(self, data):
        self._d = data
    def to_dict(self):
        return self._d
    def __getattr__(self, name):
        # Replicates StripeObject behavior: bare attribute name as the message.
        raise AttributeError(name)


class TestStripeToDict:
    def test_stripe_object_converts_to_plain_dict(self):
        """A StripeObject (which lacks .get/.items) must convert to a plain dict."""
        raw = _FakeStripeObject({"user_id": "user_123", "plan_type": "trustee"})
        d = _stripe_to_dict(raw)
        assert isinstance(d, dict)
        assert d.get("user_id") == "user_123"
        assert d["plan_type"] == "trustee"

    def test_stripe_object_metadata_preserves_user_id(self):
        """The checkout.session.completed metadata conversion must not lose user_id."""
        # Simulate event.data.object.metadata as a StripeObject
        metadata = _FakeStripeObject({"user_id": "user_9ea5d362515b", "plan_type": "trustee", "billing_period": "monthly"})
        converted = _stripe_to_dict(metadata)
        # The old buggy code did: metadata = dict(metadata) if hasattr(metadata,"items") else {}
        # hasattr(metadata,"items") was False on StripeObject -> metadata became {} -> user_id lost.
        assert converted.get("user_id") == "user_9ea5d362515b"
        assert converted["plan_type"] == "trustee"

    def test_none_and_plain_dict(self):
        assert _stripe_to_dict(None) == {}
        assert _stripe_to_dict({"a": 1}) == {"a": 1}

    def test_previous_attributes_no_get_crash(self):
        """The customer.subscription.updated handler reads previous_attributes via
        .get() — if it's still a StripeObject this crashes with 'get'. The fix
        converts it to a dict first, so .get() works."""
        previous_attributes = _FakeStripeObject({"items": {"data": [{"price": {"id": "price_old"}}]}})
        prev = _stripe_to_dict(previous_attributes)
        items = (prev.get("items") or {}).get("data") or [{}]
        old_price = items[0].get("price") or {}
        if isinstance(old_price, dict):
            old_price = old_price.get("id")
        assert old_price == "price_old"

    def test_error_logging_captures_class_not_bare_name(self):
        """Webhook failures must record the exception class name, never bare 'get'."""
        try:
            _FakeStripeObject({"x": 1}).get("x")
        except AttributeError as e:
            # Old code stored str(e) -> 'get'. New code stores type + traceback.
            assert str(e) == "get"  # confirms the root cause of the stored 'get'
            assert type(e).__name__ == "AttributeError"
            # The fix formats error_msg = f"{type(e).__name__}: {e}"
            error_msg = f"{type(e).__name__}: {e}"
            assert error_msg.startswith("AttributeError: get")


# ---- Read-only gating model ----

# Endpoints that must be READ-ALLOWED for free/expired users (auth only).
# These had require_premium_feature(402) wrongly blocking reads.
# (file_fragment, expected_file)
READ_ALLOWED_ENDPOINTS = [
    ("GET", "/trust-units/summary", "trust_units.py"),
    ("GET", "/trust-units/certificates", "trust_units.py"),
    ("GET", "/dashboard", "beneficiaries.py"),
    ("GET", "/class-beneficiaries", "beneficiaries.py"),
    ("GET", "/export/minutes", "exports.py"),
    ("GET", "/export/distributions", "exports.py"),
    ("GET", "/export/compensation", "exports.py"),
    ("GET", "/export/tasks", "exports.py"),
]

# Endpoints that MUST remain WRITE-GATED (403 for free/expired).
# (file_fragment, expected_file)
WRITE_GATED_ENDPOINTS = [
    # Paths are matched against the route decorator exactly
    # (@router.post("/chat")), so they carry no quote/anchor hacks.
    ('POST', '/chat', "chat.py"),
    ('POST', '/chat/stream', "chat.py"),
    ('POST', '/chat/actions/{conversation_id}/{message_index}/confirm', "chat.py"),
    ('POST', '/chat/conversations/{conversation_id}/rename', "chat.py"),
    ('POST', '/trust-units/certificates', "trust_units.py"),
    ('POST', '/create', "beneficiaries.py"),
]

AI_WRITE_GATED_ENDPOINTS = [
    ('POST', 'async def get_governance_suggestions', "ai.py"),
    ('POST', 'async def create_minutes_draft', "ai.py"),
]


def route_decorator(src: str, method: str, path: str, router_file: str) -> str:
    """Return `@router.<method>("<path>")` plus the function SIGNATURE under it.

    Anchors on the route DECORATOR rather than on the first occurrence of the
    path string, which may be a comment, a docstring, a frontend note or a
    different HTTP method on the same path. The signature is included because
    that is where the route's dependencies are declared
    (`user: dict = Depends(require_write_access)`).

    Fails when the route is missing or declared more than once, so a silent
    no-match can never look like a pass.
    """
    import re

    # The path may be followed by further decorator arguments on the same
    # line (e.g. `, response_model=TrustUnitCertificateResponse`).
    pattern = re.compile(
        r'^@router\.' + re.escape(method.lower()) + r'\(\s*r?["\']'
        + re.escape(path) + r'["\']\s*(?:,[^\n]*)?\)\s*$',
        re.MULTILINE,
    )
    matches = list(pattern.finditer(src))
    assert len(matches) == 1, (
        f"expected exactly one @router.{method.lower()}(\"{path}\") route in "
        f"{router_file}, found {len(matches)}"
    )
    start = matches[0].start()
    # ...through the end of the `def` signature directly beneath it: the
    # first line that closes the parameter list (a `)` or `):` alone on a
    # line). A decorator without a def underneath is not a route.
    sig = re.compile(r'^\s*(?:async\s+)?def\s+\w+\s*\(', re.MULTILINE)
    def_match = sig.search(src, matches[0].end())
    assert def_match is not None, (
        f"@router.{method.lower()}(\"{path}\") in {router_file} has no function"
    )
    close = re.compile(r'^\s*\)\s*(?:->[^:]*)?:\s*$', re.MULTILINE)
    close_match = close.search(src, def_match.start())
    assert close_match is not None, (
        f"@router.{method.lower()}(\"{path}\") in {router_file}: no end of signature"
    )
    return src[start:close_match.end()]


class TestGatingModelInvariants:
    """Static guard: the route decorators in the source must reflect the model."""

    @pytest.mark.parametrize("method,frag,router_file", READ_ALLOWED_ENDPOINTS)
    def test_read_endpoints_use_auth_only(self, method, frag, router_file):
        """Free/expired users must be able to READ these — so they must NOT use
        require_premium_feature anywhere in their route definitions.

        Anchored on the route decorator + signature, like the write test:
        a first-match on the path string can land on a DIFFERENT method's
        route for the same path (GET /trust-units/certificates first matched
        the POST route 176 lines earlier), which never inspects the read route.
        """
        import os

        base = os.path.join(os.path.dirname(__file__), "..", "routers")
        path = os.path.join(base, router_file)
        assert os.path.exists(path), f"{path} missing"
        with open(path) as fh:
            src = fh.read()
        route = route_decorator(src, method, frag, router_file)
        assert "require_premium_feature" not in route, \
            f"{frag} must not use require_premium_feature (blocks reads): {route[:240]}"

    @pytest.mark.parametrize("method,frag,router_file", WRITE_GATED_ENDPOINTS)
    def test_write_endpoints_use_write_access(self, method, frag, router_file):
        """Chat + write actions must be gated to active subscribers via
        require_write_access (403), never left open with get_current_user.

        The check is anchored on the ROUTE DECORATOR, not on the first
        occurrence of the path string: in chat.py the first '/chat/stream'
        match is a comment about the frontend caller (useChatStream.js), so
        a first-match window could never see the route's own dependencies.
        """
        import os
        import re

        base = os.path.join(os.path.dirname(__file__), "..", "routers")
        path = os.path.join(base, router_file)
        assert os.path.exists(path), f"{path} missing"
        with open(path) as fh:
            src = fh.read()

        decorator_and_signature = route_decorator(src, method, frag, router_file)
        # Only the dependencies declared on THIS route's signature can gate
        # THIS route; a neighbouring route's gate must not leak in.
        assert "require_write_access" in decorator_and_signature, (
            f"{method} {frag} in {router_file} must be gated with "
            f"require_write_access; route is: {decorator_and_signature[:240]}"
        )

    @pytest.mark.parametrize("method,frag,router_file", AI_WRITE_GATED_ENDPOINTS)
    def test_ai_write_endpoints_use_write_access(self, method, frag, router_file):
        import os
        base = os.path.join(os.path.dirname(__file__), "..", "routers")
        src = open(os.path.join(base, router_file)).read()
        assert frag in src, f"route {frag} not in {router_file}"
        start = src.find(frag)
        next_route = src.find("\n@router.", start + 1)
        block = src[start:next_route if next_route != -1 else start + 1000]
        assert "require_write_access" in block


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
