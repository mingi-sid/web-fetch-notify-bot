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
