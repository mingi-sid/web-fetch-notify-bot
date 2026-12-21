"""Summarize a single YouTube video from a link sent in chat."""
import re
from typing import Iterable, List
from urllib.parse import parse_qs, urlparse

from loguru import logger

from src import youtube, youtube_store, youtube_summary

URL_RE = re.compile(r"https?://[^\s<>\"']+")
ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_PATH_PREFIXES = ("live", "shorts", "embed")


def _video_id(url: str):
    parsed = urlparse(url.rstrip(").,]>"))
    host = (parsed.hostname or "").lower()
    parts = [p for p in parsed.path.split("/") if p]
    if host == "youtu.be":
        candidate = parts[0] if parts else ""
    elif host == "youtube.com" or host.endswith(".youtube.com"):
        if parsed.path == "/watch":
            candidate = (parse_qs(parsed.query).get("v") or [""])[0]
        elif len(parts) >= 2 and parts[0] in _PATH_PREFIXES:
            candidate = parts[1]
        else:
            return None
    else:
        return None
    return candidate if ID_RE.match(candidate) else None


def extract_video_ids(text: str, extra_urls: Iterable[str] = ()) -> List[str]:
    """YouTube video ids found in `text` and `extra_urls`, in order, without duplicates."""
    ids: List[str] = []
    for url in [*URL_RE.findall(text or ""), *extra_urls]:
        vid = _video_id(url)
        if vid and vid not in ids:
            ids.append(vid)
    return ids


class LinkSummaryError(Exception):
    """A summary could not be produced; `user_message` is safe to show in chat."""

    def __init__(self, user_message: str):
        super().__init__(user_message)
        self.user_message = user_message


def summarize_link(video_id: str, llm, model: str) -> List[str]:
    """Telegram-ready summary messages for one video. Blocking; call from a worker thread."""
    cached = youtube_store.get_link_summary(video_id)
    if cached:
        return cached
    try:
        lines = youtube.fetch_subtitles(video_id)
    except youtube.SubtitleFetchError as e:
        if e.blocked:
            raise LinkSummaryError("유튜브가 자막 요청을 차단했습니다. 서버에 쿠키 파일(youtube.cookies_file) 설정이 필요합니다.") from e
        raise LinkSummaryError("영상 정보를 가져오지 못했습니다. 잠시 후 다시 시도해 주세요.") from e
    if not lines:
        raise LinkSummaryError("이 영상은 한국어 자막이 없어 요약할 수 없습니다.")
    try:
        info = youtube.fetch_video_info(video_id) or {}
        video = {"id": video_id, "title": info.get("title") or "", "duration": info.get("duration"),
                 "upload_date": info.get("upload_date")}
        grouped = youtube.group_lines(lines, 30)
        summary = youtube_summary.summarize(llm, model, "link", video, grouped, {})
        messages = youtube_summary.render("link", video, summary, info.get("channel") or "YouTube")
    except Exception as e:
        logger.exception(f"{video_id}: link summary failed")
        raise LinkSummaryError("요약에 실패했습니다.") from e
    youtube_store.save_link_summary(video_id, messages)
    return messages
