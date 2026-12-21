"""Summarize a single YouTube video from a link sent in chat."""
import re
from typing import Iterable, List
from urllib.parse import parse_qs, urlparse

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
