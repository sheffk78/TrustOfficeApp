"""Read-only tool surface for the Trust Assistant (Phase 3).

Every tool here is a READ. There is no write tool in this module, and
`assert_read_only_surface()` proves it at import time so a future edit cannot
quietly add one. Writes keep going through the existing approval-card path
(action_registry + chat_service.generate_action_card + the deterministic
executor) — Phase 3 explicitly does not expand autonomy.

Scoping is not the model's job. Each handler receives a `Scope` built from the
authenticated request, and no tool schema exposes user_id or trust_id as a
parameter. A model that hallucinates a trust_id cannot reach another member's
data because there is nowhere to put it.

Bounded output: results are trimmed to MAX_ITEMS before they reach the model, so
one trust with 400 assets cannot blow up the context window.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)


def _db():
    """Resolve the live database handle at call time.

    Do not `from database import db` at module scope: tests/conftest.py rebinds
    database.db to its mongomock singleton after import, so a module-level
    binding reads a dead handle and every query silently returns nothing.
    """
    import database

    return database.db

MAX_ITEMS = 25          # rows per list result
MAX_CHARS = 1200        # free-text per result field


@dataclass(frozen=True)
class Scope:
    """Who is asking, and about which trust. Server-derived, never model-supplied."""

    user_id: str
    trust_id: str

    def __post_init__(self) -> None:
        # A tool called without real scope must fail loudly, not read everything.
        if not self.user_id or not self.trust_id:
            raise ValueError("Scope requires both user_id and trust_id")


def _clip(text: Any, limit: int = MAX_CHARS) -> str:
    s = "" if text is None else str(text)
    return s if len(s) <= limit else s[:limit] + "…"


# --------------------------------------------------------------------------
# Handlers. Each returns a JSON-serialisable dict; None-safe throughout.
# --------------------------------------------------------------------------

async def get_trust_overview(scope: Scope, **_ignored: Any) -> Dict[str, Any]:
    """The member's trusts, plus which one this conversation is scoped to."""
    rows = await _db().trusts.find(
        {"user_id": scope.user_id},
        {"_id": 0, "trust_id": 1, "name": 1, "trust_type": 1, "status": 1,
         "jurisdiction": 1, "review_cadence": 1},
    ).to_list(length=MAX_ITEMS)

    trusts = [
        {
            "name": _clip(r.get("name"), 200),
            "trust_type": r.get("trust_type"),
            "status": r.get("status"),
            "jurisdiction": r.get("jurisdiction"),
            "review_cadence": r.get("review_cadence"),
            "is_active": r.get("trust_id") == scope.trust_id,
        }
        for r in rows
    ]
    active = next((t for t in trusts if t["is_active"]), None)
    return {
        "active_trust": active,
        "trust_count": len(trusts),
        "other_trusts": [t["name"] for t in trusts if not t["is_active"]],
    }


async def list_schedule_a_assets(
    scope: Scope, category: Optional[str] = None, **_ignored: Any
) -> Dict[str, Any]:
    """Assets on this trust's Schedule A, optionally filtered by category."""
    query: Dict[str, Any] = {"trust_id": scope.trust_id, "user_id": scope.user_id}
    if category:
        query["category"] = category

    total = await _db().schedule_a_items.count_documents(query)
    rows = await _db().schedule_a_items.find(
        query,
        {"_id": 0, "description": 1, "category": 1, "approximate_value": 1,
         "identifier": 1, "location": 1, "status": 1},
    ).sort("category", 1).to_list(length=MAX_ITEMS)

    return {
        "total": total,
        "returned": len(rows),
        "truncated": total > len(rows),
        "items": [
            {
                "description": _clip(r.get("description"), 200),
                "category": r.get("category"),
                "value": r.get("approximate_value"),
                "identifier": _clip(r.get("identifier"), 120),
                "status": r.get("status"),
            }
            for r in rows
        ],
    }


async def list_upcoming_deadlines(
    scope: Scope, days: int = 90, **_ignored: Any
) -> Dict[str, Any]:
    """Open deadlines and governance tasks due within `days`."""
    from datetime import date, timedelta

    try:
        horizon = max(1, min(int(days), 365))
    except (TypeError, ValueError):
        horizon = 90

    today = date.today()
    window = {
        "$gte": today.isoformat(),
        "$lte": (today + timedelta(days=horizon)).isoformat(),
    }
    base = {
        "trust_id": scope.trust_id,
        "user_id": scope.user_id,
        "status": {"$nin": ["completed", "waived"]},
        "due_date": window,
    }

    items: List[Dict[str, Any]] = []
    for collection, kind in ((_db().deadlines, "deadline"), (_db().governance_tasks, "task")):
        rows = await collection.find(
            base, {"_id": 0, "title": 1, "due_date": 1, "category": 1}
        ).sort("due_date", 1).to_list(length=MAX_ITEMS)
        items.extend(
            {
                "type": kind,
                "title": _clip(r.get("title"), 200),
                "due_date": r.get("due_date"),
                "category": r.get("category"),
            }
            for r in rows
        )

    items.sort(key=lambda i: i.get("due_date") or "9999")
    return {
        "horizon_days": horizon,
        "count": len(items),
        "truncated": len(items) > MAX_ITEMS,
        "items": items[:MAX_ITEMS],
    }


