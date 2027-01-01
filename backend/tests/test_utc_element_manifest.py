"""Gate 4.5 data-structure test: specs/utc-element-manifest.json.

The manifest declares which Uniform Trust Code concepts each minutes template's
generated record must not contradict. It is a DECLARATION layer only — no gate
logic consumes it yet — so this file validates the shape and the review-state
rules, and nothing more. It does NOT judge whether a mapping is correct: that is
an attorney's call, and until an attorney makes it every entry is 'unreviewed'.

Invariants enforced here:
  1. The file parses and has the required top-level keys.
  2. Every entry's template_id exists in TEMPLATE_REGISTRY (no phantom templates).
  3. No duplicate template_id.
  4. Every entry carries the full key set with non-empty lists.
  5. Every entry is explicitly marked unreviewed with reviewed_by null. An entry
     may not quietly become 'reviewed': that requires a named human reviewer
     (reviewed_by set, not an agent/model name) plus a reviewed_on date.
  6. utc_concepts are plain labels from _allowed_utc_concepts — no statutory
     section numbers, UTC citations, or statutory-looking text.
  7. must_not_contradict statements are non-empty strings.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
APP_REPO_DIR = os.path.abspath(os.path.join(BACKEND_DIR, ".."))
BRAND_DIR = os.path.abspath(os.path.join(APP_REPO_DIR, "..", ".."))
AUTHORED_MANIFEST = os.path.join(BRAND_DIR, "specs", "utc-element-manifest.json")
# Deliberately NOT backend/specs/: that folder is for template specs and
# test_spec_vendoring_sync forbids data artifacts there (this manifest is not a
# record — it has no "template" key). Vendored under tests/fixtures/ instead.
VENDORED_MANIFEST = os.path.join(BACKEND_DIR, "tests", "fixtures", "utc-element-manifest.json")

# The manifest is authored in the brand tree. CI checks out TrustOfficeApp
# alone, so BRAND_DIR/specs resolves to /home/runner/work/specs and does not
# exist — all 9 tests in this module failed with "manifest missing" (2027-01-01)
# once the earlier spec-path fixes stopped masking this one. Resolve authored-
# then-vendored; test_vendored_manifest_matches_authored_copy below keeps the two
# identical wherever both copies exist.
MANIFEST_PATH = AUTHORED_MANIFEST if os.path.isfile(AUTHORED_MANIFEST) else VENDORED_MANIFEST

REQUIRED_ENTRY_KEYS = {"template_id", "utc_concepts", "must_not_contradict", "review_status", "reviewed_by"}
ALLOWED_REVIEW_STATUS = {"unreviewed", "reviewed", "rejected"}
AGENT_NAME_TOKENS = ("hermes", "openclaw", "claude", "gpt", "glm", "llm", "assistant", "ai ",
                     "model", "bot", "automated")

# Signals that someone pasted a statutory citation or section number into what
# must remain a plain concept-name list.
STATUTE_PATTERN = re.compile(
    r"(?:\bUTC\b|§|\bSec\.?\s*\d|\bSection\s*\d|\bArticle\s+[IVXLCDM]+\b|\b\d+[A-Za-z]?-\d+|\(\d+\))"
)


def _manifest() -> dict:
    with open(MANIFEST_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def _entries() -> list:
    return _manifest()["templates"]


def _registry() -> dict:
    from routers.template_registry import TEMPLATE_REGISTRY

    return TEMPLATE_REGISTRY


def _looks_like_agent_name(name) -> bool:
    if not name:
        return False
    lowered = str(name).lower()
    return any(tok in lowered for tok in AGENT_NAME_TOKENS)


class TestUtcElementManifest:
    def test_manifest_parses(self):
        assert os.path.isfile(MANIFEST_PATH), f"manifest missing: {MANIFEST_PATH}"
        m = _manifest()
        assert isinstance(m, dict)
        for key in ("templates", "_allowed_utc_concepts", "_status_rules", "_disclaimer"):
            assert key in m, f"manifest missing top-level key {key!r}"

    def test_every_template_id_exists_in_registry(self):
        reg = _registry()
        unknown = [e["template_id"] for e in _entries() if e.get("template_id") not in reg]
        assert not unknown, f"manifest names templates that do not exist in TEMPLATE_REGISTRY: {unknown}"

    def test_no_duplicate_template_ids(self):
        ids = [e.get("template_id") for e in _entries()]
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        assert not dupes, f"duplicate template_id entries in manifest: {dupes}"

    def test_entry_shape(self):
        for e in _entries():
            tid = e.get("template_id", "<missing template_id>")
            missing = REQUIRED_ENTRY_KEYS - set(e)
            assert not missing, f"{tid}: entry missing keys {sorted(missing)}"
            assert isinstance(e["utc_concepts"], list) and e["utc_concepts"], (
                f"{tid}: utc_concepts must be a non-empty list"
            )
            assert isinstance(e["must_not_contradict"], list) and e["must_not_contradict"], (
                f"{tid}: must_not_contradict must be a non-empty list"
            )

    def test_every_entry_is_explicitly_unreviewed(self):
        """No entry may quietly become 'reviewed'; that needs a named human + date.

        This is the guard against a silent flag flip: as long as no attorney has
        reviewed the mapping, review_status MUST be 'unreviewed' and reviewed_by
        MUST be null. To legitimately mark an entry reviewed, this test must be
        updated together with the entry (reviewer name + reviewed_on date), which
        makes the change a visible, reviewable diff rather than a quiet flip.
        """
        bad = []
        for e in _entries():
            tid = e.get("template_id", "<missing template_id>")
            if e.get("review_status") != "unreviewed":
                bad.append(
                    f"{tid}: review_status={e.get('review_status')!r} — no attorney has reviewed "
                    f"this mapping; expected 'unreviewed'"
                )
            if e.get("reviewed_by") is not None:
                bad.append(f"{tid}: reviewed_by={e.get('reviewed_by')!r} — expected null while unreviewed")
        assert not bad, "Manifest review-state violations:\n  " + "\n  ".join(bad)

    def test_review_status_values(self):
        bad = [f"{e.get('template_id')}={e.get('review_status')}" for e in _entries()
               if e.get("review_status") not in ALLOWED_REVIEW_STATUS]
        assert not bad, f"invalid review_status value(s): {bad}"

    def test_no_agent_reviewer_names(self):
        bad = [e.get("template_id") for e in _entries() if _looks_like_agent_name(e.get("reviewed_by"))]
        assert not bad, f"reviewed_by must name a human reviewer, not an agent/model: {bad}"

    def test_concepts_are_plain_names(self):
        """Concepts must be plain labels — never section numbers or statutory text."""
        allowed = set(_manifest()["_allowed_utc_concepts"])
        violations = []
        for e in _entries():
            for c in e["utc_concepts"]:
                if not isinstance(c, str) or not c.strip():
                    violations.append(f"{e.get('template_id')}: empty concept")
                    continue
                if STATUTE_PATTERN.search(c):
                    violations.append(f"{e.get('template_id')}: concept {c!r} looks like a statutory citation")
                if c not in allowed:
                    violations.append(f"{e.get('template_id')}: concept {c!r} not in _allowed_utc_concepts")
        assert not violations, "UTC concept violations:\n  " + "\n  ".join(violations)

    def test_must_not_contradict_are_statements(self):
        for e in _entries():
            for s in e["must_not_contradict"]:
                assert isinstance(s, str) and s.strip(), f"{e.get('template_id')}: empty must_not_contradict statement"

    def test_manifest_concepts_do_not_quote_statute_text(self):
        """must_not_contradict may describe a record; it may not carry a statute citation."""
        bad = [f"{e.get('template_id')}: {s!r}" for e in _entries() for s in e["must_not_contradict"]
               if isinstance(s, str) and STATUTE_PATTERN.search(s)]
        assert not bad, "must_not_contradict contains statutory-looking citations:\n  " + "\n  ".join(bad)


def test_vendored_manifest_matches_authored_copy():
    """The vendored copy must not drift from the authored manifest.

    CI reads backend/specs/utc-element-manifest.json because the brand tree is
    not in that checkout. A stale vendored copy would let the review gate check
    an obsolete manifest while the authored one moved on, so compare whenever
    both exist. Skips where there is only one copy — nothing to compare then.
    """
    if not os.path.isfile(AUTHORED_MANIFEST):
        import pytest

        pytest.skip("authored manifest not present; only one copy to check")
    with open(AUTHORED_MANIFEST, "rb") as a, open(VENDORED_MANIFEST, "rb") as v:
        assert a.read() == v.read(), (
            "backend/specs/utc-element-manifest.json differs from the authored "
            f"manifest; fix: cp {AUTHORED_MANIFEST} {VENDORED_MANIFEST}"
        )
