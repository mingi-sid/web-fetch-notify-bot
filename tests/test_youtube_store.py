import pytest

from src import youtube_store


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(youtube_store, "DB_PATH", str(tmp_path / "y.db"))
    youtube_store.setup_database()
    return youtube_store


def test_add_video_is_idempotent(store):
    assert store.add_video("v1", "ch", "t", 100, "pending") is True
    assert store.add_video("v1", "ch", "t2", 100, "skipped") is False
    assert [r["status"] for r in store.get_pending()] == ["pending"]


def test_has_channel(store):
    assert store.has_channel("ch") is False
    store.add_video("v1", "ch", "t", None, "skipped")
    assert store.has_channel("ch") is True


def test_attempts_and_status(store):
    store.add_video("v1", "ch", "t", 100, "pending")
    assert store.record_attempt("v1") == 1
    assert store.record_attempt("v1") == 2
    store.set_status("v1", "sent")
    assert store.get_pending() == []


def test_link_summary_cache(store):
    assert store.get_link_summary("v1") is None
    store.add_video("v9", "ch", "t", None, "pending")
    store.save_link_summary("v1", ["가나다", "<b>x</b>"])
    assert store.get_link_summary("v1") == ["가나다", "<b>x</b>"]
    store.save_link_summary("v1", ["새것"])
    assert store.get_link_summary("v1") == ["새것"]
    assert [r["video_id"] for r in store.get_pending()] == ["v9"]
