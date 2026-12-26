from src.youtube_link import extract_video_ids

ID = "dQw4w9WgXcQ"


def test_extract_accepts_common_forms():
    for url in (f"https://youtu.be/{ID}?si=x&t=30", f"https://m.youtube.com/watch?v={ID}&list=L",
                f"https://www.youtube.com/live/{ID}", f"https://music.youtube.com/watch?v={ID}",
                f"https://www.youtube.com/shorts/{ID}", f"https://youtube.com/embed/{ID}"):
        assert extract_video_ids(f"봐봐 {url} 이거") == [ID], url


def test_extract_rejects_lookalikes():
    for url in (f"https://notyoutube.com/watch?v={ID}", "https://www.youtube.com/watch?v=short",
                "https://www.youtube.com/playlist?list=PL1", f"https://youtube.com.evil.com/watch?v={ID}"):
        assert extract_video_ids(url) == [], url


def test_extract_dedupes_keeps_order_and_extra_urls():
    other = "AAAAAAAAAAA"
    text = f"https://youtu.be/{ID} https://youtu.be/{other} https://youtu.be/{ID}"
    assert extract_video_ids(text) == [ID, other]
    assert extract_video_ids("없음", [f"https://youtu.be/{other}"]) == [other]


import pytest

from src import youtube, youtube_link, youtube_store
from src.youtube_link import LinkSummaryError, summarize_link

SUMMARY = {"overview": "요약", "claims": [{"t": 1, "text": "주장"}], "quotes": [], "rebuttals": []}


class FakeLLM:
    def __init__(self, error=None):
        self.calls, self.error = [], error

    def complete_json(self, model, system, prompt, max_tokens=0, stage="", schema=None):
        self.calls.append(system)
        if self.error:
            raise self.error
        return SUMMARY


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(youtube_store, "DB_PATH", str(tmp_path / "y.db"))
    youtube_store.setup_database()
    state = {"subs": [(1000, "안녕하세요"), (40000, "반갑습니다")], "fetches": 0, "err": None}

    def fetch(video_id, workdir=""):
        state["fetches"] += 1
        if state["err"]:
            raise state["err"]
        return state["subs"]

    monkeypatch.setattr(youtube, "fetch_subtitles", fetch)
    monkeypatch.setattr(youtube, "fetch_video_info",
                        lambda vid: {"title": "제목", "channel": "채널", "duration": 100, "upload_date": "20261201"})
    return state


def test_summarize_link_ok_then_cached(env):
    llm = FakeLLM()
    msgs = summarize_link("vid", llm, "m")
    assert "요약" in "".join(msgs) and "채널" in "".join(msgs)
    assert "overview" in llm.calls[0]
    assert youtube_store.get_link_summary("vid") == msgs
    assert summarize_link("vid", llm, "m") == msgs
    assert env["fetches"] == 1 and len(llm.calls) == 1


def test_summarize_link_no_subtitles(env):
    env["subs"] = None
    with pytest.raises(LinkSummaryError) as e:
        summarize_link("vid", FakeLLM(), "m")
    assert "자막" in e.value.user_message
    assert youtube_store.get_link_summary("vid") is None


def test_summarize_link_blocked_mentions_cookies(env):
    env["err"] = youtube.SubtitleFetchError("Sign in to confirm you're not a bot", blocked=True)
    with pytest.raises(LinkSummaryError) as e:
        summarize_link("vid", FakeLLM(), "m")
    assert "쿠키" in e.value.user_message


def test_summarize_link_llm_failure_not_cached(env):
    with pytest.raises(LinkSummaryError) as e:
        summarize_link("vid", FakeLLM(error=RuntimeError("boom")), "m")
    assert "실패" in e.value.user_message
    assert youtube_store.get_link_summary("vid") is None
