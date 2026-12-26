"""Prompts and Telegram rendering for YouTube live-archive summaries."""

import html
import re
from typing import Dict, List, Optional, Tuple

from loguru import logger

from src.youtube import format_ts

MAX_MESSAGE_LEN = 4096
LINK_OFFSET_SEC = 5
# Per-field cap: even if every char escapes to 5 ('&amp;'), a block of 3 fields + link stays < 4096.
MAX_FIELD_LEN = 250
MAX_QUOTES = 5

_COMMON_RULES = """\
- 입력은 유튜브 라이브 방송의 한국어 자동 생성 자막이며, 각 줄은 `[HH:MM:SS] 텍스트` 형식입니다.
- 자동 자막이라 인명·정당명·고유명사가 잘못 인식되었을 수 있습니다. 문맥으로 바로잡을 수 있으면 바로잡되, 불확실하면 단정하지 마세요.
- 모든 항목의 "t"는 해당 내용이 시작되는 줄의 시각을 **초 단위 정수**로 적습니다 (예: [00:01:05] → 65).
- 광고, 인사, 음악, 시청자 후원 안내처럼 내용이 없는 부분은 제외합니다.
- 반드시 JSON 하나만 출력하세요."""

_MENTION_RULES = """\
관심 의제 언급(mentions)은 **넓게** 잡습니다.
- "direct": 아래 정당이나 그 소속 정치인을 이름으로 직접 언급한 경우.
- "topic": 이름이 나오지 않더라도 노동·인권 등 관심 의제 자체를 다룬 경우.
아래 목록은 예시일 뿐이며, 목록에 없더라도 관련된 정당·인물·의제면 포함하세요.
- 정당 예시: {parties}
- 의제 예시: {topics}
각 언급의 "target"은 언급 대상(정당·인물·의제 이름), "summary"는 어떤 맥락에서 어떤 태도로 말했는지 1~2문장,
"quote"는 핵심 발언을 자막 원문에 가깝게 옮긴 것(자막 표현을 지어내지 말 것)입니다."""

_SUPPORT_SYSTEM = """\
당신은 시사 라이브 방송을 정리하는 편집자입니다. 이 방송은 넓은 범위의 뉴스를 다루면서 진행자가 견해를 짧게 덧붙입니다.
독자가 방송을 보지 않고도 진행자가 어떤 견해를 밝혔는지 알 수 있게 정리하세요.
{common}

출력 형식:
{{"topics": [{{"t": 정수, "title": "뉴스 제목(짧게)", "summary": "보도 내용 1~2문장",
              "opinion": "진행자의 견해·논평 요약 (없으면 null)"}}],
 "mentions": [{{"t": 정수, "kind": "direct" 또는 "topic", "target": "...", "summary": "...", "quote": "..."}}]}}
topics는 방송 순서대로 빠짐없이 적습니다. mentions는 관심 의제가 나온 경우에만 채우고, 없으면 빈 배열입니다.

{mention_rules}"""

_MONITOR_SYSTEM = """\
당신은 시사 팟캐스트 방송을 모니터링하는 분석가입니다. 독자는 이 방송을 직접 보지 않지만,
어떤 코너로 구성됐는지, 어떤 주제를 다뤘는지, 그리고 진보정당과 젠더·노동·생태·인권 의제에 대해 어떻게 언급했는지 알아야 합니다. 특히, 진보정당을 비판하거나, 사회운동을 비판하거나, 다른 세력의 비판을 언급하며 재반박한 부분은 꼭 포착합니다.
{common}

출력 형식:
{{"topics": [{{"t": 정수, "corner": "코너 이름", "title": "다룬 주제 한 줄"}}],
 "mentions": [{{"t": 정수, "kind": "direct" 또는 "topic", "target": "...", "summary": "...", "quote": "..."}}]}}
topics는 방송 순서대로 빠짐없이 적습니다. "corner"는 그 주제가 속한 코너 이름입니다
(진행자가 소개한 코너명이 있으면 그대로, 없으면 "뉴스 브리핑", "○○○ 대담"처럼 짧게 붙입니다).
긴 대담 코너는 세부 쟁점별로 나눠 적습니다. 관련 언급이 없으면 mentions는 빈 배열입니다.

분량은 관심 의제와의 관련성에 비례하게 씁니다.
- 관심 의제를 본격적으로 다룬 부분은 summary와 quote를 충실히 적습니다.
- 다른 주제를 이야기하다 관심 의제를 지나가듯 언급한 경우는 summary 한 문장, quote는 핵심 한 문장만 적습니다.
- 다음 방송 예고, 코너 소개, 잡담처럼 실제 논의가 없는 부분은 mentions에 넣지 않습니다.

{mention_rules}"""


