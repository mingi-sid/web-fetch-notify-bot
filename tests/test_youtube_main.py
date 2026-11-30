import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import youtube_main
from src import youtube_store

CONFIG = {
    "telegram": {"bot_token": "tok", "chat_id": "chat"},
    "llm": {"provider": "anthropic", "anthropic": {"digest_model": "m"}},
    "youtube": {
        "interests": {"parties": ["정의당"], "topics": ["산재"]},
        "channels": {"xsfm": {"url": "https://www.youtube.com/@xsfm2729", "name": "XSFM", "mode": "monitor"}},
    },
}


def _stream(vid):
    return {"id": vid, "title": f"title-{vid}", "live_status": "was_live", "duration": 1000}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(youtube_store, "DB_PATH", str(tmp_path / "y.db"))
    youtube_store.setup_database()
    e = SimpleNamespace(streams=[], subtitles=[(0, "안녕")], send_ok=True, sent=[], store=youtube_store)

    monkeypatch.setattr(youtube_main.youtube, "list_streams", lambda url, limit: list(e.streams))
    def fake_subs(vid, wd):
        if isinstance(e.subtitles, Exception):
            raise e.subtitles
        return e.subtitles

    monkeypatch.setattr(youtube_main.youtube, "fetch_subtitles", fake_subs)
    monkeypatch.setattr(youtube_main.youtube, "fetch_video_info",
                        lambda vid: {"upload_date": "20261126", "duration": 1000})
    monkeypatch.setattr(youtube_main.youtube_summary, "summarize",
                        lambda llm, model, mode, video, grouped, interests: {"topics": [{"t": 0, "title": video["id"]}],
                                                                             "mentions": []})

    async def fake_send(token, chat_id, messages):
        e.sent.append(messages)
        return e.send_ok

    monkeypatch.setattr(youtube_main.notifier, "send_messages", fake_send)
    return e


def _run(**kw):
    asyncio.run(youtube_main.run_once(CONFIG, llm=None, **kw))


def _status(vid):
    import sqlite3
    with sqlite3.connect(youtube_store.DB_PATH) as conn:
        return conn.execute("SELECT status FROM videos WHERE video_id = ?", (vid,)).fetchone()[0]


def test_first_run_skips_existing(env):
    env.streams = [_stream("a")]
    _run()
    assert env.sent == [] and env.store.get_pending() == [] and _status("a") == "skipped"


def test_empty_listing_does_not_consume_first_run(env):
    _run()
    env.streams = [_stream("a")]
    _run()
    assert env.sent == [] and _status("a") == "skipped"


def test_new_stream_after_first_run_is_sent(env):
    env.streams = [_stream("a")]
    _run()
    env.streams = [_stream("b"), _stream("a")]
    _run()
    assert len(env.sent) == 1 and "title-b" in env.sent[0][0] and _status("b") == "sent"


def test_waits_then_gives_up_without_subtitles(env):
    env.streams = [_stream("a")]
    _run()
    env.streams = [_stream("b"), _stream("a")]
    env.subtitles = None
    now = datetime.now(timezone.utc)
    _run(now=now + timedelta(hours=1))
    assert env.sent == [] and _status("b") == "pending"
    _run(now=now + timedelta(hours=25))
    assert _status("b") == "no_subtitles" and len(env.sent) == 1 and "자막이 없어" in env.sent[0][0]
    _run(now=now + timedelta(hours=26))
    assert len(env.sent) == 1


def test_failure_cap_marks_failed_once(env):
    env.streams = [_stream("a")]
    _run()
    env.streams = [_stream("b"), _stream("a")]
    env.send_ok = False
    for _ in range(5):
        _run()
    assert _status("b") == "failed"
    failures = [m for m in env.sent if "요약에 실패" in m[0]]
    assert len(failures) == 1
    count = len(env.sent)
    _run()
    assert len(env.sent) == count


def test_dry_run_changes_nothing(env, capsys):
    env.streams = [_stream("a")]
    _run(dry_run=True)
    assert env.store.has_channel("xsfm") is False and env.sent == []


def test_blocked_download_never_gives_up_and_notifies_once_per_day(env):
    from src.youtube import SubtitleFetchError
    env.streams = [_stream("a")]
    _run()
    env.streams = [_stream("b"), _stream("a")]
    env.subtitles = SubtitleFetchError("Sign in to confirm you're not a bot", blocked=True)
    now = datetime.now(timezone.utc)
    _run(now=now + timedelta(hours=1))
    _run(now=now + timedelta(hours=2))
    _run(now=now + timedelta(hours=20))
    assert _status("b") == "pending"
    blocked = [m for m in env.sent if "차단" in m[0]]
    assert len(blocked) == 1 and "자막이 없어" not in "".join(m[0] for m in env.sent)
    _run(now=now + timedelta(hours=26))
    assert len([m for m in env.sent if "차단" in m[0]]) == 2


def test_other_download_error_does_not_start_give_up_clock(env):
    from src.youtube import SubtitleFetchError
    env.streams = [_stream("a")]
    _run()
    env.streams = [_stream("b"), _stream("a")]
    env.subtitles = SubtitleFetchError("timed out", blocked=False)
    _run(now=datetime.now(timezone.utc) + timedelta(hours=30))
    assert _status("b") == "pending" and env.sent == []
