"""Generated capability index for the Trust Assistant system prompt (G1).

Why this module exists
----------------------
The Trust Assistant's knowledge of what TrustOffice can do lived as a
hand-maintained list of action names inside ``prompts/chat_system_practice.md``
(Block 3). That list had drifted: as of 2026-12-19 it named 21 of the 50 actions
in ``action_registry.ACTION_REGISTRY``.

But the cross-family review of 2026-12-19 (Astra 6.3 + Opus 5.5, packet at
docs/agenticos-direction/architecture/councils/2026-12-19_capability-index/)
established something more important than the drift itself:

    registry membership does not mean the assistant can do it.

An action is reachable from chat only if it is ALSO in
``chat_service.ACTION_INTENTS`` and in the classifier vocabulary. Measured on
2026-12-19:

    50  actions in the registry
    37  in ACTION_INTENTS
    33  actually routable from chat (excluding conversational plumbing)
    14  real product capabilities with NO chat route at all:
        record edit/delete (assets, transactions, minutes, tasks,
        distributions), quarterly_review, simulate_distribution,
        switch_trust, whats_needs_attention

The second figure is the load-bearing one. It means the assistant must never
say "I can do that" about a capability the classifier cannot even route to.
The council's sharpest warning — "TrustOffice supports this" is not "I can do
this for you in chat" — is therefore encoded structurally here, in two tiers:

    Tier 1  chat can act  -> offer it, build the card
    Tier 2  app only      -> name the page, never imply chat performs it

Design constraints
------------------
* Derived, never authored. Names come from ACTION_REGISTRY; tier membership is
  COMPUTED from ACTION_INTENTS at import. Only page routes are authored, since
  they live in no registry, and they are declared once in ``GROUP_ROUTES``.
* Budgeted. The rendered text must not exceed ``MAX_INDEX_TOKENS``.
  ``tests/test_capability_index.py`` fails the build if it does. This is the
  guardrail both reviewers demanded: feature growth must not silently inflate
  the cost of every member's every turn.
* Snapshot-gated. ``scripts/gen_capability_catalog.py`` writes a golden
  snapshot; a registry change without a snapshot update fails the build, so a
  new action shows up as a reviewable diff instead of a silent prompt change.
* Degrading observably. If a registry import fails the index returns "" so chat
  never breaks — but it records ``LAST_RENDER_ERROR``, because a silent empty
  index would recreate the exact G1 blindness this module exists to fix.
* Retired on a trigger, not a promise. When ``get_capabilities`` becomes
  callable, this shrinks to surface names plus the instruction to call it.
  Council condition: a dated review, not an open-ended interim.

Maintained by: backend/scripts/gen_capability_catalog.py (human-readable doc)
Gate:         backend/tests/test_capability_index.py (drift + budget + snapshot)
"""

from __future__ import annotations

import os
import sys
from typing import Dict, List, Optional, Tuple

# Hard ceiling on the rendered index, in estimated tokens (chars/4).
# Block 3 today is ~774 tokens. This index must not grow the practice prompt.
MAX_INDEX_TOKENS = 800

# Set when a registry cannot be loaded. Chat degrades to its previous behaviour
# rather than crashing, but the failure stays observable to the caller.
LAST_RENDER_ERROR: Optional[str] = None

# ---------------------------------------------------------------------------
# Surface -> page route. Routes exist in no registry, so they are authored here
# exactly once. A surface with no route renders without one.
# ---------------------------------------------------------------------------
GROUP_ROUTES: Dict[str, str] = {
    "Schedule A": "`/schedule-a`",
    "Transactions": "`/transactions`",
    "Minutes": "`/minutes`",
    "Vault": "`/vault`",
    "Beneficiaries": "`/beneficiaries`",
    "Distributions": "`/distributions`",
    "Structures": "`/structures`",
    "Calendar": "`/calendar`",
    "Compensation": "`/compensation`",
    "Investments": "`/investments`",
    "Settings": "`/settings`",
    "Guidance": "`/governance`",
    "Other": "",
}

GROUP_ORDER: List[str] = [
    "Schedule A",
    "Transactions",
    "Minutes",
    "Vault",
    "Beneficiaries",
    "Distributions",
    "Structures",
    "Calendar",
    "Compensation",
    "Investments",
    "Settings",
    "Guidance",
    "Other",
]