_LINK_SYSTEM = """\
당신은 유튜브 영상을 정리하는 편집자입니다. 독자는 영상을 보기 전에 내용을 빠르게 파악하려 합니다.
출연자가 무엇을 주장했는지, 어떤 발언이 핵심인지, 반대 주장에 어떻게 재반박·비판했는지 정리하세요.
{common}

출력 형식:
{{"overview": "영상 전체 내용을 한 문단으로 요약. 가장 중요한 부분(핵심 사실·결론·쟁점)은 **이렇게** 별표 두 개로 감싸 강조",
 "claims": [{{"t": 정수, "speaker": "발언자(모르면 null)", "text": "출연자의 주장 1~2문장"}}],
 "quotes": [{{"t": 정수, "speaker": "발언자(모르면 null)", "quote": "핵심 발언을 자막 원문에 가깝게(지어내지 말 것)"}}],
 "rebuttals": [{{"t": 정수, "against": "누구의 어떤 주장에 대한 것인지", "text": "재반박·비판 내용 1~2문장", "quote": "해당 발언(없으면 null)"}}]}}
claims·quotes·rebuttals는 영상 순서대로 적습니다. quotes는 가장 중요한 발언만 골라 최대 5개를 넘지 않게 적습니다. 반대 주장에 대한 재반박이나 비판 발언이 없으면 rebuttals는 빈 배열입니다.
"""


def _obj(properties: Dict, required: List[str]) -> Dict:
    return {"type": "OBJECT", "properties": properties, "required": required}


def _list(item: Dict) -> Dict:
    return {"type": "ARRAY", "items": item}


_STR = {"type": "STRING"}
_OPT_STR = {"type": "STRING", "nullable": True}
_INT = {"type": "INTEGER"}

# Without a schema the model occasionally drops the quoted words.
_LINK_SCHEMA = _obj(
    {
        "overview": _STR,
        "claims": _list(_obj({"t": _INT, "speaker": _OPT_STR, "text": _STR}, ["t", "text"])),
        "quotes": _list(_obj({"t": _INT, "speaker": _OPT_STR, "quote": _STR}, ["t", "quote"])),
        "rebuttals": _list(_obj({"t": _INT, "against": _STR, "text": _STR, "quote": _OPT_STR},
                                ["t", "against", "text"])),
    },
    ["overview", "claims", "quotes", "rebuttals"],
)


def build_prompt(
    mode: str, video: Dict, grouped: List[Tuple[int, str]], interests: Dict
) -> Tuple[str, str]:
    mention_rules = _MENTION_RULES.format(
        parties=", ".join(interests.get("parties") or []) or "(없음)",
        topics=", ".join(interests.get("topics") or []) or "(없음)",
    )
    template = {"monitor": _MONITOR_SYSTEM, "link": _LINK_SYSTEM}.get(mode, _SUPPORT_SYSTEM)
    system = template.format(common=_COMMON_RULES, mention_rules=mention_rules)
    body = "\n".join(f"[{format_ts(sec)}] {text}" for sec, text in grouped)
    prompt = f"방송 제목: {video.get('title', '')}\n\n자막:\n{body}"
    return system, prompt


def summarize(
    llm,
    model: str,
    mode: str,
    video: Dict,
    grouped: List[Tuple[int, str]],
    interests: Dict,
) -> Dict:
    system, prompt = build_prompt(mode, video, grouped, interests)
    extra = {"schema": _LINK_SCHEMA} if mode == "link" else {}
    result = llm.complete_json(model, system, prompt, max_tokens=16000, stage="youtube", **extra)
    if not isinstance(result, dict):
        raise ValueError(f"Unexpected summary shape: {type(result).__name__}")
    return result


def _esc(value) -> str:
    """Escapes a plain field, clipping it first so no block can exceed a Telegram message."""
    text = str(value or "")
    if len(text) > MAX_FIELD_LEN:
        text = text[:MAX_FIELD_LEN] + "…"
    return html.escape(text, quote=False)


def _seconds(value) -> Optional[int]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return None


def ts_link(video_id: str, sec, duration: Optional[int], hours: bool = True) -> str:
    """`<a>` to the moment `sec`, started a few seconds early; '' if `sec` isn't a number."""
    sec = _seconds(sec)
    if sec is None:
        return ""
    sec = max(0, sec)
    if duration:
        sec = min(sec, duration)
    target = max(0, sec - LINK_OFFSET_SEC)
    return f'<a href="https://youtu.be/{video_id}?t={target}">{format_ts(sec, hours)}</a>'


def _bullet(video: Dict, t, text: str) -> str:
    link = ts_link(video["id"], t, video.get("duration"), hours=not video.get("_compact_ts"))
    return f"• {link} {text}" if link else f"• {text}"


def _header(video: Dict, channel_name: str) -> str:
    date = video.get("upload_date") or ""
    if len(date) == 8:
        date = f"{date[:4]}-{date[4:6]}-{date[6:]}"
    meta = [
        p
        for p in (date, format_ts(video["duration"], not video.get("_compact_ts")) if video.get("duration") else "")
        if p
    ]
    meta.append(f'<a href="https://youtu.be/{video["id"]}">영상</a>')
    return (
        f"📺 <b>{_esc(channel_name)}</b> · {_esc(video.get('title'))}\n"
        + " · ".join(meta)
    )


