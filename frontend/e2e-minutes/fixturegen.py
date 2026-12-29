#!/usr/bin/env python3
"""Fixture generator for the minutes truth-matrix.

Reads the BACKEND registry (backend/routers/template_registry.py) and the UI
label scan (ui_scan.json, produced by scan_ui_labels.py from the form JSX) and
emits one complete, valid fixture per template:

    fixtures/generated/<template_id>.json
    {
      "template_type": "...",
      "source": "generated",                 # vs "handwritten" for overrides
      "fields": {...registry field -> value}, # backend truth; drives traceability
      "ui": [ {"label":..., "kind":..., "value":...}, ... ],   # what the browser fills
      "expect": ["...", ...],                # non-empty values that MUST appear
      "expect_money": {"50000": "$50,000.00"}, # amount -> the format it must appear in
      "banned": ["Private Irrevocable Trust", ...]
    }

Rules
- Values are unique, searchable tokens so a traceability pass cannot be a
  coincidence ("Zephyr Quill", "47,123.00", "March 3, 2027").
- Required fields always get a value. Optional fields get one too — the
  truth assertion "every supplied value appears" only runs on supplied values,
  so supplying more exercises more of the generator.
- Select fields get a valid option. show_if / conditional_on fields are only
  supplied when their condition is satisfied by the chosen values.
- distribution_to_beneficiaries is NOT generated (the handwritten fixture in
  fixtures/ encodes specific assertions and stays the override).

Usage:
  backend/.venv/bin/python frontend/e2e-minutes/fixturegen.py [--only a,b] [--list]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
BACKEND = REPO / "backend"
OUT_DIR = HERE / "fixtures" / "generated"
UI_SCAN = HERE / "ui_scan.json"
OVERRIDES_DIR = HERE / "fixtures"  # handwritten fixtures live here (top level)

sys.path.insert(0, str(BACKEND))


def load_registry() -> dict[str, dict[str, Any]]:
    import contextlib
    import io

    with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
        from routers.template_registry import TEMPLATE_REGISTRY  # type: ignore

    return TEMPLATE_REGISTRY


# ─────────────────────────── value tables ────────────────────────────
# Unique, non-coincidental tokens. Every generated document that carries a
# value must carry THIS token; a generic "John Smith" could pass by accident.
NAMES = ["Zephyr Quill", "Marisol Vane", "Thaddeus Orr", "Ingrid Sable"]
PERSON_ROLES = {
    "trustee": "Zephyr Quill",
    "beneficiary": "Marisol Vane",
    "grantor": "Thaddeus Orr",
    "new_trustee": "Ingrid Sable",
    "payee": "Ingrid Sable",
    "vendor": "Hollis Paper Co.",
    "custodian": "Northgate Custody",
    "bank": "First National Bank",
    "advisor": "Brim & Calloway CPA",
    "appraiser": "Orren Appraisals",
    "successor": "Ingrid Sable",
    "departing": "Thaddeus Orr",
}
AMOUNTS = [47123, 12500, 2300, 980]      # never a round "50000"; never 0
DATES = ["2027-03-03", "2027-04-04", "2027-05-05", "2027-06-06"]
DATE_HUMAN = {"2027-03-03": "March 3, 2027", "2027-04-04": "April 4, 2027",
              "2027-05-05": "May 5, 2027", "2027-06-06": "June 6, 2027"}
TEXT = {
    "address": "14 Larkspur Lane, Cedar Falls, Iowa 50613",
    "description": "A 2019 Airstream Globetrotter travel trailer, VIN 19J3A0001",
    "purpose": "Spring semester tuition and campus housing under the education standard in Article 5.2",
    "reason": "Relocating for work; the trustee can no longer attend meetings in person",
    "authority": "Section 7.3 of the trust instrument, as read to the trustees at this meeting",
    "provision": "Article 5.2 (education) applies: the invoices supplied are for accredited tuition and housing",
    "information": "Two tuition invoices, a housing lease, and the beneficiary's signed statement of resources",
    "notes": "Trustees reviewed the custodian statement dated March 1, 2027 and found it complete",
    "policy": "Preserve principal; target 4% annual draw; rebalance quarterly",
    "scope": "The Trustees reviewed the matter summary and the ledger entries it references",
    "contact": "802-555-0147 / ingrid.sable@example.com",
    "identifier": "ACQ-2027-0417",
    "location": "Storage unit 12, Ridgeline Self Storage, Cedar Falls, Iowa",
    "link": "https://custody.example.com/doc/ACQ-2027-0417",
    "generic": "Recorded by the trustees for the purpose stated in the resolution",
}

# Label → which value to use. The key is the visible <Label> text (lowercased,
# punctuation-stripped) from the UI scan; this is the ONLY hand-curated table,
# and it is keyed on label shape, not template name, so it covers all 45.
LABEL_VALUE_RULES: list[tuple[str, str]] = [
    (r"beneficiary.*name|^who made the request|payee|recipient|vendor", "beneficiary"),
    (r"new trustee|successor.*name|agent name", "new_trustee"),
    (r"departing|trustee leaving|former trustee", "departing"),
    (r"trustee name", "trustee"),
    (r"grantor|assignor|seller", "grantor"),
    (r"appraiser", "appraiser"),
    (r"custodian", "custodian"),
    (r"bank", "bank"),
    (r"tax advisor|preparer|accountant", "advisor"),
    (r"address|location|county of|situs", "address"),
    (r"property description|asset description|describe|item description", "description"),
    (r"identifier|serial|vin|account #|account or wallet|wallet", "identifier"),
    (r"link|url", "link"),
    (r"phone|email|contact", "contact"),
    (r"purpose|need|request", "purpose"),
    (r"reason|basis for removal|why", "reason"),
    (r"authority|provision|article", "provision"),
    (r"information relied|evidence|documents", "information"),
    (r"notes|context|summary|scope|findings|situation|resources", "notes"),
    (r"policy|objective|allocation|target", "policy"),
]


def money(n: int) -> dict[str, str]:
    """Return {'raw': '47123', 'formatted': '$47,123.00', 'grouped': '47,123.00'}."""
    return {"raw": str(n), "formatted": f"${n:,.2f}", "grouped": f"{n:,}.00"}


def human_date(iso: str) -> str:
    return DATE_HUMAN[iso]


def value_for_label(label: str, kind: str, idx: int) -> tuple[Any, str]:
    """Return (value, trace_kind) for a UI control. trace_kind tells the
    assertion how to look for the value ('text' | 'date' | 'money' | '')."""
    lab = re.sub(r"\s+", " ", label.lower()).strip()
    if kind == "date":
        iso = DATES[idx % len(DATES)]
        return iso, f"date:{iso}"
    if kind == "checkbox":
        return True, ""
    # "Available Balance Confirmed On", "Balance As Of", "... Date" → date
    if re.search(r"\b(confirmed on|as of|date|dated|due by|effective)\b", lab):
        iso = DATES[idx % len(DATES)]
        return iso, f"date:{iso}"
    if kind == "select":
        # Resolved from the live DOM at fill time (first real option). The
        # harness writes the chosen option text into the run's trace list.
        return {"pick": "first"}, ""
    # Money: ONLY when the label is an amount field by shape — a trailing "($)",
    # or "amount/price/value/balance/threshold" as a noun in a short label.
    # "Why this distribution, in this amount" is prose, NOT a money field.
    is_money = bool(re.search(r"\(\$\s*\)$", lab)) or (
        len(lab) <= 40
        and re.search(r"\b(amount|price|value|deposit|balance|threshold|compensation|premium|coverage|payment|total)\b", lab)
        and not re.search(r"\b(why|purpose|describe|reason|in this amount|how)\b", lab)
    )
    if is_money:
        m = money(AMOUNTS[idx % len(AMOUNTS)])
        return m["raw"], f"money:{m['raw']}"
    for pat, role in LABEL_VALUE_RULES:
        if re.search(pat, lab):
            v = PERSON_ROLES.get(role) or TEXT.get(role)
            if v:
                return v, f"text:{v}"
    v = TEXT["generic"]
    return v, f"text:{v}"


# Registry (backend) field -> value, by type/name. Independent of UI labels.
def registry_value(field: dict[str, Any], idx: int, chosen: dict[str, Any]) -> tuple[Any, bool]:
    name = field["name"]
    ftype = field.get("type", "text")
    req = bool(field.get("required"))
    cond = field.get("show_if") or field.get("conditional_on")
    if cond and not condition_met(cond, chosen):
        return None, False
    opts = field.get("options") or []
    if ftype == "select":
        if name == "departure_type":
            v = "resignation"
        elif name == "successor_status":
            v = "identified"
        elif name == "recipient_is_payee":
            v = "yes — paid directly to the beneficiary"
        elif name == "conflict_determination":
            v = "none declared"
        elif name == "scope_of_denial":
            v = "entire_request"
        elif name == "notice_status":
            v = "notice prepared, not yet given"
        elif name == "custody_status":
            v = "transferred"
        elif name == "accounting_status":
            v = "provided"
        elif name == "opportunity_to_supplement":
            v = "yes — the beneficiary was asked and given an opportunity to respond"
        elif name == "request_type":
            v = "distribution"
        elif name == "decision_method":
            v = "unanimous_written_consent"
        elif name == "tax_status":
            v = "provisional — to be determined at tax closeout"
        elif name == "distribution_characterization":
            v = "income"
        else:
            v = opts[idx % len(opts)] if opts else ""
        labels = field.get("option_labels") or {}
        chosen[name] = v
        return v, True
    if ftype == "boolean":
        v = True
        chosen[name] = v
        return v, True
    if ftype == "currency":
        v = money(AMOUNTS[idx % len(AMOUNTS)])["raw"]
        chosen[name] = v
        return v, True
    if ftype == "date":
        v = DATES[idx % len(DATES)]
        chosen[name] = v
        return v, True
    if ftype == "list":
        v = [f"{TEXT['notes']} (item {idx + 1})"]
        chosen[name] = v
        return v, True
    if ftype in ("trusteelist",):
        v = [PERSON_ROLES["trustee"], PERSON_ROLES["new_trustee"]]
        chosen[name] = v
        return v, True
    if ftype == "allocation_list":
        v = [{"beneficiary_name": PERSON_ROLES["beneficiary"], "amount": "30000", "percentage": "60"},
             {"beneficiary_name": "David Chen", "amount": "20000", "percentage": "40"}]
        chosen[name] = v
        return v, True
    # text / textarea
    role = TEXT["generic"]
    if re.search(r"name", name):
        role = PERSON_ROLES["beneficiary"] if "beneficiar" in name else PERSON_ROLES["new_trustee"]
    elif re.search(r"address|location", name):
        role = TEXT["address"]
    elif re.search(r"date", name):
        role = DATES[idx % len(DATES)]
    elif re.search(r"reason|purpose|purpose|notes|scope|context|summary", name):
        role = TEXT["notes"]
    elif req or opts or ftype == "textarea":
        role = TEXT["generic"]
    chosen[name] = role
    return role, True


# ─────────────── template-specific extras (the only hand-curated block) ───────────────
# These are NOT per-template copies of the form; they are the few templates whose
# form has repeatable rows / gating checkboxes / placeholder-addressed inputs
# that a label scan cannot see. Everything else is label-driven.
TEMPLATE_EXTRAS: dict[str, dict[str, Any]] = {
    "distribution_to_beneficiaries": {
        # Rows are addressed by placeholder (Beneficiary name / $0 / %).
        # The handwritten fixture in fixtures/ stays the authority for the
        # dedicated spec; this generated twin lets the matrix run it too.
        "skip_labels": {"Who Receives the Funds", "Basis of That Authority"},
        "label_values": {"Total Distribution Amount ($)": "50000"},
        "select_overrides": {"Is the beneficiary receiving the funds directly?": "Yes — paid directly to the beneficiary"},
        "rows": [{
            "add_button": "^add beneficiary$",
            "fields": [
                {"key": "beneficiary_name", "placeholder": "Beneficiary name"},
                {"key": "amount", "placeholder": "$0"},
                {"key": "percentage", "placeholder": "%"},
            ],
            "items": [
                {"beneficiary_name": "Marisol Vane", "amount": "30000", "percentage": "60"},
                {"beneficiary_name": "David Chen", "amount": "20000", "percentage": "40"},
            ],
        }],
        "checkboxes": [{"label": "I confirm the trust can make this distribution and still meet its remaining obligations.", "checked": True}],
        "expect": ["Marisol Vane", "David Chen", "$30,000.00", "$20,000.00"],
        "expect_money": {"30000": "$30,000.00", "20000": "$20,000.00"},
    },
    # PropertyFields family: multi-item rows addressed by placeholder.
    "acceptance_of_property": {
        "rows": [{
            "add_button": "^add another property$",
            "fields": [
                {"key": "grantor_name", "placeholder": "John Michael Smith"},
                {"key": "property_description", "placeholder": "Single-family residence at 123 Main St, Provo, UT"},
                {"key": "property_identifier", "placeholder": "VIN: 1HGBH41JXMN109186"},
                {"key": "property_value", "placeholder": "250,000"},
            ],
            "items": [{"grantor_name": "Thaddeus Orr", "property_description": "A 2019 Airstream Globetrotter travel trailer",
                       "property_identifier": "VIN 19J3A0001", "property_value": "47123"}],
        }],
        "expect": ["Thaddeus Orr", "A 2019 Airstream Globetrotter travel trailer", "VIN 19J3A0001"],
        "expect_money": {"47123": "$47,123.00"},
        "execution_allow_patterns": [],  # base notary shapes come from truth_assert.js
    },
    "bill_of_sale": {
        "rows": [{
            "add_button": "^add another property$",
            "fields": [
                {"key": "grantor_name", "placeholder": "John Michael Smith"},
                {"key": "property_description", "placeholder": "Single-family residence at 123 Main St, Provo, UT"},
                {"key": "property_identifier", "placeholder": "VIN: 1HGBH41JXMN109186"},
                {"key": "property_value", "placeholder": "250,000"},
            ],
            "items": [{"grantor_name": "Thaddeus Orr", "property_description": "A 2019 Airstream Globetrotter travel trailer",
                       "property_identifier": "VIN 19J3A0001", "property_value": "47123"}],
        }],
        "expect": ["Thaddeus Orr", "A 2019 Airstream Globetrotter travel trailer", "VIN 19J3A0001"],
        "expect_money": {"47123": "$47,123.00"},
    },
    "assignment_of_personal_property": {
        "rows": [{
            "add_button": "^add another property$",
            "fields": [
                {"key": "grantor_name", "placeholder": "John Michael Smith"},
                {"key": "property_description", "placeholder": "Single-family residence at 123 Main St, Provo, UT"},
                {"key": "property_identifier", "placeholder": "VIN: 1HGBH41JXMN109186"},
                {"key": "property_value", "placeholder": "250,000"},
            ],
            "items": [{"grantor_name": "Thaddeus Orr", "property_description": "A 2019 Airstream Globetrotter travel trailer",
                       "property_identifier": "VIN 19J3A0001", "property_value": "47123"}],
        }],
        "expect": ["Thaddeus Orr", "A 2019 Airstream Globetrotter travel trailer", "VIN 19J3A0001"],
        "expect_money": {"47123": "$47,123.00"},
    },
    "general_assignment": {
        "rows": [{
            "add_button": "^add another property$",
            "fields": [
                {"key": "grantor_name", "placeholder": "John Michael Smith"},
                {"key": "property_description", "placeholder": "Single-family residence at 123 Main St, Provo, UT"},
                {"key": "property_identifier", "placeholder": "VIN: 1HGBH41JXMN109186"},
                {"key": "property_value", "placeholder": "250,000"},
            ],
            "items": [{"grantor_name": "Thaddeus Orr", "property_description": "A 2019 Airstream Globetrotter travel trailer",
                       "property_identifier": "VIN 19J3A0001", "property_value": "47123"}],
        }],
        "expect": ["Thaddeus Orr", "A 2019 Airstream Globetrotter travel trailer", "VIN 19J3A0001"],
        "expect_money": {"47123": "$47,123.00"},
    },
    # Trustee appointment: the threshold amount only appears when the signature
    # requirement is 'threshold'/'all_trustees'; pick 'any_one' so the label
    # scan's extra field is harmless.
    "appointment_additional_trustee": {
        "select_overrides": {"Signature Requirement": "Any One Trustee (no limit)", "Gender (for document language)": "Man"},
        "expect": ["Ingrid Sable"],
    },
    "appointment_successor_trustee": {
        "select_overrides": {"Signature Requirement": "Any One Trustee (no limit)", "Gender (for document language)": "Man"},
        "expect": ["Ingrid Sable"],
    },
    "trustee_resignation": {
        # 'Departing Trustee Name' is a select of the trust's trustees; choose the first
        "select_overrides": {"What Happened": "Resigned", "How Long Is It Expected to Last?": "Permanent — the office has ended",
                             "Successor Trustee": "Appointed and accepted", "Trust Property and Records": "Handed over to the continuing trustee",
                             "Accounting for Their Period of Service": "Provided and accepted",
                             "How Was This Decided?": "Unanimous written consent"},
        "expect": ["Ingrid Sable"],
    },
    "evaluate_distribution": {
        "select_overrides": {"HEMS Category": "Education"},
        "expect": ["Marisol Vane"],
    },
}


def condition_met(cond: Any, chosen: dict[str, Any]) -> bool:
    if isinstance(cond, dict):  # show_if: {field: [values]}
        for k, vals in cond.items():
            if chosen.get(k) not in vals:
                return False
        return True
    if isinstance(cond, str):  # conditional_on: "field == 'value'"
        m = re.match(r"\s*(\w+)\s*==\s*'([^']*)'\s*$", cond)
        if m:
            return chosen.get(m.group(1)) == m.group(2)
        return True
    return True


def apply_extras(tid: str, fx: dict[str, Any]) -> dict[str, Any]:
    ex = TEMPLATE_EXTRAS.get(tid)
    if not ex:
        return fx
    skip = ex.get("skip_labels") or set()
    fx["ui"] = [u for u in fx["ui"] if u["label"] not in skip]
    for u in fx["ui"]:
        ov = (ex.get("select_overrides") or {}).get(u["label"])
        if ov is not None and u["kind"] == "select":
            u["value"] = ov
        lv = (ex.get("label_values") or {}).get(u["label"])
        if lv is not None:
            old = fx.get("money_by_label", {}).pop(u["label"], None)
            if old is not None:
                fx.get("expect_money", {}).pop(old, None)
            u["value"] = lv
            if re.search(r"\(\$\)|amount", u["label"], re.I):
                fx["expect_money"][str(lv)] = f"${int(lv):,.2f}"
                fx.setdefault("money_by_label", {})[u["label"]] = str(lv)
    if ex.get("rows"):
        fx["rows"] = ex["rows"]
    if ex.get("checkboxes"):
        fx["checkboxes"] = ex["checkboxes"]
    if ex.get("expect"):
        fx["expect"] = list(dict.fromkeys(fx["expect"] + ex["expect"]))
    if ex.get("expect_money"):
        # Extras own the money expectations for templates with hand-mapped rows
        # (the first-pass label-derived amounts are superseded).
        merged = dict(fx.get("expect_money", {}))
        merged.update(ex["expect_money"])
        fx["expect_money"] = merged
    if "execution_allow_patterns" in ex:
        fx["execution_allow_patterns"] = ex["execution_allow_patterns"]
    return fx
    if isinstance(cond, dict):  # show_if: {field: [values]}
        for k, vals in cond.items():
            if chosen.get(k) not in vals:
                return False
        return True
    if isinstance(cond, str):  # conditional_on: "field == 'value'"
        m = re.match(r"\s*(\w+)\s*==\s*'([^']*)'\s*$", cond)
        if m:
            return chosen.get(m.group(1)) == m.group(2)
        return True
    return True


def build_fixture(tid: str, tdef: dict[str, Any], scan: dict[str, Any]) -> dict[str, Any] | None:
    labels = [r for r in scan.get("labels", []) if r.get("label")]
    # Filter out labels that are headings/checkbox captions with no control
    controls = [r for r in labels if r.get("controls")]
    fields_out: dict[str, Any] = {}
    chosen: dict[str, Any] = {}
    # ── registry fields first (so show_if conditions resolve in order) ──
    for i, f in enumerate(tdef.get("fields", [])):
        v, ok = registry_value(f, i, chosen)
        if ok and v not in (None, "", []):
            fields_out[f["name"]] = v
    # ── UI controls ──
    ui = []
    expect: list[str] = []
    expect_money: dict[str, str] = {}
    money_by_label: dict[str, str] = {}
    selects: list[str] = []
    for i, r in enumerate(controls):
        c = r["controls"][0]
        kind = c["kind"]
        label = r["label"]
        if label in ("Trustees Present", "Minute Number", "Meeting Date", "Meeting Type",
                     "Trust Formation Date", "Meeting Time", "Meeting Location"):
            continue  # handled by the common header
        if kind == "input" and c.get("type") in ("date", "text") and re.search(r"\bdate\b", label, re.I):
            kind = "date"
        v, trace = value_for_label(label, kind, i)
        if kind == "checkbox":
            continue  # opt-in flags default on where the form needs it; set explicitly per template
        if trace.startswith("money:"):
            expect_money[str(v)] = money(int(v))["formatted"]
            money_by_label[label] = str(v)
        elif trace.startswith("date:"):
            expect.append(DATE_HUMAN[v])
        elif trace.startswith("text:"):
            expect.append(v)
        if kind == "select":
            selects.append(label)
        ui.append({"label": label, "kind": kind, "value": v})
    # Registry-only expectations (fields with no UI control still matter for
    # traceability when the builder passes them through; we only expect what
    # the UI actually sends, so this list is built from `ui` values above).
    fx = {
        "template_type": tid,
        "source": "generated",
        "trust_id": "trust_gate4_alpha",
        "fields": fields_out,
        "ui": ui,
        "selects_resolved_at_runtime": selects,
        "money_by_label": money_by_label,
        "handwritten_override_available": (OVERRIDES_DIR / f"{tid}.json").exists(),
        "common": {
            "minute_number": "2027-901",
            "meeting_date": DATES[0],
            "meeting_type": "unanimous_written_consent",
            "trust_formation_date": "2019-05-14",
            "trustees_present": [PERSON_ROLES["trustee"], "Thaddeus Orr"],
        },
        "expect": expect,
        "expect_money": expect_money,
        "banned": ["Private Irrevocable Trust", "GENERATION ERROR", "Traceback (most recent call last)"],
    }
    return apply_extras(tid, fx)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args()
    reg = load_registry()
    scan = json.loads(UI_SCAN.read_text()) if UI_SCAN.exists() else {}
    only = set(x for x in a.only.split(",") if x)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    made = skipped = overridden = 0
    reg_sha = hashlib.sha256((BACKEND / "routers" / "template_registry.py").read_bytes()).hexdigest()[:12]
    for tid, tdef in reg.items():
        if only and tid not in only:
            continue
        if (OVERRIDES_DIR / f"{tid}.json").exists():
            overridden += 1  # annotated in fixture; still generated so the matrix can run it
        fx = build_fixture(tid, tdef, scan.get(tid, {}))
        if fx is None:
            skipped += 1
            continue
        fx["registry_sha256_12"] = reg_sha
        (OUT_DIR / f"{tid}.json").write_text(json.dumps(fx, indent=2, ensure_ascii=False) + "\n")
        made += 1
    print(f"[fixturegen] wrote {made} fixtures to {OUT_DIR}; {overridden} handwritten overrides kept; {skipped} skipped")
    if a.list:
        for p in sorted(OUT_DIR.glob("*.json")):
            d = json.loads(p.read_text())
            print(f"  {d['template_type']:40s} ui={len(d['ui']):2d} expect={len(d['expect'])} money={len(d['expect_money'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
