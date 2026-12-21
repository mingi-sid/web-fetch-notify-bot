import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

import youtube_bot
from src.youtube_link import LinkSummaryError

A, B = "dQw4w9WgXcQ", "AAAAAAAAAAA"
CONFIG = {"telegram": {"bot_token": "1:a"}, "llm": {"provider": "anthropic", "anthropic": {"digest_model": "m"}},
          "youtube": {"bot": {"allowed_chat_ids": [1]}}}


def make_update(text, chat_id=1):
    msg = NS(text=text, caption=None, entities=(), caption_entities=(), reply_text=AsyncMock())
    return NS(effective_chat=NS(id=chat_id), effective_message=msg), msg


def run(update):
    app = youtube_bot.build_app(CONFIG, llm=object())
    asyncio.run(app.handlers[0][0].callback(update, None))


@pytest.fixture
def calls(monkeypatch):
    seen = []

    def fake(video_id, llm, model):
        seen.append((video_id, model))
        return [f"요약 {video_id}"]

    monkeypatch.setattr(youtube_bot, "summarize_link", fake)
    return seen


def test_allowed_chat_gets_summary(calls):
    update, msg = make_update(f"https://youtu.be/{A}")
    run(update)
    texts = [c.args[0] for c in msg.reply_text.await_args_list]
    assert texts[0].startswith("요약 중") and texts[-1] == f"요약 {A}"
    assert msg.reply_text.await_args_list[-1].kwargs["parse_mode"] == "HTML"
    assert calls == [(A, "m")]


def test_disallowed_chat_and_no_link_ignored(calls):
    update, msg = make_update(f"https://youtu.be/{A}", chat_id=2)
    run(update)
    update2, msg2 = make_update("링크 없음")
    run(update2)
    assert not msg.reply_text.await_count and not msg2.reply_text.await_count and calls == []


def test_summary_error_is_reported(monkeypatch):
    def boom(*a):
        raise LinkSummaryError("자막이 없습니다")

    monkeypatch.setattr(youtube_bot, "summarize_link", boom)
    update, msg = make_update(f"https://youtu.be/{A}")
    run(update)
    assert "자막이 없습니다" in msg.reply_text.await_args_list[-1].args[0]


def test_unexpected_error_does_not_crash(monkeypatch):
    monkeypatch.setattr(youtube_bot, "summarize_link", lambda *a: 1 / 0)
    update, msg = make_update(f"https://youtu.be/{A}")
    run(update)
    assert "실패" in msg.reply_text.await_args_list[-1].args[0]


def test_same_video_twice_summarized_once(calls):
    update, msg = make_update(f"https://youtu.be/{A} https://youtu.be/{B} https://youtu.be/{A}")
    run(update)
    assert [c[0] for c in calls] == [A, B]


def test_handler_ignores_edited_messages():
    app = youtube_bot.build_app(CONFIG, llm=object())
    assert "EDITED" not in repr(app.handlers[0][0].filters).upper()