# Which surface each routable action belongs to. An action missing from this
# map lands in "Other" and still renders, so a newly registered action can
# never be silently hidden by forgetting to group it. The drift test asserts
# the map contains no stale keys.
_SURFACE: Dict[str, str] = {
    "add_asset": "Schedule A",
    "contribute_asset": "Schedule A",
    "update_asset": "Schedule A",
    "asset_patch": "Schedule A",
    "asset_delete": "Schedule A",
    "prepare_funding": "Schedule A",
    # Live metals reference price + holding estimate (2026-12-28). Read-only;
    # recording the accepted value is `update_asset`.
    "value_metals": "Schedule A",
    "add_transaction": "Transactions",
    "transaction_patch": "Transactions",
    "transaction_delete": "Transactions",
    "log_minutes": "Minutes",
    "guided_minutes": "Minutes",
    "log_distribution_minutes": "Minutes",
    "minutes_patch": "Minutes",
    "minutes_delete": "Minutes",
    "run_minutes_cadence": "Minutes",
    "quarterly_review": "Minutes",
    "upload_document": "Vault",
    "review_document": "Vault",
    "create_beneficiary": "Beneficiaries",
    "update_beneficiary": "Beneficiaries",
    "remove_beneficiary": "Beneficiaries",
    "create_class_beneficiary": "Beneficiaries",
    "remove_class_beneficiary": "Beneficiaries",
    "send_certificate": "Beneficiaries",
    "create_distribution": "Distributions",
    "cancel_distribution": "Distributions",
    "distribution_patch": "Distributions",
    "distribution_delete": "Distributions",
    "simulate_distribution": "Distributions",
    "create_entity": "Structures",
    "schedule_task": "Calendar",
    "task_patch": "Calendar",
    "task_delete": "Calendar",
    "check_deadlines": "Calendar",
    "deadline_inbox": "Calendar",
    "setup_compensation": "Compensation",
    "record_compensation_payment": "Compensation",
    "add_investment": "Investments",
    "change_settings": "Settings",
    "switch_trust": "Settings",
    "recommend_action": "Guidance",
    "health_check": "Guidance",
    "change_brief": "Guidance",
    "weekly_digest": "Guidance",
    "check_amendment_preconditions": "Guidance",
    "dismiss_alert": "Guidance",
    "whats_needs_attention": "Guidance",
    "report_issue": "Guidance",
}

# Conversational plumbing: real registry entries, but not things a member
# "does" in the product sense. Never advertised as capabilities.
_PLUMBING = {"general_chat", "ask_knowledge", "emergency"}

# Edit/delete actions are named once per surface instead of enumerated 14x.
_EDIT_SUFFIXES = ("_patch", "_delete")

# Tier boundary markers. The gate splits on these, so wording can change
# without the test silently testing nothing.
TIER1_HEADER = "**Doable in chat**"
TIER2_HEADER = "**App only**"


def _load() -> Tuple[dict, set, List[str], List[str], List[str]]:
    """Return (registry, routable_intents, templates, benevolence_gated, kits)."""
    global LAST_RENDER_ERROR
    try:
        backend = os.path.dirname(os.path.abspath(__file__))
        if backend not in sys.path:
            sys.path.insert(0, backend)

        from action_registry import ACTION_REGISTRY  # noqa: WPS433

        try:
            import chat_service as _cs  # noqa: WPS433

            routable = set(getattr(_cs, "ACTION_INTENTS", set()) or set())
            if not routable:
                LAST_RENDER_ERROR = "ACTION_INTENTS empty or absent"
        except Exception as exc:  # pragma: no cover - defensive
            LAST_RENDER_ERROR = f"chat_service import failed: {exc}"
            routable = set()

        templates: List[str] = []
        gated: List[str] = []
        try:
            from routers.template_registry import get_template_registry

            base_types = {
                t.get("type", "")
                for t in (get_template_registry() or [])
                if t.get("type")
            }
            # Some templates only exist when the trust has a policy that
            # unlocks them. Rendering those unconditionally tells the model to
            # offer a template the router will reject.
            try:
                with_policy = {
                    t.get("type", "")
                    for t in (get_template_registry(benevolence_enabled=True) or [])
                    if t.get("type")
                }
                gated = sorted(with_policy - base_types)
            except Exception:
                gated = []
            templates = sorted(base_types)
        except Exception:
            templates = []

        # Admin Kits are also registry-driven (routers/trust_admin_kits.KIT_TYPES).
        # Block 3 used to hand-list six of them; deriving keeps them in step.
        kits: List[str] = []
        try:
            from routers.trust_admin_kits import KIT_TYPES

            kits = sorted(
                v.get("label", "") for v in KIT_TYPES.values() if v.get("label")
            )
        except Exception:
            kits = []

        return dict(ACTION_REGISTRY), routable, templates, gated, kits
    except Exception as exc:
        LAST_RENDER_ERROR = f"action_registry import failed: {exc}"
        return {}, set(), [], [], []