def _mention_blocks(video: Dict, mentions: List[Dict], show_empty: bool) -> List[str]:
    blocks = []
    for kind, label in (
        ("direct", "🎯 <b>직접 언급</b>"),
        ("topic", "📌 <b>의제 언급</b>"),
    ):
        items = [m for m in mentions if isinstance(m, dict) and m.get("kind") == kind]
        if not items:
            continue
        blocks.append(label)
        for m in items:
            line = _bullet(
                video,
                m.get("t"),
                f"<b>{_esc(m.get('target'))}</b>: {_esc(m.get('summary'))}",
            )
            if m.get("quote"):
                line += f"\n  “{_esc(m.get('quote'))}”"
            blocks.append(line)
    if not blocks and show_empty:
        blocks.append("🎯 관심 의제: 관련 언급 없음")
    return blocks


def _dicts(value) -> List[Dict]:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _speaker(item: Dict) -> str:
    return f"<b>{_esc(item.get('speaker'))}</b>: " if item.get("speaker") else ""


def _quote_words(item) -> str:
    if not isinstance(item, dict):
        return ""
    return str(item.get("quote") or "").strip() or str(item.get("text") or "").strip()


def _quotes(video: Dict, value) -> List[Tuple[object, str, str]]:
    """(t, speaker prefix, quote) for usable quotes; the model sometimes puts the words under "text"."""
    items = _dicts(value)
    if value and (len(items) != len(value) or not all(str(q.get("quote") or "").strip() for q in items)):
        logger.warning(f"{video['id']}: quotes without a \"quote\" value: {str(value)[:2000]}")
    usable = [(q.get("t"), _speaker(q), _quote_words(q)) for q in items if _quote_words(q)]
    return usable[:MAX_QUOTES]


def _render_link(video: Dict, summary: Dict, channel_name: str) -> List[str]:
    if video.get("duration") and video["duration"] < 3600:
        video = {**video, "_compact_ts": True}  # under an hour: MM:SS instead of HH:MM:SS
    blocks = [_header(video, channel_name), ""]
    if summary.get("overview"):
        text = html.escape(str(summary["overview"])[:1500], quote=False)
        text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text, flags=re.S).replace("**", "")
        blocks += ["📝 <b>전체 요약</b>", text, ""]
    claims = _dicts(summary.get("claims"))
    if claims:
        blocks.append("🗣 <b>출연자의 주장</b>")
        blocks += [_bullet(video, c.get("t"), _speaker(c) + _esc(c.get("text"))) for c in claims]
        blocks.append("")
    quotes = _quotes(video, summary.get("quotes"))
    if quotes:
        blocks.append("💬 <b>핵심 발언</b>")
        blocks += [_bullet(video, t, f"{speaker}“{_esc(words)}”") for t, speaker, words in quotes]
        blocks.append("")
    rebuttals = _dicts(summary.get("rebuttals"))
    if rebuttals:
        blocks.append("↩️ <b>반대 주장에 대한 재반박·비판</b>")
        for r in rebuttals:
            line = _bullet(video, r.get("t"), f"<b>{_esc(r.get('against'))}</b> → {_esc(r.get('text'))}")
            if r.get("quote"):
                line += f"\n  “{_esc(r.get('quote'))}”"
            blocks.append(line)
        blocks.append("")
    blocks.append("<i>자동 자막 기반이라 인명·당명이 틀릴 수 있습니다.</i>")
    return _split(blocks)


def _split(blocks: List[str]) -> List[str]:
    """Joins blocks with newlines into messages of at most MAX_MESSAGE_LEN chars."""
    messages, current = [], ""
    for block in blocks:
        block = block[:MAX_MESSAGE_LEN]
        candidate = f"{current}\n{block}" if current else block
        if len(candidate) > MAX_MESSAGE_LEN:
            messages.append(current)
            current = block
        else:
            current = candidate
    if current:
        messages.append(current)
    return messages


def render(mode: str, video: Dict, summary: Dict, channel_name: str) -> List[str]:
    if mode == "link":
        return _render_link(video, summary, channel_name)
    topics = [t for t in summary.get("topics") or [] if isinstance(t, dict)]
    mentions = summary.get("mentions") or []
    blocks = [_header(video, channel_name), ""]

    if mode == "monitor":
        blocks.append("🗂 <b>다룬 주제</b>")
        corner = None
        for t in topics:
            if t.get("corner") and t.get("corner") != corner:
                corner = t.get("corner")
                blocks.append(f"<b>[{_esc(corner)}]</b>")
            blocks.append(_bullet(video, t.get("t"), _esc(t.get("title"))))
        blocks.append("")
        blocks += _mention_blocks(video, mentions, show_empty=True)
        blocks += ["", "<i>자동 자막 기반이라 인명·당명이 틀릴 수 있습니다.</i>"]
    else:
        blocks.append("🗂 <b>다룬 뉴스</b>")
        for t in topics:
            line = _bullet(
                video,
                t.get("t"),
                f"<b>{_esc(t.get('title'))}</b> — {_esc(t.get('summary'))}",
            )
            if t.get("opinion"):
                line += f"\n  💬 {_esc(t.get('opinion'))}"
            blocks.append(line)
        extra = _mention_blocks(video, mentions, show_empty=False)
        if extra:
            blocks += [""] + extra
    return _split(blocks)
