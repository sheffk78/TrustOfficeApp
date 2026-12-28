"""Phase 3 guards: read-only tool surface + bounded loop.

These tests exist for the properties that would be expensive to get wrong in
production, not for coverage:

1. Scope cannot be supplied by the model. No schema exposes user_id/trust_id,
   and smuggled args are stripped, so a hallucinated trust_id cannot read
   another member's records.
2. The surface is read-only. A write tool cannot be registered without failing
   assert_read_only_surface().
3. One tool round-trip, then answer. No unbounded looping.
4. Fail-soft. A provider error or garbage response returns None so the caller
   falls back to the existing path instead of breaking chat.
5. Flag off means off — importing these modules changes nothing by default.

No network, no API key, no database: the LLM and db are both faked.
"""

import asyncio
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tool_loop
import tool_surface
from tool_surface import Scope


# --------------------------------------------------------------------------
# 1. Scope is server-derived, never model-supplied
# --------------------------------------------------------------------------

def test_no_schema_exposes_scope():
    """user_id/trust_id must not be parameters a model can set."""
    for schema in tool_surface.TOOL_SCHEMAS:
        props = schema["function"]["parameters"].get("properties", {})
        for forbidden in ("user_id", "trust_id", "scope"):
            assert forbidden not in props, (
                f"{schema['function']['name']} exposes {forbidden}"
            )


def test_scope_rejects_empty():
    with pytest.raises(ValueError):
        Scope(user_id="", trust_id="trust_x")
    with pytest.raises(ValueError):
        Scope(user_id="user_x", trust_id="")


@pytest.mark.asyncio
async def test_smuggled_scope_is_stripped(monkeypatch):
    """A model that passes trust_id in arguments must not reach another trust."""
    seen = {}

    async def fake(scope, **kwargs):
        seen["scope"] = scope
        seen["kwargs"] = kwargs
        return {"ok": True}

    monkeypatch.setitem(tool_surface._HANDLERS, "get_trust_overview", fake)
    scope = Scope(user_id="user_a", trust_id="trust_a")

    await tool_surface.dispatch(
        "get_trust_overview",
        {"user_id": "victim", "trust_id": "trust_other", "scope": "x"},
        scope,
    )

    assert seen["scope"] == scope, "handler must receive the server scope"
    for key in ("user_id", "trust_id", "scope"):
        assert key not in seen["kwargs"], f"{key} leaked through to the handler"


# --------------------------------------------------------------------------
# 2. Read-only surface
# --------------------------------------------------------------------------

def test_surface_is_read_only():
    tool_surface.assert_read_only_surface()


def test_write_tool_cannot_register(monkeypatch):
    async def fake(scope, **kw):
        return {}

    monkeypatch.setitem(tool_surface._HANDLERS, "delete_asset", fake)
    with pytest.raises(AssertionError, match="non-read tool"):
        tool_surface.assert_read_only_surface()


def test_schema_handler_drift_is_caught(monkeypatch):
    async def fake(scope, **kw):
        return {}

    monkeypatch.setitem(tool_surface._HANDLERS, "some_new_reader", fake)
    with pytest.raises(AssertionError, match="drift"):
        tool_surface.assert_read_only_surface()


def test_unknown_tool_is_data_not_crash():
    """An invented tool name must return an error dict, not raise."""
    out = asyncio.run(
        tool_surface.dispatch("rm_rf", {}, Scope(user_id="u", trust_id="t"))
    )
    assert "error" in out
    assert "unknown tool" in out["error"]


def test_handler_exception_becomes_error_dict(monkeypatch):
    async def boom(scope, **kw):
        raise RuntimeError("db down")

    monkeypatch.setitem(tool_surface._HANDLERS, "get_trust_overview", boom)
    out = asyncio.run(
        tool_surface.dispatch("get_trust_overview", {}, Scope(user_id="u", trust_id="t"))
    )
    assert "error" in out


# --------------------------------------------------------------------------
# 3 & 4. The loop: bounded, fail-soft, flag-gated
# --------------------------------------------------------------------------

def _scope():
    return Scope(user_id="user_a", trust_id="trust_a")


def test_flag_off_by_default(monkeypatch):
    monkeypatch.delenv("TA_TOOL_LOOP", raising=False)
    assert tool_loop.enabled() is False


@pytest.mark.parametrize("value", ["1", "true", "yes", "on", "TRUE"])
def test_flag_on(monkeypatch, value):
    monkeypatch.setenv("TA_TOOL_LOOP", value)
    assert tool_loop.enabled() is True


@pytest.mark.asyncio
async def test_flag_off_returns_none_without_calling_model(monkeypatch):
    monkeypatch.delenv("TA_TOOL_LOOP", raising=False)
    called = {"n": 0}

    def fake_post(*a, **kw):
        called["n"] += 1
        return {}

    monkeypatch.setattr(tool_loop, "_post", fake_post)
    assert await tool_loop.run("hi", "sys", _scope()) is None
    assert called["n"] == 0, "flag off must not spend a provider call"


@pytest.mark.asyncio
async def test_provider_error_falls_back(monkeypatch):
    monkeypatch.setenv("TA_TOOL_LOOP", "1")

    def boom(*a, **kw):
        raise RuntimeError("provider exploded")

    monkeypatch.setattr(tool_loop, "_post", boom)
    assert await tool_loop.run("hi", "sys", _scope()) is None


@pytest.mark.asyncio
async def test_plain_answer_without_tools(monkeypatch):
    monkeypatch.setenv("TA_TOOL_LOOP", "1")
    monkeypatch.setattr(
        tool_loop, "_post",
        lambda *a, **kw: {"content": "Two trusts.", "tool_calls": [], "finish_reason": "stop"},
    )
    assert await tool_loop.run("how many trusts?", "sys", _scope()) == "Two trusts."


