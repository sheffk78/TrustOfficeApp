"""Drift gate: Kit/life/brands/TrustOffice/specs/<template>.json vs the code.

Why this exists (2026-12-29): the plan says "one spec drives three artifacts"
(spec -> form fields -> generation guidance -> verification). In reality no
runtime code loads a spec file. Every spec reference in backend/ is a COMMENT:

    backend/routers/template_registry.py:605  # Spec: .../specs/distribution_to_beneficiaries.json
    backend/routers/minutes.py:2256            # Spec: .../specs/beneficiary_request_denial.json

so spec and code are hand-maintained in parallel and can drift silently: a
prompt string or a form field can stop agreeing with its spec and no test
fails. This file makes that drift a build failure instead of a shipped defect.

What it checks, per spec (data-driven; adding template #3 is one line in
SPEC_TO_TEMPLATE plus its spec file):

  1. The spec's declared template id ("template") exists in TEMPLATE_REGISTRY.
  2. Every field in the spec's required_facts list exists in the registry
     entry's "fields" list — EXCEPT the named SHARED_FIELDS, which the
     meeting shell / request envelope supplies rather than the template's own
     field list (see SHARED_FIELDS for the evidence each exemption rests on;
     an exemption that is no longer backed by real code fails this test).
  3. required flag parity: spec mandatory == registry required (for every
     field the registry owns).
  4. Select-option parity: a spec "options" list is offered verbatim by the
     registry field (the registry may offer MORE, never fewer).
  5. minutes._SPEC_GATES (the hand-maintained completeness gate that claims to
     "mirror the specs") enforces every spec-mandatory field the registry owns.

Failure messages name the exact drifting field so the fix is a lookup, not an
investigation.

Spec schema (as found, NOT redesigned here):
  top-level keys: "template", "spec_version", "created", "author",
    "document_kind", "display_name", "assistant_mode", ["review", ...prose],
    "required_facts", "deferred_facts", "required_elements",
    "banned_in_output", "generation_guidance"
  required_facts[]: {"field": <id>, "label", "type", "mandatory": bool,
                    "tier": "A|B|C", "closes_defect", ["options"], ["note"],
                    ["conditional_on"], ["new_field"], ["relabel"],
                    ["was_optional"]}
  required_elements[]: {"element": <name>, "source": <field ids or
                    "computed in code" / "generated statement, no field">,
                    "status": "have|fix|new|gap ..."}   <-- element list, keyed
                    "element"; "source" names the required_facts ids
  deferred_facts[]: {"field", "why_deferred"}
  banned_in_output: [str]
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

# The specs live in the brand folder, above the app repo:
#   .../brands/TrustOffice/projects/TrustOfficeApp/backend  ->  .../brands/TrustOffice/specs/<template>.json
BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
APP_REPO_DIR = os.path.abspath(os.path.join(BACKEND_DIR, ".."))
BRAND_DIR = os.path.abspath(os.path.join(APP_REPO_DIR, "..", ".."))
AUTHORED_SPECS_DIR = os.path.join(BRAND_DIR, "specs")
VENDORED_SPECS_DIR = os.path.join(BACKEND_DIR, "specs")

# Read the authored tree when this checkout has one, else the vendored copy
# that ships inside backend/. CI checks out TrustOfficeApp alone, so BRAND_DIR
# resolves to the GitHub Actions workspace and "specs" does not exist there —
# every spec test in this module failed on /home/runner/work/specs (all 33
# cases, 2027-01-01). Same resolution and same reasoning as tests/spec_paths.py;
# byte-identity between the two trees is asserted separately, so reading either
# copy here tests the same content.
SPECS_DIR = AUTHORED_SPECS_DIR if os.path.isdir(AUTHORED_SPECS_DIR) else VENDORED_SPECS_DIR

# One line per template that has a spec. Adding template #3 = one entry here
# plus specs/<template_id>.json.
SPEC_TO_TEMPLATE = {
    "appointment_successor_trustee": "appointment_successor_trustee",
    "trustee_direction": "trustee_direction",
    "distribution_to_beneficiaries": "distribution_to_beneficiaries",
    "beneficiary_request_denial": "beneficiary_request_denial",
    "loan_authorization": "loan_authorization",
    "spending_authorization": "spending_authorization",
    "real_estate_purchase": "real_estate_purchase",
    "beneficiary_distribution_notice": "beneficiary_distribution_notice",
    "beneficiary_periodic_notice": "beneficiary_periodic_notice",
    "assignment_of_personal_property": "assignment_of_personal_property",
    "beneficiary_loan": "beneficiary_loan",
    "hems_distribution": "hems_distribution",
    "trustee_resignation": "trustee_resignation",
    "conflict_of_interest": "conflict_of_interest",
    "trust_amendment": "trust_amendment",
    "annual_review": "annual_review",
    "trustee_compensation": "trustee_compensation",
    "initial_trustee_meeting": "initial_trustee_meeting",
    "bill_of_sale": "bill_of_sale",
    "general_assignment": "general_assignment",
    "beneficiary_receipt_release": "beneficiary_receipt_release",
    "grantor_trust_election": "grantor_trust_election",
    "reserve_account_resolution": "reserve_account_resolution",
    "successor_trustee_acceptance": "successor_trustee_acceptance",
    "trustee_indemnification_release": "trustee_indemnification_release",
    "evaluate_distribution": "evaluate_distribution",
    "benevolence_approval": "benevolence_approval",
    "insurance_authorization": "insurance_authorization",
    "trust_termination": "trust_termination",
    "bank_account_authorization": "bank_account_authorization",
    "acceptance_of_property": "acceptance_of_property",
    "appointment_additional_trustee": "appointment_additional_trustee",
    "business_interest_acquisition": "business_interest_acquisition",
    "change_of_situs": "change_of_situs",
    "designation_of_beneficiaries": "designation_of_beneficiaries",
    "disposition_of_asset": "disposition_of_asset",
    "emergency_ratification": "emergency_ratification",
    "fiscal_year_election": "fiscal_year_election",
    "general_meeting": "general_meeting",
    "investment_policy": "investment_policy",
    "power_of_attorney": "power_of_attorney",
    "quarterly_review": "quarterly_review",
    "real_estate_lease": "real_estate_lease",
    "tax_filing_authorization": "tax_filing_authorization",
}

# Facts a spec requires that are NOT expected to appear in the registry entry's
# own "fields" list because the shared meeting shell / request envelope
# supplies them for every template. Each exemption is tied to the code that
# actually supplies the value, and test_shared_field_exemptions_are_still_backed
# fails if that code disappears — so this list cannot become a place to hide
# drift.
#
#   meeting_date     -> request envelope (MinutesTemplateFormPage formData.meeting_date;
#                       routers/minutes.py reads template_data["meeting_date"] as the
#                       decision/meeting date and renders it in the shell header).
#   trustees_present -> shared attendee selector (frontend buildBaseData spreads
#                       formData.trustees_present into every template payload;
#                       minutes._SPEC_GATES path enforces it for every spec template).
#   decision_method  -> for beneficiary_request_denial ONLY: registry field +
#                       DenialFields select. It is deliberately NOT exempted for
#                       distribution_to_beneficiaries — see test_required_facts_exist.
SHARED_FIELD_EVIDENCE = {
    "meeting_date": ("frontend/src/pages/MinutesTemplateFormPage.js", "meeting_date:"),
    "trustees_present": (
        "frontend/src/pages/minutesTemplateForm/templateDataBuilders.js",
        "trustees_present: formData.trustees_present",
    ),
}
SHARED_FIELDS = set(SHARED_FIELD_EVIDENCE)


# ── Known, verified spec-vs-code drift (FOUND BY THIS TEST, 2026-12-29) ──────────
#
# These are REAL defects in the code, not spec problems, and they are listed
# here only so the rest of the suite stays mergeable while they are open. They
# are NOT exemptions:
#   * the owning test fails on any NEW drift immediately (not listed here);
#   * the owning test also fails once a listed defect is FIXED, until the entry
#     is deleted (so an entry can never become a permanent hiding place);
#   * test_known_drift_is_visible prints every open defect on every run.
#
# Each check owns its own known-drift map, keyed by template then field, and the
# owning test verifies the entry is STILL a real gap on every run (see
# test_required_facts_exist / test_spec_gates_mirror_spec_mandatory_fields).
# To close an entry: fix the code as described, then delete the entry.

# Drift owned by test_required_facts_exist (spec fact not collected by the registry).
KNOWN_DRIFT_UNCOLLECTED = {
    # 2026-12-29: distribution_to_beneficiaries.decision_method closed. The field is
    # now collected in TEMPLATE_REGISTRY (select, required), enforced by
    # minutes._SPEC_GATES, rendered only from the recorded value, and the chat.py
    # setdefault('unanimous_written_consent') fabrication is removed (defect H10).
}


# Drift owned by test_spec_gates_mirror_spec_mandatory_fields (registry field is
# marked required but the generation completeness gate does not enforce it).
KNOWN_DRIFT_UNGATED = {
    # 2026-12-29: distribution_to_beneficiaries.distribution_items closed. It is now
    # in minutes._SPEC_GATES and an empty schedule fails generation naming the fact;
    # within the generator an unnamed beneficiary is a 422, never a dropped row (H9).

    # 2026-12-29: the nine initial_trustee_meeting act booleans are DELIBERATELY not
    # gated. Gating them refused every legitimate first meeting (4 pre-existing
    # create/generate tests 422'd) because they are recorded decisions, not
    # preconditions. The defect they carry is in the generator — defaulting each act
    # to True so an empty record fabricated 14 resolutions — and the fix belongs
    # there: state "not adopted at this meeting". A deliberate False is already a
    # recorded answer via _fact_absent. Listed so the gap stays visible, not silent.
    "initial_trustee_meeting": {
        f: ("Recorded decision, not a precondition. Gated here it refused every "
            "legitimate first meeting; the generator must state \"not recorded\" "
            "instead of defaulting the value.")
        for f in (
            "accept_trusteeship", "acknowledge_fiduciary_duties", "authorize_ein",
            "accept_initial_property", "authorize_insurance", "designate_record_keeper",
            "adopt_governance_standards", "authorize_professional_services",
            "ratify_prior_actions", "fiscal_year_end", "compensation_type",
        )
    },
}


def _known_drift(template_id: str) -> set:
    """Union of all known-drift fields for a template (for reporting)."""
    return set(KNOWN_DRIFT_UNCOLLECTED.get(template_id, {})) | set(KNOWN_DRIFT_UNGATED.get(template_id, {}))


# Facts a spec may cite as sourced from the trust record. The frontend builder
# injects these into every template payload (templateDataBuilders.js buildBaseData,
# lines 18-21) from the trust entity; the generators read them from template_data.
TRUST_RECORD_FIELDS = {
    "article_ref_distribution",
    "article_ref_compensation",
    "article_ref_amendment",
    "beneficiary_standard",
}


def _matches_source(token: str, known: set) -> bool:
    """Resolve a prose source token against known ids.

    Exact id wins. Otherwise a known id that CONTAINS the token resolves it, so
    the specs' shorthand ("items" for distribution_items, "trustees" for
    trustees_present) matches without listing every abbreviation.
    """
    token = token.strip().lower()
    if not token:
        return False
    if token in {k.lower() for k in known}:
        return True
    toks = {k.lower() for k in known}
    return any(token in k for k in toks)


def _spec_path(spec_name: str) -> str:
    return os.path.join(SPECS_DIR, f"{spec_name}.json")


def _load_spec(spec_name: str) -> dict:
    with open(_spec_path(spec_name), "r", encoding="utf-8") as f:
        return json.load(f)


def _registry() -> dict:
    from routers.template_registry import TEMPLATE_REGISTRY

    return TEMPLATE_REGISTRY


def _registry_fields(template_id: str) -> dict:
    return {f["name"]: f for f in _registry()[template_id].get("fields", [])}


def _spec_gates_from_minutes() -> dict:
    """Parse the hand-maintained _SPEC_GATES table out of routers/minutes.py.

    The table is a local literal inside an endpoint function, so it is read
    from source rather than imported.
    """
    src_path = os.path.join(BACKEND_DIR, "routers", "minutes.py")
    with open(src_path, "r", encoding="utf-8") as f:
        src = f.read()
    m = re.search(r"_SPEC_GATES: dict\[str, list\[tuple\[str, str\]\]\] = \{(.*?)\n    \}", src, re.S)
    assert m, "minutes._SPEC_GATES table not found — update this parser"
    body = m.group(1)
    gates: dict[str, list[str]] = {}
    # Each entry starts with a quoted template id followed by ": [" and runs to
    # its closing "]," (optionally followed by a trailing comma / newline).
    for entry in re.finditer(r'"([a-z_]+)": \[(.*?)\](?:,\s*(?=\n|$))?', body, re.S):
        gates[entry.group(1)] = re.findall(r'\("([a-z_]+)", "', entry.group(2))
    return gates


def _frontend_source(rel_path: str) -> str:
    path = os.path.join(APP_REPO_DIR, rel_path)
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def _discover_specs() -> dict:
    """Auto-register every specs/<template_id>.json.

    SPEC_TO_TEMPLATE was hand-maintained, so a newly authored spec was invisible
    to this gate — the exact "inert spec" failure it exists to catch. Discovery is
    additive: an explicit entry still wins, and a spec whose ``template`` field
    names a real registry entry maps to that id.
    """
    from routers.template_registry import TEMPLATE_REGISTRY

    found = dict(SPEC_TO_TEMPLATE)
    if not os.path.isdir(SPECS_DIR):
        return found
    for fn in sorted(os.listdir(SPECS_DIR)):
        if not fn.endswith(".json"):
            continue
        name = fn[: -len(".json")]
        if name in found:
            continue
        try:
            with open(os.path.join(SPECS_DIR, fn), "r", encoding="utf-8") as f:
                doc = json.load(f)
            # `specs/` also holds support files that are not templates — e.g.
            # trustee_resignation_bans.json, which is a list of enforcement rows.
            # A non-mapping document declares no template, so it is not a spec to
            # parameterise; skip it rather than crashing collection on .get().
            if not isinstance(doc, dict):
                continue
            declared = doc.get("template") or name
        except (OSError, ValueError):
            continue  # malformed specs are reported by test_spec_file_parses
        if declared in TEMPLATE_REGISTRY:
            found[name] = declared
    return found


def pytest_generate_tests(metafunc):
    if "spec_name" in metafunc.fixturenames:
        metafunc.parametrize("spec_name", sorted(_discover_specs()))


class TestSpecFilesLoad:
    def test_specs_dir_exists(self):
        assert os.path.isdir(SPECS_DIR), f"specs dir missing: {SPECS_DIR}"

    def test_spec_file_parses(self, spec_name):
        spec = _load_spec(spec_name)
        assert isinstance(spec, dict), f"{spec_name}.json is not a JSON object"
        for key in ("template", "required_facts", "required_elements"):
            assert key in spec, f"{spec_name}.json missing top-level key {key!r}"


class TestSpecRegistryDrift:
    def test_spec_template_id_matches_registry(self, spec_name):
        spec = _load_spec(spec_name)
        declared = spec["template"]
        assert declared == SPEC_TO_TEMPLATE[spec_name], (
            f"{spec_name}.json declares template {declared!r} but SPEC_TO_TEMPLATE maps it to "
            f"{SPEC_TO_TEMPLATE[spec_name]!r} — fix the map (or rename the spec) so the drift "
            f"gate is checking the template the spec describes"
        )
        assert declared in _registry(), (
            f"spec {spec_name!r} declares template id {declared!r} which does not exist in "
            f"TEMPLATE_REGISTRY — the spec describes a template the code does not have"
        )

    def test_required_facts_exist(self, spec_name):
        """Every spec required fact is collected somewhere the record can reach it.

        Fails on any drift NOT listed in KNOWN_DRIFT_UNCOLLECTED. A listed entry
        must still be a real gap: once the code is fixed, this test fails until
        the entry is deleted, so the list can never become a permanent exemption.
        """
        spec = _load_spec(spec_name)
        template_id = spec["template"]
        reg_fields = _registry_fields(template_id)
        known = set(KNOWN_DRIFT_UNCOLLECTED.get(template_id, {}))
        missing, open_known = [], []
        for fact in spec["required_facts"]:
            field = fact["field"]
            collected = field in reg_fields or field in SHARED_FIELDS
            if collected:
                continue
            tier = fact.get('tier')
            entry = f"{template_id}.{field} (mandatory={fact.get('mandatory')}, tier={tier}, type={fact.get('type')!r})"
            if field in known:
                open_known.append(field)  # a listed defect that is still a real gap
            else:
                missing.append(entry)
        assert not missing, (
            "Spec -> registry field drift:\n  " + "\n  ".join(missing)
            + "\nEither add the field to TEMPLATE_REGISTRY[<template>]['fields'] or, if it is "
            "supplied by the shared meeting shell, document it in SHARED_FIELD_EVIDENCE with "
            "the code that supplies it. Do NOT delete the fact from the spec to make this pass."
        )
        # Every KNOWN_DRIFT_UNCOLLECTED entry must still be an actual gap; once fixed,
        # the entry must be deleted so the list cannot become a permanent exemption.
        stale = sorted(known - set(open_known))
        assert not stale, (
            f"KNOWN_DRIFT_UNCOLLECTED lists {stale} for {template_id!r} but the code no longer drifts "
            f"there (the field is now collected). Delete that KNOWN_DRIFT_UNCOLLECTED entry."
        )

    def test_no_unsourced_shared_field_exemptions(self, spec_name):
        """An exemption must rest on real code, or it is a place to hide drift."""
        for field, (rel_path, marker) in SHARED_FIELD_EVIDENCE.items():
            assert marker in _frontend_source(rel_path), (
                f"shared-field exemption for {field!r} is stale: {rel_path!r} no longer contains "
                f"{marker!r}. Re-verify how the value is supplied, then update SHARED_FIELD_EVIDENCE "
                f"or add {field!r} to the registry."
            )

    def test_required_flag_parity(self, spec_name):
        spec = _load_spec(spec_name)
        template_id = spec["template"]
        reg_fields = _registry_fields(template_id)
        mismatches = []
        for fact in spec["required_facts"]:
            field = fact["field"]
            if field not in reg_fields:
                continue  # covered by test_required_facts_exist
            spec_req = bool(fact.get("mandatory"))
            reg_req = bool(reg_fields[field].get("required"))
            if spec_req != reg_req:
                mismatches.append(
                    f"{template_id}.{field}: spec mandatory={spec_req} but registry required={reg_req}"
                )
        assert not mismatches, "Spec -> registry required-flag drift:\n  " + "\n  ".join(mismatches)

    def test_select_options_match(self, spec_name):
        spec = _load_spec(spec_name)
        template_id = spec["template"]
        reg_fields = _registry_fields(template_id)
        drift = []
        for fact in spec["required_facts"]:
            field = fact["field"]
            spec_opts = fact.get("options")
            if not spec_opts or field not in reg_fields:
                continue
            reg_opts = reg_fields[field].get("options") or []
            missing = [o for o in spec_opts if o not in reg_opts]
            if missing:
                drift.append(
                    f"{template_id}.{field}: spec option(s) {missing!r} are not offered by the "
                    f"registry field (registry offers {reg_opts!r})"
                )
        assert not drift, "Spec -> registry select-options drift:\n  " + "\n  ".join(drift)

    def test_required_elements_sources_resolve(self, spec_name):
        """Every required_elements[].source must point at something real.

        "source" is prose in the specs ("distribution_total + items",
        "article_ref_distribution", "computed in code"), so this resolves each
        source as: an explicit non-field source, OR a comma/'+'-separated list
        of tokens of which at least one names a spec fact, a registry field, a
        shared field, or a trust-record field the frontend builder injects. An
        element whose source names nothing the code actually holds fails here.
        """
        spec = _load_spec(spec_name)
        template_id = spec["template"]
        fact_ids = {f["field"] for f in spec["required_facts"]}
        reg_fields = _registry_fields(template_id)
        known = fact_ids | set(reg_fields) | SHARED_FIELDS | TRUST_RECORD_FIELDS
        non_field_sources = {"computed in code", "generated statement, no field",
                             "generator constant", "trust record"}
        unresolved = []
        for el in spec["required_elements"]:
            source = el["source"]
            if source in non_field_sources:
                continue
            tokens = [re.sub(r"\s*\(.*\)$", "", t).strip() for t in re.split(r"\s*[+,]\s*|\s+and\s+", source)]
            if any(_matches_source(tok, known) for tok in tokens if tok):
                continue
            unresolved.append(
                f"element {el['element']!r} cites source {source!r} which resolves to no spec fact or code field"
            )
        assert not unresolved, (
            f"{spec_name}.json required_elements cite sources that resolve to nothing:\n  "
            + "\n  ".join(unresolved)
        )

    def test_spec_gates_mirror_spec_mandatory_fields(self, spec_name):
        """minutes._SPEC_GATES claims to mirror the specs; verify it does."""
        spec = _load_spec(spec_name)
        template_id = spec["template"]
        gates = _spec_gates_from_minutes()
        assert template_id in gates, (
            f"minutes._SPEC_GATES has no entry for {template_id!r} although a spec exists — "
            f"the completeness gate would not enforce any of the spec's mandatory facts"
        )
        reg_fields = _registry_fields(template_id)
        mandatory_owned = {
            f["field"] for f in spec["required_facts"]
            if f.get("mandatory") and f["field"] in reg_fields
        }
        ungated = sorted(mandatory_owned - set(gates[template_id]))
        known = set(KNOWN_DRIFT_UNGATED.get(template_id, {}))
        new_drift = [f for f in ungated if f not in known]
        assert not new_drift, (
            f"{template_id}: spec-mandatory registry field(s) {new_drift} are NOT enforced by "
            f"minutes._SPEC_GATES — a record can be generated without them"
        )
        # A KNOWN_DRIFT_UNGATED entry that is now gated has been fixed: it must be deleted.
        fixed = sorted(f for f in known if f in mandatory_owned and f not in ungated)
        assert not fixed, (
            f"KNOWN_DRIFT_UNGATED lists {fixed} for {template_id!r} but minutes._SPEC_GATES now enforces "
            f"them. Delete those entries."
        )

    def test_known_drift_is_visible(self):
        """Open defects are printed with every run — they must not be forgotten."""
        lines = []
        for owner, table in (("uncollected", KNOWN_DRIFT_UNCOLLECTED), ("not gated", KNOWN_DRIFT_UNGATED)):
            for template_id, fields in sorted(table.items()):
                for field, detail in fields.items():
                    lines.append(f"OPEN SPEC-vs-CODE DRIFT [{owner}]  {template_id}.{field}\n    {detail}")
        # The tables being empty is the desired end state (every drift closed), so this
        # no longer asserts non-empty; it only prints whatever is still open.
        if lines:
            print("\n\n" + "\n".join(lines))
