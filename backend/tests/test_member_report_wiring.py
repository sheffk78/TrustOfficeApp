"""Wiring tests: the report must actually be filed, and must never break chat.

Two failure modes worth guarding, both realistic:

1. The report never gets filed because it depended on the LLM choosing to file it.
   Chat has no tool-calling — filing is a code path, so it must be reachable from
   code. These tests drive the interception function directly.

2. Filing throws and takes the member's chat turn down with it. A member reporting
   a bug being told "internal error" is the worst possible outcome, so the
   interception is asserted to swallow every failure.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import mongomock_motor
import pytest

import member_reports as mr


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def chat_env(monkeypatch):
    """Import the router with a mocked error store."""
    import error_alerting
    store = mongomock_motor.AsyncMongoMockClient()["chatwiring"]
    monkeypatch.setattr(error_alerting, "db", store)
    monkeypatch.setattr(error_alerting, "_send_discord_alert", lambda *a, **k: None, raising=False)

    import routers.chat as chat_router
    return store, chat_router


def _msgs():
    return [
        SimpleNamespace(role="user", content="i click create minutes and it spins forever"),
    ]


def test_bug_report_is_filed_from_the_chat_turn(chat_env):
    store, chat = chat_env

    result = run(chat._file_member_report_if_reported(
        store, "u1", "I click Create Minutes and it spins forever",
        "general_chat",  # deliberately the WRONG intent
        "conv-1", {"current_screen": "/minutes/create"}, _msgs(),
    ))

    assert result is not None, "a clear bug report produced no filing"
    docs = run(store.error_logs.find({}).to_list(10))
    assert len(docs) == 1
    assert docs[0]["error_type"].startswith(mr.MEMBER_REPORT_TYPE)
    assert docs[0]["metadata"]["reported_by"] == "u1"
    assert "spins forever" in docs[0]["metadata"]["conversation_excerpt"]


def test_report_issue_intent_files_even_with_calm_wording(chat_env):
    """The classifier can flag a bug report the phrase list misses."""
    store, chat = chat_env
    result = run(chat._file_member_report_if_reported(
        store, "u1", "the allocation screen shows the wrong total",
        "report_issue", "conv-2", {}, None,
    ))
    assert result is not None
    docs = run(store.error_logs.find({}).to_list(10))
    assert docs[0]["metadata"]["category"] == "data_wrong"


def test_ordinary_question_is_not_filed(chat_env):
    store, chat = chat_env
    result = run(chat._file_member_report_if_reported(
        store, "u1", "how do I add a beneficiary?", "ask_knowledge", "conv-3", {}, None,
    ))
    assert result is None
    assert run(store.error_logs.count_documents({})) == 0


def test_filing_failure_never_breaks_the_chat_turn(chat_env, monkeypatch):
    """A member reporting a bug must never be told 'internal error'."""
    store, chat = chat_env

    def boom(**kwargs):
        raise RuntimeError("error store is down")

    monkeypatch.setattr(mr, "file_report", boom)

    result = run(chat._file_member_report_if_reported(
        store, "u1", "this is broken and won't save", "report_issue", "conv-4", {}, None,
    ))
    assert result is None, "failure should be swallowed, not raised into the turn"


def test_excerpt_captures_prior_context_so_the_report_is_actionable(chat_env):
    store, chat = chat_env
    msgs = [
        SimpleNamespace(role="user", content="how do I make minutes"),
        SimpleNamespace(role="assistant", content="open your Minutes section"),
        SimpleNamespace(role="user", content="ok i did that but it spins forever"),
    ]
    run(chat._file_member_report_if_reported(
        store, "u1", "ok i did that but it spins forever", "report_issue", "conv-5", {}, msgs,
    ))
    doc = run(store.error_logs.find_one({}))
    excerpt = doc["metadata"]["conversation_excerpt"]
    assert "how do I make minutes" in excerpt
    assert "spins forever" in excerpt
