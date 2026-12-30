from src import youtube
import json
from pathlib import Path

from src.youtube import filter_streams, format_ts, group_lines, parse_json3

FIX = Path(__file__).parent / "fixtures"


def test_filter_streams_only_was_live():
    e = [{"id": "a", "title": "x", "live_status": "was_live"},
         {"id": "b", "title": "x", "live_status": "is_live"},
         {"id": "c", "title": "x", "live_status": "is_upcoming"},
         {"id": "d", "title": "x", "live_status": None}]
    assert [x["id"] for x in filter_streams(e, [], [])] == ["a"]


def test_filter_streams_title_patterns():
    e = [{"id": "a", "title": "[NEWS BY DAYLIGHT] 11월", "live_status": "was_live"},
         {"id": "b", "title": "[요즘은 팟캐스트시대] 642", "live_status": "was_live"}]
    assert [x["id"] for x in filter_streams(e, [r"NEWS BY DAYLIGHT"], [])] == ["a"]
    assert [x["id"] for x in filter_streams(e, [], [r"팟캐스트시대"])] == ["a"]


def test_parse_json3_skips_empty_events():
    lines = parse_json3(json.loads((FIX / "sample.ko.json3").read_text()))
    assert lines == [(1200, "안녕하세요 여러분"), (4210, "오늘의 뉴스입니다"),
                     (33000, "정의당은 논평을"), (95000, "[음악]")]


def test_group_lines_30s_windows():
    lines = [(0, "a"), (10_000, "b"), (31_000, "c"), (59_000, "d"), (61_000, "e")]
    assert group_lines(lines) == [(0, "a b"), (31, "c d"), (61, "e")]


def test_format_ts():
    assert format_ts(0) == "00:00:00"
    assert format_ts(3725) == "01:02:05"


def test_ydl_opts_adds_cookiefile_when_configured(tmp_path):
    from src import youtube
    youtube.configure(cookies_file=None)
    assert "cookiefile" not in youtube._ydl_opts({})
    youtube.configure(cookies_file=str(tmp_path / "c.txt"))
    assert youtube._ydl_opts({})["cookiefile"] == str(tmp_path / "c.txt")
    youtube.configure(cookies_file=None)


def test_is_blocked_error():
    from src.youtube import is_blocked_error
    assert is_blocked_error("ERROR: [youtube] x: Sign in to confirm you’re not a bot. This helps")
    assert not is_blocked_error("ERROR: Unable to download webpage: timed out")


def test_ydl_opts_tolerates_missing_formats():
    from src import youtube
    assert youtube._ydl_opts({})["ignore_no_formats_error"] is True


def test_pick_subtitle_url_prefers_manual_then_lang_order():
    from src.youtube import pick_subtitle_url
    info = {"subtitles": {"en": [{"ext": "json3", "url": "e"}]},
            "automatic_captions": {"ko-orig": [{"ext": "json3", "url": "o"}],
                                   "ko": [{"ext": "vtt", "url": "v"}, {"ext": "json3", "url": "k"}]}}
    assert pick_subtitle_url(info) == ("ko", "k")
    info["subtitles"]["ko"] = [{"ext": "json3", "url": "m"}]
    assert pick_subtitle_url(info) == ("ko", "m")
    assert pick_subtitle_url({}) is None


def test_pick_subtitle_url_skips_translated_track():
    def track(url):
        return [{"ext": "json3", "url": url}]

    translated = "https://y/api/timedtext?lang=en&tlang=ko"
    original = "https://y/api/timedtext?lang=ko"
    info = {"automatic_captions": {"ko": track(translated), "ko-orig": track(original)}}
    assert youtube.pick_subtitle_url(info) == ("ko-orig", original)
    # A foreign-language video only has the translation: still use it.
    only = {"automatic_captions": {"ko": track(translated)}}
    assert youtube.pick_subtitle_url(only) == ("ko", translated)
