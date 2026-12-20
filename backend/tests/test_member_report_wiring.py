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


# ---------------------------------------------------------------------------
# Review regressions (2026-12-20, Astra)
# ---------------------------------------------------------------------------


def test_files_with_dict_shaped_history(chat_env):
    """C8: production history entries are dicts, not objects.

    conversation["messages"] is read with .get() throughout routers/chat.py, so the
    history list is a list of dicts. The original code used m.role/m.content, which
    raised AttributeError on every conversation that had any history — swallowed by
    the except in _file_member_report_if_reported, so returning members' reports
    were silently never filed. The original tests passed SimpleNamespace objects
    and masked it completely.
    """
    store, chat = chat_env
    dict_history = [
        {"role": "user", "content": "how do I make minutes"},
        {"role": "assistant", "content": "open your Minutes section"},
        {"role": "user", "content": "i click create and it spins forever"},
    ]

    result = run(chat._file_member_report_if_reported(
        store, "u1", "i click create and it spins forever",
        "general_chat", "conv-dict", {}, dict_history,
    ))

    assert result is not None, (
        "report from a conversation WITH history produced no filing — "
        "the dict/object shape bug is back"
    )
    docs = run(store.error_logs.find({}).to_list(10))
    assert len(docs) == 1
    excerpt = docs[0]["metadata"]["conversation_excerpt"]
    assert "how do I make minutes" in excerpt, "history excerpt is empty — dicts not read"


def test_streaming_path_files_reports(chat_env):
    """C1: the Trust Assistant page uses /ai/chat/stream, not /ai/chat.

    Filing was only wired into the non-streaming chat(), whose sole caller is
    MinutesTemplateFormPage. On the real chat page nothing was filed while the
    model confirmed a report that did not exist.

    This asserts the generator has a filing call site, because driving the full
    SSE generator needs a live LLM. It is a structural guard, and it is honest
    about that: if someone deletes the call site the test fails.
    """
    import inspect
    _, chat = chat_env

    src = inspect.getsource(chat._chat_stream_generator)
    assert "_file_member_report_if_reported" in src, (
        "streaming generator no longer files member reports — the main chat page "
        "would silently accept bug reports and file nothing (C1 regression)"
    )