@pytest.mark.asyncio
async def test_one_tool_round_trip_then_answer(monkeypatch):
    """Exactly two model calls: choose a tool, then answer from its result."""
    monkeypatch.setenv("TA_TOOL_LOOP", "1")
    calls = []

    async def fake_tool(scope, **kw):
        return {"trust_count": 2, "other_trusts": ["Beach House Trust"]}

    monkeypatch.setitem(tool_surface._HANDLERS, "get_trust_overview", fake_tool)

    def fake_post(model, messages, **kw):
        calls.append({"messages": list(messages), **kw})
        if len(calls) == 1:
            return {
                "content": "",
                "tool_calls": [{
                    "id": "c1",
                    "function": {"name": "get_trust_overview", "arguments": "{}"},
                }],
                "finish_reason": "tool_calls",
            }
        # second round must be forbidden from calling tools again
        assert "tools" not in kw, "final round must omit tool schemas entirely"
        tool_msg = next(m for m in messages if m["role"] == "tool")
        assert "Beach House Trust" in tool_msg["content"]
        assert any(
            m["role"] == "user" and m["content"] == tool_loop.FINAL_ROUND_RULE
            for m in messages
        ), "final round must carry the prose-only rule"
        return {"content": "You have 2 trusts.", "tool_calls": [], "finish_reason": "stop"}

    monkeypatch.setattr(tool_loop, "_post", fake_post)

    answer = await tool_loop.run("how many trusts?", "sys", _scope())
    assert answer == "You have 2 trusts."
    assert len(calls) == 2, "must be exactly one tool round-trip"


@pytest.mark.asyncio
async def test_second_round_bans_tool_calls(monkeypatch):
    monkeypatch.setenv("TA_TOOL_LOOP", "1")
    seen = []

    def fake_post(model, messages, **kw):
        seen.append(kw.get("tools"))
        return {
            "content": "",
            "tool_calls": [{"id": "c", "function": {"name": "get_trust_overview",
                                                    "arguments": "{}"}}],
            "finish_reason": "tool_calls",
        }

    monkeypatch.setattr(tool_loop, "_post", fake_post)
    out = await tool_loop.run("loop forever", "sys", _scope())

    assert seen[0] is not None, "first round must offer tool schemas"
    assert seen[-1] is None, "final round must not offer tool schemas"
    assert len(seen) <= tool_loop.MAX_STEPS, "must not exceed MAX_STEPS"
    assert out is None, "no prose available -> fall back"


@pytest.mark.asyncio
async def test_leaked_tool_markup_never_reaches_the_member(monkeypatch):
    """A final answer that is a tool-call template must be discarded.

    Confirmed against prod 2026-12-28: with the schemas still present and
    tool_choice="none", deepseek-v4.1-flash returned its raw <invoke> block as
    plain content, and the loop shipped it to the UI verbatim.
    """
    monkeypatch.setenv("TA_TOOL_LOOP", "1")
    leaked = (
        '<invoke name="search_trust_document">'
        '<parameter name="query" string="true">trustees</parameter>'
        "</invoke>"
    )
    n = {"i": 0}

    def fake_post(model, messages, **kw):
        n["i"] += 1
        if n["i"] == 1:
            return {"content": "", "tool_calls": [{
                "id": "c", "function": {"name": "get_trust_overview", "arguments": "{}"}
            }], "finish_reason": "tool_calls"}
        return {"content": leaked, "tool_calls": [], "finish_reason": "stop"}

    async def fake_tool(scope, **kw):
        return {"ok": True}

    monkeypatch.setitem(tool_surface._HANDLERS, "get_trust_overview", fake_tool)
    monkeypatch.setattr(tool_loop, "_post", fake_post)

    assert await tool_loop.run("who are the trustees?", "sys", _scope()) is None


@pytest.mark.asyncio
async def test_unknown_tool_call_is_survivable(monkeypatch):
    monkeypatch.setenv("TA_TOOL_LOOP", "1")
    n = {"i": 0}

    def fake_post(model, messages, **kw):
        n["i"] += 1
        if n["i"] == 1:
            return {"content": "", "tool_calls": [{
                "id": "x", "function": {"name": "nonexistent_tool", "arguments": "{}"}
            }], "finish_reason": "tool_calls"}
        blob = next(m for m in messages if m["role"] == "tool")["content"]
        assert "unknown tool" in blob
        return {"content": "I could not check that.", "tool_calls": [], "finish_reason": "stop"}

    monkeypatch.setattr(tool_loop, "_post", fake_post)
    assert await tool_loop.run("q", "sys", _scope()) == "I could not check that."


@pytest.mark.asyncio
async def test_tool_round_trip_cap_per_round(monkeypatch):
    """A model that emits many tool calls in one round is capped."""
    monkeypatch.setenv("TA_TOOL_LOOP", "1")
    handled = {"n": 0}

    async def counting(scope, **kw):
        handled["n"] += 1
        return {"ok": True}

    monkeypatch.setitem(tool_surface._HANDLERS, "get_trust_overview", counting)

    rounds = {"i": 0}

    def fake_post(model, messages, **kw):
        rounds["i"] += 1
        if rounds["i"] == 1:
            return {"content": "", "tool_calls": [
                {"id": f"c{i}", "function": {"name": "get_trust_overview", "arguments": "{}"}}
                for i in range(20)
            ], "finish_reason": "tool_calls"}
        return {"content": "done", "tool_calls": [], "finish_reason": "stop"}

    monkeypatch.setattr(tool_loop, "_post", fake_post)
    await tool_loop.run("q", "sys", _scope())
    assert handled["n"] <= tool_loop.MAX_TOOL_CALLS