def _split(actions: dict, routable: set) -> Tuple[List[str], List[str], List[str]]:
    """Partition registry into (in_chat, app_only, app_only_edit_delete)."""
    tier1: List[str] = []
    tier2: List[str] = []
    edits: List[str] = []
    for name in actions:
        if name in _PLUMBING:
            continue
        if name in routable:
            tier1.append(name)
        elif name.endswith(_EDIT_SUFFIXES):
            edits.append(name)
        else:
            tier2.append(name)
    return sorted(tier1), sorted(tier2), sorted(edits)


def _surface_group(names: List[str]) -> List[str]:
    """Render names grouped by surface, one line per surface."""
    buckets: Dict[str, List[str]] = {g: [] for g in GROUP_ORDER}
    for n in names:
        buckets.setdefault(_SURFACE.get(n, "Other"), []).append(n)
    out: List[str] = []
    for g in GROUP_ORDER:
        items = sorted(buckets.get(g, []))
        if not items:
            continue
        route = GROUP_ROUTES.get(g, "")
        out.append(f"- {g}" + (f" ({route})" if route else "") + ": " + ", ".join(items))
    return out


def render_capability_index(benevolence_enabled: bool = False) -> str:
    """Render the two-tier capability index for the practice prompt.

    Returns "" if the registry cannot be loaded, so a broken import degrades the
    prompt to its previous behaviour instead of breaking chat. Callers that care
    about observability should check ``LAST_RENDER_ERROR``.
    """
    actions, routable, templates, gated, kits = _load()
    if not actions:
        return ""

    tier1, tier2, edits = _split(actions, routable)
    edit_surfaces = sorted({_SURFACE.get(n, "Other") for n in edits})

    lines: List[str] = []
    lines.append("### What TrustOffice can do (generated from the action registry)")
    lines.append("")
    lines.append(
        TIER1_HEADER + " — offer it and build the card; never say you cannot:"
    )
    lines.extend(_surface_group(tier1))

    lines.append("")
    lines.append(
        TIER2_HEADER + " — the product does this, chat cannot. Name the page in "
        "plain words (never a route path); do not imply you will perform it:"
    )
    if edits:
        lines.append(
            "- Changing or removing existing records: " + ", ".join(edit_surfaces)
        )
    if tier2:
        lines.extend(_surface_group(tier2))

    if kits:
        lines.append("")
        lines.append(
            "**Admin Kits** (Vault, Templates tab): " + ", ".join(kits) + "."
        )

    if templates:
        offered = list(templates) + (gated if benevolence_enabled else [])
        lines.append("")
        lines.append(
            "**Minutes templates** (`minutes_type` must be one of): "
            + ", ".join(sorted(offered))
        )

    return "\n".join(lines)


def index_tokens(text: Optional[str] = None) -> int:
    """Estimated token count of the rendered index (chars/4)."""
    if text is None:
        text = render_capability_index()
    return len(text) // 4


# --- helpers used by the drift / budget / snapshot test --------------------

def registry_action_names() -> List[str]:
    actions, _, _, _, _ = _load()
    return sorted(actions)


def chat_routable_names() -> List[str]:
    """Actions the assistant can actually be routed to today."""
    actions, routable, _, _, _ = _load()
    return sorted(n for n in actions if n in routable and n not in _PLUMBING)


def app_only_names() -> List[str]:
    """Real product capabilities with no chat route — tier 2, including edits."""
    actions, routable, _, _, _ = _load()
    return sorted(n for n in actions if n not in routable and n not in _PLUMBING)


def surface_map_keys() -> List[str]:
    return sorted(_SURFACE)
