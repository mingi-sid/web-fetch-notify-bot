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
