"""Telegram bot: send a YouTube link, get back a summary.

Runs continuously (long polling). See run_youtube_bot.sh for a systemd example.
Use a bot token no other process is polling.
"""
import asyncio
import os

from loguru import logger
from telegram import Update
from telegram.ext import Application, ContextTypes, MessageHandler, filters

from card_bot import _message_urls, is_allowed
from main import load_config, setup_logging
from src import youtube, youtube_store
from src.llm import LLMClient
from src.youtube_link import LinkSummaryError, extract_video_ids, summarize_link

PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))


def build_app(config: dict, llm) -> Application:
    yt_conf = config.get("youtube") or {}
    token = (yt_conf.get("telegram") or {}).get("bot_token") or config["telegram"]["bot_token"]
    allowed = (yt_conf.get("bot") or {}).get("allowed_chat_ids", [])
    provider = config["llm"].get("provider", "anthropic")
    model = yt_conf.get("model") or config["llm"][provider]["digest_model"]
    if not allowed:
        logger.warning("youtube.bot.allowed_chat_ids is empty: the bot will ignore every chat")

    async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        chat_id = update.effective_chat.id
        if not is_allowed(chat_id, allowed):
            logger.info(f"Ignoring message from chat {chat_id}")
            return
        msg = update.effective_message
        for video_id in extract_video_ids("", _message_urls(update)):
            await msg.reply_text(f"요약 중입니다… https://youtu.be/{video_id}", disable_web_page_preview=True)
            try:
                messages = await asyncio.to_thread(summarize_link, video_id, llm, model)
            except LinkSummaryError as e:
                await msg.reply_text(e.user_message)
                continue
            except Exception:
                logger.exception(f"Unexpected failure for {video_id}")
                await msg.reply_text("요약에 실패했습니다.")
                continue
            for text in messages:
                await msg.reply_text(text, parse_mode="HTML", disable_web_page_preview=True)

    app = Application.builder().token(token).build()
    app.add_handler(MessageHandler(filters.UpdateType.MESSAGE & (filters.TEXT | filters.CAPTION) & ~filters.COMMAND, on_message))
    return app


def main() -> None:
    setup_logging()
    config = load_config()
    cookies = (config.get("youtube") or {}).get("cookies_file")
    if cookies and not os.path.isabs(cookies):
        cookies = os.path.join(PROJECT_ROOT, cookies)
    if cookies and not os.path.exists(cookies):
        logger.error(f"youtube.cookies_file not found: {cookies}; continuing without cookies.")
        cookies = None
    youtube.configure(cookies_file=cookies)
    youtube_store.setup_database()
    llm = LLMClient(config["llm"])
    logger.info("YouTube link bot starting (long polling)")
    build_app(config, llm).run_polling(allowed_updates=[Update.MESSAGE])


if __name__ == "__main__":
    main()
