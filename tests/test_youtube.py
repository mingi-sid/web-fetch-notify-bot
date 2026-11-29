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
