from loguru import logger

from src.youtube_summary import build_prompt, render, summarize, ts_link

V = {"id": "vid", "title": "방송", "duration": 1000, "upload_date": "20261126"}


def test_ts_link_offset_and_clamp():
    assert ts_link("vid", 100, 1000) == '<a href="https://youtu.be/vid?t=95">00:01:40</a>'
    assert 't=0"' in ts_link("vid", 3, 1000)
    assert ts_link("vid", "x", 1000) == ""


def test_render_clamps_bad_timestamps():
    s = {"topics": [{"t": 99999, "title": "a"}, {"t": -4, "title": "b"}, {"t": "x", "title": "c"}], "mentions": []}
    out = "".join(render("monitor", V, s, "XSFM"))
    assert "t=995" in out and "t=0" in out and "• c" in out


def test_render_monitor_no_mentions():
    out = "".join(render("monitor", V, {"topics": [], "mentions": []}, "XSFM"))
    assert "관련 언급 없음" in out and "자동 자막" in out


def test_render_monitor_splits_direct_and_topic():
    s = {"topics": [], "mentions": [
        {"t": 20, "kind": "topic", "target": "산재", "summary": "s", "quote": "q"},
        {"t": 10, "kind": "direct", "target": "정의당", "summary": "s", "quote": "q"}]}
    out = "".join(render("monitor", V, s, "XSFM"))
    assert out.index("🎯") < out.index("정의당") < out.index("📌") < out.index("산재")


def test_render_escapes_html():
    s = {"topics": [{"t": 1, "title": "<b>&", "summary": "x", "opinion": None}]}
    assert "&lt;b&gt;&amp;" in "".join(render("support", V, s, "민하"))


def test_render_support_opinion_and_header():
    s = {"topics": [{"t": 1, "title": "금리", "summary": "인상", "opinion": "서민 부담"}]}
    out = "".join(render("support", V, s, "민하"))
    assert "민하" in out and "2026-11-26" in out and "💬 서민 부담" in out


def test_render_splits_long_output():
    s = {"topics": [{"t": i, "title": "가" * 300, "summary": "나" * 300, "opinion": None} for i in range(30)]}
    msgs = render("support", V, s, "민하")
    assert len(msgs) > 1 and all(len(m) <= 4096 for m in msgs)


def test_build_prompt_contains_lines_and_interests():
    system, prompt = build_prompt("monitor", V, [(65, "안녕")], {"parties": ["정의당"], "topics": ["산재"]})
    assert "[00:01:05] 안녕" in prompt and "정의당" in system + prompt and "산재" in system + prompt


def test_render_huge_field_keeps_html_valid():
    import re
    s = {"topics": [], "mentions": [
        {"t": 10, "kind": "direct", "target": "정의당", "summary": "s", "quote": "<&>" * 3000}]}
    msgs = render("monitor", V, s, "XSFM")
    assert all(len(m) <= 4096 for m in msgs)
    for m in msgs:
        assert not re.search(r"&(?!(amp|lt|gt);)", m)
        assert m.count("<a ") == m.count("</a>") and m.count("<b>") == m.count("</b>")


def test_render_monitor_groups_topics_by_corner():
    s = {"topics": [{"t": 1, "corner": "뉴스 브리핑", "title": "a"},
                    {"t": 2, "corner": "뉴스 브리핑", "title": "b"},
                    {"t": 3, "corner": "대담 <x>", "title": "c"},
                    {"t": 4, "title": "d"}], "mentions": []}
    out = "".join(render("monitor", V, s, "XSFM"))
    assert out.count("[뉴스 브리핑]") == 1 and "[대담 &lt;x&gt;]" in out
    assert out.index("[뉴스 브리핑]") < out.index("• <a") < out.index("[대담") < out.index("</a> d")


def test_monitor_prompt_asks_for_corner_and_proportional_length():
    system, _ = build_prompt("monitor", V, [(0, "x")], {})
    assert '"corner"' in system and "예고" in system


LINK = {
    "overview": "전체 내용입니다.",
    "claims": [{"t": 10, "speaker": "홍길동", "text": "주장 A"}],
    "quotes": [{"t": 20, "speaker": "홍길동", "quote": "핵심 발언 A"}],
    "rebuttals": [{"t": 30, "against": "상대 주장", "text": "재반박 내용", "quote": "비판 발언"}],
}


