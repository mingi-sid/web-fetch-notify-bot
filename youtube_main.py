"""
YouTube live-archive summaries.

    python youtube_main.py            # run hourly: find new live archives, summarize, send to Telegram
    python youtube_main.py --dry-run  # print summaries instead of sending; changes no state
"""
import argparse
import asyncio
import os
import tempfile
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional

from loguru import logger

from main import setup_logging, load_config
from src import notifier, youtube, youtube_store, youtube_summary
from src.llm import LLMClient

PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SCAN_LIMIT = 10
DEFAULT_SUBTITLE_WAIT_HOURS = 24
MAX_ATTEMPTS = 5
WINDOW_SEC = 30
COVERAGE_WARN_RATIO = 0.8
BLOCK_NOTICE_KEY = "blocked_notice_at"
BLOCK_NOTICE_INTERVAL = timedelta(hours=24)


def _discover(channel_id: str, channel: Dict, scan_limit: int, dry_run: bool):
    entries = youtube.list_streams(channel["url"], scan_limit)
    streams = youtube.filter_streams(entries, channel.get("title_include") or [], channel.get("title_exclude") or [])
    if not entries:
        # Never treat a failed/empty listing as the channel's first run.
        return
    first_run = not youtube_store.has_channel(channel_id)
    if dry_run:
        logger.info(f"[dry-run] {channel_id}: {len(streams)} live archives listed (first_run={first_run}).")
        return
    if first_run:
        if not streams:
            return  # nothing to mark yet; the next listing with archives becomes the baseline
        for s in streams:
            youtube_store.add_video(s["id"], channel_id, s["title"], s.get("duration"), "skipped")
        logger.info(f"{channel_id}: first run, marked {len(streams)} existing archives as skipped.")
        return
    for s in streams:
        if youtube_store.add_video(s["id"], channel_id, s["title"], s.get("duration"), "pending"):
            logger.info(f"{channel_id}: new live archive {s['id']} '{s['title']}'")


def _video_url(video_id: str) -> str:
    return f"https://youtu.be/{video_id}"


async def _notice(telegram_conf: Dict, chat_id: str, channel_name: str, row: Dict, text: str, dry_run: bool):
    from html import escape
    message = (f"⚠️ <b>{escape(channel_name, quote=False)}</b> · {escape(row['title'], quote=False)}\n"
               f"{text} {_video_url(row['video_id'])}")
    if dry_run:
        print(message)
        return
    await notifier.send_messages(telegram_conf["bot_token"], chat_id, [message])


async def _block_notice(ctx: Dict, chat_id: str, now: datetime):
    """Tells the user YouTube is blocking us, at most once per BLOCK_NOTICE_INTERVAL."""
    last = youtube_store.get_meta(BLOCK_NOTICE_KEY)
    if last and now - datetime.fromisoformat(last) < BLOCK_NOTICE_INTERVAL:
        return
    message = ("⚠️ 유튜브가 자막 요청을 봇으로 의심해 차단하고 있습니다. "
               "config.yaml의 youtube.cookies_file에 쿠키 파일을 지정해 주세요. 대기 중인 방송은 계속 재시도합니다.")
    if ctx["dry_run"]:
        print(message)
        return
    youtube_store.set_meta(BLOCK_NOTICE_KEY, now.isoformat())
    await notifier.send_messages(ctx["telegram"]["bot_token"], chat_id, [message])


