#!/bin/bash

# Runs the YouTube link summary bot (long polling; stays running).
#   Send a YouTube link to the bot in Telegram, get back a summary.

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" &>/dev/null && pwd)"
cd "$PROJECT_DIR"

# systemd has a minimal PATH; let yt-dlp find deno (JS runtime) if installed.
export PATH="$HOME/.deno/bin:$PATH"

if [ -f ".venv/bin/activate" ]; then
    source .venv/bin/activate
fi

exec python3 youtube_bot.py

# --- systemd ---
#
# /etc/systemd/system/youtube-bot.service:
#
# [Unit]
# Description=Telegram YouTube link summary bot
# After=network-online.target
# Wants=network-online.target
#
# [Service]
# User=<your user>
# ExecStart=/path/to/web-fetch-notify-bot/run_youtube_bot.sh
# Restart=always
# RestartSec=10
#
# [Install]
# WantedBy=multi-user.target
#
# sudo systemctl daemon-reload && sudo systemctl enable --now youtube-bot
# journalctl -u youtube-bot -f