def test_build_prompt_link_asks_four_sections():
    system, _ = build_prompt("link", V, [(0, "a")], {})
    for key in ("overview", "claims", "quotes", "rebuttals"):
        assert key in system


def test_render_link_sections_in_order():
    out = "".join(render("link", V, LINK, "채널"))
    assert out.index("전체 요약") < out.index("주장") < out.index("핵심 발언") < out.index("재반박")
    assert "채널" in out and "t=5" in out and "t=25" in out and "t=25" in out


def test_render_link_missing_keys_and_bad_values():
    assert isinstance("".join(render("link", V, {}, "c")), str)
    bad = {"claims": [None, {"t": "x", "text": "a"}], "quotes": "bad", "rebuttals": [1]}
    out = "".join(render("link", V, bad, "c"))
    assert "• a" in out and "핵심 발언" not in out and "재반박" not in out


def test_render_link_escapes_and_splits():
    s = {"overview": "<b>&", "claims": [{"t": i, "text": "가" * 300} for i in range(40)]}
    msgs = render("link", V, s, "c")
    assert "&lt;b&gt;&amp;" in msgs[0]
    assert len(msgs) > 1 and all(len(m) <= 4096 for m in msgs)


def test_link_overview_bold_markers_become_html_bold():
    s = {"overview": "일반 **중요 부분** 일반 <i>&"}
    out = "".join(render("link", V, s, "c"))
    assert "<b>중요 부분</b>" in out and "&lt;i&gt;&amp;" in out and "**" not in out


def test_link_prompt_asks_bold_and_max_five_quotes():
    system, _ = build_prompt("link", V, [(0, "a")], {})
    assert "**" in system and "5개" in system


def test_link_quotes_capped_at_five():
    s = {"quotes": [{"t": i, "quote": f"발언{i}"} for i in range(8)]}
    out = "".join(render("link", V, s, "c"))
    assert "발언4" in out and "발언5" not in out


def test_link_short_video_omits_hours():
    out = "".join(render("link", V, {"claims": [{"t": 65, "text": "a"}]}, "c"))  # V duration 1000s
    assert ">01:05</a>" in out and "00:01:05" not in out and "00:16:40" not in out and "16:40" in out


def test_link_long_video_keeps_hours_and_other_modes_unchanged():
    long_v = {**V, "duration": 4000}
    assert ">00:01:05</a>" in "".join(render("link", long_v, {"claims": [{"t": 65, "text": "a"}]}, "c"))
    assert ">00:01:40</a>" in ts_link("vid", 100, 1000)
    unknown = {**V, "duration": None}
    assert ">00:01:05</a>" in "".join(render("link", unknown, {"claims": [{"t": 65, "text": "a"}]}, "c"))


def test_link_quote_falls_back_to_text_key():
    out = "".join(render("link", V, {"quotes": [{"t": 1, "speaker": "A", "text": "대체 발언"}]}, "c"))
    assert "“대체 발언”" in out


def test_link_empty_quotes_are_dropped_and_logged():
    logged = []
    sink = logger.add(lambda m: logged.append(str(m)), level="WARNING")
    try:
        s = {"quotes": [{"t": 1, "quote": None}, {"t": 2, "content": "다른 키"}, {"t": 3, "quote": "  "}]}
        out = "".join(render("link", V, s, "c"))
    finally:
        logger.remove(sink)
    assert "“" not in out and "핵심 발언" not in out
    assert "content" in "".join(logged) and "vid" in "".join(logged)


def test_link_quote_cap_applies_after_dropping_empty():
    s = {"quotes": [{"t": 0}] + [{"t": i, "quote": f"발언{i}"} for i in range(1, 7)]}
    out = "".join(render("link", V, s, "c"))
    assert "발언5" in out and "발언6" not in out


def test_summarize_link_requires_quote_in_schema_only_for_link():
    seen = []

    class LLM:
        def complete_json(self, model, system, prompt, **kwargs):
            seen.append(kwargs.get("schema"))
            return {}

    summarize(LLM(), "m", "link", V, [(0, "a")], {})
    summarize(LLM(), "m", "support", V, [(0, "a")], {})
    quote_item = seen[0]["properties"]["quotes"]["items"]
    assert "quote" in quote_item["required"] and "t" in quote_item["required"]
    assert set(seen[0]["required"]) == {"overview", "claims", "quotes", "rebuttals"}
    assert seen[1] is None