async def _process(row: Dict, channel: Dict, ctx: Dict, now: datetime):
    video_id = row["video_id"]
    name = channel.get("name", row["channel_id"])
    chat_id = channel.get("chat_id", ctx["telegram"]["chat_id"])
    dry_run = ctx["dry_run"]

    try:
        with tempfile.TemporaryDirectory() as workdir:
            lines = youtube.fetch_subtitles(video_id, workdir)
    except youtube.SubtitleFetchError as e:
        # A failed download says nothing about whether subtitles exist: keep retrying, never give up.
        if e.blocked:
            await _block_notice(ctx, chat_id, now)
        return
    if not dry_run and youtube_store.get_meta(BLOCK_NOTICE_KEY):
        youtube_store.set_meta(BLOCK_NOTICE_KEY, None)  # downloads work again

    if not lines:
        first_seen = datetime.fromisoformat(row["first_seen_at"])
        if now - first_seen >= timedelta(hours=ctx["wait_hours"]):
            logger.warning(f"{video_id}: no subtitles after {ctx['wait_hours']}h, giving up.")
            if not dry_run:
                youtube_store.set_status(video_id, "no_subtitles")
            await _notice(ctx["telegram"], chat_id, name, row, "자막이 없어 요약하지 못했습니다.", dry_run)
        else:
            logger.info(f"{video_id}: subtitles not available yet; will retry.")
        return

    try:
        info = youtube.fetch_video_info(video_id) or {}
        duration = info.get("duration") or row.get("duration")
        last_sec = lines[-1][0] // 1000
        if duration and last_sec < duration * COVERAGE_WARN_RATIO:
            logger.warning(f"{video_id}: subtitles end at {last_sec}s of {duration}s; summary may be partial.")
        video = {"id": video_id, "title": row["title"], "duration": duration, "upload_date": info.get("upload_date")}
        grouped = youtube.group_lines(lines, WINDOW_SEC)
        mode = channel.get("mode", "support")
        summary = youtube_summary.summarize(ctx["llm"], ctx["model"], mode, video, grouped, ctx["interests"])
        messages = youtube_summary.render(mode, video, summary, name)

        if dry_run:
            print("\n\n----- 8< -----\n\n".join(messages))
            return
        if not await notifier.send_messages(ctx["telegram"]["bot_token"], chat_id, messages):
            raise RuntimeError("Telegram send failed")
        youtube_store.set_status(video_id, "sent")
        logger.info(f"{video_id}: summary sent ({len(messages)} messages).")
    except Exception as e:
        if dry_run:
            logger.error(f"[dry-run] {video_id}: {e}")
            return
        attempts = youtube_store.record_attempt(video_id)
        logger.error(f"{video_id}: summary attempt {attempts}/{MAX_ATTEMPTS} failed: {e}")
        if attempts >= MAX_ATTEMPTS:
            youtube_store.set_status(video_id, "failed")
            await _notice(ctx["telegram"], chat_id, name, row, "요약에 실패했습니다.", dry_run)


async def run_once(config: Dict, llm, dry_run: bool = False, now: Optional[datetime] = None):
    yt_conf = config["youtube"]
    channels = yt_conf.get("channels") or {}
    now = now or datetime.now(timezone.utc)
    provider = config["llm"].get("provider", "anthropic")
    ctx = {
        "llm": llm,
        "model": yt_conf.get("model") or config["llm"][provider]["digest_model"],
        "telegram": {**config["telegram"], **(yt_conf.get("telegram") or {})},
        "interests": yt_conf.get("interests") or {},
        "wait_hours": yt_conf.get("subtitle_wait_hours", DEFAULT_SUBTITLE_WAIT_HOURS),
        "dry_run": dry_run,
    }
    scan_limit = yt_conf.get("scan_limit", DEFAULT_SCAN_LIMIT)
    cookies = yt_conf.get("cookies_file")
    if cookies and not os.path.isabs(cookies):
        cookies = os.path.join(PROJECT_ROOT, cookies)
    if cookies and not os.path.exists(cookies):
        logger.error(f"youtube.cookies_file not found: {cookies}; continuing without cookies.")
        cookies = None
    youtube.configure(cookies_file=cookies)

    for channel_id, channel in channels.items():
        _discover(channel_id, channel, scan_limit, dry_run)

    for row in youtube_store.get_pending():
        channel = channels.get(row["channel_id"])
        if channel is None:
            logger.info(f"{row['video_id']}: channel '{row['channel_id']}' no longer configured; skipping.")
            continue
        await _process(row, channel, ctx, now)


def run():
    parser = argparse.ArgumentParser(description="YouTube live-archive summaries")
    parser.add_argument("--dry-run", action="store_true", help="print summaries instead of sending them")
    args = parser.parse_args()

    try:
        setup_logging()
        config = load_config()
        if not config.get("youtube"):
            logger.warning("No 'youtube' section in config.yaml; nothing to do.")
            return
        youtube_store.setup_database()
        llm = LLMClient(config["llm"])
        asyncio.run(run_once(config, llm, dry_run=args.dry_run))
        llm.log_usage("youtube")
    except Exception as e:
        logger.critical(f"A critical error occurred in the YouTube pipeline: {e}", exc_info=True)


if __name__ == "__main__":
    run()