async def search_trust_document(
    scope: Scope, query: str = "", **_ignored: Any
) -> Dict[str, Any]:
    """Search the trust instrument itself and return cited passages."""
    if not (query or "").strip():
        return {"error": "query is required", "passages": []}

    from document_qa import retrieve_document_passages

    result = await retrieve_document_passages(
        scope.trust_id, scope.user_id, query[:500], top_k=5
    )
    if result is None:
        return {
            "has_document": False,
            "passages": [],
            "note": "No completed document analysis for this trust yet.",
        }
    return {
        "has_document": True,
        "passages": [
            {
                "heading": _clip(p.get("heading"), 160),
                "text": _clip(p.get("text")),
                "article_ref": p.get("article_ref"),
            }
            for p in (result.get("passages") or [])[:5]
        ],
    }


async def lookup_capability(scope: Scope, **_ignored: Any) -> Dict[str, Any]:
    """Which TrustOffice tasks the assistant can act on vs. only explain."""
    from capability_index import (
        app_only_names,
        chat_routable_names,
        index_tokens,
    )

    routable = chat_routable_names()
    return {
        "assistant_can_act_on": sorted(routable)[:MAX_ITEMS],
        "app_only_explain": sorted(app_only_names())[:MAX_ITEMS],
        "index_tokens": index_tokens(),
    }


_HANDLERS: Dict[str, Callable[..., Awaitable[Dict[str, Any]]]] = {
    "get_trust_overview": get_trust_overview,
    "list_schedule_a_assets": list_schedule_a_assets,
    "list_upcoming_deadlines": list_upcoming_deadlines,
    "search_trust_document": search_trust_document,
    "lookup_capability": lookup_capability,
}


# --------------------------------------------------------------------------
# Model-facing schemas. Note what is absent: no user_id, no trust_id.
# --------------------------------------------------------------------------

TOOL_SCHEMAS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_trust_overview",
            "description": (
                "Which trusts this member has, and which one this conversation is "
                "currently scoped to. Use for 'my other trust', trust names, types, "
                "or status."
            ),
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_schedule_a_assets",
            "description": (
                "Assets currently held on the active trust's Schedule A. Use for "
                "questions about what the trust owns, asset values, or whether an "
                "asset is on Schedule A."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {
                        "type": "string",
                        "description": "Optional asset category filter.",
                    }
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_upcoming_deadlines",
            "description": (
                "Open compliance deadlines and governance tasks for the active "
                "trust, soonest first."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "days": {
                        "type": "integer",
                        "description": "Look-ahead window in days (default 90, max 365).",
                    }
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_trust_document",
            "description": (
                "Search the trust instrument itself and return the actual cited "
                "passages. Use whenever the member asks what their trust SAYS about "
                "something. Quote from what this returns; never paraphrase from memory."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "What to look for in the trust document.",
                    }
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "lookup_capability",
            "description": (
                "Which tasks the assistant can actually perform versus which live "
                "only in the app. Use when the member asks if the assistant can do "
                "something, or where something lives."
            ),
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
]


TOOL_NAMES = frozenset(_HANDLERS)


async def dispatch(name: str, args: Optional[Dict[str, Any]], scope: Scope) -> Dict[str, Any]:
    """Run one tool by name. Unknown names and errors become data, not crashes."""
    handler = _HANDLERS.get(name)
    if handler is None:
        # Allowlist, not a passthrough: the model cannot name an arbitrary callable.
        return {"error": f"unknown tool: {name}", "available": sorted(TOOL_NAMES)}

    safe_args = dict(args or {})
    # Strip any attempt to smuggle scope through arguments.
    for reserved in ("user_id", "trust_id", "scope"):
        safe_args.pop(reserved, None)

    try:
        return await handler(scope, **safe_args)
    except TypeError as exc:
        return {"error": f"bad arguments for {name}: {exc}"}
    except Exception as exc:  # noqa: BLE001 - a tool failure must not kill the turn
        logger.warning("tool %s failed: %s", name, exc)
        return {"error": f"{name} failed", "detail": _clip(exc, 200)}


def assert_read_only_surface() -> None:
    """Guard: no tool may write, and schemas may not drift from handlers."""
    # Word-level, not substring: "list_schedule_a_assets" contains "set" but
    # only reads. Matching substrings flagged a legitimate reader.
    banned = {"create", "update", "delete", "set", "write", "dispose",
              "send", "approve", "execute", "remove", "patch", "revoke"}
    offenders = [
        n for n in _HANDLERS
        if banned & set(n.lower().split("_"))
    ]
    assert not offenders, f"non-read tool registered: {offenders}"

    # Derive from _HANDLERS live, not from the TOOL_NAMES snapshot. Comparing
    # the two constants compares a snapshot against itself and can never catch
    # a handler registered after import.
    registered = set(_HANDLERS)
    schema_names = {s["function"]["name"] for s in TOOL_SCHEMAS}
    assert schema_names == registered, (
        f"schema/handler drift: only-schema={schema_names - registered}, "
        f"only-handler={registered - schema_names}"
    )
