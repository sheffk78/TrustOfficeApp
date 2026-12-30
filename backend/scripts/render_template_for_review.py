#!/usr/bin/env python3
"""
render_template_for_review.py — render one minutes template for human or model review.

WHY THIS EXISTS
    A cross-family reviewer cannot judge a generator; it can only judge output.
    Until now the only way to see what a template actually produces was to open
    the app, create a trust, fill the form and generate a document — so reviews
    either skipped the render or reviewed the source code and guessed.

    This renders the real thing through the real assembly path
    (generate_template_document, which includes the shell header, certification
    block and signature lines), with either a complete fixture or nothing at all.
    The all-blank render is the important one: it is where every invented default
    in this codebase has appeared.

USAGE
    python3 scripts/render_template_for_review.py <template_type> [--full] [--blank] [--json]

    --full   render with a complete fixture (every field plausibly filled)
    --blank  render with nothing recorded ({} template_data)
    default  --full

EXIT
    0 rendered, 1 render failed
"""

from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# The app requires these at import time. They are throwaway local values, never
# production secrets — the same pattern backend tests use.
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "render_for_review")
os.environ.setdefault("JWT_SECRET", "render-only-not-a-real-secret")
os.environ.setdefault("CORS_ORIGINS", "https://app.trustoffice.app")

TRUST = {
    "trust_id": "trust_review_fixture",
    "name": "The Kohler Family Trust",
    "trustees": ["Jeffrey Kohler", "Ann Kohler"],
    "ein": "87-1234567",
    "state_code": "UT",
    "jurisdiction": "Utah",
}

# A complete, plausible recording. Values are deliberately ordinary so a reviewer
# can see whether the document preserves them verbatim or improves on them.
FIXTURES: dict[str, dict] = {
    "trust_termination": {
        "trustees_present": ["Jeffrey Kohler", "Ann Kohler"],
        "meeting_date": "2026-02-20",
        "termination_date": "2026-03-01",
        "termination_reason": (
            "The trust's stated purposes have been fully accomplished: the trust-owned "
            "residence was sold in January 2026 and the proceeds, together with the "
            "remaining brokerage balance, exceed all recorded obligations."
        ),
        "distribution_plan": (
            "The proceeds held in account ...4471, less the final accounting reserve, are "
            "distributed outright to Ann Kohler, the sole remaining beneficiary. The "
            "reserve is distributed on approval of the final accounting."
        ),
        "outstanding_obligations": (
            "No debts, liens or claims are known to the trustees. The 2026 federal income "
            "tax return for the trust remains to be filed."
        ),
        "final_accounting_date": "June 30, 2026",
        "vote": "Unanimous written consent of both trustees",
    },
    "distribution_to_beneficiaries": {
        "trustees_present": ["Jeffrey Kohler", "Ann Kohler"],
        "meeting_date": "2026-02-20",
        "decision_method": "unanimous_written_consent",
        "distribution_total": 50000,
        "distribution_date": "2026-03-01",
        "distribution_purpose": (
            "The beneficiary is enrolled in a graduate program beginning March 2026 and "
            "requested funds for tuition and fees. The trust's distribution standard permits "
            "distributions for education, and the trustees determined this request meets it."
        ),
        "funding_source": "Trust brokerage account ...4471",
        "available_balance_at": "2026-02-19",
        "post_distribution_solvent": True,
        "recipient_is_payee": "yes — paid directly to the beneficiary",
        "distribution_characterization": "income",
        "tax_status": "provisional — to be determined at tax closeout",
        "conflict_determination": "none declared",
        "distribution_items": [
            {"beneficiary_name": "Sarah Chen", "amount": 50000, "percentage": 100},
        ],
    },
    "beneficiary_request_denial": {
        "trustees_present": ["Jeffrey Kohler", "Ann Kohler"],
        "meeting_date": "2026-02-20",
        "beneficiary_name": "Ann Kohler",
        "request_type": "distribution",
        "request_amount": 25000,
        "request_date": "2026-02-01",
        "denial_reasons": "The request is not permitted by the distribution standard.",
        "vote": "Unanimous written consent of both trustees",
    },
}


def _generic(template: str) -> dict:
    """A neutral recording for templates with no hand-written fixture.

    Every string field gets a distinguishable value so a reviewer can trace it
    into the document; a field that never appears is a field the generator dropped.
    """
    from routers.template_registry import TEMPLATE_REGISTRY

    entry = TEMPLATE_REGISTRY.get(template) or {}
    data: dict = {
        "trustees_present": ["Jeffrey Kohler", "Ann Kohler"],
        "meeting_date": "2026-02-20",
        "vote": "Unanimous written consent of both trustees",
    }
    for f in entry.get("fields", []):
        n = f.get("name")
        if not n or n in data:
            continue
        t = f.get("type", "text")
        if t in ("date",):
            data[n] = "2026-03-01"
        elif t in ("number", "currency"):
            data[n] = 1000
        elif t == "checkbox":
            data[n] = True
        else:
            data[n] = f"Recorded value for {f.get('label') or n}."
    return data


def render(template: str, data: dict) -> str:
    from routers.minutes import generate_template_document

    return generate_template_document(TRUST, template, data)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("template")
    ap.add_argument("--blank", action="store_true", help="render with nothing recorded")
    ap.add_argument("--full", action="store_true", help="render with a complete fixture (default)")
    ap.add_argument("--both", action="store_true", help="render both, labelled")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    from routers.template_registry import TEMPLATE_REGISTRY

    if args.template not in TEMPLATE_REGISTRY:
        print(f"unknown template: {args.template}", file=sys.stderr)
        return 1

    try:
        if args.both:
            full = render(args.template, FIXTURES.get(args.template) or _generic(args.template))
            blank = render(args.template, {})
            print("===== COMPLETE RECORDING =====\n")
            print(full)
            print("\n\n===== NOTHING RECORDED =====\n")
            print(blank)
            return 0

        data = {} if args.blank else (FIXTURES.get(args.template) or _generic(args.template))
        doc = render(args.template, data)
        if args.json:
            print(json.dumps({"template": args.template, "blank": args.blank, "document": doc}, indent=2))
        else:
            print(doc)
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"render failed for {args.template}: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
