"""YouTube access via yt-dlp: live-archive listing and Korean auto-subtitles."""
import json
import os
import re
from typing import Dict, List, Optional, Tuple

from loguru import logger

SUB_LANGS = ["ko", "ko-orig"]
_BLOCK_MARKERS = ("confirm you", "not a bot", "Sign in to confirm")

_settings: Dict = {"cookies_file": None}


class SubtitleFetchError(Exception):
    """Subtitle download failed (as opposed to no subtitles existing yet)."""

    def __init__(self, message: str, blocked: bool = False):
        super().__init__(message)
        self.blocked = blocked


def configure(cookies_file: Optional[str] = None):
    """Sets options shared by every yt-dlp call (e.g. a Netscape cookies.txt for bot checks)."""
    _settings["cookies_file"] = cookies_file


def is_blocked_error(message: str) -> bool:
    return any(marker in message for marker in _BLOCK_MARKERS)


def _ydl_opts(opts: Dict) -> Dict:
    # Subtitles/metadata only: with cookies but no JS runtime YouTube may expose no video formats,
    # which would otherwise abort the whole extraction.
    base = {"quiet": True, "no_warnings": True, "noprogress": True, "ignore_no_formats_error": True}
    if _settings["cookies_file"]:
        base["cookiefile"] = _settings["cookies_file"]
    return {**base, **opts}


def _ydl(opts: Dict):
    import yt_dlp
    return yt_dlp.YoutubeDL(_ydl_opts(opts))


def list_streams(channel_url: str, limit: int) -> List[Dict]:
    """Lists the channel's /streams tab (newest first) without per-video requests."""
    url = channel_url.rstrip("/") + "/streams"
    try:
        with _ydl({"extract_flat": "in_playlist", "playlistend": limit}) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as e:
        logger.error(f"Could not list streams for {url}: {e}")
        return []
    return [{"id": e.get("id"), "title": e.get("title") or "", "live_status": e.get("live_status"),
             "duration": int(e["duration"]) if e.get("duration") else None}
            for e in (info.get("entries") or [])[:limit] if e and e.get("id")]


def filter_streams(entries: List[Dict], include: List[str], exclude: List[str]) -> List[Dict]:
    """Keeps finished live broadcasts whose title passes the include/exclude regexes."""
    result = []
    for e in entries:
        if e.get("live_status") != "was_live":
            continue
        title = e.get("title") or ""
        if include and not any(re.search(p, title) for p in include):
            continue
        if any(re.search(p, title) for p in exclude):
            continue
        result.append(e)
    return result


def fetch_video_info(video_id: str) -> Optional[Dict]:
    try:
        with _ydl({"skip_download": True}) as ydl:
            info = ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)
    except Exception as e:
        logger.error(f"Could not fetch info for {video_id}: {e}")
        return None
    return {"upload_date": info.get("upload_date"),
            "duration": int(info["duration"]) if info.get("duration") else None,
            "title": info.get("title"),
            "channel": info.get("channel") or info.get("uploader")}


def pick_subtitle_url(info: Dict) -> Optional[Tuple[str, str]]:
    """
    Returns (lang, json3 url): manual before auto captions, in SUB_LANGS order.
    Machine-translated tracks ("tlang=") come last: YouTube often answers them with HTTP 429,
    and even Korean videos can list "ko" as a translation of an English track.
    """
    found = [(lang, t["url"])
             for key in ("subtitles", "automatic_captions")
             for lang in SUB_LANGS
             for t in (info.get(key) or {}).get(lang) or []
             if t.get("ext") == "json3" and t.get("url")]
    originals = [f for f in found if "tlang=" not in f[1]]
    return next(iter(originals or found), None)


def fetch_subtitles(video_id: str, workdir: str = "") -> Optional[List[Tuple[int, str]]]:
    """
    Fetches Korean (manual or auto) json3 subtitles; None if there are none yet.
    Reads the caption URL from the metadata instead of yt-dlp's download step, which writes
    nothing when YouTube exposes no video formats (e.g. cookies without a JS runtime).
    Raises SubtitleFetchError when the request itself fails (blocked=True for bot checks).
    """
    try:
        with _ydl({"skip_download": True}) as ydl:
            info = ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)
            picked = pick_subtitle_url(info or {})
            if not picked:
                logger.info(f"No Korean subtitles yet for {video_id}")
                return None
            lang, url = picked
            data = json.loads(ydl.urlopen(url).read().decode("utf-8"))
    except Exception as e:
        logger.error(f"Subtitle download failed for {video_id}: {e}")
        raise SubtitleFetchError(str(e), blocked=is_blocked_error(str(e))) from e
    lines = parse_json3(data)
    logger.info(f"{video_id}: fetched {lang} subtitles ({len(lines)} lines)")
    return lines or None


def parse_json3(data: Dict) -> List[Tuple[int, str]]:
    """Returns (start ms, text) per caption event, skipping empty/newline-only events."""
    lines = []
    for event in data.get("events") or []:
        segs = event.get("segs")
        if not segs:
            continue
        text = "".join(s.get("utf8", "") for s in segs).replace("\n", " ")
        text = re.sub(r"\s+", " ", text).strip()
        if text:
            lines.append((int(event.get("tStartMs", 0)), text))
    return lines


def group_lines(lines: List[Tuple[int, str]], window_sec: int = 30) -> List[Tuple[int, str]]:
    """Merges caption lines into windows of `window_sec`, each starting at its first line."""
    groups: List[Tuple[int, List[str]]] = []
    start_ms = None
    for ms, text in lines:
        if start_ms is None or ms - start_ms >= window_sec * 1000:
            start_ms = ms
            groups.append((ms // 1000, [text]))
        else:
            groups[-1][1].append(text)
    return [(sec, " ".join(texts)) for sec, texts in groups]


def format_ts(seconds: int, hours: bool = True) -> str:
    """HH:MM:SS, or MM:SS when `hours` is False."""
    seconds = int(seconds)
    if not hours:
        return f"{seconds // 60:02d}:{seconds % 60:02d}"
    return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"
