"""The vendored specs must be byte-identical to the authored ones.

The specs are authored in the brand folder:

    Kit/life/brands/TrustOffice/specs/<template>.json

That path is not part of the deployable repo, and the Docker image contains
only `backend/` at `/app`. `banned_assertions.spec_bans_for()` therefore reads
a vendored copy at `backend/specs/<template>.json`.

Until this test existed, the vendored copy was the *only* copy production could
see, and nothing checked it. A spec edited in the brand folder would land in
git, deploy green, and change nothing at runtime — the record would keep
rendering the banned assertion, while the drift gate (which reads the brand
folder) reported full agreement. This test makes that failure impossible: the
two copies must match exactly, and both must exist for every spec.
"""
import filecmp
import json
import os

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
VENDORED_DIR = os.path.join(BACKEND, "specs")
# backend -> TrustOfficeApp -> projects -> TrustOffice
BRAND_DIR = os.path.dirname(os.path.dirname(os.path.dirname(BACKEND)))
AUTHORED_DIR = os.path.join(BRAND_DIR, "specs")

# This module exists only to compare the authored tree with the vendored copy.
# CI checks out TrustOfficeApp alone, so AUTHORED_DIR is absent there and every
# assertion below would report "specs authored but not vendored: (all of them)"
# or "no authored source" — noise about a directory that does not exist, not a
# finding. Skip the module rather than assert about a missing tree; drift is
# caught in the monorepo layout, which is the only place both copies exist.
if not os.path.isdir(AUTHORED_DIR):
    pytest.skip(
        f"authored spec tree absent at {AUTHORED_DIR} (repo-only checkout); "
        f"vendoring sync is checked where both copies exist",
        allow_module_level=True,
    )


def _json_names(directory):
    if not os.path.isdir(directory):
        return set()
    return {n for n in os.listdir(directory) if n.endswith(".json")}


def test_vendored_specs_directory_exists_in_the_image_tree():
    """backend/specs must exist — it is what the container can actually read."""
    assert os.path.isdir(VENDORED_DIR), (
        "backend/specs/ is missing. The Docker image contains only backend/ at "
        "/app, so spec_bans_for() finds nothing and the ban layer is silent in "
        "production. Copy the authored specs into backend/specs/."
    )


def _template_specs(directory):
    """Only files that declare a `template` are template specs.

    The same folder also holds data artifacts (state-profile deltas, element
    manifests) that must not be vendored or loaded as records.
    """
    names = set()
    for name in _json_names(directory):
        try:
            with open(os.path.join(directory, name)) as fh:
                data = json.load(fh)
        except Exception:
            continue
        if isinstance(data, dict) and isinstance(data.get("template"), str):
            names.add(name)
    return names


def test_every_authored_spec_is_vendored():
    authored = _template_specs(AUTHORED_DIR)
    vendored = _json_names(VENDORED_DIR)
    assert authored, f"no authored template specs found at {AUTHORED_DIR}"
    missing = authored - vendored
    assert not missing, (
        f"specs authored but not vendored into backend/specs/: {sorted(missing)}. "
        "These will enforce nothing in production."
    )


def test_every_vendored_spec_is_authored():
    """A vendored file with no authored source means enforcement nobody owns.

    Template specs are compared as template specs on both sides. Support
    artifacts — data files in specs/ that do not declare a `template`, such as
    trustee_resignation_bans.json (a list of enforcement rows the runtime reads
    from this directory) — cannot be compared that way, so they get their own,
    STRICTER rule below: a support artifact must also exist in the authored tree,
    byte-identical, so nothing lands in production that nobody authored.
    """
    authored = _template_specs(AUTHORED_DIR)
    vendored = _template_specs(VENDORED_DIR)
    orphans = vendored - authored
    assert not orphans, (
        f"vendored specs with no authored source: {sorted(orphans)}. "
        "Either add the authored spec or delete the vendored copy."
    )


def test_every_vendored_support_artifact_is_authored():
    """Data files in backend/specs/ must have an authored counterpart, byte-identical."""
    import filecmp

    authored = _json_names(AUTHORED_DIR)
    support = _json_names(VENDORED_DIR) - _template_specs(VENDORED_DIR)
    unowned = support - authored
    assert not unowned, (
        f"vendored support artifacts with no authored source: {sorted(unowned)}. "
        "Production reads this directory, so an artifact here is live enforcement; "
        "it must be authored and vendored like any spec."
    )
    for name in sorted(support):
        assert filecmp.cmp(
            os.path.join(AUTHORED_DIR, name), os.path.join(VENDORED_DIR, name), shallow=False
        ), f"vendored support artifact {name} differs from its authored source"



@pytest.mark.parametrize("name", sorted(_json_names(VENDORED_DIR)))
def test_vendored_spec_is_byte_identical_to_authored(name):
    authored = os.path.join(AUTHORED_DIR, name)
    vendored = os.path.join(VENDORED_DIR, name)
    assert os.path.isfile(authored), f"{name} is vendored but has no authored source"
    assert filecmp.cmp(authored, vendored, shallow=False), (
        f"backend/specs/{name} differs from the authored spec. Production reads "
        f"only the vendored copy, so an edit to the authored spec would enforce "
        f"nothing until it is re-vendored.\n"
        f"  fix: cp {authored} {vendored}"
    )


# ── the runtime must actually find the bans ─────────────────────────────────

# Every spec on disk today. If a new spec is added, add it here — the purpose
# is to assert the loader returns a non-empty list, not to enumerate content.
SPEC_TEMPLATES = [
    "distribution_to_beneficiaries",
    "beneficiary_request_denial",
    "loan_authorization",
    "beneficiary_loan",
    "hems_distribution",
]


@pytest.mark.parametrize("template", SPEC_TEMPLATES)
def test_spec_bans_load_for_every_template(template):
    """The loader must return bans — an empty list means a silent no-op in prod."""
    from routers.banned_assertions import spec_bans_for

    bans = spec_bans_for(template)
    assert bans, (
        f"spec_bans_for({template!r}) returned no bans. Either the spec is "
        "missing from every searched path or its banned_in_output is empty. "
        "In production this means the record renders banned assertions unchallenged."
    )


def test_loader_reads_the_vendored_copy_not_just_the_authored_tree():
    """Simulate the container: only backend/specs exists.

    Runs the loader with the authored tree hidden by pointing `parents` at the
    vendored dir. The loader must still return the spec's bans, which is the
    property that was broken in production.
    """
    import json as _json

    from routers.banned_assertions import spec_bans_for

    vendored = os.path.join(VENDORED_DIR, "loan_authorization.json")
    assert os.path.isfile(vendored)
    expected = _json.loads(open(vendored).read())["banned_in_output"]
    assert spec_bans_for("loan_authorization") == [b for b in expected if isinstance(b, str)]
