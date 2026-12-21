"""Generate the capability artifacts from the live registries.

Writes three things, all derived — never hand-edited:

  tests/snapshots/capability_index.txt   the exact prompt text (gate-compared)
  tests/snapshots/capability_index.json  tier membership, for humans reading diffs
  CAPABILITY-CATALOG.md                  the full human-readable catalog

Run after ANY change to action_registry.py, chat_service.ACTION_INTENTS, or
routers/template_registry.py, then read the diff before committing:

    cd backend && ./venv/bin/python scripts/gen_capability_catalog.py
    git diff tests/snapshots/ CAPABILITY-CATALOG.md
"""

import json
import os
import sys

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(BACKEND)
sys.path.insert(0, BACKEND)

import capability_index as ci  # noqa: E402
from action_registry import ACTION_REGISTRY  # noqa: E402

SNAP_DIR = os.path.join(BACKEND, "tests", "snapshots")
os.makedirs(SNAP_DIR, exist_ok=True)

index_text = ci.render_capability_index()
if not index_text:
    sys.exit(f"FATAL: capability index rendered empty ({ci.LAST_RENDER_ERROR})")

in_chat = ci.chat_routable_names()
app_only = ci.app_only_names()
registry = ci.registry_action_names()

# --- 1. snapshot: the exact text the prompt will carry ---------------------
snap_path = os.path.join(SNAP_DIR, "capability_index.txt")
with open(snap_path, "w", encoding="utf-8") as f:
    f.write(index_text)

# --- 2. manifest: tier membership for reviewable diffs --------------------
manifest = {
    "generated_from": [
        "action_registry.ACTION_REGISTRY",
        "chat_service.ACTION_INTENTS",
        "routers.template_registry",
    ],
    "counts": {
        "registry": len(registry),
        "in_chat": len(in_chat),
        "app_only": len(app_only),
        "index_tokens": ci.index_tokens(index_text),
        "budget_tokens": ci.MAX_INDEX_TOKENS,
    },
    "in_chat": in_chat,
    "app_only": app_only,
}
with open(os.path.join(SNAP_DIR, "capability_index.json"), "w", encoding="utf-8") as f:
    json.dump(manifest, f, indent=1)
    f.write("\n")

# --- 3. human-readable catalog -------------------------------------------
rows = []
for intent in registry:
    d = ACTION_REGISTRY[intent]
    if intent in in_chat:
        tier = "chat"
    elif intent in app_only:
        tier = "app only"
    else:
        tier = "internal"
    rows.append(
        {
            "intent": intent,
            "tier": tier,
            "type": d.get("type"),
            "description": d.get("description"),
            "requires_write": bool(d.get("requires_write")),
            "confirmation_required": bool(d.get("confirmation_required")),
            "api_endpoint": d.get("api_endpoint"),
            "required_fields": [x["name"] for x in d.get("fields", []) if x.get("required")],
            "optional_fields": [
                x["name"] for x in d.get("fields", []) if not x.get("required")
            ],
        }
    )

md = []
md.append("# TrustOffice Capability Catalog")
md.append("")
md.append(
    "**GENERATED — do not edit.** Source: `action_registry.py`, "
    "`chat_service.ACTION_INTENTS`, `routers/template_registry.py`."
)
md.append("")
md.append(
    "Regenerate: `cd backend && ./venv/bin/python scripts/gen_capability_catalog.py`"
)
md.append("")
md.append("## Tier legend")
md.append("")
md.append(
    "- **chat** — the assistant can be routed to this and can act. It may offer to do it."
)
md.append(
    "- **app only** — the product supports it, but no chat route exists. The assistant "
    "must name the page and never imply it will perform the action. This is the tier "
    "that keeps \"TrustOffice supports this\" distinct from \"I can do this for you.\""
)
md.append("- **internal** — conversational plumbing, never advertised.")
md.append("")
c = manifest["counts"]
md.append("## Counts")
md.append("")
md.append(f"- Registry actions: **{c['registry']}**")
md.append(f"- Doable in chat: **{c['in_chat']}**")
md.append(f"- App only (no chat route): **{c['app_only']}**")
md.append(
    f"- Prompt index size: **{c['index_tokens']} tokens** "
    f"(budget {c['budget_tokens']})"
)
md.append("")
md.append("## Capabilities")
md.append("")
for r in rows:
    badge = {"chat": "**chat**", "app only": "app only", "internal": "_internal_"}[r["tier"]]
    w = "write" if r["requires_write"] else "read"
    appr = ", approval" if r["confirmation_required"] else ""
    md.append(f"### `{r['intent']}` — {badge} ({w}{appr})")
    if r["description"]:
        md.append(r["description"])
    if r["api_endpoint"]:
        md.append(f"Endpoint: `{r['api_endpoint']}`")
    if r["required_fields"]:
        md.append(f"Required: {', '.join('`'+x+'`' for x in r['required_fields'])}")
    if r["optional_fields"]:
        md.append(f"Optional: {', '.join('`'+x+'`' for x in r['optional_fields'])}")
    md.append("")

with open(os.path.join(BACKEND, "CAPABILITY-CATALOG.md"), "w", encoding="utf-8") as f:
    f.write("\n".join(md))

print(f"registry={len(registry)} in_chat={len(in_chat)} app_only={len(app_only)}")
print(f"index tokens={ci.index_tokens(index_text)} (budget {ci.MAX_INDEX_TOKENS})")
print(f"wrote {snap_path}")
print("wrote", os.path.join(SNAP_DIR, "capability_index.json"))
print("wrote", os.path.join(BACKEND, "CAPABILITY-CATALOG.md"))
